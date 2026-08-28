"""PostgreSQL adapter for the redacted Feishu inbound fact boundary."""

from __future__ import annotations

import hmac
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.feishu import (
    FeishuChatType,
    FeishuIngressDecision,
    FeishuIngressStatus,
    FeishuPrincipalSource,
)
from database.feishu_authorization import resolve_current_s1_authorization
from database.models import (
    ConversationRow,
    FeishuAppBindingRow,
    FeishuChatBindingRow,
    FeishuIdentityBindingRow,
    FeishuIngressEventRow,
    TenantRow,
)
from imaging_domain.feishu_persistence import (
    FeishuAppBindingRecord,
    FeishuChatBindingRecord,
    FeishuIngressDraft,
    FeishuIngressRecord,
    FeishuIngressRegistration,
    FeishuPrincipalResolution,
)
from imaging_domain.formal_persistence import TrustedPrincipalRecord
from imaging_domain.persistence import IdempotencyConflictError, RepositoryError


def _failure(exc: BaseException) -> RepositoryError:
    retryable = isinstance(exc, DBAPIError) and bool(exc.connection_invalidated)
    return RepositoryError(
        "REPOSITORY_UNAVAILABLE" if retryable else "REPOSITORY_OPERATION_FAILED",
        "Persistence operation failed.",
        retryable=retryable,
    )


def _ingress_record(row: FeishuIngressEventRow) -> FeishuIngressRecord:
    return FeishuIngressRecord(
        id=row.id,
        event_id=row.event_id,
        message_id=row.message_id,
        tenant_id=row.tenant_id,
        status=FeishuIngressStatus(row.status),
        decision=(
            FeishuIngressDecision(row.decision_code)
            if row.decision_code is not None
            else None
        ),
        trace_id=row.trace_id,
        conversation_id=row.conversation_id,
        command_id=row.command_id,
        principal_source=(
            FeishuPrincipalSource(row.principal_source)
            if row.principal_source is not None
            else None
        ),
    )


class SqlAlchemyFeishuIngressRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def register_event(
        self,
        *,
        draft: FeishuIngressDraft,
    ) -> FeishuIngressRegistration:
        row = FeishuIngressEventRow(
            id=draft.id,
            event_id=draft.event_id,
            message_id=draft.message_id,
            app_id=draft.app_id,
            tenant_key=draft.tenant_key,
            sender_open_id=draft.sender_open_id,
            sender_type=draft.sender_type,
            chat_id=draft.chat_id,
            chat_type=draft.chat_type,
            schema_version=draft.schema_version,
            event_type=draft.event_type,
            message_type=draft.message_type,
            content_sha256=draft.content_sha256,
            event_fingerprint=draft.event_fingerprint,
            message_fingerprint=draft.message_fingerprint,
            trace_id=draft.trace_id,
            audit_json=draft.audit,
            received_at=draft.received_at,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as exc:
            constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            if constraint not in {
                "uq_feishu_ingress_event_id",
                "uq_feishu_ingress_message_id",
                "pk_feishu_ingress_events",
            }:
                raise _failure(exc) from None
            try:
                if constraint in {"uq_feishu_ingress_event_id", "pk_feishu_ingress_events"}:
                    existing = await self._session.scalar(
                        select(FeishuIngressEventRow).where(
                            FeishuIngressEventRow.event_id == draft.event_id
                        )
                    )
                    matching = existing is not None and hmac.compare_digest(
                        existing.event_fingerprint,
                        draft.event_fingerprint,
                    )
                    replay_decision = FeishuIngressDecision.EVENT_REPLAYED
                else:
                    existing = await self._session.scalar(
                        select(FeishuIngressEventRow).where(
                            FeishuIngressEventRow.message_id == draft.message_id
                        )
                    )
                    matching = (
                        existing is not None
                        and existing.message_fingerprint is not None
                        and draft.message_fingerprint is not None
                        and hmac.compare_digest(
                            existing.message_fingerprint,
                            draft.message_fingerprint,
                        )
                    )
                    replay_decision = FeishuIngressDecision.MESSAGE_REPLAYED
            except SQLAlchemyError as lookup_exc:
                raise _failure(lookup_exc) from None
            if not matching or existing is None:
                raise IdempotencyConflictError from None
            return FeishuIngressRegistration(
                record=_ingress_record(existing),
                replay=True,
                replay_decision=replay_decision,
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        return FeishuIngressRegistration(record=_ingress_record(row), replay=False)

    async def resolve_app(self, *, app_id: str) -> FeishuAppBindingRecord | None:
        try:
            row = await self._session.scalar(
                select(FeishuAppBindingRow)
                .join(TenantRow, TenantRow.id == FeishuAppBindingRow.tenant_id)
                .where(
                    FeishuAppBindingRow.app_id == app_id,
                    FeishuAppBindingRow.status == "active",
                    TenantRow.status == "active",
                )
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            return None
        return FeishuAppBindingRecord(
            tenant_id=row.tenant_id,
            tenant_key=row.tenant_key,
            app_id=row.app_id,
            bot_open_id=row.bot_open_id,
            audience_mode=row.audience_mode,
            public_user_id=row.public_user_id,
            public_permission_scope_id=row.public_permission_scope_id,
        )

    async def resolve_principal(
        self,
        *,
        app: FeishuAppBindingRecord,
        open_id: str,
    ) -> FeishuPrincipalResolution:
        now = datetime.now(UTC)
        try:
            identity = await self._session.scalar(
                select(FeishuIdentityBindingRow).where(
                    FeishuIdentityBindingRow.app_id == app.app_id,
                    FeishuIdentityBindingRow.open_id == open_id,
                )
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if identity is not None:
            if (
                identity.tenant_id != app.tenant_id
                or identity.app_id != app.app_id
                or identity.open_id != open_id
                or identity.status != "active"
                or identity.classification != "S1"
            ):
                return _principal_denied(FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED)
            principal = await resolve_current_s1_authorization(
                self._session,
                tenant_id=identity.tenant_id,
                user_id=identity.user_id,
                permission_scope_id=identity.permission_scope_id,
                now=now,
            )
            if principal is None:
                return _principal_denied(FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED)
            return FeishuPrincipalResolution(
                principal=principal,
                source=FeishuPrincipalSource.EXPLICIT_IDENTITY,
                decision=None,
            )
        if app.audience_mode != "tenant_s1_public":
            return _principal_denied(FeishuIngressDecision.UNKNOWN_IDENTITY)
        if app.public_user_id is None or app.public_permission_scope_id is None:
            return _principal_denied(FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED)
        principal = await resolve_current_s1_authorization(
            self._session,
            tenant_id=app.tenant_id,
            user_id=app.public_user_id,
            permission_scope_id=app.public_permission_scope_id,
            now=now,
        )
        if principal is None:
            return _principal_denied(FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED)
        return FeishuPrincipalResolution(
            principal=principal,
            source=FeishuPrincipalSource.TENANT_S1_PUBLIC,
            decision=None,
        )

    async def resolve_group(
        self,
        *,
        app: FeishuAppBindingRecord,
        chat_id: str,
    ) -> FeishuChatBindingRecord | None:
        try:
            row = await self._session.scalar(
                select(FeishuChatBindingRow).where(
                    FeishuChatBindingRow.tenant_id == app.tenant_id,
                    FeishuChatBindingRow.app_id == app.app_id,
                    FeishuChatBindingRow.chat_id == chat_id,
                    FeishuChatBindingRow.chat_type == "group",
                    FeishuChatBindingRow.status == "active",
                )
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            return None
        return FeishuChatBindingRecord(
            tenant_id=row.tenant_id,
            app_id=row.app_id,
            chat_id=row.chat_id,
            internal=row.internal,
        )

    async def ensure_conversation(
        self,
        *,
        principal: TrustedPrincipalRecord,
        app_id: str,
        chat_id: str,
        chat_type: FeishuChatType,
        conversation_id: UUID,
        title: str,
        created_at: datetime,
    ) -> UUID:
        scope = principal.scopes[0]
        statement = (
            pg_insert(ConversationRow)
            .values(
                id=conversation_id,
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                title=title,
                status="active",
                source_channel="feishu",
                classification="S1",
                permission_scope_id=scope.id,
                row_version=0,
                created_at=created_at,
                updated_at=created_at,
            )
            .on_conflict_do_nothing(index_elements=[ConversationRow.id])
        )
        try:
            await self._session.execute(statement)
            row = await self._session.scalar(
                select(ConversationRow).where(
                    ConversationRow.tenant_id == principal.tenant_id,
                    ConversationRow.id == conversation_id,
                )
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None or (
            row.owner_user_id != principal.user_id
            or row.permission_scope_id != scope.id
            or row.classification != "S1"
            or row.source_channel != "feishu"
            or row.status != "active"
        ):
            raise RepositoryError(
                "FEISHU_CONVERSATION_BINDING_CONFLICT",
                "Feishu conversation binding is not valid.",
            )
        del app_id, chat_id, chat_type
        return row.id

    async def mark_decision(
        self,
        *,
        ingress_id: UUID,
        tenant_id: UUID | None,
        status: FeishuIngressStatus,
        decision: FeishuIngressDecision,
        processed_at: datetime,
        conversation_id: UUID | None = None,
        command_id: UUID | None = None,
        principal_source: FeishuPrincipalSource | None = None,
        content_sha256: str | None = None,
    ) -> FeishuIngressRecord:
        values: dict[str, object] = {
            "tenant_id": tenant_id,
            "status": status.value,
            "decision_code": decision.value,
            "processed_at": processed_at,
            "conversation_id": conversation_id,
            "command_id": command_id,
            "principal_source": (
                principal_source.value if principal_source is not None else None
            ),
        }
        if principal_source is not None:
            values["audit_json"] = FeishuIngressEventRow.audit_json.op("||")(
                {"principalSource": principal_source.value}
            )
        if content_sha256 is not None:
            values["content_sha256"] = content_sha256
        try:
            row = (
                await self._session.scalars(
                    update(FeishuIngressEventRow)
                    .where(
                        FeishuIngressEventRow.id == ingress_id,
                        FeishuIngressEventRow.status == FeishuIngressStatus.RECEIVED.value,
                    )
                    .values(**values)
                    .returning(FeishuIngressEventRow)
                )
            ).one_or_none()
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            raise RepositoryError(
                "FEISHU_INGRESS_STATE_CONFLICT",
                "Feishu ingress state changed concurrently.",
            )
        return _ingress_record(row)


def _principal_denied(decision: FeishuIngressDecision) -> FeishuPrincipalResolution:
    return FeishuPrincipalResolution(principal=None, source=None, decision=decision)

"""Controlled PostgreSQL adapter for TASK-011A live provisioning evidence."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import pairwise
from types import TracebackType
from uuid import UUID, uuid5

from sqlalchemy import Select, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from database.feishu_authorization import resolve_current_s1_authorization
from database.metadata import SCHEMA_NAME
from database.models import (
    FeishuAppBindingRow,
    FeishuCardDeliveryAttemptRow,
    FeishuCardDeliveryRow,
    FeishuChatBindingRow,
    FeishuIdentityBindingRow,
    FeishuIngressEventRow,
    JobRow,
)
from imaging_domain.feishu_live import (
    FeishuBindingMutation,
    FeishuChallengeSnapshot,
    FeishuMessageEvidenceSnapshot,
    FeishuPreflightSnapshot,
    FeishuProvisioningError,
    FeishuProvisioningTarget,
    classify_feishu_job_terminal,
    correlation_sha256,
)
from imaging_domain.persistence import RepositoryError

_PROVISIONING_NAMESPACE = UUID("7a727646-782d-4d2f-90f9-e523f40d1d31")
_EXPECTED_REVISION = "0010_task011a_public_s1_audience"
_EXPECTED_RUNTIME_GRANTS: dict[str, frozenset[str]] = {
    "feishu_app_bindings": frozenset({"SELECT"}),
    "feishu_identity_bindings": frozenset({"SELECT"}),
    "feishu_chat_bindings": frozenset({"SELECT"}),
    "feishu_ingress_events": frozenset({"SELECT", "INSERT", "UPDATE"}),
    "feishu_card_deliveries": frozenset({"SELECT", "INSERT", "UPDATE"}),
    "feishu_card_delivery_attempts": frozenset({"SELECT", "INSERT"}),
}
FEISHU_TABLE_PRIVILEGES = (
    "SELECT",
    "INSERT",
    "UPDATE",
    "DELETE",
    "TRUNCATE",
    "REFERENCES",
    "TRIGGER",
)


class SqlAlchemyFeishuProvisioningRepository:
    """Exact-match mapping mutations and read-only live evidence checks."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        now_factory: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._now_factory = now_factory or (lambda: datetime.now(UTC))

    async def require_internal_target(self, target: FeishuProvisioningTarget) -> None:
        now = self._now_factory()
        try:
            principal = await resolve_current_s1_authorization(
                self._session,
                tenant_id=target.tenant_id,
                user_id=target.user_id,
                permission_scope_id=target.permission_scope_id,
                now=now,
            )
        except RepositoryError:
            raise FeishuProvisioningError("FEISHU_INTERNAL_TARGET_LOOKUP_FAILED") from None
        if principal is None:
            raise FeishuProvisioningError("FEISHU_INTERNAL_TARGET_INVALID")

    async def ensure_app_binding(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation:
        row = await self._session.scalar(
            select(FeishuAppBindingRow)
            .where(FeishuAppBindingRow.app_id == target.app_id)
            .with_for_update()
        )
        if row is None:
            self._session.add(
                FeishuAppBindingRow(
                    id=_stable_binding_id("app", target.app_id),
                    tenant_id=target.tenant_id,
                    app_id=target.app_id,
                    tenant_key=target.tenant_key,
                    bot_open_id=target.bot_open_id,
                    audience_mode=target.audience_mode.value,
                    public_user_id=target.public_user_id,
                    public_permission_scope_id=target.public_permission_scope_id,
                    status="active",
                )
            )
            await self._flush()
            return FeishuBindingMutation(created_count=1)
        if not _app_matches(row, target) or row.status != "active":
            raise FeishuProvisioningError("FEISHU_APP_BINDING_MISMATCH")
        return FeishuBindingMutation(reused_count=1)

    async def ensure_identity_binding(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation:
        row = await self._session.scalar(
            select(FeishuIdentityBindingRow)
            .where(
                FeishuIdentityBindingRow.app_id == target.app_id,
                FeishuIdentityBindingRow.open_id == target.user_open_id,
            )
            .with_for_update()
        )
        if row is None:
            self._session.add(
                FeishuIdentityBindingRow(
                    id=_stable_binding_id(
                        "identity", target.app_id, target.user_open_id
                    ),
                    tenant_id=target.tenant_id,
                    app_id=target.app_id,
                    open_id=target.user_open_id,
                    user_id=target.user_id,
                    permission_scope_id=target.permission_scope_id,
                    classification="S1",
                    status="active",
                )
            )
            await self._flush()
            return FeishuBindingMutation(created_count=1)
        if not _identity_matches(row, target) or row.status != "active":
            raise FeishuProvisioningError("FEISHU_IDENTITY_BINDING_MISMATCH")
        return FeishuBindingMutation(reused_count=1)

    async def ensure_chat_binding(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation:
        if target.group_chat_id is None:
            raise FeishuProvisioningError("FEISHU_GROUP_TARGET_REQUIRED")
        row = await self._session.scalar(
            select(FeishuChatBindingRow)
            .where(
                FeishuChatBindingRow.app_id == target.app_id,
                FeishuChatBindingRow.chat_id == target.group_chat_id,
            )
            .with_for_update()
        )
        if row is None:
            self._session.add(
                FeishuChatBindingRow(
                    id=_stable_binding_id("chat", target.app_id, target.group_chat_id),
                    tenant_id=target.tenant_id,
                    app_id=target.app_id,
                    chat_id=target.group_chat_id,
                    chat_type="group",
                    internal=True,
                    status="active",
                )
            )
            await self._flush()
            return FeishuBindingMutation(created_count=1)
        if not _chat_matches(row, target) or row.status != "active":
            raise FeishuProvisioningError("FEISHU_CHAT_BINDING_MISMATCH")
        return FeishuBindingMutation(reused_count=1)

    async def disable_exact_bindings(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation:
        app = await self._session.scalar(
            select(FeishuAppBindingRow)
            .where(FeishuAppBindingRow.app_id == target.app_id)
            .with_for_update()
        )
        identity = await self._session.scalar(
            select(FeishuIdentityBindingRow)
            .where(
                FeishuIdentityBindingRow.app_id == target.app_id,
                FeishuIdentityBindingRow.open_id == target.user_open_id,
            )
            .with_for_update()
        )
        chat: FeishuChatBindingRow | None = None
        if target.group_chat_id is not None:
            chat = await self._session.scalar(
                select(FeishuChatBindingRow)
                .where(
                    FeishuChatBindingRow.app_id == target.app_id,
                    FeishuChatBindingRow.chat_id == target.group_chat_id,
                )
                .with_for_update()
            )
        if (
            app is None
            or not _app_matches(app, target)
            or identity is None
            or not _identity_matches(identity, target)
            or (
                target.group_chat_id is not None
                and (chat is None or not _chat_matches(chat, target))
            )
        ):
            raise FeishuProvisioningError("FEISHU_DISABLE_TARGET_MISMATCH")
        rows: list[FeishuAppBindingRow | FeishuIdentityBindingRow | FeishuChatBindingRow] = [
            identity,
        ]
        if chat is not None:
            rows.append(chat)
        rows.append(app)
        disabled = 0
        reused = 0
        for row in rows:
            if row.status == "active":
                row.status = "disabled"
                disabled += 1
            elif row.status == "disabled":
                reused += 1
            else:
                raise FeishuProvisioningError("FEISHU_DISABLE_TARGET_MISMATCH")
        await self._flush()
        return FeishuBindingMutation(disabled_count=disabled, reused_count=reused)

    async def inspect_preflight(
        self,
        target: FeishuProvisioningTarget,
        *,
        runtime_role: str,
        outbound_disabled: bool,
    ) -> FeishuPreflightSnapshot:
        revision = await self._session.scalar(
            text("SELECT version_num FROM public.alembic_version")
        )
        try:
            await self.require_internal_target(target)
        except FeishuProvisioningError:
            internal_target_valid = False
        else:
            internal_target_valid = True
        active_mapping_count = await self._active_mapping_count(target)
        actual_role = await self._session.scalar(text("SELECT current_user"))
        grant_check_count = 0
        valid_grant_count = 0
        for table_name, allowed in _EXPECTED_RUNTIME_GRANTS.items():
            qualified_name = f"{SCHEMA_NAME}.{table_name}"
            for privilege in FEISHU_TABLE_PRIVILEGES:
                actual = bool(
                    await self._session.scalar(
                        select(
                            func.has_table_privilege(
                                func.current_user(), qualified_name, privilege
                            )
                        )
                    )
                )
                grant_check_count += 1
                if actual is (privilege in allowed):
                    valid_grant_count += 1
        return FeishuPreflightSnapshot(
            revision=str(revision) if revision is not None else None,
            expected_mapping_count=target.expected_mapping_count,
            active_mapping_count=active_mapping_count,
            grant_check_count=grant_check_count,
            valid_grant_count=valid_grant_count,
            internal_target_valid=internal_target_valid,
            runtime_role_matches=actual_role == runtime_role,
            outbound_disabled=outbound_disabled,
        )

    async def inspect_messages(
        self,
        target: FeishuProvisioningTarget,
        *,
        direct_challenge_sha256: str,
        group_challenge_sha256: str,
        challenge_not_before: datetime,
    ) -> FeishuMessageEvidenceSnapshot:
        if target.group_chat_id is None:
            raise FeishuProvisioningError("FEISHU_GROUP_TARGET_REQUIRED")
        await self.require_internal_target(target)
        if await self._active_mapping_count(target) != target.expected_mapping_count:
            raise FeishuProvisioningError("FEISHU_MESSAGE_TARGET_INVALID")
        direct = await self._inspect_challenge(
            target,
            challenge_sha256=direct_challenge_sha256,
            chat_type="p2p",
            chat_id=None,
            challenge_not_before=challenge_not_before,
        )
        group = await self._inspect_challenge(
            target,
            challenge_sha256=group_challenge_sha256,
            chat_type="group",
            chat_id=target.group_chat_id,
            challenge_not_before=challenge_not_before,
        )
        return FeishuMessageEvidenceSnapshot(direct=direct, group=group)

    async def _active_mapping_count(self, target: FeishuProvisioningTarget) -> int:
        app = await self._session.scalar(
            select(FeishuAppBindingRow).where(FeishuAppBindingRow.app_id == target.app_id)
        )
        identity = await self._session.scalar(
            select(FeishuIdentityBindingRow).where(
                FeishuIdentityBindingRow.app_id == target.app_id,
                FeishuIdentityBindingRow.open_id == target.user_open_id,
            )
        )
        rows_valid = int(
            app is not None and app.status == "active" and _app_matches(app, target)
        ) + int(
            identity is not None
            and identity.status == "active"
            and _identity_matches(identity, target)
        )
        if target.group_chat_id is not None:
            chat = await self._session.scalar(
                select(FeishuChatBindingRow).where(
                    FeishuChatBindingRow.app_id == target.app_id,
                    FeishuChatBindingRow.chat_id == target.group_chat_id,
                )
            )
            rows_valid += int(
                chat is not None and chat.status == "active" and _chat_matches(chat, target)
            )
        return rows_valid

    async def _inspect_challenge(
        self,
        target: FeishuProvisioningTarget,
        *,
        challenge_sha256: str,
        chat_type: str,
        chat_id: str | None,
        challenge_not_before: datetime,
    ) -> FeishuChallengeSnapshot:
        ingress_rows = list(
            await self._session.scalars(
                feishu_ingress_evidence_statement(
                    target,
                    challenge_sha256=challenge_sha256,
                    chat_type=chat_type,
                    chat_id=chat_id,
                    challenge_not_before=challenge_not_before,
                )
            )
        )
        command_ids = {row.command_id for row in ingress_rows if row.command_id is not None}
        job_count = 0
        job_terminal = False
        job_succeeded = False
        job_failed_safely = False
        if command_ids:
            jobs = list(
                await self._session.scalars(
                    select(JobRow).where(JobRow.id.in_(command_ids))
                )
            )
            job_count = len(jobs)
            if len(jobs) == 1:
                job = jobs[0]
                job_terminal, job_succeeded, job_failed_safely = (
                    classify_feishu_job_terminal(job.status, job.error_code)
                )
        ingress_ids = [row.id for row in ingress_rows]
        deliveries: list[FeishuCardDeliveryRow] = []
        if ingress_ids:
            deliveries = list(
                await self._session.scalars(
                    select(FeishuCardDeliveryRow).where(
                        FeishuCardDeliveryRow.ingress_id.in_(ingress_ids)
                    )
                )
            )
        delivery_ids = [row.id for row in deliveries]
        attempts: list[FeishuCardDeliveryAttemptRow] = []
        if delivery_ids:
            attempts = list(
                await self._session.scalars(
                    select(FeishuCardDeliveryAttemptRow)
                    .where(FeishuCardDeliveryAttemptRow.delivery_id.in_(delivery_ids))
                    .order_by(
                        FeishuCardDeliveryAttemptRow.delivery_id,
                        FeishuCardDeliveryAttemptRow.attempt,
                    )
                )
            )
        return FeishuChallengeSnapshot(
            ingress_count=len(ingress_rows),
            command_count=len(command_ids),
            job_count=job_count,
            job_terminal=job_terminal,
            job_succeeded=job_succeeded,
            job_failed_safely=job_failed_safely,
            delivery_count=len(deliveries),
            initial_card_count=sum(
                row.initial_reply_message_id is not None and row.card_message_id is not None
                for row in deliveries
            ),
            final_delivery_count=sum(
                row.stage == "final" and row.status == "delivered" for row in deliveries
            ),
            attempt_count=len(attempts),
            attempts_append_only=feishu_delivery_attempts_are_valid(deliveries, attempts),
            message_id_sha256=(
                correlation_sha256(ingress_rows[0].message_id)
                if len(ingress_rows) == 1 and ingress_rows[0].message_id is not None
                else None
            ),
        )

    async def _flush(self) -> None:
        try:
            await self._session.flush()
        except SQLAlchemyError:
            raise FeishuProvisioningError("FEISHU_PROVISION_TRANSACTION_FAILED") from None


def feishu_ingress_evidence_statement(
    target: FeishuProvisioningTarget,
    *,
    challenge_sha256: str,
    chat_type: str,
    chat_id: str | None,
    challenge_not_before: datetime,
) -> Select[tuple[FeishuIngressEventRow]]:
    predicates = [
        FeishuIngressEventRow.tenant_id == target.tenant_id,
        FeishuIngressEventRow.app_id == target.app_id,
        FeishuIngressEventRow.sender_open_id == target.user_open_id,
        FeishuIngressEventRow.chat_type == chat_type,
        FeishuIngressEventRow.content_sha256 == challenge_sha256,
        FeishuIngressEventRow.received_at >= challenge_not_before,
        FeishuIngressEventRow.status == "command_submitted",
        FeishuIngressEventRow.decision_code == "accepted",
        FeishuIngressEventRow.message_type == "text",
    ]
    if chat_id is not None:
        predicates.append(FeishuIngressEventRow.chat_id == chat_id)
    return select(FeishuIngressEventRow).where(*predicates)


class SqlAlchemyFeishuProvisioningUnitOfWork:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        now_factory: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._now_factory = now_factory
        self._session: AsyncSession | None = None
        self.provisioning: SqlAlchemyFeishuProvisioningRepository

    async def __aenter__(self) -> SqlAlchemyFeishuProvisioningUnitOfWork:
        self._session = self._session_factory()
        await self._session.begin()
        self.provisioning = SqlAlchemyFeishuProvisioningRepository(
            self._session,
            now_factory=self._now_factory,
        )
        return self

    async def commit(self) -> None:
        if self._session is None:
            raise RuntimeError("unit of work is not active")
        try:
            await self._session.commit()
        except SQLAlchemyError:
            await self._session.rollback()
            raise FeishuProvisioningError("FEISHU_PROVISION_TRANSACTION_FAILED") from None

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        if exc_type is not None or self._session.in_transaction():
            await self._session.rollback()
        await self._session.close()
        self._session = None


def _stable_binding_id(kind: str, *values: str) -> UUID:
    return uuid5(_PROVISIONING_NAMESPACE, ":".join((kind, *values)))


def _app_matches(row: FeishuAppBindingRow, target: FeishuProvisioningTarget) -> bool:
    return (
        row.tenant_id == target.tenant_id
        and row.app_id == target.app_id
        and row.tenant_key == target.tenant_key
        and row.bot_open_id == target.bot_open_id
        and row.audience_mode == target.audience_mode.value
        and row.public_user_id == target.public_user_id
        and row.public_permission_scope_id == target.public_permission_scope_id
    )


def _identity_matches(
    row: FeishuIdentityBindingRow, target: FeishuProvisioningTarget
) -> bool:
    return (
        row.tenant_id == target.tenant_id
        and row.app_id == target.app_id
        and row.open_id == target.user_open_id
        and row.user_id == target.user_id
        and row.permission_scope_id == target.permission_scope_id
        and row.classification == "S1"
    )


def _chat_matches(row: FeishuChatBindingRow, target: FeishuProvisioningTarget) -> bool:
    return (
        target.group_chat_id is not None
        and row.tenant_id == target.tenant_id
        and row.app_id == target.app_id
        and row.chat_id == target.group_chat_id
        and row.chat_type == "group"
        and row.internal
    )


def feishu_delivery_attempts_are_valid(
    deliveries: list[FeishuCardDeliveryRow],
    attempts: list[FeishuCardDeliveryAttemptRow],
) -> bool:
    by_delivery: defaultdict[UUID, list[FeishuCardDeliveryAttemptRow]] = defaultdict(list)
    for attempt in attempts:
        by_delivery[attempt.delivery_id].append(attempt)
    for delivery in deliveries:
        rows = by_delivery[delivery.id]
        if delivery.stage != "final" or delivery.status != "delivered":
            return False
        if not rows or [row.attempt for row in rows] != list(range(1, len(rows) + 1)):
            return False
        if delivery.attempt != len(rows):
            return False
        if (
            rows[-1].outcome != "succeeded"
            or rows[-1].operation != "update_card"
            or rows[-1].projection_version != delivery.projection_version
        ):
            return False
        if any(
            current.projection_version > following.projection_version
            for current, following in pairwise(rows)
        ):
            return False
        if any(row.projection_version > delivery.projection_version for row in rows):
            return False
        update_seen = False
        initial_rows: list[FeishuCardDeliveryAttemptRow] = []
        update_rows: list[FeishuCardDeliveryAttemptRow] = []
        for row in rows:
            if row.operation == "update_card":
                update_seen = True
                update_rows.append(row)
            elif row.operation != "initial_reply_and_card" or update_seen:
                return False
            else:
                initial_rows.append(row)
        if not initial_rows or not update_rows:
            return False
        if min(row.projection_version for row in update_rows) <= max(
            row.projection_version for row in initial_rows
        ):
            return False
        if not any(row.outcome == "succeeded" for row in initial_rows):
            return False
        if not any(row.outcome == "succeeded" for row in update_rows):
            return False
    return True

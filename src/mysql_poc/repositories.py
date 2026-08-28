"""Phase 2 MySQL-only repository subset with PostgreSQL-independent public ports."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.domain_v1.conversation import ConversationV1, MessageV1
from imaging_domain.formal_persistence import ConversationPage, JobRecord
from imaging_domain.persistence import (
    ConcurrentUpdateError,
    EntityNotFoundError,
    IdempotencyConflictError,
    JobClaim,
    RepositoryError,
    TenantRecord,
    UserRecord,
)
from mysql_poc.models import (
    Phase2Conversation,
    Phase2ConversationMessage,
    Phase2Job,
    Phase2Tenant,
    Phase2User,
)


def _failure(exc: BaseException) -> RepositoryError:
    retryable = isinstance(exc, DBAPIError) and bool(exc.connection_invalidated)
    return RepositoryError(
        "REPOSITORY_UNAVAILABLE" if retryable else "REPOSITORY_OPERATION_FAILED",
        "Persistence operation failed.",
        retryable=retryable,
    )


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _mysql_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise RepositoryError("INVALID_JOB_REQUEST", "Job timestamp must include a timezone.")
    return value.astimezone(UTC).replace(tzinfo=None)


def _conversation_contract(row: Phase2Conversation) -> ConversationV1:
    return ConversationV1(
        id=str(row.id),
        owner_user_id=str(row.owner_user_id),
        title=row.title,
        status=row.status,
        source_channel=row.source_channel,
        classification=row.classification,
        permission_scope_id=str(row.permission_scope_id),
        last_message_at=None if row.last_message_at is None else _utc(row.last_message_at),
        row_version=row.row_version,
        created_at=_utc(row.created_at),
        archived_at=None if row.archived_at is None else _utc(row.archived_at),
    )


def _message_contract(row: Phase2ConversationMessage) -> MessageV1:
    return MessageV1.model_validate(
        {
            "id": str(row.id),
            "conversationId": str(row.conversation_id),
            "role": row.role,
            "messageType": row.message_type,
            "content": row.content_json,
            "status": row.status,
            "classification": row.classification,
            "permissionScopeId": str(row.permission_scope_id),
            "correlationId": row.correlation_id,
            "createdAt": _utc(row.created_at),
        }
    )


def _encode_cursor(timestamp: datetime, row_id: UUID) -> str:
    payload = json.dumps([_utc(timestamp).isoformat(), str(row_id)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_cursor(cursor: str, *, kind: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        timestamp, row_id = json.loads(raw)
        parsed = datetime.fromisoformat(timestamp)
        if parsed.tzinfo is None:
            raise ValueError
        return _mysql_datetime(parsed), UUID(row_id)
    except (binascii.Error, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise RepositoryError("INVALID_CURSOR", f"{kind} cursor is invalid.") from exc


def _fingerprint(
    *,
    tenant_id: UUID,
    job_type: str,
    payload: dict[str, object],
    priority: int,
    available_at: datetime,
    max_attempts: int,
) -> str:
    request = {
        "tenantId": str(tenant_id),
        "jobType": job_type,
        "payload": payload,
        "priority": priority,
        "availableAt": available_at.astimezone(UTC).isoformat(),
        "maxAttempts": max_attempts,
    }
    try:
        canonical = json.dumps(
            request, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode()
    except (TypeError, ValueError) as exc:
        raise RepositoryError("INVALID_JOB_REQUEST", "Job request is not valid JSON.") from exc
    return hashlib.sha256(canonical).hexdigest()


class MySQLPhase2TenantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_tenant(self, *, tenant_id: UUID) -> TenantRecord:
        try:
            row = await self._session.scalar(
                select(Phase2Tenant).where(
                    Phase2Tenant.id == tenant_id, Phase2Tenant.status == "active"
                )
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            raise EntityNotFoundError
        return TenantRecord(
            row.id,
            row.tenant_key,
            row.name,
            row.status,
            row.row_version,
            _utc(row.created_at),
            _utc(row.updated_at),
        )

    async def get_user(self, *, tenant_id: UUID, user_id: UUID) -> UserRecord:
        try:
            row = await self._session.scalar(
                select(Phase2User).where(
                    Phase2User.tenant_id == tenant_id,
                    Phase2User.id == user_id,
                    Phase2User.status == "active",
                )
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            raise EntityNotFoundError
        return UserRecord(
            row.id,
            row.tenant_id,
            row.user_key,
            row.display_name,
            row.status,
            row.row_version,
            _utc(row.created_at),
            _utc(row.updated_at),
        )


class MySQLPhase2ConversationRepository:
    """Low-risk Conversation/Message CRUD, isolated from the PostgreSQL adapter.

    Scope ids are always an explicit query predicate.  The PostgreSQL scope
    clearance and reverse-integrity trigger invariants are deliberately not
    claimed by this PoC subset.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _allowed(scope_ids: frozenset[UUID]) -> tuple[UUID, ...]:
        if not scope_ids:
            return ()
        return tuple(scope_ids)

    async def create(
        self,
        *,
        tenant_id: UUID,
        conversation: ConversationV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        scope_id = UUID(conversation.permission_scope_id)
        if scope_id not in allowed_scope_ids:
            raise EntityNotFoundError
        row = Phase2Conversation(
            id=UUID(conversation.id),
            tenant_id=tenant_id,
            owner_user_id=UUID(conversation.owner_user_id),
            title=conversation.title,
            status=conversation.status.value,
            source_channel=conversation.source_channel.value,
            classification=conversation.classification.value,
            permission_scope_id=scope_id,
            last_message_at=(
                None
                if conversation.last_message_at is None
                else _mysql_datetime(conversation.last_message_at)
            ),
            row_version=conversation.row_version,
            created_at=_mysql_datetime(conversation.created_at),
            updated_at=_mysql_datetime(conversation.created_at),
            archived_at=(
                None
                if conversation.archived_at is None
                else _mysql_datetime(conversation.archived_at)
            ),
        )
        try:
            self._session.add(row)
            await self._session.flush()
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        return _conversation_contract(row)

    async def get(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        scopes = self._allowed(allowed_scope_ids)
        if not scopes:
            raise EntityNotFoundError
        try:
            row = await self._session.scalar(
                select(Phase2Conversation).where(
                    Phase2Conversation.tenant_id == tenant_id,
                    Phase2Conversation.id == conversation_id,
                    Phase2Conversation.permission_scope_id.in_(scopes),
                )
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            raise EntityNotFoundError
        return _conversation_contract(row)

    async def list_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        limit: int,
        cursor: str | None,
    ) -> ConversationPage:
        if not 1 <= limit <= 100:
            raise RepositoryError("INVALID_LIMIT", "Limit is outside the allowed range.")
        scopes = self._allowed(allowed_scope_ids)
        if not scopes:
            return ConversationPage([], None)
        statement = select(Phase2Conversation).where(
            Phase2Conversation.tenant_id == tenant_id,
            Phase2Conversation.owner_user_id == owner_user_id,
            Phase2Conversation.permission_scope_id.in_(scopes),
        )
        if cursor is not None:
            updated_at, row_id = _decode_cursor(cursor, kind="Conversation")
            statement = statement.where(
                or_(
                    Phase2Conversation.updated_at < updated_at,
                    and_(
                        Phase2Conversation.updated_at == updated_at,
                        Phase2Conversation.id > row_id,
                    ),
                )
            )
        try:
            rows = list(
                (
                    await self._session.scalars(
                        statement.order_by(
                            Phase2Conversation.updated_at.desc(), Phase2Conversation.id.asc()
                        ).limit(limit + 1)
                    )
                ).all()
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        visible = rows[:limit]
        next_cursor = (
            _encode_cursor(visible[-1].updated_at, visible[-1].id)
            if len(rows) > limit and visible
            else None
        )
        return ConversationPage([_conversation_contract(row) for row in visible], next_cursor)

    async def rename_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        title: str,
        expected_row_version: int,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        return await self._versioned_update(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_id=conversation_id,
            expected_row_version=expected_row_version,
            allowed_scope_ids=allowed_scope_ids,
            values={"title": title},
        )

    async def archive_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        expected_row_version: int,
        archived_at: datetime,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        return await self._versioned_update(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_id=conversation_id,
            expected_row_version=expected_row_version,
            allowed_scope_ids=allowed_scope_ids,
            values={"status": "archived", "archived_at": _mysql_datetime(archived_at)},
        )

    async def _versioned_update(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        expected_row_version: int,
        allowed_scope_ids: frozenset[UUID],
        values: dict[str, object],
    ) -> ConversationV1:
        scopes = self._allowed(allowed_scope_ids)
        if not scopes:
            raise EntityNotFoundError
        try:
            result = cast(
                CursorResult[Any],
                await self._session.execute(
                    update(Phase2Conversation)
                    .where(
                        Phase2Conversation.tenant_id == tenant_id,
                        Phase2Conversation.owner_user_id == owner_user_id,
                        Phase2Conversation.id == conversation_id,
                        Phase2Conversation.row_version == expected_row_version,
                        Phase2Conversation.permission_scope_id.in_(scopes),
                    )
                    .values(
                        **values,
                        row_version=Phase2Conversation.row_version + 1,
                        updated_at=func.greatest(
                            Phase2Conversation.updated_at,
                            func.utc_timestamp(6),
                            func.coalesce(
                                Phase2Conversation.last_message_at,
                                Phase2Conversation.created_at,
                            ),
                        ),
                    )
                ),
            )
            if result.rowcount != 1:
                existing = await self._session.scalar(
                    select(Phase2Conversation.id).where(
                        Phase2Conversation.tenant_id == tenant_id,
                        Phase2Conversation.owner_user_id == owner_user_id,
                        Phase2Conversation.id == conversation_id,
                        Phase2Conversation.permission_scope_id.in_(scopes),
                    )
                )
                if existing is None:
                    raise EntityNotFoundError
                raise ConcurrentUpdateError
            row = await self._session.scalar(
                select(Phase2Conversation).where(
                    Phase2Conversation.tenant_id == tenant_id,
                    Phase2Conversation.id == conversation_id,
                )
            )
        except (ConcurrentUpdateError, EntityNotFoundError):
            raise
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            raise RepositoryError("REPOSITORY_OPERATION_FAILED", "Persistence operation failed.")
        return _conversation_contract(row)

    async def append_message_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        message: MessageV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> MessageV1:
        conversation_id = UUID(message.conversation_id)
        message_scope_id = UUID(message.permission_scope_id)
        scopes = self._allowed(allowed_scope_ids)
        if not scopes or message_scope_id not in allowed_scope_ids:
            raise EntityNotFoundError
        try:
            conversation = await self._session.scalar(
                select(Phase2Conversation)
                .where(
                    Phase2Conversation.tenant_id == tenant_id,
                    Phase2Conversation.owner_user_id == owner_user_id,
                    Phase2Conversation.id == conversation_id,
                    Phase2Conversation.permission_scope_id.in_(scopes),
                )
                .with_for_update()
            )
            if conversation is None or message.classification.value > conversation.classification:
                raise EntityNotFoundError
            row = Phase2ConversationMessage(
                id=UUID(message.id),
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                role=message.role.value,
                message_type=message.message_type.value,
                content_json=message.content.model_dump(mode="json", by_alias=True),
                status=message.status.value,
                classification=message.classification.value,
                permission_scope_id=message_scope_id,
                correlation_id=message.correlation_id,
                created_at=_mysql_datetime(message.created_at),
            )
            self._session.add(row)
            await self._session.flush()
            await self._session.execute(
                update(Phase2Conversation)
                .where(
                    Phase2Conversation.id == conversation_id,
                    Phase2Conversation.tenant_id == tenant_id,
                )
                .values(
                    last_message_at=func.greatest(
                        func.coalesce(Phase2Conversation.last_message_at, row.created_at),
                        row.created_at,
                    ),
                    updated_at=func.greatest(Phase2Conversation.updated_at, row.created_at),
                    row_version=Phase2Conversation.row_version + 1,
                )
            )
        except EntityNotFoundError:
            raise
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        return _message_contract(row)

    async def list_messages_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        limit: int,
        cursor: str | None,
    ) -> tuple[Sequence[MessageV1], str | None]:
        if not 1 <= limit <= 100:
            raise RepositoryError("INVALID_LIMIT", "Limit is outside the allowed range.")
        scopes = self._allowed(allowed_scope_ids)
        if not scopes:
            return (), None
        statement = select(Phase2ConversationMessage).where(
            Phase2ConversationMessage.tenant_id == tenant_id,
            Phase2ConversationMessage.conversation_id == conversation_id,
            Phase2ConversationMessage.permission_scope_id.in_(scopes),
            select(Phase2Conversation.id)
            .where(
                Phase2Conversation.tenant_id == tenant_id,
                Phase2Conversation.owner_user_id == owner_user_id,
                Phase2Conversation.id == conversation_id,
                Phase2Conversation.permission_scope_id.in_(scopes),
            )
            .exists(),
        )
        if cursor is not None:
            created_at, row_id = _decode_cursor(cursor, kind="Message")
            statement = statement.where(
                or_(
                    Phase2ConversationMessage.created_at > created_at,
                    and_(
                        Phase2ConversationMessage.created_at == created_at,
                        Phase2ConversationMessage.id > row_id,
                    ),
                )
            )
        try:
            rows = list(
                (
                    await self._session.scalars(
                        statement.order_by(
                            Phase2ConversationMessage.created_at.asc(),
                            Phase2ConversationMessage.id.asc(),
                        ).limit(limit + 1)
                    )
                ).all()
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        visible = rows[:limit]
        next_cursor = (
            _encode_cursor(visible[-1].created_at, visible[-1].id)
            if len(rows) > limit and visible
            else None
        )
        return tuple(_message_contract(row) for row in visible), next_cursor


class MySQLPhase2JobRepository:
    """Subset equivalent of the M0 job port, isolated until later phases approve wiring."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        *,
        tenant_id: UUID,
        job_type: str,
        payload: dict[str, object],
        idempotency_key: str,
        priority: int,
        available_at: datetime,
        max_attempts: int,
    ) -> UUID:
        available = _mysql_datetime(available_at)
        fingerprint = _fingerprint(
            tenant_id=tenant_id,
            job_type=job_type,
            payload=payload,
            priority=priority,
            available_at=available_at,
            max_attempts=max_attempts,
        )
        job_id = uuid4()
        statement = mysql_insert(Phase2Job).values(
            id=job_id,
            tenant_id=tenant_id,
            job_type=job_type,
            payload_json=payload,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            priority=priority,
            available_at=available,
            max_attempts=max_attempts,
        )
        statement = statement.on_duplicate_key_update(id=Phase2Job.id)
        try:
            await self._session.execute(statement)
            row = await self._session.scalar(
                select(Phase2Job).where(Phase2Job.idempotency_key == idempotency_key)
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            raise RepositoryError("REPOSITORY_OPERATION_FAILED", "Persistence operation failed.")
        if row.request_fingerprint != fingerprint:
            raise IdempotencyConflictError
        return row.id

    async def claim_next(
        self,
        *,
        tenant_id: UUID,
        worker_id: str,
        lease_duration: timedelta,
        owner_user_id: UUID | None = None,
    ) -> JobClaim | None:
        micros = int(lease_duration.total_seconds() * 1_000_000)
        if micros <= 0 or micros > 3_600_000_000:
            raise RepositoryError("INVALID_LEASE", "Lease duration must be positive and bounded.")
        eligible = and_(
            Phase2Job.tenant_id == tenant_id,
            Phase2Job.available_at <= func.utc_timestamp(6),
            Phase2Job.attempt < Phase2Job.max_attempts,
            # Phase 2 deliberately claims queued rows only. Expired-lease
            # reclaim has fencing semantics that remains in a later batch.
            Phase2Job.status == "queued",
        )
        if owner_user_id is not None:
            owner_value = func.json_extract(Phase2Job.payload_json, "$.ownerUserId")
            eligible = and_(
                eligible,
                func.json_type(owner_value) == "STRING",
                func.lower(func.json_unquote(owner_value)) == str(owner_user_id),
            )
        try:
            row = await self._session.scalar(
                select(Phase2Job)
                .where(eligible)
                .order_by(
                    Phase2Job.priority.desc(),
                    Phase2Job.available_at.asc(),
                    Phase2Job.created_at.asc(),
                    Phase2Job.id.asc(),
                )
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if row is None:
                return None
            lease_token = uuid4()
            result = cast(
                CursorResult[Any],
                await self._session.execute(
                    update(Phase2Job)
                    .where(Phase2Job.id == row.id, Phase2Job.tenant_id == tenant_id)
                    .values(
                        status="running",
                        attempt=Phase2Job.attempt + 1,
                        lease_owner=worker_id,
                        lease_until=func.timestampadd(
                            text("MICROSECOND"), micros, func.utc_timestamp(6)
                        ),
                        lease_token=lease_token,
                        heartbeat_at=func.utc_timestamp(6),
                        row_version=Phase2Job.row_version + 1,
                        updated_at=func.utc_timestamp(6),
                    )
                ),
            )
            if result.rowcount != 1:
                raise ConcurrentUpdateError
            # MySQL has no UPDATE ... RETURNING.  The row remains locked in
            # this transaction, so refresh is the bounded authority read.
            await self._session.refresh(row)
            claimed = row
        except RepositoryError:
            raise
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if claimed is None or claimed.lease_until is None or claimed.lease_token is None:
            raise RepositoryError("REPOSITORY_OPERATION_FAILED", "Persistence operation failed.")
        return JobClaim(
            claimed.id,
            claimed.tenant_id,
            claimed.job_type,
            dict(claimed.payload_json),
            claimed.attempt,
            claimed.max_attempts,
            worker_id,
            _utc(claimed.lease_until),
            claimed.lease_token,
            claimed.row_version,
        )

    async def expire_exhausted(self, *, tenant_id: UUID) -> Sequence[JobRecord]:
        try:
            rows = list(
                (
                    await self._session.scalars(
                        select(Phase2Job)
                        .where(
                            Phase2Job.tenant_id == tenant_id,
                            Phase2Job.status == "running",
                            Phase2Job.attempt >= Phase2Job.max_attempts,
                            Phase2Job.lease_until <= func.utc_timestamp(6),
                        )
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            for row in rows:
                await self._session.execute(
                    update(Phase2Job)
                    .where(Phase2Job.id == row.id, Phase2Job.tenant_id == tenant_id)
                    .values(
                        status="dead",
                        error_code="MAX_ATTEMPTS_EXHAUSTED",
                        lease_owner=None,
                        lease_until=None,
                        lease_token=None,
                        heartbeat_at=None,
                        row_version=Phase2Job.row_version + 1,
                        updated_at=func.utc_timestamp(6),
                    )
                )
                await self._session.refresh(row)
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        return [_job_record(row) for row in rows]

    async def heartbeat(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        worker_id: str,
        lease_duration: timedelta,
        lease_token: UUID,
        expected_attempt: int,
    ) -> None:
        micros = int(lease_duration.total_seconds() * 1_000_000)
        if micros <= 0 or micros > 3_600_000_000:
            raise RepositoryError("INVALID_LEASE", "Lease duration must be positive and bounded.")
        try:
            result = cast(
                CursorResult[Any],
                await self._session.execute(
                    update(Phase2Job)
                    .where(
                        Phase2Job.tenant_id == tenant_id,
                        Phase2Job.id == job_id,
                        Phase2Job.status == "running",
                        Phase2Job.lease_owner == worker_id,
                        Phase2Job.lease_token == lease_token,
                        Phase2Job.attempt == expected_attempt,
                        Phase2Job.lease_until > func.utc_timestamp(6),
                    )
                    .values(
                        heartbeat_at=func.utc_timestamp(6),
                        lease_until=func.timestampadd(
                            text("MICROSECOND"), micros, func.utc_timestamp(6)
                        ),
                        row_version=Phase2Job.row_version + 1,
                        updated_at=func.utc_timestamp(6),
                    )
                ),
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if result.rowcount != 1:
            raise ConcurrentUpdateError

    async def finish(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        worker_id: str,
        lease_token: UUID,
        expected_attempt: int,
        succeeded: bool,
        error_code: str | None = None,
    ) -> None:
        try:
            result = cast(
                CursorResult[Any],
                await self._session.execute(
                    update(Phase2Job)
                    .where(
                        Phase2Job.tenant_id == tenant_id,
                        Phase2Job.id == job_id,
                        Phase2Job.status == "running",
                        Phase2Job.lease_owner == worker_id,
                        Phase2Job.lease_token == lease_token,
                        Phase2Job.attempt == expected_attempt,
                        Phase2Job.lease_until > func.utc_timestamp(6),
                    )
                    .values(
                        status="succeeded" if succeeded else "failed",
                        error_code=None if succeeded else error_code,
                        lease_owner=None,
                        lease_until=None,
                        lease_token=None,
                        heartbeat_at=None,
                        row_version=Phase2Job.row_version + 1,
                        updated_at=func.utc_timestamp(6),
                    )
                ),
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if result.rowcount != 1:
            raise ConcurrentUpdateError


def _job_record(row: Phase2Job) -> JobRecord:
    return JobRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        job_type=row.job_type,
        payload=dict(row.payload_json),
        status=row.status,
        attempt=row.attempt,
        max_attempts=row.max_attempts,
        error_code=row.error_code,
        created_at=_utc(row.created_at),
        updated_at=_utc(row.updated_at),
    )

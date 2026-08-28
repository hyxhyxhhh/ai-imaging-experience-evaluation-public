"""PostgreSQL repository adapters with tenant and permission-scope enforcement."""

import base64
import binascii
import hashlib
import hmac
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import (
    Interval,
    String,
    and_,
    bindparam,
    case,
    exists,
    false,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement, SQLColumnExpression

from contracts.domain_v1.conversation import ConversationV1, MessageV1
from contracts.domain_v1.enums import Classification
from database.models import (
    ConversationMessageRow,
    ConversationRow,
    JobRow,
    OutboxEventRow,
    PermissionScopeRow,
    RoleRow,
    TenantRow,
    UserRoleRow,
    UserRow,
)
from imaging_domain.formal_persistence import (
    ConversationPage,
    JobEnqueueResult,
    JobRecord,
    PrincipalScopeRecord,
    PublicEventRecord,
    TrustedPrincipalRecord,
)
from imaging_domain.persistence import (
    ConcurrentUpdateError,
    EntityNotFoundError,
    IdempotencyConflictError,
    JobClaim,
    MessagePage,
    RepositoryError,
    TenantRecord,
    UserRecord,
)

_CLASSIFICATION_RANK = {
    Classification.S1.value: 1,
    Classification.S2.value: 2,
    Classification.S3.value: 3,
    Classification.S4.value: 4,
}

_UUID_TEXT_PATTERN = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _repository_failure(exc: BaseException) -> RepositoryError:
    retryable = isinstance(exc, DBAPIError) and bool(exc.connection_invalidated)
    return RepositoryError(
        "REPOSITORY_UNAVAILABLE" if retryable else "REPOSITORY_OPERATION_FAILED",
        "Persistence operation failed.",
        retryable=retryable,
    )


def _conversation_contract(row: ConversationRow) -> ConversationV1:
    return ConversationV1(
        id=str(row.id),
        owner_user_id=str(row.owner_user_id),
        title=row.title,
        status=row.status,
        source_channel=row.source_channel,
        classification=row.classification,
        permission_scope_id=str(row.permission_scope_id),
        last_message_at=row.last_message_at,
        row_version=row.row_version,
        created_at=row.created_at,
        archived_at=row.archived_at,
    )


def _message_contract(row: ConversationMessageRow) -> MessageV1:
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
            "createdAt": row.created_at,
        }
    )


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise RepositoryError("INVALID_IDENTIFIER", "Identifier must be a UUID.") from exc


def _classification_rank_sql(column: SQLColumnExpression[str]) -> ColumnElement[int]:
    return cast(
        ColumnElement[int],
        case(_CLASSIFICATION_RANK, value=column, else_=0),
    )


def _scope_access_predicate(
    *,
    tenant_id: UUID,
    resource_scope_id: SQLColumnExpression[UUID],
    resource_classification: SQLColumnExpression[str],
    allowed_scope_ids: frozenset[UUID],
    now: datetime,
) -> ColumnElement[bool]:
    if not allowed_scope_ids:
        return false()
    return cast(
        ColumnElement[bool],
        exists(
            select(PermissionScopeRow.id).where(
                PermissionScopeRow.tenant_id == tenant_id,
                PermissionScopeRow.id == resource_scope_id,
                PermissionScopeRow.id.in_(allowed_scope_ids),
                PermissionScopeRow.status == "active",
                PermissionScopeRow.valid_from <= now,
                or_(PermissionScopeRow.valid_to.is_(None), PermissionScopeRow.valid_to > now),
                _classification_rank_sql(PermissionScopeRow.classification_clearance)
                >= _classification_rank_sql(resource_classification),
            )
        ),
    )


async def _require_scope_access(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    scope_id: UUID,
    resource_classification: str,
    allowed_scope_ids: frozenset[UUID],
    now: datetime,
) -> None:
    if scope_id not in allowed_scope_ids:
        raise EntityNotFoundError
    try:
        scope = await session.scalar(
            select(PermissionScopeRow).where(
                PermissionScopeRow.tenant_id == tenant_id,
                PermissionScopeRow.id == scope_id,
                PermissionScopeRow.status == "active",
                PermissionScopeRow.valid_from <= now,
                or_(PermissionScopeRow.valid_to.is_(None), PermissionScopeRow.valid_to > now),
            )
        )
    except SQLAlchemyError as exc:
        raise _repository_failure(exc) from None
    if scope is None:
        raise EntityNotFoundError
    if _CLASSIFICATION_RANK.get(scope.classification_clearance, 0) < _CLASSIFICATION_RANK.get(
        resource_classification, 0
    ):
        raise EntityNotFoundError


def _job_request_fingerprint(
    *,
    tenant_id: UUID,
    job_type: str,
    payload: dict[str, object],
    priority: int,
    available_at: datetime,
    max_attempts: int,
) -> str:
    if available_at.tzinfo is None:
        raise RepositoryError("INVALID_JOB_REQUEST", "Job timestamp must include a timezone.")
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
            request,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise RepositoryError("INVALID_JOB_REQUEST", "Job request is not valid JSON.") from exc
    return hashlib.sha256(canonical).hexdigest()


def _command_request_fingerprint(
    *,
    tenant_id: UUID,
    job_type: str,
    payload: dict[str, object],
    priority: int,
    max_attempts: int,
) -> str:
    """Fingerprint a command while excluding server-generated scheduling time."""

    request = {
        "tenantId": str(tenant_id),
        "jobType": job_type,
        "payload": payload,
        "priority": priority,
        "maxAttempts": max_attempts,
    }
    try:
        canonical = json.dumps(
            request,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise RepositoryError("INVALID_JOB_REQUEST", "Job request is not valid JSON.") from exc
    return hashlib.sha256(canonical).hexdigest()


class SqlAlchemyTenantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_tenant(self, *, tenant_id: UUID) -> TenantRecord:
        try:
            row = await self._session.scalar(
                select(TenantRow).where(TenantRow.id == tenant_id, TenantRow.status == "active")
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if row is None:
            raise EntityNotFoundError
        return TenantRecord(
            row.id,
            row.tenant_key,
            row.name,
            row.status,
            row.row_version,
            row.created_at,
            row.updated_at,
        )

    async def get_user(self, *, tenant_id: UUID, user_id: UUID) -> UserRecord:
        try:
            row = await self._session.scalar(
                select(UserRow).where(
                    UserRow.tenant_id == tenant_id,
                    UserRow.id == user_id,
                    UserRow.status == "active",
                )
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if row is None:
            raise EntityNotFoundError
        return UserRecord(
            row.id,
            row.tenant_id,
            row.user_key,
            row.display_name,
            row.status,
            row.row_version,
            row.created_at,
            row.updated_at,
        )


class SqlAlchemyPrincipalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def resolve_local_principal(
        self,
        *,
        tenant_key: str,
        user_key: str,
    ) -> TrustedPrincipalRecord:
        now = datetime.now(UTC)
        try:
            identity = (
                await self._session.execute(
                    select(TenantRow, UserRow)
                    .join(UserRow, UserRow.tenant_id == TenantRow.id)
                    .where(
                        TenantRow.tenant_key == tenant_key,
                        TenantRow.status == "active",
                        UserRow.user_key == user_key,
                        UserRow.status == "active",
                    )
                )
            ).one_or_none()
            if identity is None:
                raise EntityNotFoundError
            tenant, user = identity
            grants = (
                await self._session.execute(
                    select(RoleRow.code, PermissionScopeRow)
                    .join(
                        UserRoleRow,
                        and_(
                            UserRoleRow.tenant_id == RoleRow.tenant_id,
                            UserRoleRow.role_id == RoleRow.id,
                        ),
                    )
                    .join(
                        PermissionScopeRow,
                        and_(
                            PermissionScopeRow.tenant_id == UserRoleRow.tenant_id,
                            PermissionScopeRow.id == UserRoleRow.permission_scope_id,
                        ),
                    )
                    .where(
                        UserRoleRow.tenant_id == tenant.id,
                        UserRoleRow.user_id == user.id,
                        UserRoleRow.status == "active",
                        UserRoleRow.valid_from <= now,
                        or_(UserRoleRow.valid_to.is_(None), UserRoleRow.valid_to > now),
                        RoleRow.status == "active",
                        PermissionScopeRow.status == "active",
                        PermissionScopeRow.valid_from <= now,
                        or_(
                            PermissionScopeRow.valid_to.is_(None),
                            PermissionScopeRow.valid_to > now,
                        ),
                    )
                    .order_by(RoleRow.code.asc(), PermissionScopeRow.id.asc())
                )
            ).all()
        except RepositoryError:
            raise
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if not grants:
            raise EntityNotFoundError
        roles = tuple(sorted({str(role_code) for role_code, _ in grants}))
        scope_by_id = {
            scope.id: PrincipalScopeRecord(
                id=scope.id,
                name=scope.name,
                classification_clearance=scope.classification_clearance,
            )
            for _, scope in grants
        }
        return TrustedPrincipalRecord(
            tenant_id=tenant.id,
            user_id=user.id,
            display_name=user.display_name,
            roles=roles,
            scopes=tuple(scope_by_id[key] for key in sorted(scope_by_id, key=str)),
        )


class SqlAlchemyConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        tenant_id: UUID,
        conversation: ConversationV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        scope_id = _uuid(conversation.permission_scope_id)
        await _require_scope_access(
            self._session,
            tenant_id=tenant_id,
            scope_id=scope_id,
            resource_classification=conversation.classification.value,
            allowed_scope_ids=allowed_scope_ids,
            now=datetime.now(UTC),
        )
        row = ConversationRow(
            id=_uuid(conversation.id),
            tenant_id=tenant_id,
            owner_user_id=_uuid(conversation.owner_user_id),
            title=conversation.title,
            status=conversation.status.value,
            source_channel=conversation.source_channel.value,
            classification=conversation.classification.value,
            permission_scope_id=scope_id,
            last_message_at=conversation.last_message_at,
            row_version=conversation.row_version,
            created_at=conversation.created_at,
            updated_at=conversation.created_at,
            archived_at=conversation.archived_at,
        )
        try:
            self._session.add(row)
            await self._session.flush()
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        return _conversation_contract(row)

    async def get(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        now = datetime.now(UTC)
        try:
            row = await self._session.scalar(
                select(ConversationRow).where(
                    ConversationRow.tenant_id == tenant_id,
                    ConversationRow.id == conversation_id,
                    _scope_access_predicate(
                        tenant_id=tenant_id,
                        resource_scope_id=ConversationRow.permission_scope_id,
                        resource_classification=ConversationRow.classification,
                        allowed_scope_ids=allowed_scope_ids,
                        now=now,
                    ),
                )
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if row is None:
            raise EntityNotFoundError
        return _conversation_contract(row)

    async def get_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        conversation = await self.get(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            allowed_scope_ids=allowed_scope_ids,
        )
        if conversation.owner_user_id != str(owner_user_id):
            raise EntityNotFoundError
        return conversation

    async def list(
        self,
        *,
        tenant_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        limit: int = 50,
    ) -> list[ConversationV1]:
        if not 1 <= limit <= 100:
            raise RepositoryError("INVALID_LIMIT", "Limit is outside the allowed range.")
        now = datetime.now(UTC)
        try:
            rows = (
                await self._session.scalars(
                    select(ConversationRow)
                    .where(
                        ConversationRow.tenant_id == tenant_id,
                        _scope_access_predicate(
                            tenant_id=tenant_id,
                            resource_scope_id=ConversationRow.permission_scope_id,
                            resource_classification=ConversationRow.classification,
                            allowed_scope_ids=allowed_scope_ids,
                            now=now,
                        ),
                    )
                    .order_by(ConversationRow.updated_at.desc(), ConversationRow.id.asc())
                    .limit(limit)
                )
            ).all()
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        return [_conversation_contract(row) for row in rows]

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
        ordering_filter = None
        if cursor is not None:
            cursor_time, cursor_id = _decode_conversation_cursor(cursor)
            ordering_filter = or_(
                ConversationRow.updated_at < cursor_time,
                and_(ConversationRow.updated_at == cursor_time, ConversationRow.id > cursor_id),
            )
        now = datetime.now(UTC)
        statement = select(ConversationRow).where(
            ConversationRow.tenant_id == tenant_id,
            ConversationRow.owner_user_id == owner_user_id,
            _scope_access_predicate(
                tenant_id=tenant_id,
                resource_scope_id=ConversationRow.permission_scope_id,
                resource_classification=ConversationRow.classification,
                allowed_scope_ids=allowed_scope_ids,
                now=now,
            ),
        )
        if ordering_filter is not None:
            statement = statement.where(ordering_filter)
        statement = statement.order_by(
            ConversationRow.updated_at.desc(), ConversationRow.id.asc()
        ).limit(limit + 1)
        try:
            rows = list((await self._session.scalars(statement)).all())
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        has_more = len(rows) > limit
        visible = rows[:limit]
        next_cursor = (
            _encode_conversation_cursor(visible[-1]) if has_more and visible else None
        )
        return ConversationPage([_conversation_contract(row) for row in visible], next_cursor)

    async def rename(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        title: str,
        expected_row_version: int,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        return await self._versioned_update(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            expected_row_version=expected_row_version,
            allowed_scope_ids=allowed_scope_ids,
            values={
                "title": title,
                "updated_at": func.greatest(
                    ConversationRow.updated_at,
                    func.clock_timestamp(),
                    func.coalesce(
                        ConversationRow.last_message_at,
                        ConversationRow.created_at,
                    ),
                ),
            },
        )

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
            conversation_id=conversation_id,
            expected_row_version=expected_row_version,
            allowed_scope_ids=allowed_scope_ids,
            owner_user_id=owner_user_id,
            values={
                "title": title,
                "updated_at": func.greatest(
                    ConversationRow.updated_at,
                    func.clock_timestamp(),
                    func.coalesce(
                        ConversationRow.last_message_at,
                        ConversationRow.created_at,
                    ),
                ),
            },
        )

    async def archive(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        expected_row_version: int,
        archived_at: datetime,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        return await self._versioned_update(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            expected_row_version=expected_row_version,
            allowed_scope_ids=allowed_scope_ids,
            values={
                "status": "archived",
                "archived_at": archived_at,
                "updated_at": func.greatest(
                    ConversationRow.updated_at,
                    archived_at,
                    func.clock_timestamp(),
                    func.coalesce(ConversationRow.last_message_at, archived_at),
                ),
            },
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
            conversation_id=conversation_id,
            expected_row_version=expected_row_version,
            allowed_scope_ids=allowed_scope_ids,
            owner_user_id=owner_user_id,
            values={
                "status": "archived",
                "archived_at": archived_at,
                "updated_at": func.greatest(
                    ConversationRow.updated_at,
                    archived_at,
                    func.clock_timestamp(),
                    func.coalesce(ConversationRow.last_message_at, archived_at),
                ),
            },
        )

    async def _versioned_update(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        expected_row_version: int,
        allowed_scope_ids: frozenset[UUID],
        values: dict[str, object],
        owner_user_id: UUID | None = None,
    ) -> ConversationV1:
        now = datetime.now(UTC)
        statement = (
            update(ConversationRow)
            .where(
                ConversationRow.tenant_id == tenant_id,
                ConversationRow.id == conversation_id,
                ConversationRow.row_version == expected_row_version,
                _scope_access_predicate(
                    tenant_id=tenant_id,
                    resource_scope_id=ConversationRow.permission_scope_id,
                    resource_classification=ConversationRow.classification,
                    allowed_scope_ids=allowed_scope_ids,
                    now=now,
                ),
            )
            .values(**values, row_version=ConversationRow.row_version + 1)
            .returning(ConversationRow)
        )
        if owner_user_id is not None:
            statement = statement.where(ConversationRow.owner_user_id == owner_user_id)
        try:
            row = (await self._session.scalars(statement)).one_or_none()
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if row is None:
            exists = await self._session.scalar(
                select(ConversationRow.id).where(
                    ConversationRow.tenant_id == tenant_id,
                    ConversationRow.id == conversation_id,
                    _scope_access_predicate(
                        tenant_id=tenant_id,
                        resource_scope_id=ConversationRow.permission_scope_id,
                        resource_classification=ConversationRow.classification,
                        allowed_scope_ids=allowed_scope_ids,
                        now=now,
                    ),
                )
            )
            if owner_user_id is not None:
                owner_matches = await self._session.scalar(
                    select(ConversationRow.id).where(
                        ConversationRow.tenant_id == tenant_id,
                        ConversationRow.id == conversation_id,
                        ConversationRow.owner_user_id == owner_user_id,
                    )
                )
                if owner_matches is None:
                    raise EntityNotFoundError
            if exists is None:
                raise EntityNotFoundError
            raise ConcurrentUpdateError
        return _conversation_contract(row)

    async def append_message(
        self,
        *,
        tenant_id: UUID,
        message: MessageV1,
        allowed_scope_ids: frozenset[UUID],
        owner_user_id: UUID | None = None,
    ) -> MessageV1:
        now = datetime.now(UTC)
        conversation_id = _uuid(message.conversation_id)
        message_scope_id = _uuid(message.permission_scope_id)
        owner_predicate = (
            ()
            if owner_user_id is None
            else (ConversationRow.owner_user_id == owner_user_id,)
        )
        try:
            conversation = await self._session.scalar(
                select(ConversationRow).where(
                    ConversationRow.tenant_id == tenant_id,
                    ConversationRow.id == conversation_id,
                    *owner_predicate,
                    _scope_access_predicate(
                        tenant_id=tenant_id,
                        resource_scope_id=ConversationRow.permission_scope_id,
                        resource_classification=ConversationRow.classification,
                        allowed_scope_ids=allowed_scope_ids,
                        now=now,
                    ),
                )
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if conversation is None:
            raise EntityNotFoundError
        if _CLASSIFICATION_RANK[message.classification.value] > _CLASSIFICATION_RANK[
            conversation.classification
        ]:
            raise EntityNotFoundError
        await _require_scope_access(
            self._session,
            tenant_id=tenant_id,
            scope_id=message_scope_id,
            resource_classification=message.classification.value,
            allowed_scope_ids=allowed_scope_ids,
            now=now,
        )
        row = ConversationMessageRow(
            id=_uuid(message.id),
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            role=message.role.value,
            message_type=message.message_type.value,
            content_json=message.content.model_dump(mode="json", by_alias=True),
            status=message.status.value,
            classification=message.classification.value,
            permission_scope_id=message_scope_id,
            correlation_id=message.correlation_id,
            created_at=message.created_at,
        )
        try:
            self._session.add(row)
            await self._session.flush()
            updated = cast(
                CursorResult[Any],
                await self._session.execute(
                    update(ConversationRow)
                    .where(
                        ConversationRow.tenant_id == tenant_id,
                        ConversationRow.id == row.conversation_id,
                        *owner_predicate,
                        _scope_access_predicate(
                            tenant_id=tenant_id,
                            resource_scope_id=ConversationRow.permission_scope_id,
                            resource_classification=ConversationRow.classification,
                            allowed_scope_ids=allowed_scope_ids,
                            now=now,
                        ),
                    )
                    .values(
                        last_message_at=func.greatest(
                            func.coalesce(ConversationRow.last_message_at, row.created_at),
                            row.created_at,
                        ),
                        updated_at=func.greatest(ConversationRow.updated_at, row.created_at),
                        row_version=ConversationRow.row_version + 1,
                    )
                ),
            )
            if updated.rowcount != 1:
                raise EntityNotFoundError
        except RepositoryError:
            raise
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        return _message_contract(row)

    async def append_message_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        message: MessageV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> MessageV1:
        await self.get_for_owner(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_id=_uuid(message.conversation_id),
            allowed_scope_ids=allowed_scope_ids,
        )
        return await self.append_message(
            tenant_id=tenant_id,
            message=message,
            allowed_scope_ids=allowed_scope_ids,
            owner_user_id=owner_user_id,
        )

    async def get_message_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        message_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> MessageV1:
        now = datetime.now(UTC)
        conversation_is_accessible = exists(
            select(ConversationRow.id).where(
                ConversationRow.tenant_id == tenant_id,
                ConversationRow.id == conversation_id,
                ConversationRow.owner_user_id == owner_user_id,
                _scope_access_predicate(
                    tenant_id=tenant_id,
                    resource_scope_id=ConversationRow.permission_scope_id,
                    resource_classification=ConversationRow.classification,
                    allowed_scope_ids=allowed_scope_ids,
                    now=now,
                ),
            )
        )
        try:
            row = await self._session.scalar(
                select(ConversationMessageRow).where(
                    ConversationMessageRow.tenant_id == tenant_id,
                    ConversationMessageRow.conversation_id == conversation_id,
                    ConversationMessageRow.id == message_id,
                    conversation_is_accessible,
                    _scope_access_predicate(
                        tenant_id=tenant_id,
                        resource_scope_id=ConversationMessageRow.permission_scope_id,
                        resource_classification=ConversationMessageRow.classification,
                        allowed_scope_ids=allowed_scope_ids,
                        now=now,
                    ),
                )
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if row is None:
            raise EntityNotFoundError
        return _message_contract(row)

    async def list_messages(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        limit: int = 50,
        cursor: str | None = None,
        owner_user_id: UUID | None = None,
        newest_window: bool = False,
    ) -> MessagePage:
        if not 1 <= limit <= 100:
            raise RepositoryError("INVALID_LIMIT", "Limit is outside the allowed range.")
        ordering_filter = None
        if cursor is not None:
            cursor_time, cursor_id = _decode_cursor(cursor)
            if newest_window:
                ordering_filter = or_(
                    ConversationMessageRow.created_at < cursor_time,
                    and_(
                        ConversationMessageRow.created_at == cursor_time,
                        ConversationMessageRow.id < cursor_id,
                    ),
                )
            else:
                ordering_filter = or_(
                    ConversationMessageRow.created_at > cursor_time,
                    and_(
                        ConversationMessageRow.created_at == cursor_time,
                        ConversationMessageRow.id > cursor_id,
                    ),
                )
        now = datetime.now(UTC)
        conversation_is_accessible = exists(
            select(ConversationRow.id).where(
                ConversationRow.tenant_id == tenant_id,
                ConversationRow.id == conversation_id,
                _scope_access_predicate(
                    tenant_id=tenant_id,
                    resource_scope_id=ConversationRow.permission_scope_id,
                    resource_classification=ConversationRow.classification,
                    allowed_scope_ids=allowed_scope_ids,
                    now=now,
                ),
            )
        )
        if owner_user_id is not None:
            conversation_is_accessible = exists(
                select(ConversationRow.id).where(
                    ConversationRow.tenant_id == tenant_id,
                    ConversationRow.id == conversation_id,
                    ConversationRow.owner_user_id == owner_user_id,
                    _scope_access_predicate(
                        tenant_id=tenant_id,
                        resource_scope_id=ConversationRow.permission_scope_id,
                        resource_classification=ConversationRow.classification,
                        allowed_scope_ids=allowed_scope_ids,
                        now=now,
                    ),
                )
            )
        statement = select(ConversationMessageRow).where(
            ConversationMessageRow.tenant_id == tenant_id,
            ConversationMessageRow.conversation_id == conversation_id,
            conversation_is_accessible,
            _scope_access_predicate(
                tenant_id=tenant_id,
                resource_scope_id=ConversationMessageRow.permission_scope_id,
                resource_classification=ConversationMessageRow.classification,
                allowed_scope_ids=allowed_scope_ids,
                now=now,
            ),
        )
        if ordering_filter is not None:
            statement = statement.where(ordering_filter)
        if newest_window:
            statement = statement.order_by(
                ConversationMessageRow.created_at.desc(), ConversationMessageRow.id.desc()
            )
        else:
            statement = statement.order_by(
                ConversationMessageRow.created_at.asc(), ConversationMessageRow.id.asc()
            )
        statement = statement.limit(limit + 1)
        try:
            rows = list((await self._session.scalars(statement)).all())
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        has_more = len(rows) > limit
        visible = rows[:limit]
        if newest_window:
            next_cursor = _encode_cursor(visible[-1]) if has_more and visible else None
            visible.reverse()
        else:
            next_cursor = _encode_cursor(visible[-1]) if has_more and visible else None
        return MessagePage([_message_contract(row) for row in visible], next_cursor)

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
        await self.get_for_owner(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_id=conversation_id,
            allowed_scope_ids=allowed_scope_ids,
        )
        page = await self.list_messages(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            allowed_scope_ids=allowed_scope_ids,
            limit=limit,
            cursor=cursor,
            owner_user_id=owner_user_id,
            newest_window=True,
        )
        return list(page.items), page.next_cursor


class SqlAlchemyJobRepository:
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
        request_fingerprint = _job_request_fingerprint(
            tenant_id=tenant_id,
            job_type=job_type,
            payload=payload,
            priority=priority,
            available_at=available_at,
            max_attempts=max_attempts,
        )
        row = JobRow(
            tenant_id=tenant_id,
            job_type=job_type,
            payload_json=payload,
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            priority=priority,
            available_at=available_at,
            max_attempts=max_attempts,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as exc:
            constraint_name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            if constraint_name == "uq_jobs_idempotency_key":
                try:
                    existing = await self._session.scalar(
                        select(JobRow).where(JobRow.idempotency_key == idempotency_key)
                    )
                except SQLAlchemyError as lookup_exc:
                    raise _repository_failure(lookup_exc) from None
                if existing is not None and hmac.compare_digest(
                    existing.request_fingerprint,
                    request_fingerprint,
                ):
                    return existing.id
                raise IdempotencyConflictError from None
            raise _repository_failure(exc) from None
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        return row.id

    async def enqueue_command(
        self,
        *,
        job_id: UUID,
        tenant_id: UUID,
        job_type: str,
        payload: dict[str, object],
        idempotency_key: str,
        priority: int,
        available_at: datetime,
        max_attempts: int,
    ) -> JobEnqueueResult:
        request_fingerprint = _command_request_fingerprint(
            tenant_id=tenant_id,
            job_type=job_type,
            payload=payload,
            priority=priority,
            max_attempts=max_attempts,
        )
        row = JobRow(
            id=job_id,
            tenant_id=tenant_id,
            job_type=job_type,
            payload_json=payload,
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            priority=priority,
            available_at=available_at,
            max_attempts=max_attempts,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as exc:
            constraint_name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            if constraint_name in {"uq_jobs_idempotency_key", "pk_jobs"}:
                try:
                    existing = await self._session.scalar(
                        select(JobRow).where(
                            JobRow.id == job_id,
                            JobRow.idempotency_key == idempotency_key,
                        )
                    )
                except SQLAlchemyError as lookup_exc:
                    raise _repository_failure(lookup_exc) from None
                if existing is not None and hmac.compare_digest(
                    existing.request_fingerprint,
                    request_fingerprint,
                ):
                    return JobEnqueueResult(existing.id, True)
                raise IdempotencyConflictError from None
            raise _repository_failure(exc) from None
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        return JobEnqueueResult(row.id, False)

    async def get(self, *, tenant_id: UUID, job_id: UUID) -> JobRecord:
        try:
            row = await self._session.scalar(
                select(JobRow).where(JobRow.tenant_id == tenant_id, JobRow.id == job_id)
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if row is None:
            raise EntityNotFoundError
        return JobRecord(
            id=row.id,
            tenant_id=row.tenant_id,
            job_type=row.job_type,
            payload=dict(row.payload_json),
            status=row.status,
            attempt=row.attempt,
            max_attempts=row.max_attempts,
            error_code=row.error_code,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def claim_next(
        self,
        *,
        tenant_id: UUID,
        worker_id: str,
        lease_duration: timedelta,
        job_type: str | None = None,
        owner_user_id: UUID | None = None,
    ) -> JobClaim | None:
        if lease_duration <= timedelta(0):
            raise RepositoryError("INVALID_LEASE", "Lease duration must be positive.")
        eligible = and_(
            JobRow.tenant_id == tenant_id,
            JobRow.available_at <= func.clock_timestamp(),
            JobRow.attempt < JobRow.max_attempts,
            or_(
                JobRow.status == "queued",
                and_(
                    JobRow.status == "running",
                    JobRow.lease_until <= func.clock_timestamp(),
                ),
            ),
        )
        if job_type is not None:
            eligible = and_(eligible, JobRow.job_type == job_type)
        if owner_user_id is not None:
            eligible = and_(
                eligible,
                func.jsonb_typeof(JobRow.payload_json["ownerUserId"]) == "string",
                func.lower(JobRow.payload_json["ownerUserId"].astext)
                == str(owner_user_id),
            )
        candidate = (
            select(JobRow.id)
            .where(eligible)
            .order_by(JobRow.priority.desc(), JobRow.available_at.asc(), JobRow.created_at.asc())
            .with_for_update(skip_locked=True)
            .limit(1)
            .cte("job_claim_candidate")
        )
        lease_interval = bindparam(
            "claim_lease_duration",
            lease_duration,
            type_=Interval(),
        )
        lease_token = uuid4()
        try:
            row = (
                await self._session.scalars(
                    update(JobRow)
                    .where(
                        JobRow.tenant_id == tenant_id,
                        JobRow.id == candidate.c.id,
                    )
                    .values(
                        status="running",
                        attempt=JobRow.attempt + 1,
                        lease_owner=worker_id,
                        lease_until=func.clock_timestamp() + lease_interval,
                        lease_token=lease_token,
                        heartbeat_at=func.clock_timestamp(),
                        row_version=JobRow.row_version + 1,
                        updated_at=func.greatest(
                            JobRow.updated_at,
                            func.clock_timestamp(),
                        ),
                    )
                    .returning(JobRow)
                )
            ).one_or_none()
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if row is None:
            return None
        if row.lease_until is None or row.lease_token is None:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED",
                "Persistence operation failed.",
            )
        return JobClaim(
            row.id,
            row.tenant_id,
            row.job_type,
            dict(row.payload_json),
            row.attempt,
            row.max_attempts,
            worker_id,
            row.lease_until,
            row.lease_token,
            row.row_version,
        )

    async def expire_exhausted(
        self,
        *,
        tenant_id: UUID,
        job_type: str | None = None,
        owner_user_id: UUID | None = None,
    ) -> Sequence[JobRecord]:
        """Atomically fence expired claims that cannot be attempted again."""

        exhausted = and_(
            JobRow.tenant_id == tenant_id,
            JobRow.status == "running",
            JobRow.attempt >= JobRow.max_attempts,
            JobRow.lease_until <= func.clock_timestamp(),
        )
        if job_type is not None:
            exhausted = and_(exhausted, JobRow.job_type == job_type)
        if owner_user_id is not None:
            exhausted = and_(
                exhausted,
                func.jsonb_typeof(JobRow.payload_json["ownerUserId"]) == "string",
                func.lower(JobRow.payload_json["ownerUserId"].astext)
                == str(owner_user_id),
            )
        try:
            rows = list(
                (
                    await self._session.scalars(
                        update(JobRow)
                        .where(exhausted)
                        .values(
                            status="dead",
                            error_code="MAX_ATTEMPTS_EXHAUSTED",
                            lease_owner=None,
                            lease_until=None,
                            lease_token=None,
                            heartbeat_at=None,
                            row_version=JobRow.row_version + 1,
                            updated_at=func.greatest(
                                JobRow.updated_at,
                                func.clock_timestamp(),
                            ),
                        )
                        .returning(JobRow)
                    )
                ).all()
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        return [_job_record(row) for row in rows]

    async def quarantine_unattributed(
        self,
        *,
        tenant_id: UUID,
        job_type: str,
    ) -> Sequence[JobRecord]:
        """Atomically terminate formal commands without a valid owner reference.

        A dispatcher may safely run this tenant-wide cleanup because it cannot
        attach an event to any Conversation. Commands with a syntactically valid
        owner remain exclusively visible to that owner's dispatcher.
        """

        owner_value = JobRow.payload_json["ownerUserId"]
        owner_text = owner_value.astext
        known_owner = exists().where(
            UserRow.tenant_id == JobRow.tenant_id,
            UserRow.id.cast(String) == func.lower(owner_text),
        )
        unattributed = and_(
            JobRow.tenant_id == tenant_id,
            JobRow.job_type == job_type,
            JobRow.status.in_(("queued", "running")),
            or_(
                func.jsonb_typeof(owner_value).is_distinct_from("string"),
                owner_text.is_(None),
                owner_text.op("!~")(_UUID_TEXT_PATTERN),
                and_(
                    func.jsonb_typeof(owner_value) == "string",
                    owner_text.op("~")(_UUID_TEXT_PATTERN),
                    ~known_owner,
                ),
            ),
        )
        try:
            rows = list(
                (
                    await self._session.scalars(
                        update(JobRow)
                        .where(unattributed)
                        .values(
                            status="dead",
                            error_code="COMMAND_OWNER_INVALID",
                            lease_owner=None,
                            lease_until=None,
                            lease_token=None,
                            heartbeat_at=None,
                            row_version=JobRow.row_version + 1,
                            updated_at=func.greatest(
                                JobRow.updated_at,
                                func.clock_timestamp(),
                            ),
                        )
                        .returning(JobRow)
                    )
                ).all()
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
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
        if lease_duration <= timedelta(0):
            raise RepositoryError("INVALID_LEASE", "Lease duration must be positive.")
        lease_interval = bindparam(
            "heartbeat_lease_duration",
            lease_duration,
            type_=Interval(),
        )
        try:
            result = cast(
                CursorResult[Any],
                await self._session.execute(
                    update(JobRow)
                    .where(
                        JobRow.tenant_id == tenant_id,
                        JobRow.id == job_id,
                        JobRow.status == "running",
                        JobRow.lease_owner == worker_id,
                        JobRow.lease_token == lease_token,
                        JobRow.attempt == expected_attempt,
                        JobRow.lease_until > func.clock_timestamp(),
                    )
                    .values(
                        heartbeat_at=func.clock_timestamp(),
                        lease_until=func.clock_timestamp() + lease_interval,
                        row_version=JobRow.row_version + 1,
                        updated_at=func.greatest(
                            JobRow.updated_at,
                            func.clock_timestamp(),
                        ),
                    )
                ),
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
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
                    update(JobRow)
                    .where(
                        JobRow.tenant_id == tenant_id,
                        JobRow.id == job_id,
                        JobRow.status == "running",
                        JobRow.lease_owner == worker_id,
                        JobRow.lease_token == lease_token,
                        JobRow.attempt == expected_attempt,
                        JobRow.lease_until > func.clock_timestamp(),
                    )
                    .values(
                        status="succeeded" if succeeded else "failed",
                        error_code=None if succeeded else error_code,
                        lease_owner=None,
                        lease_until=None,
                        lease_token=None,
                        row_version=JobRow.row_version + 1,
                        updated_at=func.greatest(
                            JobRow.updated_at,
                            func.clock_timestamp(),
                        ),
                    )
                ),
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if result.rowcount != 1:
            raise ConcurrentUpdateError

    async def finish_dispatch_outcome_unknown(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        worker_id: str,
        lease_token: UUID,
        expected_attempt: int,
    ) -> None:
        """Fence a reclaimed command whose one-shot provider POST may have started."""

        try:
            result = cast(
                CursorResult[Any],
                await self._session.execute(
                    update(JobRow)
                    .where(
                        JobRow.tenant_id == tenant_id,
                        JobRow.id == job_id,
                        JobRow.status == "running",
                        JobRow.lease_owner == worker_id,
                        JobRow.lease_token == lease_token,
                        JobRow.attempt == expected_attempt,
                        JobRow.lease_until > func.clock_timestamp(),
                    )
                    .values(
                        status="dead",
                        error_code="DIFY_DISPATCH_OUTCOME_UNKNOWN",
                        lease_owner=None,
                        lease_until=None,
                        lease_token=None,
                        heartbeat_at=None,
                        row_version=JobRow.row_version + 1,
                        updated_at=func.greatest(
                            JobRow.updated_at,
                            func.clock_timestamp(),
                        ),
                    )
                ),
            )
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        if result.rowcount != 1:
            raise ConcurrentUpdateError


class SqlAlchemyPublicEventRepository:
    ALLOWED_EVENT_TYPES = frozenset(
        {
            "conversation.message.accepted",
            "conversation.analysis.started",
            "conversation.retrieval.started",
            "conversation.gateway.received",
            "conversation.answer.composing",
            "conversation.answer.completed",
            "conversation.answer.failed",
        }
    )

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_for_conversation(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        last_event_id: UUID | None,
        limit: int,
    ) -> list[PublicEventRecord]:
        if not 1 <= limit <= 200:
            raise RepositoryError("INVALID_LIMIT", "Limit is outside the allowed range.")
        ordering_filter = None
        if last_event_id is not None:
            try:
                anchor = await self._session.scalar(
                    select(OutboxEventRow).where(
                        OutboxEventRow.tenant_id == tenant_id,
                        OutboxEventRow.aggregate_type == "Conversation",
                        OutboxEventRow.aggregate_id == conversation_id,
                        OutboxEventRow.id == last_event_id,
                        OutboxEventRow.event_type.in_(self.ALLOWED_EVENT_TYPES),
                    )
                )
            except SQLAlchemyError as exc:
                raise _repository_failure(exc) from None
            if anchor is None:
                raise EntityNotFoundError
            ordering_filter = or_(
                OutboxEventRow.created_at > anchor.created_at,
                and_(
                    OutboxEventRow.created_at == anchor.created_at,
                    OutboxEventRow.id > anchor.id,
                ),
            )
        statement = select(OutboxEventRow).where(
            OutboxEventRow.tenant_id == tenant_id,
            OutboxEventRow.aggregate_type == "Conversation",
            OutboxEventRow.aggregate_id == conversation_id,
            OutboxEventRow.event_type.in_(self.ALLOWED_EVENT_TYPES),
        )
        if ordering_filter is not None:
            statement = statement.where(ordering_filter)
        statement = statement.order_by(
            OutboxEventRow.created_at.asc(), OutboxEventRow.id.asc()
        ).limit(limit)
        try:
            rows = list((await self._session.scalars(statement)).all())
        except SQLAlchemyError as exc:
            raise _repository_failure(exc) from None
        return [
            PublicEventRecord(
                id=row.id,
                tenant_id=row.tenant_id,
                aggregate_id=row.aggregate_id,
                event_type=row.event_type,
                payload=dict(row.payload_json),
                created_at=row.created_at,
            )
            for row in rows
        ]


def _job_record(row: JobRow) -> JobRecord:
    return JobRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        job_type=row.job_type,
        payload=dict(row.payload_json),
        status=row.status,
        attempt=row.attempt,
        max_attempts=row.max_attempts,
        error_code=row.error_code,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _encode_cursor(row: ConversationMessageRow) -> str:
    payload = json.dumps(
        [row.created_at.astimezone(UTC).isoformat(), str(row.id)], separators=(",", ":")
    ).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        padding = "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(cursor + padding)
        timestamp, row_id = json.loads(raw)
        created_at = datetime.fromisoformat(timestamp)
        if created_at.tzinfo is None:
            raise ValueError
        return created_at.astimezone(UTC), UUID(row_id)
    except (binascii.Error, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise RepositoryError("INVALID_CURSOR", "Message cursor is invalid.") from exc


def _encode_conversation_cursor(row: ConversationRow) -> str:
    payload = json.dumps(
        [row.updated_at.astimezone(UTC).isoformat(), str(row.id)], separators=(",", ":")
    ).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_conversation_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        padding = "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(cursor + padding)
        timestamp, row_id = json.loads(raw)
        updated_at = datetime.fromisoformat(timestamp)
        if updated_at.tzinfo is None:
            raise ValueError
        return updated_at.astimezone(UTC), UUID(row_id)
    except (binascii.Error, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise RepositoryError("INVALID_CURSOR", "Conversation cursor is invalid.") from exc

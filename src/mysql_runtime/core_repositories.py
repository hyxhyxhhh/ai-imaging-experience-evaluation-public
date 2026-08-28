# ruff: noqa: E501
"""Core formal persistence adapters backed only by ``imaging_ai_*`` facts."""

from __future__ import annotations

import base64
import binascii
import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from contracts.domain_v1.conversation import ConversationV1, MessageV1
from imaging_domain.formal_persistence import (
    ConversationPage,
    JobEnqueueResult,
    JobRecord,
    PrincipalScopeRecord,
    TrustedPrincipalRecord,
)
from imaging_domain.persistence import (
    ConcurrentUpdateError,
    EntityNotFoundError,
    JobClaim,
    RepositoryError,
)
from mysql_runtime.repositories import MySQLRuntimeJobRepository


class MySQLRuntimeConversationRepository:
    """The callback-required formal conversation operations in one connection."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def create(
        self,
        *,
        tenant_id: UUID,
        conversation: ConversationV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        if UUID(conversation.permission_scope_id) not in allowed_scope_ids:
            raise EntityNotFoundError
        if not conversation.title:
            raise RepositoryError("REPOSITORY_OPERATION_FAILED", "Persistence operation failed.")
        values = {
            "id": conversation.id,
            "tenant": str(tenant_id),
            "owner": conversation.owner_user_id,
            "title": conversation.title,
            "channel": conversation.source_channel.value,
            "classification": conversation.classification.value,
            "scope": conversation.permission_scope_id,
            "created": conversation.created_at.astimezone(UTC).replace(tzinfo=None),
        }
        parent = await self._connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_users u JOIN imaging_ai_user_roles ur "
                "ON ur.tenant_id=u.tenant_id AND ur.user_id=u.id JOIN imaging_ai_scopes s "
                "ON s.tenant_id=ur.tenant_id AND s.id=ur.permission_scope_id "
                "WHERE u.tenant_id=UUID_TO_BIN(:tenant,1) AND u.id=UUID_TO_BIN(:owner,1) "
                "AND u.status='active' AND ur.status='active' AND ur.valid_from<=UTC_TIMESTAMP(6) "
                "AND (ur.valid_to IS NULL OR ur.valid_to>UTC_TIMESTAMP(6)) "
                "AND s.id=UUID_TO_BIN(:scope,1) AND s.status='active' "
                "AND s.valid_from<=UTC_TIMESTAMP(6) AND (s.valid_to IS NULL OR s.valid_to>UTC_TIMESTAMP(6)) "
                "AND FIELD(s.classification_clearance,'S1','S2','S3','S4')>=FIELD(:classification,'S1','S2','S3','S4') FOR UPDATE"
            ),
            values,
        )
        if parent is None:
            raise EntityNotFoundError
        try:
            await self._connection.execute(
                text(
                    "INSERT INTO imaging_ai_conversations(id,tenant_id,owner_user_id,title,status,"
                    "source_channel,classification,permission_scope_id,row_version,created_at,updated_at) "
                    "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:owner,1),:title,"
                    "'active',:channel,:classification,UUID_TO_BIN(:scope,1),0,:created,:created)"
                ),
                values,
            )
        except SQLAlchemyError as error:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
            ) from error
        return await self.get_for_owner(
            tenant_id=tenant_id,
            owner_user_id=UUID(conversation.owner_user_id),
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=allowed_scope_ids,
        )

    async def get_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1:
        row = await self._conversation_row(
            tenant_id, owner_user_id, conversation_id, allowed_scope_ids
        )
        if row is None:
            raise EntityNotFoundError
        return _conversation(row)

    async def append_message_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        message: MessageV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> MessageV1:
        if UUID(message.permission_scope_id) not in allowed_scope_ids:
            raise EntityNotFoundError
        try:
            parent = await self._connection.scalar(
                text(
                    "SELECT 1 FROM imaging_ai_conversations WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                    "AND id=UUID_TO_BIN(:conversation,1) AND owner_user_id=UUID_TO_BIN(:owner,1) "
                    "AND permission_scope_id=UUID_TO_BIN(:scope,1) AND classification=:classification "
                    "AND status='active' FOR UPDATE"
                ),
                {
                    "tenant": str(tenant_id),
                    "conversation": message.conversation_id,
                    "owner": str(owner_user_id),
                    "scope": message.permission_scope_id,
                    "classification": message.classification.value,
                },
            )
            if parent is None:
                raise EntityNotFoundError
            await self._connection.execute(
                text(
                    "INSERT INTO imaging_ai_conversation_messages("
                    "id,tenant_id,conversation_id,role,message_type,content_json,status,classification,"
                    "permission_scope_id,correlation_id,created_at) VALUES(UUID_TO_BIN(:id,1),"
                    "UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:conversation,1),:role,:type,CAST(:content AS JSON),"
                    ":status,:classification,UUID_TO_BIN(:scope,1),:correlation,:created)"
                ),
                {
                    "id": message.id,
                    "tenant": str(tenant_id),
                    "conversation": message.conversation_id,
                    "role": message.role.value,
                    "type": message.message_type.value,
                    "content": message.content.model_dump_json(by_alias=True),
                    "status": message.status.value,
                    "classification": message.classification.value,
                    "scope": message.permission_scope_id,
                    "correlation": message.correlation_id,
                    "created": message.created_at.astimezone(UTC).replace(tzinfo=None),
                },
            )
            await self._connection.execute(
                text(
                    "UPDATE imaging_ai_conversations SET last_message_at=:created,"
                    "updated_at=GREATEST(updated_at,:created),row_version=row_version+1 "
                    "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:conversation,1)"
                ),
                {
                    "tenant": str(tenant_id),
                    "conversation": message.conversation_id,
                    "created": message.created_at.astimezone(UTC).replace(tzinfo=None),
                },
            )
        except SQLAlchemyError as error:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
            ) from error
        return message

    async def get_message_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        message_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> MessageV1:
        await self.get_for_owner(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_id=conversation_id,
            allowed_scope_ids=allowed_scope_ids,
        )
        result = await self._connection.execute(
            text(
                "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(conversation_id,1) conversation_id,"
                "role,message_type,content_json,status,classification,"
                "BIN_TO_UUID(permission_scope_id,1) permission_scope_id,correlation_id,created_at "
                "FROM imaging_ai_conversation_messages WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                "AND conversation_id=UUID_TO_BIN(:conversation,1) AND id=UUID_TO_BIN(:message,1)"
            ),
            {
                "tenant": str(tenant_id),
                "conversation": str(conversation_id),
                "message": str(message_id),
            },
        )
        row = result.mappings().one_or_none()
        if row is None or UUID(row["permission_scope_id"]) not in allowed_scope_ids:
            raise EntityNotFoundError
        return _message(dict(row))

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
        if not allowed_scope_ids:
            return ConversationPage([], None)
        scope_sql, parameters = _scope_parameters(allowed_scope_ids)
        parameters.update(
            {"tenant": str(tenant_id), "owner": str(owner_user_id), "limit": limit + 1}
        )
        cursor_sql = ""
        if cursor is not None:
            timestamp, row_id = _decode_cursor(cursor)
            parameters.update(
                {"cursor_at": timestamp.replace(tzinfo=None), "cursor_id": str(row_id)}
            )
            cursor_sql = " AND (updated_at<:cursor_at OR (updated_at=:cursor_at AND id>UUID_TO_BIN(:cursor_id,1)))"
        rows = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(owner_user_id,1) owner_user_id,title,status,source_channel,classification,"
                        "BIN_TO_UUID(permission_scope_id,1) permission_scope_id,last_message_at,row_version,created_at,archived_at "
                        "FROM imaging_ai_conversations WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1) "
                        f"AND permission_scope_id IN ({scope_sql})"
                        + cursor_sql
                        + " ORDER BY updated_at DESC,id ASC LIMIT :limit"
                    ),
                    parameters,
                )
            )
            .mappings()
            .all()
        )
        visible = [dict(row) for row in rows[:limit]]
        next_cursor = (
            _encode_cursor(visible[-1], "updated_at") if len(rows) > limit and visible else None
        )
        return ConversationPage([_conversation(row) for row in visible], next_cursor)

    async def list_messages_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        limit: int,
        cursor: str | None,
    ) -> tuple[list[MessageV1], str | None]:
        if not 1 <= limit <= 100:
            raise RepositoryError("INVALID_LIMIT", "Limit is outside the allowed range.")
        await self.get_for_owner(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_id=conversation_id,
            allowed_scope_ids=allowed_scope_ids,
        )
        scope_sql, parameters = _scope_parameters(allowed_scope_ids)
        parameters.update(
            {"tenant": str(tenant_id), "conversation": str(conversation_id), "limit": limit + 1}
        )
        cursor_sql = ""
        if cursor is not None:
            timestamp, row_id = _decode_cursor(cursor)
            parameters.update(
                {"cursor_at": timestamp.replace(tzinfo=None), "cursor_id": str(row_id)}
            )
            cursor_sql = " AND (created_at<:cursor_at OR (created_at=:cursor_at AND id<UUID_TO_BIN(:cursor_id,1)))"
        rows = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(conversation_id,1) conversation_id,role,message_type,content_json,status,classification,"
                        "BIN_TO_UUID(permission_scope_id,1) permission_scope_id,correlation_id,created_at FROM imaging_ai_conversation_messages "
                        "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND conversation_id=UUID_TO_BIN(:conversation,1) "
                        f"AND permission_scope_id IN ({scope_sql})"
                        + cursor_sql
                        + " ORDER BY created_at DESC,id DESC LIMIT :limit"
                    ),
                    parameters,
                )
            )
            .mappings()
            .all()
        )
        visible = [dict(row) for row in rows[:limit]]
        next_cursor = (
            _encode_cursor(visible[-1], "created_at") if len(rows) > limit and visible else None
        )
        visible.reverse()
        return [_message(row) for row in visible], next_cursor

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
        if not title:
            raise ConcurrentUpdateError
        await self._conditional_conversation_update(
            tenant_id,
            owner_user_id,
            conversation_id,
            expected_row_version,
            "title=:title, row_version=row_version+1, updated_at=GREATEST(updated_at,UTC_TIMESTAMP(6),COALESCE(last_message_at,created_at))",
            {"title": title},
        )
        return await self.get_for_owner(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_id=conversation_id,
            allowed_scope_ids=allowed_scope_ids,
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
        await self._conditional_conversation_update(
            tenant_id,
            owner_user_id,
            conversation_id,
            expected_row_version,
            "status='archived', archived_at=:archived, row_version=row_version+1, "
            "updated_at=GREATEST(updated_at,:archived,UTC_TIMESTAMP(6),COALESCE(last_message_at,:archived))",
            {"archived": archived_at.astimezone(UTC).replace(tzinfo=None)},
            active_only=True,
        )
        return await self.get_for_owner(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_id=conversation_id,
            allowed_scope_ids=allowed_scope_ids,
        )

    async def _conditional_conversation_update(
        self,
        tenant: UUID,
        owner: UUID,
        conversation: UUID,
        expected: int,
        assignments: str,
        values: dict[str, object],
        *,
        active_only: bool = False,
    ) -> None:
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_conversations SET "
                + assignments
                + " WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1)"
                + " AND id=UUID_TO_BIN(:conversation,1) AND row_version=:expected"
                + (" AND status='active'" if active_only else "")
            ),
            {
                "tenant": str(tenant),
                "owner": str(owner),
                "conversation": str(conversation),
                "expected": expected,
                **values,
            },
        )
        if result.rowcount != 1:
            raise ConcurrentUpdateError

    async def _conversation_row(
        self, tenant: UUID, owner: UUID, conversation: UUID, scopes: frozenset[UUID]
    ) -> dict[str, Any] | None:
        if not scopes:
            return None
        scope_terms = ",".join(f"UUID_TO_BIN(:scope_{i},1)" for i, _ in enumerate(scopes))
        params: dict[str, object] = {
            "tenant": str(tenant),
            "owner": str(owner),
            "conversation": str(conversation),
        }
        params.update({f"scope_{i}": str(scope) for i, scope in enumerate(scopes)})
        result = await self._connection.execute(
            text(
                "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(owner_user_id,1) owner_user_id,title,status,source_channel,classification,BIN_TO_UUID(permission_scope_id,1) permission_scope_id,last_message_at,row_version,created_at,archived_at FROM imaging_ai_conversations WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1) AND id=UUID_TO_BIN(:conversation,1) AND permission_scope_id IN ("
                + scope_terms
                + ")"
            ),
            params,
        )
        row = result.mappings().one_or_none()
        return dict(row) if row is not None else None


class MySQLRuntimePrincipalRepository:
    """Read the active tenant/user/role/scope chain from formal MySQL facts."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def resolve_local_principal(
        self, *, tenant_key: str, user_key: str
    ) -> TrustedPrincipalRecord:
        rows = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(t.id,1) tenant_id,BIN_TO_UUID(u.id,1) user_id,"
                        "u.display_name,r.code,BIN_TO_UUID(s.id,1) scope_id,s.name,"
                        "s.classification_clearance FROM imaging_ai_tenants t "
                        "JOIN imaging_ai_users u ON u.tenant_id=t.id "
                        "JOIN imaging_ai_user_roles ur ON ur.tenant_id=t.id AND ur.user_id=u.id "
                        "JOIN imaging_ai_roles r ON r.tenant_id=t.id AND r.id=ur.role_id "
                        "JOIN imaging_ai_scopes s ON s.tenant_id=t.id AND s.id=ur.permission_scope_id "
                        "WHERE t.tenant_key=:tenant_key AND t.status='active' "
                        "AND u.user_key=:user_key AND u.status='active' AND ur.status='active' "
                        "AND ur.valid_from<=UTC_TIMESTAMP(6) AND (ur.valid_to IS NULL OR ur.valid_to>UTC_TIMESTAMP(6)) "
                        "AND r.status='active' AND s.status='active' AND s.valid_from<=UTC_TIMESTAMP(6) "
                        "AND (s.valid_to IS NULL OR s.valid_to>UTC_TIMESTAMP(6)) ORDER BY r.code,s.id"
                    ),
                    {"tenant_key": tenant_key, "user_key": user_key},
                )
            )
            .mappings()
            .all()
        )
        if not rows:
            raise EntityNotFoundError
        first = dict(rows[0])
        scopes = {
            UUID(row["scope_id"]): PrincipalScopeRecord(
                id=UUID(row["scope_id"]),
                name=row["name"],
                classification_clearance=row["classification_clearance"],
            )
            for row in rows
        }
        return TrustedPrincipalRecord(
            tenant_id=UUID(first["tenant_id"]),
            user_id=UUID(first["user_id"]),
            display_name=first["display_name"],
            roles=tuple(sorted({str(row["code"]) for row in rows})),
            scopes=tuple(scopes[key] for key in sorted(scopes, key=str)),
        )


class MySQLRuntimeFormalJobRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection
        self._jobs = MySQLRuntimeJobRepository()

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
        if job_type != "conversation.message.generate.v1" or priority != 0 or max_attempts != 3:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Unsupported formal command shape."
            )
        fingerprint = _command_fingerprint(tenant_id, job_type, payload, priority, max_attempts)
        existing = await self._lookup(tenant_id, job_id)
        if existing is not None:
            if (
                existing["idempotency_key"] == idempotency_key
                and existing["request_fingerprint"] == fingerprint
            ):
                return JobEnqueueResult(job_id, True)
            raise RepositoryError(
                "IDEMPOTENCY_CONFLICT", "Command identity conflicts with existing facts."
            )
        await self._jobs.enqueue_message_command(
            self._connection,
            job_id=job_id,
            tenant_id=tenant_id,
            payload=json.dumps(payload, separators=(",", ":")),
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        return JobEnqueueResult(job_id, False)

    async def get(self, *, tenant_id: UUID, job_id: UUID) -> JobRecord:
        row = await self._lookup(tenant_id, job_id)
        if row is None:
            raise EntityNotFoundError
        return JobRecord(
            id=job_id,
            tenant_id=tenant_id,
            job_type=row["job_type"],
            payload=_object(row["payload_json"]),
            status=row["status"],
            attempt=int(row["attempt"]),
            max_attempts=int(row["max_attempts"]),
            error_code=row["error_code"],
            created_at=_utc(row["created_at"]),
            updated_at=_utc(row["updated_at"]),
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
        lease_seconds = int(lease_duration.total_seconds())
        if lease_seconds <= 0:
            raise RepositoryError("INVALID_LEASE", "Lease duration must be positive.")
        try:
            claimed = await self._jobs.claim(
                self._connection,
                tenant_id=tenant_id,
                worker=worker_id,
                lease_seconds=lease_seconds,
                job_type=job_type,
                owner_user_id=owner_user_id,
            )
        except SQLAlchemyError as error:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
            ) from error
        if claimed is None:
            return None
        job_id = claimed.job_id
        row = await self._lookup(tenant_id, job_id)
        if row is None or row["lease_token"] is None or row["lease_until"] is None:
            raise RepositoryError("REPOSITORY_OPERATION_FAILED", "Claim did not persist.")
        return JobClaim(
            id=job_id,
            tenant_id=tenant_id,
            job_type=row["job_type"],
            payload=_object(row["payload_json"]),
            attempt=claimed.attempt,
            max_attempts=int(row["max_attempts"]),
            lease_owner=worker_id,
            lease_until=_utc(row["lease_until"]),
            lease_token=UUID(row["lease_token"]),
            row_version=int(row["row_version"]),
        )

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
        accepted = await self._jobs.heartbeat(
            self._connection,
            job_id=job_id,
            worker=worker_id,
            lease_token=lease_token,
            attempt=expected_attempt,
            lease_seconds=int(lease_duration.total_seconds()),
        )
        if not accepted:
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
            accepted = await self._jobs.finish(
                self._connection,
                job_id=job_id,
                worker=worker_id,
                lease_token=lease_token,
                attempt=expected_attempt,
                succeeded=succeeded,
                error_code=error_code,
            )
        except SQLAlchemyError as error:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
            ) from error
        if not accepted:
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
        try:
            accepted = await self._jobs.finish(
                self._connection,
                job_id=job_id,
                worker=worker_id,
                lease_token=lease_token,
                attempt=expected_attempt,
                succeeded=False,
                error_code="DIFY_DISPATCH_OUTCOME_UNKNOWN",
                terminal_status="dead",
            )
        except SQLAlchemyError as error:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
            ) from error
        if not accepted:
            raise ConcurrentUpdateError

    async def expire_exhausted(
        self, *, tenant_id: UUID, job_type: str | None = None, owner_user_id: UUID | None = None
    ) -> list[JobRecord]:
        return await self._terminalize(
            tenant_id=tenant_id,
            job_type=job_type,
            owner_user_id=owner_user_id,
            status="running",
            error_code="MAX_ATTEMPTS_EXHAUSTED",
        )

    async def quarantine_unattributed(self, *, tenant_id: UUID, job_type: str) -> list[JobRecord]:
        return await self._terminalize(
            tenant_id=tenant_id,
            job_type=job_type,
            owner_user_id=None,
            status=None,
            error_code="COMMAND_OWNER_INVALID",
        )

    async def _terminalize(
        self,
        *,
        tenant_id: UUID,
        job_type: str | None,
        owner_user_id: UUID | None,
        status: str | None,
        error_code: str,
    ) -> list[JobRecord]:
        try:
            now = await self._connection.scalar(text("SELECT UTC_TIMESTAMP(6)"))
            owner_predicate = ""
            if error_code == "MAX_ATTEMPTS_EXHAUSTED":
                owner_predicate = " AND (:owner IS NULL OR JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.ownerUserId'))=:owner)"
                eligible = "status='running' AND attempt>=max_attempts AND lease_until<=:now"
            else:
                eligible = (
                    "status IN ('queued','running') AND (JSON_TYPE(JSON_EXTRACT(payload_json,'$.ownerUserId'))<>'STRING' "
                    "OR JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.ownerUserId')) NOT REGEXP '^[0-9a-fA-F-]{36}$' "
                    "OR NOT EXISTS(SELECT 1 FROM imaging_ai_users u WHERE u.tenant_id=imaging_ai_jobs.tenant_id "
                    "AND BIN_TO_UUID(u.id,1)=LOWER(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.ownerUserId')))))"
                )
            rows = (
                (
                    await self._connection.execute(
                        text(
                            "SELECT BIN_TO_UUID(id,1) id FROM imaging_ai_jobs WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                            "AND (:job_type IS NULL OR job_type=:job_type) AND "
                            + eligible
                            + owner_predicate
                            + " FOR UPDATE"
                        ),
                        {
                            "tenant": str(tenant_id),
                            "job_type": job_type,
                            "owner": str(owner_user_id) if owner_user_id else None,
                            "now": now,
                        },
                    )
                )
                .mappings()
                .all()
            )
            if not rows:
                return []
            ids = [row["id"] for row in rows]
            parameters: dict[str, object] = {
                "tenant": str(tenant_id),
                "now": now,
                "error": error_code,
            }
            placeholders = []
            for index, identifier in enumerate(ids):
                key = f"id_{index}"
                parameters[key] = identifier
                placeholders.append(f"UUID_TO_BIN(:{key},1)")
            await self._connection.execute(
                text(
                    "UPDATE imaging_ai_jobs SET status='dead',error_code=:error,lease_owner=NULL,"
                    "lease_until=NULL,lease_token=NULL,heartbeat_at=NULL,claim_enabled=0,claim_ready_at=:now,"
                    "row_version=row_version+1,updated_at=GREATEST(updated_at,:now) "
                    "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id IN ("
                    + ",".join(placeholders)
                    + ")"
                ),
                parameters,
            )
            rows = (
                (
                    await self._connection.execute(
                        text(
                            "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,job_type,payload_json,"
                            "status,attempt,max_attempts,error_code,created_at,updated_at FROM imaging_ai_jobs "
                            "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id IN ("
                            + ",".join(placeholders)
                            + ")"
                        ),
                        parameters,
                    )
                )
                .mappings()
                .all()
            )
        except SQLAlchemyError as error:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
            ) from error
        return [
            JobRecord(
                id=UUID(row["id"]),
                tenant_id=UUID(row["tenant_id"]),
                job_type=row["job_type"],
                payload=_object(row["payload_json"]),
                status=row["status"],
                attempt=int(row["attempt"]),
                max_attempts=int(row["max_attempts"]),
                error_code=row["error_code"],
                created_at=_utc(row["created_at"]),
                updated_at=_utc(row["updated_at"]),
            )
            for row in rows
        ]

    async def _lookup(self, tenant: UUID, job: UUID) -> dict[str, Any] | None:
        result = await self._connection.execute(
            text(
                "SELECT job_type,payload_json,status,attempt,max_attempts,error_code,created_at,updated_at,idempotency_key,request_fingerprint,"
                "BIN_TO_UUID(lease_token,1) lease_token,lease_until,row_version FROM imaging_ai_jobs "
                "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:job,1)"
            ),
            {"tenant": str(tenant), "job": str(job)},
        )
        row = result.mappings().one_or_none()
        return dict(row) if row is not None else None


class MySQLRuntimeOutboxWriter:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def append(
        self,
        *,
        event_id: UUID,
        tenant_id: UUID,
        aggregate_type: str,
        aggregate_id: UUID,
        event_type: str,
        payload: dict[str, object],
    ) -> UUID:
        try:
            if aggregate_type == "Conversation":
                conversation = await self._connection.scalar(
                    text(
                        "SELECT 1 FROM imaging_ai_conversations "
                        "WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                        "AND id=UUID_TO_BIN(:aggregate,1) FOR UPDATE"
                    ),
                    {"tenant": str(tenant_id), "aggregate": str(aggregate_id)},
                )
                if conversation is None:
                    raise RepositoryError(
                        "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
                    )
            await self._connection.execute(
                text(
                    "INSERT INTO imaging_ai_outbox_events("
                    "id,tenant_id,aggregate_type,aggregate_id,event_type,payload_json) "
                    "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:kind,"
                    "UUID_TO_BIN(:aggregate,1),:event,CAST(:payload AS JSON))"
                ),
                {
                    "id": str(event_id),
                    "tenant": str(tenant_id),
                    "kind": aggregate_type,
                    "aggregate": str(aggregate_id),
                    "event": event_type,
                    "payload": json.dumps(payload, separators=(",", ":")),
                },
            )
        except SQLAlchemyError as error:
            raise RepositoryError(
                "REPOSITORY_OPERATION_FAILED", "Persistence operation failed."
            ) from error
        return event_id


def _conversation(row: dict[str, Any]) -> ConversationV1:
    return ConversationV1.model_validate(
        {
            "id": row["id"],
            "ownerUserId": row["owner_user_id"],
            "title": row["title"],
            "status": row["status"],
            "sourceChannel": row["source_channel"],
            "classification": row["classification"],
            "permissionScopeId": row["permission_scope_id"],
            "lastMessageAt": row["last_message_at"].replace(tzinfo=UTC)
            if row["last_message_at"]
            else None,
            "rowVersion": row["row_version"],
            "createdAt": row["created_at"].replace(tzinfo=UTC),
            "archivedAt": row["archived_at"].replace(tzinfo=UTC) if row["archived_at"] else None,
        }
    )


def _message(row: dict[str, Any]) -> MessageV1:
    return MessageV1.model_validate(
        {
            "id": row["id"],
            "conversationId": row["conversation_id"],
            "role": row["role"],
            "messageType": row["message_type"],
            "content": _object(row["content_json"]),
            "status": row["status"],
            "classification": row["classification"],
            "permissionScopeId": row["permission_scope_id"],
            "correlationId": row["correlation_id"],
            "createdAt": _utc(row["created_at"]),
        }
    )


def _scope_parameters(scopes: frozenset[UUID]) -> tuple[str, dict[str, object]]:
    if not scopes:
        return "NULL", {}
    values = tuple(sorted(scopes, key=str))
    return (
        ",".join(f"UUID_TO_BIN(:scope_{index},1)" for index, _ in enumerate(values)),
        {f"scope_{index}": str(value) for index, value in enumerate(values)},
    )


def _utc(value: object) -> datetime:
    timestamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return timestamp.replace(tzinfo=UTC) if timestamp.tzinfo is None else timestamp.astimezone(UTC)


def _encode_cursor(row: dict[str, Any], timestamp_key: str) -> str:
    payload = json.dumps(
        [_utc(row[timestamp_key]).isoformat(), str(row["id"])], separators=(",", ":")
    )
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        timestamp, row_id = json.loads(raw)
        resolved = datetime.fromisoformat(timestamp)
        if resolved.tzinfo is None:
            raise ValueError
        return resolved.astimezone(UTC), UUID(row_id)
    except (binascii.Error, ValueError, TypeError, json.JSONDecodeError) as error:
        raise RepositoryError("INVALID_CURSOR", "Cursor is invalid.") from error


def _object(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    return cast(dict[str, object], json.loads(str(value)))


def _command_fingerprint(
    tenant: UUID, job_type: str, payload: dict[str, object], priority: int, max_attempts: int
) -> str:
    import hashlib

    return hashlib.sha256(
        json.dumps(
            {
                "tenantId": str(tenant),
                "jobType": job_type,
                "payload": payload,
                "priority": priority,
                "maxAttempts": max_attempts,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()

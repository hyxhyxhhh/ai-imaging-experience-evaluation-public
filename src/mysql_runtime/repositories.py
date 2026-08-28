"""Narrow MySQL runtime repository for the formal message-command queue.

This adapter intentionally owns the only MySQL write path for command jobs.
It uses server UTC and READ COMMITTED rather than caller-supplied wall clocks.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True)
class MySQLJobClaim:
    job_id: UUID
    lease_token: UUID
    attempt: int


class MySQLRuntimeJobRepository:
    async def enqueue_message_command(
        self,
        session: AsyncConnection,
        *,
        job_id: UUID,
        tenant_id: UUID,
        payload: str,
        idempotency_key: str,
        request_fingerprint: str,
    ) -> None:
        try:
            command = json.loads(payload)
            required = {
                "schemaVersion",
                "conversationId",
                "ownerUserId",
                "userMessageId",
                "assistantMessageId",
                "requestHash",
                "pageContext",
            }
            if not isinstance(command, dict) or set(command) != required:
                raise ValueError("message command fields are not exact")
            if command["schemaVersion"] != "message-command.v1":
                raise ValueError("unsupported message command schema")
            for field in ("conversationId", "ownerUserId", "userMessageId", "assistantMessageId"):
                UUID(str(command[field]))
            request_hash = str(command["requestHash"])
            if len(request_hash) != 64 or any(
                char not in "0123456789abcdef" for char in request_hash
            ):
                raise ValueError("invalid request hash")
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise ValueError("invalid message-command.v1 payload") from error

        parent = (
            (
                await session.execute(
                    text(
                        "SELECT c.permission_scope_id,c.classification,c.source_channel "
                        "FROM imaging_ai_conversations c "
                        "JOIN imaging_ai_scopes s ON s.tenant_id=c.tenant_id "
                        "AND s.id=c.permission_scope_id "
                        "WHERE c.tenant_id=UUID_TO_BIN(:tenant_id,1) "
                        "AND c.id=UUID_TO_BIN(:conversation_id,1) "
                        "AND c.owner_user_id=UUID_TO_BIN(:owner_user_id,1) "
                        "AND c.status='active' AND s.status='active' "
                        "AND s.valid_from<=UTC_TIMESTAMP(6) "
                        "AND (s.valid_to IS NULL OR s.valid_to>UTC_TIMESTAMP(6)) "
                        "AND FIELD(s.classification_clearance,'S1','S2','S3','S4')"
                        ">=FIELD(c.classification,'S1','S2','S3','S4') FOR UPDATE"
                    ),
                    {
                        "tenant_id": str(tenant_id),
                        "conversation_id": str(command["conversationId"]),
                        "owner_user_id": str(command["ownerUserId"]),
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if parent is None or parent["source_channel"] not in {"web", "feishu", "cli", "mcp"}:
            raise ValueError("message command parent validation failed")
        await session.execute(
            text(
                "INSERT INTO imaging_ai_jobs("
                "id,tenant_id,job_type,payload_json,status,priority,available_at,attempt,"
                "max_attempts,idempotency_key,request_fingerprint,claim_enabled,claim_ready_at) "
                "VALUES(UUID_TO_BIN(:job_id,1),UUID_TO_BIN(:tenant_id,1),"
                "'conversation.message.generate.v1',CAST(:payload AS JSON),'queued',0,"
                "UTC_TIMESTAMP(6),0,3,:idempotency_key,:request_fingerprint,1,UTC_TIMESTAMP(6)) "
                "ON DUPLICATE KEY UPDATE id=id"
            ),
            {
                "job_id": str(job_id),
                "tenant_id": str(tenant_id),
                "payload": payload,
                "idempotency_key": idempotency_key,
                "request_fingerprint": request_fingerprint,
            },
        )

    async def claim(
        self,
        session: AsyncConnection,
        *,
        tenant_id: UUID,
        worker: str,
        lease_seconds: int = 30,
        job_type: str | None = None,
        owner_user_id: UUID | None = None,
    ) -> MySQLJobClaim | None:
        if not 0 < lease_seconds <= 3600:
            raise ValueError("invalid lease duration")
        now = await session.scalar(text("SELECT UTC_TIMESTAMP(6)"))
        selected = (
            (
                await session.execute(
                    text(
                        "SELECT BIN_TO_UUID(id,1) job_id FROM imaging_ai_jobs "
                        "WHERE tenant_id=UUID_TO_BIN(:tenant_id,1) AND claim_enabled=1 "
                        "AND claim_ready_at<=:now AND available_at<=:now AND attempt<max_attempts "
                        "AND (:job_type IS NULL OR job_type=:job_type) "
                        "AND (:owner_user_id IS NULL OR JSON_UNQUOTE("
                        "JSON_EXTRACT(payload_json,'$.ownerUserId'))=:owner_user_id) "
                        "ORDER BY priority DESC,available_at ASC,created_at ASC,id ASC "
                        "LIMIT 1 FOR UPDATE SKIP LOCKED"
                    ),
                    {
                        "tenant_id": str(tenant_id),
                        "now": now,
                        "job_type": job_type,
                        "owner_user_id": str(owner_user_id) if owner_user_id else None,
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if selected is None:
            return None
        token = uuid4()
        result = await session.execute(
            text(
                "UPDATE imaging_ai_jobs SET status='running',attempt=attempt+1,"
                "lease_owner=:worker,lease_until=DATE_ADD(:now,INTERVAL :lease_seconds SECOND),"
                "lease_token=UUID_TO_BIN(:token,1),heartbeat_at=:now,row_version=row_version+1,"
                "updated_at=GREATEST(updated_at,:now),claim_enabled=1,"
                "claim_ready_at=DATE_ADD(:now,INTERVAL :lease_seconds SECOND) "
                "WHERE tenant_id=UUID_TO_BIN(:tenant_id,1) AND id=UUID_TO_BIN(:job_id,1) "
                "AND claim_enabled=1 AND claim_ready_at<=:now AND available_at<=:now "
                "AND attempt<max_attempts"
            ),
            {
                "tenant_id": str(tenant_id),
                "job_id": selected["job_id"],
                "worker": worker,
                "lease_seconds": lease_seconds,
                "token": str(token),
                "now": now,
            },
        )
        if result.rowcount != 1:
            return None
        attempt = await session.scalar(
            text("SELECT attempt FROM imaging_ai_jobs WHERE id=UUID_TO_BIN(:job_id,1)"),
            {"job_id": selected["job_id"]},
        )
        return MySQLJobClaim(UUID(selected["job_id"]), token, int(attempt))

    async def heartbeat(
        self,
        session: AsyncConnection,
        *,
        job_id: UUID,
        worker: str,
        lease_token: UUID,
        attempt: int,
        lease_seconds: int = 30,
    ) -> bool:
        now = await session.scalar(text("SELECT UTC_TIMESTAMP(6)"))
        result = await session.execute(
            text(
                "UPDATE imaging_ai_jobs SET lease_until=DATE_ADD(:now,"
                "INTERVAL :lease_seconds SECOND),claim_ready_at=DATE_ADD(:now,"
                "INTERVAL :lease_seconds SECOND),"
                "heartbeat_at=:now,"
                "row_version=row_version+1,updated_at=GREATEST(updated_at,:now) "
                "WHERE id=UUID_TO_BIN(:job_id,1) AND status='running' AND lease_owner=:worker "
                "AND lease_token=UUID_TO_BIN(:lease_token,1) AND attempt=:attempt "
                "AND lease_until>:now"
            ),
            {
                "job_id": str(job_id),
                "worker": worker,
                "lease_token": str(lease_token),
                "attempt": attempt,
                "lease_seconds": lease_seconds,
                "now": now,
            },
        )
        return result.rowcount == 1

    async def finish(
        self,
        session: AsyncConnection,
        *,
        job_id: UUID,
        worker: str,
        lease_token: UUID,
        attempt: int,
        succeeded: bool,
        error_code: str | None = None,
        terminal_status: str | None = None,
    ) -> bool:
        now = await session.scalar(text("SELECT UTC_TIMESTAMP(6)"))
        result = await session.execute(
            text(
                "UPDATE imaging_ai_jobs SET status=COALESCE("
                ":terminal_status,IF(:succeeded,'succeeded','failed')),"
                "error_code=IF(:succeeded,NULL,:error_code),"
                "lease_owner=NULL,lease_until=NULL,lease_token=NULL,heartbeat_at=NULL,"
                "claim_enabled=0,claim_ready_at=:now,row_version=row_version+1,"
                "updated_at=GREATEST(updated_at,:now) WHERE id=UUID_TO_BIN(:job_id,1) "
                "AND status='running' AND lease_owner=:worker "
                "AND lease_token=UUID_TO_BIN(:lease_token,1) "
                "AND attempt=:attempt AND lease_until>:now"
            ),
            {
                "job_id": str(job_id),
                "worker": worker,
                "lease_token": str(lease_token),
                "attempt": attempt,
                "succeeded": succeeded,
                "error_code": error_code,
                "terminal_status": terminal_status,
                "now": now,
            },
        )
        return result.rowcount == 1


class MySQLRuntimeUserRoleRepository:
    """Application-transaction implementation of the user-role timeline guard."""

    async def grant(
        self,
        connection: AsyncConnection,
        *,
        grant_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        role_id: UUID,
        permission_scope_id: UUID,
        valid_from: datetime | str,
        valid_to: datetime | str | None,
    ) -> None:
        if valid_to is not None and str(valid_to) <= str(valid_from):
            raise ValueError("invalid role range")
        values = {
            "id": str(grant_id),
            "tenant": str(tenant_id),
            "user": str(user_id),
            "role": str(role_id),
            "scope": str(permission_scope_id),
            "from": valid_from,
            "to": valid_to,
        }
        await connection.execute(
            text(
                "INSERT IGNORE INTO imaging_ai_user_role_guards("
                "tenant_id,user_id,role_id,permission_scope_id) VALUES("
                "UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:user,1),UUID_TO_BIN(:role,1),"
                "UUID_TO_BIN(:scope,1))"
            ),
            values,
        )
        await connection.execute(
            text(
                "SELECT user_id FROM imaging_ai_user_role_guards "
                "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND user_id=UUID_TO_BIN(:user,1) "
                "AND role_id=UUID_TO_BIN(:role,1) AND permission_scope_id=UUID_TO_BIN(:scope,1) "
                "FOR UPDATE"
            ),
            values,
        )
        parent = await connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_users u JOIN imaging_ai_roles r "
                "ON r.tenant_id=u.tenant_id AND r.id=UUID_TO_BIN(:role,1) "
                "JOIN imaging_ai_scopes s ON s.tenant_id=u.tenant_id "
                "AND s.id=UUID_TO_BIN(:scope,1) WHERE u.tenant_id=UUID_TO_BIN(:tenant,1) "
                "AND u.id=UUID_TO_BIN(:user,1)"
            ),
            values,
        )
        if parent is None:
            raise ValueError("user-role parent is invalid")
        overlap = await connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_user_roles WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                "AND user_id=UUID_TO_BIN(:user,1) AND role_id=UUID_TO_BIN(:role,1) "
                "AND permission_scope_id=UUID_TO_BIN(:scope,1) AND status='active' "
                "AND valid_from<COALESCE(CAST(:to AS DATETIME(6)),'9999-12-31 23:59:59.999999') "
                "AND COALESCE(valid_to,'9999-12-31 23:59:59.999999')>"
                "CAST(:from AS DATETIME(6)) LIMIT 1"
            ),
            values,
        )
        if overlap is not None:
            raise ValueError("active user role interval overlaps")
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_user_roles("
                "id,tenant_id,user_id,role_id,permission_scope_id,valid_from,valid_to,status) "
                "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:user,1),"
                "UUID_TO_BIN(:role,1),UUID_TO_BIN(:scope,1),:from,:to,'active')"
            ),
            values,
        )

    async def revoke(self, connection: AsyncConnection, *, grant_id: UUID) -> bool:
        result = await connection.execute(
            text(
                "UPDATE imaging_ai_user_roles SET status='revoked' "
                "WHERE id=UUID_TO_BIN(:id,1) AND status='active'"
            ),
            {"id": str(grant_id)},
        )
        return result.rowcount == 1

    async def update_interval(
        self,
        connection: AsyncConnection,
        *,
        grant_id: UUID,
        valid_from: datetime | str,
        valid_to: datetime | str | None,
    ) -> bool:
        if valid_to is not None and str(valid_to) <= str(valid_from):
            raise ValueError("invalid role range")
        current = (
            (
                await connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(tenant_id,1) tenant,BIN_TO_UUID(user_id,1) user,"
                        "BIN_TO_UUID(role_id,1) role,BIN_TO_UUID(permission_scope_id,1) scope "
                        "FROM imaging_ai_user_roles WHERE id=UUID_TO_BIN(:id,1) "
                        "AND status='active' FOR UPDATE"
                    ),
                    {"id": str(grant_id)},
                )
            )
            .mappings()
            .one_or_none()
        )
        if current is None:
            return False
        values = {
            "id": str(grant_id),
            "tenant": current["tenant"],
            "user": current["user"],
            "role": current["role"],
            "scope": current["scope"],
            "from": valid_from,
            "to": valid_to,
        }
        await connection.execute(
            text(
                "SELECT user_id FROM imaging_ai_user_role_guards "
                "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND user_id=UUID_TO_BIN(:user,1) "
                "AND role_id=UUID_TO_BIN(:role,1) AND permission_scope_id=UUID_TO_BIN(:scope,1) "
                "FOR UPDATE"
            ),
            values,
        )
        overlap = await connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_user_roles WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                "AND user_id=UUID_TO_BIN(:user,1) AND role_id=UUID_TO_BIN(:role,1) "
                "AND permission_scope_id=UUID_TO_BIN(:scope,1) AND status='active' "
                "AND id<>UUID_TO_BIN(:id,1) "
                "AND valid_from<COALESCE(CAST(:to AS DATETIME(6)),'9999-12-31 23:59:59.999999') "
                "AND COALESCE(valid_to,'9999-12-31 23:59:59.999999')>"
                "CAST(:from AS DATETIME(6)) LIMIT 1"
            ),
            values,
        )
        if overlap is not None:
            raise ValueError("active user role interval overlaps")
        result = await connection.execute(
            text(
                "UPDATE imaging_ai_user_roles SET valid_from=:from,valid_to=:to "
                "WHERE id=UUID_TO_BIN(:id,1) AND status='active'"
            ),
            values,
        )
        return result.rowcount == 1

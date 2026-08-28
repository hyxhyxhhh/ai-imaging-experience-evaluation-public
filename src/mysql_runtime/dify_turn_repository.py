# ruff: noqa: E501
"""Formal MySQL adapter for the currently deployed Dify turn contract."""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from imaging_domain.formal_persistence import DifyTurnRecord
from imaging_domain.persistence import EntityNotFoundError, RepositoryError


class MySQLRuntimeDifyTurnRepository:
    """Transaction-bound implementation of the PostgreSQL Dify turn repository."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def register(self, *, record: DifyTurnRecord) -> DifyTurnRecord:
        try:
            parent = await self._connection.scalar(
                text(
                    "SELECT 1 FROM imaging_ai_conversations c "
                    "JOIN imaging_ai_scopes s ON s.tenant_id=c.tenant_id "
                    "AND s.id=c.permission_scope_id WHERE c.tenant_id=UUID_TO_BIN(:tenant,1) "
                    "AND c.id=UUID_TO_BIN(:conversation,1) "
                    "AND c.owner_user_id=UUID_TO_BIN(:owner,1) "
                    "AND c.permission_scope_id=UUID_TO_BIN(:scope,1) "
                    "AND c.classification=:classification AND c.status='active' "
                    "AND s.status='active' AND s.valid_from<=UTC_TIMESTAMP(6) "
                    "AND (s.valid_to IS NULL OR s.valid_to>UTC_TIMESTAMP(6)) FOR UPDATE"
                ),
                {
                    "tenant": str(record.tenant_id),
                    "conversation": str(record.conversation_id),
                    "owner": str(record.owner_user_id),
                    "scope": str(record.permission_scope_id),
                    "classification": record.classification,
                },
            )
            if parent is None:
                raise RepositoryError("DIFY_TURN_WRITE_FAILED", "Dify turn parent is invalid.")
            await self._connection.execute(
                text(
                    "INSERT INTO imaging_ai_dify_orchestration_turns("
                    "id,tenant_id,owner_user_id,permission_scope_id,conversation_id,user_message_id,"
                    "assistant_message_id,turn_ref,conversation_ref,classification,status) VALUES("
                    "UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:owner,1),"
                    "UUID_TO_BIN(:scope,1),UUID_TO_BIN(:conversation,1),UUID_TO_BIN(:user_message,1),"
                    "UUID_TO_BIN(:assistant_message,1),:turn,:conversation_ref,:classification,'pending')"
                ),
                {
                    "id": str(record.id),
                    "tenant": str(record.tenant_id),
                    "owner": str(record.owner_user_id),
                    "scope": str(record.permission_scope_id),
                    "conversation": str(record.conversation_id),
                    "user_message": str(record.user_message_id),
                    "assistant_message": str(record.assistant_message_id),
                    "turn": record.turn_ref,
                    "conversation_ref": record.conversation_ref,
                    "classification": record.classification,
                },
            )
        except SQLAlchemyError as error:
            raise RepositoryError(
                "DIFY_TURN_WRITE_FAILED", "Dify turn could not be persisted."
            ) from error
        return await self.get_for_context(
            tenant_id=record.tenant_id,
            owner_user_id=record.owner_user_id,
            conversation_ref=record.conversation_ref,
            turn_ref=record.turn_ref,
        )

    async def latest_provider_conversation(
        self, *, tenant_id: UUID, owner_user_id: UUID, conversation_id: UUID
    ) -> str | None:
        value = await self._connection.scalar(
            text(
                "SELECT provider_conversation_id FROM imaging_ai_dify_orchestration_turns WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1) AND conversation_id=UUID_TO_BIN(:conversation,1) AND status='completed' ORDER BY updated_at DESC,id DESC LIMIT 1"
            ),
            {
                "tenant": str(tenant_id),
                "owner": str(owner_user_id),
                "conversation": str(conversation_id),
            },
        )
        return cast(str | None, value)

    async def begin_dispatch(
        self, *, tenant_id: UUID, owner_user_id: UUID, conversation_id: UUID, turn_ref: str
    ) -> bool:
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_dify_orchestration_turns SET status='dispatching',updated_at=UTC_TIMESTAMP(6) "
                "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1) "
                "AND conversation_id=UUID_TO_BIN(:conversation,1) AND turn_ref=:turn AND status='pending'"
            ),
            {
                "tenant": str(tenant_id),
                "owner": str(owner_user_id),
                "conversation": str(conversation_id),
                "turn": turn_ref,
            },
        )
        return result.rowcount == 1

    async def bind_result(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_ref: str,
        turn_ref: str,
        source_capability: str,
        query_intent: str,
        result_id: UUID,
    ) -> DifyTurnRecord:
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_dify_orchestration_turns t JOIN imaging_ai_scoring_results r "
                "ON r.tenant_id=t.tenant_id AND r.id=UUID_TO_BIN(:result,1) "
                "SET t.result_id=r.id,t.source_capability=:capability,t.query_intent=:intent,"
                "t.updated_at=UTC_TIMESTAMP(6) WHERE t.tenant_id=UUID_TO_BIN(:tenant,1) "
                "AND t.owner_user_id=UUID_TO_BIN(:owner,1) AND t.conversation_ref=:ref "
                "AND t.turn_ref=:turn AND t.status='dispatching' AND t.result_id IS NULL "
                "AND t.run_status_job_id IS NULL AND r.owner_user_id=t.owner_user_id "
                "AND r.permission_scope_id=t.permission_scope_id AND r.classification=t.classification"
            ),
            {
                "tenant": str(tenant_id),
                "owner": str(owner_user_id),
                "ref": conversation_ref,
                "turn": turn_ref,
                "capability": source_capability,
                "intent": query_intent,
                "result": str(result_id),
            },
        )
        if result.rowcount != 1:
            raise RepositoryError("DIFY_RESULT_BINDING_FAILED", "Dify result binding failed.")
        return await self.get_for_context(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_ref=conversation_ref,
            turn_ref=turn_ref,
        )

    async def bind_run_status(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_ref: str,
        turn_ref: str,
        job_id: UUID,
    ) -> DifyTurnRecord:
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_dify_orchestration_turns t JOIN imaging_ai_jobs j "
                "ON j.tenant_id=t.tenant_id AND j.id=UUID_TO_BIN(:job,1) "
                "SET t.run_status_job_id=j.id,t.source_capability='context_read',"
                "t.query_intent='run_status',t.updated_at=UTC_TIMESTAMP(6) "
                "WHERE t.tenant_id=UUID_TO_BIN(:tenant,1) AND t.owner_user_id=UUID_TO_BIN(:owner,1) "
                "AND t.conversation_ref=:ref AND t.turn_ref=:turn AND t.status='dispatching' "
                "AND t.result_id IS NULL AND t.run_status_job_id IS NULL"
            ),
            {
                "tenant": str(tenant_id),
                "owner": str(owner_user_id),
                "ref": conversation_ref,
                "turn": turn_ref,
                "job": str(job_id),
            },
        )
        if result.rowcount != 1:
            raise RepositoryError("DIFY_RESULT_BINDING_FAILED", "Dify run-status binding failed.")
        return await self.get_for_context(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            conversation_ref=conversation_ref,
            turn_ref=turn_ref,
        )

    async def get_for_context(
        self, *, tenant_id: UUID, owner_user_id: UUID, conversation_ref: str, turn_ref: str
    ) -> DifyTurnRecord:
        row = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,BIN_TO_UUID(owner_user_id,1) owner_user_id,BIN_TO_UUID(permission_scope_id,1) permission_scope_id,BIN_TO_UUID(conversation_id,1) conversation_id,BIN_TO_UUID(user_message_id,1) user_message_id,BIN_TO_UUID(assistant_message_id,1) assistant_message_id,turn_ref,conversation_ref,classification,status,source_capability,query_intent,BIN_TO_UUID(result_id,1) result_id,BIN_TO_UUID(run_status_job_id,1) run_status_job_id,provider_conversation_id,provider_message_id,provider_task_id FROM imaging_ai_dify_orchestration_turns WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1) AND conversation_ref=:ref AND turn_ref=:turn"
                    ),
                    {
                        "tenant": str(tenant_id),
                        "owner": str(owner_user_id),
                        "ref": conversation_ref,
                        "turn": turn_ref,
                    },
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise EntityNotFoundError
        values = cast(dict[str, Any], dict(row))
        return DifyTurnRecord(
            id=UUID(values["id"]),
            tenant_id=UUID(values["tenant_id"]),
            owner_user_id=UUID(values["owner_user_id"]),
            permission_scope_id=UUID(values["permission_scope_id"]),
            conversation_id=UUID(values["conversation_id"]),
            user_message_id=UUID(values["user_message_id"]),
            assistant_message_id=UUID(values["assistant_message_id"]),
            turn_ref=cast(str, values["turn_ref"]),
            conversation_ref=cast(str, values["conversation_ref"]),
            classification=cast(str, values["classification"]),
            status=cast(str, values["status"]),
            source_capability=cast(str | None, values["source_capability"]),
            query_intent=cast(str | None, values["query_intent"]),
            result_id=UUID(values["result_id"]) if values["result_id"] is not None else None,
            run_status_job_id=(
                UUID(values["run_status_job_id"])
                if values["run_status_job_id"] is not None
                else None
            ),
            provider_conversation_id=cast(str | None, values["provider_conversation_id"]),
            provider_message_id=cast(str | None, values["provider_message_id"]),
            provider_task_id=cast(str | None, values["provider_task_id"]),
        )

    async def complete(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
        provider_conversation_id: str,
        provider_message_id: str,
        provider_task_id: str,
    ) -> None:
        row = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(id,1) id,conversation_ref FROM imaging_ai_dify_orchestration_turns "
                        "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1) "
                        "AND conversation_id=UUID_TO_BIN(:conversation,1) AND turn_ref=:turn "
                        "AND status='dispatching' FOR UPDATE"
                    ),
                    {
                        "tenant": str(tenant_id),
                        "owner": str(owner_user_id),
                        "conversation": str(conversation_id),
                        "turn": turn_ref,
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise RepositoryError("DIFY_TURN_WRITE_FAILED", "Dify turn cannot complete.")
        await self._connection.execute(
            text(
                "INSERT INTO imaging_ai_dify_provider_guards(tenant_id,provider_conversation_id,"
                "owner_user_id,conversation_id,conversation_ref) VALUES(UUID_TO_BIN(:tenant,1),:provider,"
                "UUID_TO_BIN(:owner,1),UUID_TO_BIN(:conversation,1),:ref) "
                "ON DUPLICATE KEY UPDATE provider_conversation_id=provider_conversation_id"
            ),
            {
                "tenant": str(tenant_id),
                "provider": provider_conversation_id,
                "owner": str(owner_user_id),
                "conversation": str(conversation_id),
                "ref": row["conversation_ref"],
            },
        )
        guard = await self._connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_dify_provider_guards WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                "AND provider_conversation_id=:provider AND owner_user_id=UUID_TO_BIN(:owner,1) "
                "AND conversation_id=UUID_TO_BIN(:conversation,1) AND conversation_ref=:ref FOR UPDATE"
            ),
            {
                "tenant": str(tenant_id),
                "provider": provider_conversation_id,
                "owner": str(owner_user_id),
                "conversation": str(conversation_id),
                "ref": row["conversation_ref"],
            },
        )
        if guard is None:
            raise RepositoryError(
                "DIFY_TURN_WRITE_FAILED", "Provider conversation binding conflicts."
            )
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_dify_orchestration_turns SET status='completed',"
                "provider_conversation_id=:provider_conversation,provider_message_id=:provider_message,"
                "provider_task_id=:provider_task,updated_at=UTC_TIMESTAMP(6) WHERE id=UUID_TO_BIN(:id,1) "
                "AND status='dispatching'"
            ),
            {
                "id": row["id"],
                "provider_conversation": provider_conversation_id,
                "provider_message": provider_message_id,
                "provider_task": provider_task_id,
            },
        )
        if result.rowcount != 1:
            raise RepositoryError("DIFY_TURN_WRITE_FAILED", "Dify turn cannot complete.")

    async def validate_result_binding(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
        source_capability: str,
        query_intent: str,
        result_id: UUID,
    ) -> bool:
        return await self._binding_exists(
            "source_capability=:capability AND query_intent=:intent "
            "AND result_id=UUID_TO_BIN(:result,1)",
            {
                "tenant": str(tenant_id),
                "owner": str(owner_user_id),
                "conversation": str(conversation_id),
                "turn": turn_ref,
                "capability": source_capability,
                "intent": query_intent,
                "result": str(result_id),
            },
        )

    async def validate_run_status_binding(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
        job_id: UUID,
    ) -> bool:
        return await self._binding_exists(
            "source_capability='context_read' AND query_intent='run_status' "
            "AND run_status_job_id=UUID_TO_BIN(:job,1)",
            {
                "tenant": str(tenant_id),
                "owner": str(owner_user_id),
                "conversation": str(conversation_id),
                "turn": turn_ref,
                "job": str(job_id),
            },
        )

    async def fail(
        self, *, tenant_id: UUID, owner_user_id: UUID, conversation_id: UUID, turn_ref: str
    ) -> bool:
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_dify_orchestration_turns SET status='failed',updated_at=UTC_TIMESTAMP(6) "
                "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1) "
                "AND conversation_id=UUID_TO_BIN(:conversation,1) AND turn_ref=:turn "
                "AND status IN ('pending','dispatching')"
            ),
            {
                "tenant": str(tenant_id),
                "owner": str(owner_user_id),
                "conversation": str(conversation_id),
                "turn": turn_ref,
            },
        )
        return result.rowcount == 1

    async def _binding_exists(self, predicate: str, parameters: dict[str, object]) -> bool:
        try:
            value = await self._connection.scalar(
                text(
                    "SELECT 1 FROM imaging_ai_dify_orchestration_turns "
                    "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1) "
                    "AND conversation_id=UUID_TO_BIN(:conversation,1) AND turn_ref=:turn "
                    "AND status='dispatching' AND " + predicate + " LIMIT 1"
                ),
                parameters,
            )
        except SQLAlchemyError as error:
            raise RepositoryError(
                "DIFY_RESULT_BINDING_FAILED", "Dify result binding failed."
            ) from error
        return value is not None

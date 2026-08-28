"""Controlled Dify-turn writers for the MySQL Phase 3 PoC."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class MySQLDifyTurnRepository:
    """Calls the EXECUTE-only Dify state-machine procedures."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        tenant_id: UUID,
        turn_id: UUID,
        owner_id: UUID,
        scope_id: UUID,
        classification: str,
        conversation_id: UUID,
        user_message_id: UUID,
        assistant_message_id: UUID,
        turn_ref: str,
        conversation_ref: str,
    ) -> None:
        await self._call(
            "imaging_ai_phase3_dify_create",
            tenant_id.bytes,
            turn_id.bytes,
            owner_id.bytes,
            scope_id.bytes,
            classification,
            conversation_id.bytes,
            user_message_id.bytes,
            assistant_message_id.bytes,
            turn_ref,
            conversation_ref,
        )

    async def dispatch(self, tenant_id: UUID, turn_id: UUID) -> None:
        await self._call("imaging_ai_phase3_dify_dispatch", tenant_id.bytes, turn_id.bytes)

    async def complete(
        self,
        *,
        tenant_id: UUID,
        turn_id: UUID,
        provider_conversation_id: str,
        provider_message_id: str,
        provider_task_id: str,
        source_capability: str,
        query_intent: str,
        result_id: UUID | None = None,
        run_status_job_id: UUID | None = None,
    ) -> None:
        await self._call(
            "imaging_ai_phase3_dify_complete",
            tenant_id.bytes,
            turn_id.bytes,
            provider_conversation_id,
            provider_message_id,
            provider_task_id,
            source_capability,
            query_intent,
            None if result_id is None else result_id.bytes,
            None if run_status_job_id is None else run_status_job_id.bytes,
        )

    async def fail(self, tenant_id: UUID, turn_id: UUID) -> None:
        await self._call("imaging_ai_phase3_dify_fail", tenant_id.bytes, turn_id.bytes)

    async def _call(self, procedure: str, *values: object) -> None:
        await self._session.execute(
            text(f"CALL {procedure}({', '.join(f':v{i}' for i in range(len(values)))})"),
            {f"v{i}": value for i, value in enumerate(values)},
        )

"""Append-only scoring fact bundle for the MySQL Phase 3 PoC."""

from __future__ import annotations

import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class MySQLScoringFactRepository:
    """Calls the only runtime-authorized scoring writer."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append_bundle(
        self,
        *,
        tenant_id: UUID,
        scope_id: UUID,
        classification: str,
        source_id: UUID,
        rule_id: UUID,
        measurement_id: UUID,
        result_id: UUID,
        evidence_id: UUID,
        source_key: str,
        rule_key: str,
        measurement_key: str,
        idempotency_key: str,
        source_json: dict[str, object],
        rule_json: dict[str, object],
        measurement_json: dict[str, object],
        result_json: dict[str, object],
        supersedes_result_id: UUID | None = None,
    ) -> None:
        values = (
            tenant_id.bytes,
            scope_id.bytes,
            classification,
            source_id.bytes,
            rule_id.bytes,
            measurement_id.bytes,
            result_id.bytes,
            evidence_id.bytes,
            source_key,
            rule_key,
            measurement_key,
            idempotency_key,
            json.dumps(source_json),
            json.dumps(rule_json),
            json.dumps(measurement_json),
            json.dumps(result_json),
            None if supersedes_result_id is None else supersedes_result_id.bytes,
        )
        placeholders = ", ".join(f":v{index}" for index in range(len(values)))
        await self._session.execute(
            text(f"CALL imaging_ai_phase3_scoring_append_bundle({placeholders})"),
            {f"v{index}": value for index, value in enumerate(values)},
        )

"""Controlled MySQL write path for scope/classification invariants.

The procedures are the security boundary: the runtime account receives EXECUTE
and SELECT but no direct DML on these tables.  Callers must wrap one operation
in their own short database transaction; no external side effect belongs in it.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from imaging_domain.persistence import RepositoryError

_RETRYABLE_MYSQL_CODES = frozenset({1205, 1213})
_MAX_ATTEMPTS = 3


def _db_time(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise RepositoryError("INVALID_SCOPE_INPUT", "timestamp must include a timezone.")
    return value.astimezone(UTC).replace(tzinfo=None)


def _mysql_code(error: OperationalError) -> int | None:
    original = getattr(error, "orig", None)
    args = getattr(original, "args", ())
    return args[0] if args and isinstance(args[0], int) else None


async def retry_safe_mysql_transaction[T](operation: Callable[[], Awaitable[T]]) -> T:
    """Retry only a known-idempotent, pure database transaction at most twice."""
    for attempt in range(_MAX_ATTEMPTS):
        try:
            return await operation()
        except OperationalError as error:
            if _mysql_code(error) not in _RETRYABLE_MYSQL_CODES or attempt == _MAX_ATTEMPTS - 1:
                raise
            # Bounded exponential backoff with jitter; caller owns its deadline.
            await asyncio.sleep((0.025 * (3**attempt)) + random.uniform(0, 0.050 * (3**attempt)))
    raise AssertionError("retry loop must return or raise")


class MySQLScopeClassificationRepository:
    """Procedure-only writer for the Phase 3C scope/classification tables."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_scope(
        self,
        *,
        tenant_id: UUID,
        scope_id: UUID,
        classification_clearance: str,
        status: str,
        valid_from: datetime,
        valid_to: datetime | None,
    ) -> None:
        await self._call(
            "imaging_ai_phase3_scope_upsert",
            tenant_id.bytes,
            scope_id.bytes,
            classification_clearance,
            status,
            _db_time(valid_from),
            None if valid_to is None else _db_time(valid_to),
        )

    async def upsert_conversation(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        permission_scope_id: UUID,
        classification: str,
    ) -> None:
        await self._call(
            "imaging_ai_phase3_scope_conversation_upsert",
            tenant_id.bytes,
            conversation_id.bytes,
            permission_scope_id.bytes,
            classification,
        )

    async def upsert_message(
        self,
        *,
        tenant_id: UUID,
        message_id: UUID,
        conversation_id: UUID,
        permission_scope_id: UUID,
        classification: str,
    ) -> None:
        await self._call(
            "imaging_ai_phase3_scope_message_upsert",
            tenant_id.bytes,
            message_id.bytes,
            conversation_id.bytes,
            permission_scope_id.bytes,
            classification,
        )

    async def _call(self, procedure: str, *values: object) -> None:
        placeholders = ", ".join(f":value_{index}" for index in range(len(values)))
        await self._session.execute(
            text(f"CALL {procedure}({placeholders})"),
            {f"value_{index}": value for index, value in enumerate(values)},
        )

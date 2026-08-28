"""Formal transaction boundary for the MySQL runtime path.

This deliberately uses one connection/transaction for Feishu ingress, formal
conversation/message, command job and public-event outbox writes.
"""

from __future__ import annotations

from collections.abc import Callable
from types import TracebackType
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction

from mysql_runtime.core_repositories import (
    MySQLRuntimeConversationRepository,
    MySQLRuntimeFormalJobRepository,
    MySQLRuntimeOutboxWriter,
    MySQLRuntimePrincipalRepository,
)
from mysql_runtime.dify_turn_repository import MySQLRuntimeDifyTurnRepository
from mysql_runtime.feishu_repository import (
    MySQLRuntimeFeishuIngressRepository,
    MySQLRuntimeFeishuOutboundRepository,
)
from mysql_runtime.scoring_repository import MySQLRuntimeScoringRepository


class MySQLRuntimeFormalUnitOfWork:
    """Single-transaction UoW used by the MySQL Feishu inbound route."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._connection: AsyncConnection | None = None
        self._transaction: AsyncTransaction | None = None
        self.conversations: MySQLRuntimeConversationRepository
        self.principals: MySQLRuntimePrincipalRepository
        self.jobs: MySQLRuntimeFormalJobRepository
        self.feishu: MySQLRuntimeFeishuIngressRepository
        self.feishu_outbound: MySQLRuntimeFeishuOutboundRepository
        self.dify_turns: MySQLRuntimeDifyTurnRepository
        self.scoring: MySQLRuntimeScoringRepository
        self._outbox: MySQLRuntimeOutboxWriter

    async def __aenter__(self) -> MySQLRuntimeFormalUnitOfWork:
        self._connection = await self._engine.connect()
        self._transaction = await self._connection.begin()
        self.conversations = MySQLRuntimeConversationRepository(self._connection)
        self.principals = MySQLRuntimePrincipalRepository(self._connection)
        self.jobs = MySQLRuntimeFormalJobRepository(self._connection)
        self.feishu = MySQLRuntimeFeishuIngressRepository(self._connection)
        self.feishu_outbound = MySQLRuntimeFeishuOutboundRepository(self._connection)
        self.dify_turns = MySQLRuntimeDifyTurnRepository(self._connection)
        self.scoring = MySQLRuntimeScoringRepository(self._connection)
        self._outbox = MySQLRuntimeOutboxWriter(self._connection)
        return self

    async def add_outbox_event(
        self,
        *,
        event_id: UUID,
        tenant_id: UUID,
        aggregate_type: str,
        aggregate_id: UUID,
        event_type: str,
        payload: dict[str, object],
    ) -> UUID:
        return await self._outbox.append(
            event_id=event_id,
            tenant_id=tenant_id,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event_type,
            payload=payload,
        )

    async def commit(self) -> None:
        if self._transaction is None:
            raise RuntimeError("unit of work is not active")
        await self._transaction.commit()

    async def rollback(self) -> None:
        if self._transaction is not None and self._transaction.is_active:
            await self._transaction.rollback()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc, traceback
        try:
            await self.rollback()
        finally:
            if self._connection is not None:
                await self._connection.close()
            self._connection = None
            self._transaction = None


def create_mysql_runtime_formal_uow_factory(
    engine: AsyncEngine,
) -> Callable[[], MySQLRuntimeFormalUnitOfWork]:
    return lambda: MySQLRuntimeFormalUnitOfWork(engine)

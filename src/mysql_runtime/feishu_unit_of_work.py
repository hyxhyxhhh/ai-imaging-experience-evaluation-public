"""Transactional mysql_runtime factory for the deployed Feishu outbound worker."""

from __future__ import annotations

from collections.abc import Callable
from types import TracebackType
from typing import cast

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction

from imaging_domain.feishu_outbound_persistence import FeishuOutboundUnitOfWork
from mysql_runtime.feishu_repository import (
    MySQLRuntimeFeishuOutboundRepository,
    MySQLRuntimePublicEventRepository,
)


class MySQLRuntimeFeishuOutboundUnitOfWork:
    """One MySQL transaction shared by replay reads and delivery procedures."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._connection: AsyncConnection | None = None
        self._transaction: AsyncTransaction | None = None
        self.events: MySQLRuntimePublicEventRepository
        self.feishu_outbound: MySQLRuntimeFeishuOutboundRepository

    async def __aenter__(self) -> MySQLRuntimeFeishuOutboundUnitOfWork:
        self._connection = await self._engine.connect()
        self._transaction = await self._connection.begin()
        self.events = MySQLRuntimePublicEventRepository(self._connection)
        self.feishu_outbound = MySQLRuntimeFeishuOutboundRepository(self._connection)
        return self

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
            if self._transaction is not None and self._transaction.is_active:
                await self._transaction.rollback()
        finally:
            if self._connection is not None:
                await self._connection.close()
            self._connection = None
            self._transaction = None


def create_mysql_runtime_feishu_outbound_uow_factory(
    engine: AsyncEngine,
) -> Callable[[], FeishuOutboundUnitOfWork]:
    """Return the factory shape consumed by projector and dispatcher services."""

    return cast(
        Callable[[], FeishuOutboundUnitOfWork],
        lambda: MySQLRuntimeFeishuOutboundUnitOfWork(engine),
    )

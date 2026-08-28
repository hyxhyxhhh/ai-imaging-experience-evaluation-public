from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from imaging_domain.persistence import RepositoryError
from mysql_poc.session import create_mysql_poc_engine, create_mysql_poc_session_factory
from mysql_poc.user_role_timeline import MySQLUserRoleTimelineRepository, UserRoleTimelineRecord


@pytest.fixture
async def sessions() -> async_sessionmaker[AsyncSession]:
    url = os.environ["MYSQL_POC_RUNTIME_URL"]
    engine = create_mysql_poc_engine(url)
    try:
        yield create_mysql_poc_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def clean(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions.begin() as session:
        await session.execute(text("DELETE FROM imaging_ai_phase3_user_roles"))
        await session.execute(text("DELETE FROM imaging_ai_phase3_user_role_timeline_guards"))


def record(
    start: datetime, end: datetime | None, *, status: str = "active", record_id=None
) -> UserRoleTimelineRecord:
    shared = uuid4()
    return UserRoleTimelineRecord(
        record_id or uuid4(), shared, uuid4(), uuid4(), uuid4(), start, end, status
    )


async def test_overlap_adjacency_open_and_revoked(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    base = record(now, now + timedelta(hours=2))
    async with sessions.begin() as session:
        await MySQLUserRoleTimelineRepository(session).save(record=base)

    def same(start, end, *, status: str = "active"):
        return UserRoleTimelineRecord(
            uuid4(),
            base.tenant_id,
            base.user_id,
            base.role_id,
            base.permission_scope_id,
            start,
            end,
            status,
        )

    for candidate in (
        same(now + timedelta(minutes=30), now + timedelta(hours=1)),
        same(now - timedelta(hours=1), now + timedelta(minutes=1)),
    ):
        async with sessions.begin() as session:
            with pytest.raises(RepositoryError, match="overlaps"):
                await MySQLUserRoleTimelineRepository(session).save(record=candidate)
    async with sessions.begin() as session:
        await MySQLUserRoleTimelineRepository(session).save(
            record=same(now + timedelta(hours=2), None)
        )
    async with sessions.begin() as session:
        await MySQLUserRoleTimelineRepository(session).save(
            record=same(now + timedelta(hours=1), now + timedelta(hours=3), status="revoked")
        )


async def test_concurrent_first_write_and_rollback(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    base = record(now, now + timedelta(hours=1))

    def clone():
        return UserRoleTimelineRecord(
            uuid4(),
            base.tenant_id,
            base.user_id,
            base.role_id,
            base.permission_scope_id,
            base.valid_from,
            base.valid_to,
            "active",
        )

    async def save(item):
        async with sessions.begin() as session:
            try:
                await MySQLUserRoleTimelineRepository(session).save(record=item)
                return True
            except RepositoryError:
                return False

    assert sum(await asyncio.gather(save(clone()), save(clone()))) == 1
    async with sessions() as session:
        async with session.begin():
            await MySQLUserRoleTimelineRepository(session).save(
                record=record(now + timedelta(days=2), None)
            )
            await session.rollback()
        assert await session.scalar(text("SELECT COUNT(*) FROM imaging_ai_phase3_user_roles")) == 1


async def test_concurrent_update_serializes_on_one_guard_and_uses_read_committed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    first = record(now, now + timedelta(hours=1))
    second = UserRoleTimelineRecord(
        uuid4(),
        first.tenant_id,
        first.user_id,
        first.role_id,
        first.permission_scope_id,
        now + timedelta(hours=1),
        now + timedelta(hours=2),
        "active",
    )
    async with sessions.begin() as session:
        repository = MySQLUserRoleTimelineRepository(session)
        await repository.save(record=first)
        await repository.save(record=second)

    async def save(item: UserRoleTimelineRecord) -> bool:
        async with sessions.begin() as session:
            try:
                await MySQLUserRoleTimelineRepository(session).save(record=item)
                return True
            except RepositoryError:
                return False

    moved = UserRoleTimelineRecord(
        second.id,
        second.tenant_id,
        second.user_id,
        second.role_id,
        second.permission_scope_id,
        now + timedelta(minutes=30),
        now + timedelta(hours=2),
        "active",
    )
    unchanged = UserRoleTimelineRecord(
        first.id,
        first.tenant_id,
        first.user_id,
        first.role_id,
        first.permission_scope_id,
        first.valid_from,
        first.valid_to,
        "active",
    )
    assert await asyncio.gather(save(moved), save(unchanged)) == [False, True]
    async with sessions() as session:
        assert await session.scalar(text("SELECT @@transaction_isolation")) == "READ-COMMITTED"

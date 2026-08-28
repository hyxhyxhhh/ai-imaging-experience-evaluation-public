"""Real MySQL 8.0 regressions for the Phase 3A guard/lease/fencing primitive."""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mysql_poc.guard_lease import MySQLGuardLeaseRepository
from mysql_poc.session import create_mysql_poc_engine, create_mysql_poc_session_factory


@pytest.fixture
async def guard_sessions() -> async_sessionmaker[AsyncSession]:
    url = os.environ.get("MYSQL_POC_RUNTIME_URL", "")
    if not url:
        pytest.skip("MySQL 8.0 PoC profile is not enabled")
    engine = create_mysql_poc_engine(url)
    try:
        yield create_mysql_poc_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def clean_guard_leases(guard_sessions: async_sessionmaker[AsyncSession]) -> None:
    async with guard_sessions.begin() as session:
        await session.execute(text("DELETE FROM imaging_ai_phase3_guard_leases"))


async def test_guard_lease_uses_database_utc_and_read_committed(
    guard_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with guard_sessions.begin() as session:
        repository = MySQLGuardLeaseRepository(session)
        lease = await repository.acquire(
            namespace="advisor-worker",
            business_key="singleton",
            owner="worker-a",
            lease_duration=timedelta(seconds=5),
        )
        isolation = await session.scalar(text("SELECT @@transaction_isolation"))
        timezone = await session.scalar(text("SELECT @@session.time_zone"))
    assert lease is not None
    assert lease.fencing_token == 1
    assert lease.expires_at.tzinfo is not None
    assert isolation == "READ-COMMITTED"
    assert timezone == "+00:00"


async def test_same_key_has_one_owner_and_different_keys_do_not_block(
    guard_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async def acquire(owner: str, key: str):
        async with guard_sessions.begin() as session:
            return await MySQLGuardLeaseRepository(session).acquire(
                namespace="provider-conversation",
                business_key=key,
                owner=owner,
                lease_duration=timedelta(seconds=5),
            )

    first, second = await asyncio.gather(acquire("worker-a", "same"), acquire("worker-b", "same"))
    assert sum(item is not None for item in (first, second)) == 1
    other_a, other_b = await asyncio.gather(acquire("worker-a", "one"), acquire("worker-b", "two"))
    assert other_a is not None
    assert other_b is not None


async def test_renew_release_and_expired_takeover_fence_old_worker(
    guard_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with guard_sessions.begin() as session:
        repository = MySQLGuardLeaseRepository(session)
        old_lease = await repository.acquire(
            namespace="feishu-bootstrap",
            business_key="public-s1",
            owner="worker-old",
            lease_duration=timedelta(milliseconds=30),
        )
    assert old_lease is not None
    await asyncio.sleep(0.08)  # Simulates a crashed/disconnected worker that cannot release.
    async with guard_sessions.begin() as session:
        repository = MySQLGuardLeaseRepository(session)
        new_lease = await repository.acquire(
            namespace="feishu-bootstrap",
            business_key="public-s1",
            owner="worker-new",
            lease_duration=timedelta(seconds=5),
        )
        assert new_lease is not None
        assert new_lease.fencing_token == old_lease.fencing_token + 1
        assert await repository.fenced_touch(lease=old_lease) is False
        assert await repository.renew(lease=old_lease, lease_duration=timedelta(seconds=5)) is None
        assert await repository.release(lease=old_lease) is False
        assert await repository.fenced_touch(lease=new_lease) is True
        renewed = await repository.renew(lease=new_lease, lease_duration=timedelta(seconds=5))
        assert renewed is not None
        assert renewed.fencing_token == new_lease.fencing_token
        assert await repository.release(lease=renewed) is True


async def test_released_lease_is_reacquired_with_a_new_fencing_token(
    guard_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with guard_sessions.begin() as session:
        repository = MySQLGuardLeaseRepository(session)
        first = await repository.acquire(
            namespace="dify-binding",
            business_key="tenant:provider-conversation",
            owner="worker-a",
            lease_duration=timedelta(seconds=5),
        )
        assert first is not None
        assert await repository.release(lease=first) is True
        second = await repository.acquire(
            namespace="dify-binding",
            business_key="tenant:provider-conversation",
            owner="worker-b",
            lease_duration=timedelta(seconds=5),
        )
    assert second is not None
    assert second.fencing_token == first.fencing_token + 1

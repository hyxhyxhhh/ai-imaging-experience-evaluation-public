"""Real MySQL 8.0 proof tests; skipped unless the isolated opt-in URL is supplied."""

from __future__ import annotations

import asyncio
import os
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from mysql_poc.models import PocJob, PocRecord, PocUpsert


@pytest.fixture
async def session_factory() -> async_sessionmaker[AsyncSession]:
    url = os.environ.get("MYSQL_POC_RUNTIME_URL", "")
    if not url:
        pytest.skip("MySQL 8.0 PoC profile is not enabled")
    parsed = urlsplit(url)
    if parsed.scheme != "mysql+aiomysql" or parsed.hostname != "127.0.0.1" or parsed.port != 33307:
        pytest.fail("refusing a MySQL PoC URL outside the isolated localhost instance")
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
        connect_args={"init_command": "SET time_zone = '+00:00'"},
    )
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def clean_poc_tables(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory.begin() as session:
        await session.execute(text("DELETE FROM imaging_ai_poc_records"))
        await session.execute(text("DELETE FROM imaging_ai_poc_jobs"))
        await session.execute(text("DELETE FROM imaging_ai_poc_upserts"))


async def test_async_driver_uuid_json_and_json_constraint(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    record_id = uuid4()
    async with session_factory.begin() as session:
        session.add(PocRecord(id=record_id, payload={"kind": "poc", "count": 1}))
    async with session_factory() as session:
        row = await session.get(PocRecord, record_id)
    assert row is not None
    assert row.id == record_id
    assert row.payload == {"kind": "poc", "count": 1}
    async with session_factory() as session:
        with pytest.raises(SQLAlchemyError):
            await session.execute(
                text(
                    "INSERT INTO imaging_ai_poc_records (id, payload) "
                    "VALUES (:id, CAST('[1]' AS JSON))"
                ),
                {"id": uuid4().bytes},
            )
        await session.rollback()


async def test_skip_locked_claims_distinct_jobs(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory.begin() as session:
        session.add_all([PocJob(priority=5), PocJob(priority=5)])
    first = session_factory()
    second = session_factory()
    try:
        await first.begin()
        first_id = await first.scalar(
            select(PocJob.id)
            .where(PocJob.status == "queued")
            .order_by(PocJob.priority.desc(), PocJob.created_at, PocJob.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        await second.begin()
        second_id = await second.scalar(
            select(PocJob.id)
            .where(PocJob.status == "queued")
            .order_by(PocJob.priority.desc(), PocJob.created_at, PocJob.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        assert first_id is not None and second_id is not None and first_id != second_id
        await first.execute(update(PocJob).where(PocJob.id == first_id).values(status="running"))
        await second.execute(update(PocJob).where(PocJob.id == second_id).values(status="running"))
        await first.commit()
        await second.commit()
    finally:
        await asyncio.gather(first.close(), second.close())


async def test_mysql_upsert_returning_replacement_and_database_utc(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    statement = mysql_insert(PocUpsert).values(key="stable-key", value=1)
    statement = statement.on_duplicate_key_update(value=PocUpsert.value + 1)
    async with session_factory.begin() as session:
        await session.execute(statement)
        await session.execute(statement)
    async with session_factory.begin() as session:
        # MySQL 8.0 does not provide PostgreSQL UPDATE ... RETURNING.  Fetch
        # the authority row in the same transaction after the atomic DML.
        value = await session.scalar(select(PocUpsert.value).where(PocUpsert.key == "stable-key"))
        assert value == 2
        await session.execute(text("SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED"))
        clock, time_zone, isolation = (
            await session.execute(
                text("SELECT UTC_TIMESTAMP(6), @@session.time_zone, @@transaction_isolation")
            )
        ).one()
    assert (
        clock.tzinfo is None
    )  # MySQL DATETIME has no timezone metadata; application normalizes UTC.
    assert time_zone == "+00:00"
    assert isolation == "READ-COMMITTED"


async def test_runtime_account_has_dml_but_not_schema_ddl(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        with pytest.raises(SQLAlchemyError):
            await session.execute(text("CREATE TABLE runtime_must_not_create (id INT PRIMARY KEY)"))
        await session.rollback()

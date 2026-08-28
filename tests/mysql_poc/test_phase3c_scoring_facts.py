from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mysql_poc.scope_classification import MySQLScopeClassificationRepository
from mysql_poc.scoring_facts import MySQLScoringFactRepository
from mysql_poc.session import create_mysql_poc_engine, create_mysql_poc_session_factory


@pytest.fixture
async def runtime() -> async_sessionmaker[AsyncSession]:
    engine = create_mysql_poc_engine(os.environ["MYSQL_POC_RUNTIME_URL"])
    try:
        yield create_mysql_poc_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture
async def migrator() -> async_sessionmaker[AsyncSession]:
    engine = create_mysql_poc_engine(os.environ["MYSQL_POC_MIGRATION_URL"])
    try:
        yield create_mysql_poc_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def clean(migrator: async_sessionmaker[AsyncSession]) -> None:
    async with migrator.begin() as session:
        await session.execute(text("SET @imaging_ai_scoring_write = 1"))
        await session.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for table in (
            "imaging_ai_phase3_scoring_evidence",
            "imaging_ai_phase3_scoring_results",
            "imaging_ai_phase3_scoring_measurements",
            "imaging_ai_phase3_scoring_rules",
            "imaging_ai_phase3_scoring_sources",
        ):
            await session.execute(text(f"DELETE FROM {table}"))
        await session.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        await session.execute(text("SET @imaging_ai_scoring_write = NULL"))


async def _scope(
    runtime: async_sessionmaker[AsyncSession], tenant: UUID, scope: UUID, clearance: str = "S4"
) -> None:
    async with runtime.begin() as session:
        await MySQLScopeClassificationRepository(session).upsert_scope(
            tenant_id=tenant,
            scope_id=scope,
            classification_clearance=clearance,
            status="active",
            valid_from=datetime.now(UTC) - timedelta(minutes=1),
            valid_to=None,
        )


def _ids() -> tuple[UUID, UUID, UUID, UUID, UUID]:
    return uuid4(), uuid4(), uuid4(), uuid4(), uuid4()


async def _append(
    runtime: async_sessionmaker[AsyncSession],
    tenant: UUID,
    scope: UUID,
    classification: str = "S1",
    *,
    ids: tuple[UUID, UUID, UUID, UUID, UUID] | None = None,
    key: str = "fact",
) -> tuple[UUID, UUID, UUID, UUID, UUID]:
    selected = ids or _ids()
    async with runtime.begin() as session:
        await MySQLScoringFactRepository(session).append_bundle(
            tenant_id=tenant,
            scope_id=scope,
            classification=classification,
            source_id=selected[0],
            rule_id=selected[1],
            measurement_id=selected[2],
            result_id=selected[3],
            evidence_id=selected[4],
            source_key=f"source:{key}",
            rule_key=f"rule:{key}",
            measurement_key=f"measurement:{key}",
            idempotency_key=f"result:{key}",
            source_json={"sha256": "A" * 64},
            rule_json={"rule": "approved"},
            measurement_json={"maximumDroppedFrames": 0},
            result_json={"score": 100},
        )
    return selected


async def test_append_only_bundle_and_correction(runtime: async_sessionmaker[AsyncSession]) -> None:
    tenant, scope = uuid4(), uuid4()
    await _scope(runtime, tenant, scope)
    first = await _append(runtime, tenant, scope)
    correction = _ids()
    async with runtime.begin() as session:
        await MySQLScoringFactRepository(session).append_bundle(
            tenant_id=tenant,
            scope_id=scope,
            classification="S1",
            source_id=correction[0],
            rule_id=correction[1],
            measurement_id=correction[2],
            result_id=correction[3],
            evidence_id=correction[4],
            source_key="source:correction",
            rule_key="rule:correction",
            measurement_key="measurement:correction",
            idempotency_key="result:correction",
            source_json={"sha256": "B" * 64},
            rule_json={"rule": "corrected"},
            measurement_json={"maximumDroppedFrames": 1},
            result_json={"score": 90},
            supersedes_result_id=first[3],
        )
    async with runtime() as session:
        assert (
            await session.scalar(text("SELECT COUNT(*) FROM imaging_ai_phase3_scoring_results"))
            == 2
        )


async def test_update_delete_direct_dml_and_duplicate_are_rejected(
    runtime: async_sessionmaker[AsyncSession], migrator: async_sessionmaker[AsyncSession]
) -> None:
    tenant, scope = uuid4(), uuid4()
    await _scope(runtime, tenant, scope)
    ids = await _append(runtime, tenant, scope)
    tables = (
        "imaging_ai_phase3_scoring_sources",
        "imaging_ai_phase3_scoring_rules",
        "imaging_ai_phase3_scoring_measurements",
        "imaging_ai_phase3_scoring_results",
        "imaging_ai_phase3_scoring_evidence",
    )
    async with runtime() as session:
        for table in tables:
            for statement in (
                text(f"UPDATE {table} SET tenant_id = tenant_id"),
                text(f"DELETE FROM {table}"),
            ):
                with pytest.raises(OperationalError):
                    await session.execute(statement)
                await session.rollback()
    async with migrator() as session:
        for table in tables:
            with pytest.raises(OperationalError):
                await session.execute(text(f"DELETE FROM {table}"))
            await session.rollback()
    with pytest.raises(IntegrityError):
        await _append(runtime, tenant, scope, ids=ids)


async def test_invalid_scope_and_rollback_leave_no_scoring_fact(
    runtime: async_sessionmaker[AsyncSession],
) -> None:
    tenant, low_scope = uuid4(), uuid4()
    await _scope(runtime, tenant, low_scope, "S1")
    with pytest.raises(OperationalError, match="exceeds active scope"):
        await _append(runtime, tenant, low_scope, "S2")
    active_scope = uuid4()
    await _scope(runtime, tenant, active_scope)
    async with runtime() as session:
        await session.begin()
        await MySQLScoringFactRepository(session).append_bundle(
            tenant_id=tenant,
            scope_id=active_scope,
            classification="S1",
            source_id=uuid4(),
            rule_id=uuid4(),
            measurement_id=uuid4(),
            result_id=uuid4(),
            evidence_id=uuid4(),
            source_key="source:rollback",
            rule_key="rule:rollback",
            measurement_key="measurement:rollback",
            idempotency_key="result:rollback",
            source_json={"ok": True},
            rule_json={"ok": True},
            measurement_json={"ok": True},
            result_json={"ok": True},
        )
        await session.rollback()
    async with runtime() as session:
        assert (
            await session.scalar(text("SELECT COUNT(*) FROM imaging_ai_phase3_scoring_results"))
            == 0
        )

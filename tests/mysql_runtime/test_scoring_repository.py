# ruff: noqa: E501
"""Real local MySQL evidence for the formal scoring runtime adapter."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from imaging_domain.persistence import EntityNotFoundError, RepositoryError
from imaging_domain.scoring_source import verify_scoring_source
from mysql_runtime.scoring_repository import MySQLRuntimeScoringRepository
from mysql_runtime.session import create_mysql_runtime_engine

WORKBOOK = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "controlled_sources"
    / "feishu_exports"
    / "2026-07-30"
    / "05_test_cases_and_results"
    / "基础体验打分模型_测试用例_数据采集.xlsx"
)


async def _parents(connection, *, clearance: str = "S1") -> tuple[UUID, UUID, UUID]:
    tenant, user, scope = uuid4(), uuid4(), uuid4()
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_tenants(id,tenant_key,name) VALUES(UUID_TO_BIN(:id,1),:key,'scoring')"
        ),
        {"id": str(tenant), "key": f"scoring-{tenant.hex}"},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_users(id,tenant_id,user_key,display_name) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:key,'scorer')"
        ),
        {"id": str(user), "tenant": str(tenant), "key": f"scorer-{user.hex}"},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_scopes(id,tenant_id,name,classification_clearance,project_ids_json,scenario_ids_json,source_ids_json,document_ids_json,valid_from) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'scope',:clearance,JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),UTC_TIMESTAMP(6))"
        ),
        {"id": str(scope), "tenant": str(tenant), "clearance": clearance},
    )
    return tenant, user, scope


@pytest.fixture
async def engines():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        yield migration, runtime
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_runtime_repository_seeds_and_reads_append_only_scoring_facts(engines) -> None:
    migration, runtime = engines
    async with migration.begin() as connection:
        tenant, user, scope = await _parents(connection)
    source = verify_scoring_source(WORKBOOK)
    async with runtime.begin() as connection:
        repository = MySQLRuntimeScoringRepository(connection)
        await repository.seed_verified_source(
            tenant_id=tenant,
            permission_scope_id=scope,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        await repository.seed_verified_source(
            tenant_id=tenant,
            permission_scope_id=scope,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        with pytest.raises(RepositoryError, match="conflict"):
            await repository.seed_verified_source(
                tenant_id=tenant,
                permission_scope_id=scope,
                classification="S2",
                source=source,
                published_at=datetime(2026, 7, 30, tzinfo=UTC),
            )
        result = await repository.create_authoritative_result(
            tenant_id=tenant,
            owner_user_id=user,
            allowed_scope_ids=frozenset({scope}),
            query_kind="score",
            subjects=("CN5C",),
            generated_at=datetime(2026, 8, 6, tzinfo=UTC),
        )
        replay = await repository.create_authoritative_result(
            tenant_id=tenant,
            owner_user_id=user,
            allowed_scope_ids=frozenset({scope}),
            query_kind="score",
            subjects=("CN5C",),
            generated_at=datetime(2026, 8, 7, tzinfo=UTC),
        )
        assert replay == result
        loaded = await repository.get_result_for_owner(
            tenant_id=tenant,
            owner_user_id=user,
            result_id=UUID(result.result_id),
            allowed_scope_ids=frozenset({scope}),
        )
        assert loaded == result


@pytest.mark.asyncio
async def test_scoring_facts_rollback_and_invalid_scope_are_rejected(
    engines,
) -> None:
    migration, runtime = engines
    source = verify_scoring_source(WORKBOOK)
    async with migration.begin() as connection:
        tenant, _user, scope = await _parents(connection)
    async with runtime.connect() as connection:
        transaction = await connection.begin()
        repository = MySQLRuntimeScoringRepository(connection)
        await repository.seed_verified_source(
            tenant_id=tenant,
            permission_scope_id=scope,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        await transaction.rollback()
    async with runtime.connect() as connection:
        assert (
            await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_scoring_sources WHERE tenant_id=UUID_TO_BIN(:tenant,1)"
                ),
                {"tenant": str(tenant)},
            )
            == 0
        )
    async with migration.begin() as connection:
        bad_tenant, _bad_user, bad_scope = await _parents(connection)
    async with runtime.begin() as connection:
        with pytest.raises(RepositoryError):
            await MySQLRuntimeScoringRepository(connection).seed_verified_source(
                tenant_id=tenant,
                permission_scope_id=bad_scope,
                classification="S1",
                source=source,
                published_at=datetime(2026, 7, 30, tzinfo=UTC),
            )
        assert bad_tenant != tenant


@pytest.mark.asyncio
async def test_scoring_result_concurrent_idempotency_and_tenant_boundary(engines) -> None:
    migration, runtime = engines
    source = verify_scoring_source(WORKBOOK)
    async with migration.begin() as connection:
        tenant, user, scope = await _parents(connection)
        other, other_user, other_scope = await _parents(connection)
    async with runtime.begin() as connection:
        await MySQLRuntimeScoringRepository(connection).seed_verified_source(
            tenant_id=tenant,
            permission_scope_id=scope,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )

    async def create() -> str:
        async with runtime.begin() as connection:
            result = await MySQLRuntimeScoringRepository(connection).create_authoritative_result(
                tenant_id=tenant,
                owner_user_id=user,
                allowed_scope_ids=frozenset({scope}),
                query_kind="score",
                subjects=("CN5C",),
                generated_at=datetime(2026, 8, 6, tzinfo=UTC),
            )
            return result.result_id

    first, second = await asyncio.gather(create(), create())
    assert first == second
    async with runtime.begin() as connection:
        repository = MySQLRuntimeScoringRepository(connection)
        with pytest.raises(EntityNotFoundError):
            await repository.get_result_for_owner(
                tenant_id=other,
                owner_user_id=other_user,
                result_id=UUID(first),
                allowed_scope_ids=frozenset({other_scope}),
            )


@pytest.mark.asyncio
async def test_scoring_repository_exposes_append_only_fact_writes(engines) -> None:
    migration, runtime = engines
    source = verify_scoring_source(WORKBOOK)
    async with migration.begin() as connection:
        tenant, user, scope = await _parents(connection, clearance="S4")
    async with runtime.begin() as connection:
        repository = MySQLRuntimeScoringRepository(connection)
        await repository.seed_verified_source(
            tenant_id=tenant,
            permission_scope_id=scope,
            classification="S4",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        await repository.create_authoritative_result(
            tenant_id=tenant,
            owner_user_id=user,
            allowed_scope_ids=frozenset({scope}),
            query_kind="score",
            subjects=("CN5C",),
            generated_at=datetime(2026, 8, 6, tzinfo=UTC),
        )
    assert not hasattr(MySQLRuntimeScoringRepository, "update_source")
    assert not hasattr(MySQLRuntimeScoringRepository, "delete_result")

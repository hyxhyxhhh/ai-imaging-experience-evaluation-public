# ruff: noqa: E501
"""Non-skipped PostgreSQL/MySQL contract evidence for formal scoring facts."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from database.scoring_repository import SqlAlchemyScoringRepository
from database.session import create_session_factory
from imaging_domain.scoring_source import verify_scoring_source
from mysql_runtime.scoring_repository import MySQLRuntimeScoringRepository
from mysql_runtime.session import create_mysql_runtime_engine
from tests.database.helpers import seed_tenant

WORKBOOK = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "controlled_sources"
    / "feishu_exports"
    / "2026-07-30"
    / "05_test_cases_and_results"
    / "基础体验打分模型_测试用例_数据采集.xlsx"
)


@pytest.mark.postgres
async def test_formal_scoring_repository_contract_on_postgresql_and_mysql(database_engine) -> None:
    mysql_url = os.environ.get("MYSQL_RUNTIME_MIGRATION_URL", "")
    if not mysql_url:
        pytest.fail("MYSQL_RUNTIME_MIGRATION_URL is required")
    source = verify_scoring_source(WORKBOOK)
    pg_seed = await seed_tenant(database_engine, "mysql-runtime-scoring-contract")
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=pg_seed.tenant_id,
            permission_scope_id=pg_seed.scope_id,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        pg_result = await repository.create_authoritative_result(
            tenant_id=pg_seed.tenant_id,
            owner_user_id=pg_seed.user_id,
            allowed_scope_ids=frozenset({pg_seed.scope_id}),
            query_kind="score",
            subjects=("CN5C",),
            generated_at=datetime(2026, 8, 6, tzinfo=UTC),
        )
    mysql = create_mysql_runtime_engine(mysql_url)
    try:
        async with mysql.begin() as connection:
            tenant, user, scope = uuid4(), uuid4(), uuid4()
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_tenants(id,tenant_key,name) VALUES(UUID_TO_BIN(:id,1),:key,'contract')"
                ),
                {"id": str(tenant), "key": f"contract-{tenant.hex}"},
            )
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_users(id,tenant_id,user_key,display_name) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:key,'contract')"
                ),
                {"id": str(user), "tenant": str(tenant), "key": f"contract-{user.hex}"},
            )
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_scopes(id,tenant_id,name,classification_clearance,project_ids_json,scenario_ids_json,source_ids_json,document_ids_json,valid_from) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'contract','S1',JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),UTC_TIMESTAMP(6))"
                ),
                {"id": str(scope), "tenant": str(tenant)},
            )
            repository = MySQLRuntimeScoringRepository(connection)
            await repository.seed_verified_source(
                tenant_id=tenant,
                permission_scope_id=scope,
                classification="S1",
                source=source,
                published_at=datetime(2026, 7, 30, tzinfo=UTC),
            )
            mysql_result = await repository.create_authoritative_result(
                tenant_id=tenant,
                owner_user_id=user,
                allowed_scope_ids=frozenset({scope}),
                query_kind="score",
                subjects=("CN5C",),
                generated_at=datetime(2026, 8, 6, tzinfo=UTC),
            )
        assert [item.model_dump(mode="json", by_alias=True) for item in mysql_result.items] == [
            item.model_dump(mode="json", by_alias=True) for item in pg_result.items
        ]
        assert mysql_result.source.model_dump(
            mode="json", by_alias=True
        ) == pg_result.source.model_dump(mode="json", by_alias=True)
        assert mysql_result.rule_version == pg_result.rule_version
        assert mysql_result.rule_hash == pg_result.rule_hash
        assert [item.locator for item in mysql_result.evidence] == [
            item.locator for item in pg_result.evidence
        ]
    finally:
        await mysql.dispose()

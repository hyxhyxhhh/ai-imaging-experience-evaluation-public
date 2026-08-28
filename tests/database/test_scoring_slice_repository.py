import asyncio
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from contracts.scoring_slice import BaseTierResultV1
from database.models import (
    PermissionScopeRow,
    ScoringEvidenceRow,
    ScoringMeasurementRow,
    ScoringResultRow,
    ScoringRuleRow,
    ScoringSourceRow,
)
from database.scoring_repository import (
    SOURCE_KEY,
    SqlAlchemyScoringRepository,
    fact_id,
)
from database.session import create_session_factory
from imaging_domain.persistence import EntityNotFoundError, RepositoryError
from imaging_domain.scoring_source import verify_scoring_source
from tests.database.helpers import seed_tenant, synthetic_uuid

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("clean_database")]
ROOT = Path(__file__).resolve().parents[2]
WORKBOOK = (
    ROOT
    / "data"
    / "controlled_sources"
    / "feishu_exports"
    / "2026-07-30"
    / "05_test_cases_and_results"
    / "基础体验打分模型_测试用例_数据采集.xlsx"
)


@pytest.mark.postgres
async def test_seed_query_and_result_are_authorized_and_idempotent(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(database_engine, "scoring")
    other = await seed_tenant(database_engine, "other")
    source = verify_scoring_source(WORKBOOK)
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=tenant.scope_id,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=tenant.scope_id,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        context = await repository.load_authority_context(
            tenant_id=tenant.tenant_id,
            allowed_scope_ids=frozenset({tenant.scope_id}),
            subjects=("CN5C",),
        )
        assert context is not None
        assert context.permission_scope_id == tenant.scope_id
        result = await repository.create_authoritative_result(
            tenant_id=tenant.tenant_id,
            owner_user_id=tenant.user_id,
            allowed_scope_ids=frozenset({tenant.scope_id}),
            query_kind="score",
            subjects=("CN5C",),
            generated_at=datetime(2026, 8, 6, tzinfo=UTC),
        )
        replay = await repository.create_authoritative_result(
            tenant_id=tenant.tenant_id,
            owner_user_id=tenant.user_id,
            allowed_scope_ids=frozenset({tenant.scope_id}),
            query_kind="score",
            subjects=("CN5C",),
            generated_at=datetime(2026, 8, 7, tzinfo=UTC),
        )
        assert result.result_id == replay.result_id
        assert [item.base_tier_score for item in result.items] == [100, 100]
        loaded = await repository.get_result_for_owner(
            tenant_id=tenant.tenant_id,
            owner_user_id=tenant.user_id,
            result_id=UUID(result.result_id),
            allowed_scope_ids=frozenset({tenant.scope_id}),
        )
        assert loaded.calculation_hash == result.calculation_hash
        with pytest.raises(EntityNotFoundError):
            await repository.get_result_for_owner(
                tenant_id=other.tenant_id,
                owner_user_id=other.user_id,
                result_id=UUID(result.result_id),
                allowed_scope_ids=frozenset({other.scope_id}),
            )


@pytest.mark.postgres
async def test_concurrent_identical_result_creation_returns_the_committed_winner(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(database_engine, "concurrent-result")
    source = verify_scoring_source(WORKBOOK)
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        await SqlAlchemyScoringRepository(session).seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=tenant.scope_id,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )

    async def create() -> BaseTierResultV1:
        async with factory.begin() as session:
            return await SqlAlchemyScoringRepository(session).create_authoritative_result(
                tenant_id=tenant.tenant_id,
                owner_user_id=tenant.user_id,
                allowed_scope_ids=frozenset({tenant.scope_id}),
                query_kind="score",
                subjects=("CN5C",),
                generated_at=datetime(2026, 8, 6, tzinfo=UTC),
            )

    first, second = await asyncio.gather(create(), create())

    assert first == second
    async with factory() as session:
        results = list((await session.scalars(select(ScoringResultRow))).all())
        evidence = list((await session.scalars(select(ScoringEvidenceRow))).all())
    assert len(results) == 1
    assert len(evidence) == len(first.evidence)


@pytest.mark.postgres
async def test_registered_deduction_is_non_executable_and_facts_are_immutable(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(database_engine, "immutable")
    source = verify_scoring_source(WORKBOOK)
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=tenant.scope_id,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        deduction = await session.scalar(
            select(ScoringRuleRow).where(
                ScoringRuleRow.tenant_id == tenant.tenant_id,
                ScoringRuleRow.source_cell == "AI23",
            )
        )
        assert deduction is not None
        assert deduction.executable is False
        assert deduction.publication_status == "registered_not_executable"
    async with factory() as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                update(ScoringSourceRow)
                .where(ScoringSourceRow.tenant_id == tenant.tenant_id)
                .values(file_name="changed.xlsx")
            )
            await session.commit()
        await session.rollback()
        for model in (
            ScoringSourceRow,
            ScoringRuleRow,
            ScoringMeasurementRow,
            ScoringResultRow,
            ScoringEvidenceRow,
        ):
            with pytest.raises(DBAPIError):
                await session.execute(delete(model).where(model.tenant_id == tenant.tenant_id))
                await session.commit()
            await session.rollback()


@pytest.mark.postgres
async def test_seed_conflict_fails_closed(database_engine: AsyncEngine) -> None:
    tenant = await seed_tenant(database_engine, "conflict")
    other = await seed_tenant(database_engine, "conflict-other")
    source = verify_scoring_source(WORKBOOK)
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=tenant.scope_id,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        with pytest.raises(RepositoryError, match="conflict"):
            await repository.seed_verified_source(
                tenant_id=tenant.tenant_id,
                permission_scope_id=other.scope_id,
                classification="S1",
                source=source,
                published_at=datetime(2026, 7, 30, tzinfo=UTC),
            )


@pytest.mark.postgres
async def test_proposed_result_cannot_override_authoritative_calculation_or_binding(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(database_engine, "forged-result")
    other = await seed_tenant(database_engine, "forged-result-other")
    source = verify_scoring_source(WORKBOOK)
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=tenant.scope_id,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        authoritative = await repository.create_authoritative_result(
            tenant_id=tenant.tenant_id,
            owner_user_id=tenant.user_id,
            allowed_scope_ids=frozenset({tenant.scope_id}),
            query_kind="score",
            subjects=("CN5C",),
            generated_at=datetime(2026, 8, 6, tzinfo=UTC),
        )
    attacks = []
    base = authoritative.model_dump(mode="json", by_alias=True)
    forged_score = {**base, "calculationHash": "a" * 64}
    forged_score["items"] = [dict(item) for item in base["items"]]
    forged_score["items"][0]["baseTierScore"] = 99
    attacks.append(BaseTierResultV1.model_validate(forged_score))
    attacks.append(
        authoritative.model_copy(update={"title": "forged title"})
    )
    attacks.append(
        authoritative.model_copy(update={"classification": "S4"})
    )
    attacks.append(
        authoritative.model_copy(update={"owner_user_id": str(other.user_id)})
    )
    for attack in attacks:
        async with factory.begin() as session:
            repository = SqlAlchemyScoringRepository(session)
            with pytest.raises(RepositoryError, match="conflicts"):
                await repository.validate_and_save_result(
                    result=attack,
                    tenant_id=tenant.tenant_id,
                    owner_user_id=tenant.user_id,
                    allowed_scope_ids=frozenset({tenant.scope_id}),
                )
    async with factory() as session:
        rows = list((await session.scalars(select(ScoringResultRow))).all())
    assert len(rows) == 1
    assert rows[0].result_json["items"][0]["baseTierScore"] == 100
    assert rows[0].calculation_hash != "a" * 64


@pytest.mark.postgres
async def test_result_inherits_the_single_authoritative_source_scope_and_classification(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(
        database_engine,
        "multi-scope-authority",
        classification_clearance="S4",
    )
    scope_b = synthetic_uuid("scope:multi-scope-authority-b")
    now = datetime(2026, 8, 6, tzinfo=UTC)
    async with database_engine.begin() as connection:
        await connection.execute(
            insert(PermissionScopeRow).values(
                id=scope_b,
                tenant_id=tenant.tenant_id,
                name="Synthetic Authority Scope B",
                classification_clearance="S4",
                project_ids_json=["project-authority-b"],
                scenario_ids_json=[],
                source_ids_json=[],
                document_ids_json=[],
                valid_from=now,
                status="active",
                row_version=0,
                created_at=now,
                updated_at=now,
            )
        )
    source = verify_scoring_source(WORKBOOK)
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=scope_b,
            classification="S4",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        context = await repository.load_authority_context(
            tenant_id=tenant.tenant_id,
            allowed_scope_ids=frozenset({tenant.scope_id, scope_b}),
            subjects=("CN5C",),
        )
        result = await repository.create_authoritative_result(
            tenant_id=tenant.tenant_id,
            owner_user_id=tenant.user_id,
            allowed_scope_ids=frozenset({tenant.scope_id, scope_b}),
            query_kind="score",
            subjects=("CN5C",),
            generated_at=now,
        )
    assert context is not None
    assert context.permission_scope_id == scope_b
    assert context.classification == "S4"
    assert result.permission_scope_id == str(scope_b)
    assert result.classification == "S4"
    assert result.permission_scope_id != str(tenant.scope_id)


@pytest.mark.postgres
async def test_scoring_facts_block_reverse_scope_clearance_downgrade(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(
        database_engine,
        "scoring-reverse-classification",
        classification_clearance="S4",
    )
    source = verify_scoring_source(WORKBOOK)
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=tenant.scope_id,
            classification="S4",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        await repository.create_authoritative_result(
            tenant_id=tenant.tenant_id,
            owner_user_id=tenant.user_id,
            allowed_scope_ids=frozenset({tenant.scope_id}),
            query_kind="score",
            subjects=("CN5C",),
        )
    async with factory() as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                update(PermissionScopeRow)
                .where(PermissionScopeRow.id == tenant.scope_id)
                .values(classification_clearance="S1")
            )
            await session.commit()
        await session.rollback()


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("publication_status", "executable"),
    [("published", False), ("registered_not_executable", True)],
)
async def test_raw_rule_publication_matrix_rejects_invalid_combinations(
    database_engine: AsyncEngine,
    publication_status: str,
    executable: bool,
) -> None:
    tenant = await seed_tenant(database_engine, f"rule-matrix-{publication_status}-{executable}")
    source = verify_scoring_source(WORKBOOK)
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=tenant.scope_id,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
    async with factory() as session:
        with pytest.raises(DBAPIError):
            session.add(
                ScoringRuleRow(
                    id=synthetic_uuid(f"invalid-rule:{publication_status}:{executable}"),
                    tenant_id=tenant.tenant_id,
                    source_id=fact_id(tenant.tenant_id, SOURCE_KEY),
                    rule_key=f"invalid-{publication_status}-{executable}",
                    version="v1",
                    source_cell="AG23",
                    rule_hash="0" * 64,
                    publication_status=publication_status,
                    executable=executable,
                    dsl_json={"invalid": True},
                    source_text="invalid",
                )
            )
            await session.commit()
        await session.rollback()

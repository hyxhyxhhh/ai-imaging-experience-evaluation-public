"""PostgreSQL read-only selector for existing authoritative results."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from contracts.intelligent_answering import (
    AdvisorySourceType,
    AdvisoryTurnKind,
    IntelligentAnswerQuery,
)
from contracts.scoring_slice import BASE_TIER_LIMITATION, BaseTierResultV1
from database.intelligent_answering_repository import (
    SqlAlchemyConfirmedResultGateway,
)
from database.models import ConversationRow, ScoringResultRow
from database.scoring_repository import SqlAlchemyScoringRepository
from database.session import create_session_factory
from imaging_domain.intelligent_answering import AdvisorySecurityContext
from imaging_domain.scoring_source import verify_scoring_source
from tests.database.helpers import TenantSeed, seed_tenant, synthetic_uuid

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("clean_database")]
CURSOR_KEY = b"synthetic-task011d-cursor-key"


async def _seed_result(
    engine: AsyncEngine,
    *,
    key: str,
    subject: str = "CN5C",
    generated_at: datetime,
) -> tuple[TenantSeed, str, BaseTierResultV1]:
    tenant = await seed_tenant(engine, key)
    workbook = (
        Path(__file__).resolve().parents[2]
        / "data"
        / "controlled_sources"
        / "feishu_exports"
        / "2026-07-30"
        / "05_test_cases_and_results"
        / "基础体验打分模型_测试用例_数据采集.xlsx"
    )
    source = verify_scoring_source(workbook)
    factory = create_session_factory(engine)
    async with factory.begin() as session:
        repository = SqlAlchemyScoringRepository(session)
        await repository.seed_verified_source(
            tenant_id=tenant.tenant_id,
            permission_scope_id=tenant.scope_id,
            classification="S1",
            source=source,
            published_at=datetime(2026, 7, 30, tzinfo=UTC),
        )
        result = await repository.create_authoritative_result(
            tenant_id=tenant.tenant_id,
            owner_user_id=tenant.user_id,
            allowed_scope_ids=frozenset({tenant.scope_id}),
            query_kind="score",
            subjects=(subject,),
            generated_at=generated_at,
        )
        conversation_id = synthetic_uuid(f"conversation:{key}")
        session.add(
            ConversationRow(
                id=conversation_id,
                tenant_id=tenant.tenant_id,
                owner_user_id=tenant.user_id,
                permission_scope_id=tenant.scope_id,
                classification="S1",
                title="Synthetic advisory conversation",
                status="active",
                source_channel="web",
            )
        )
    return (tenant, str(conversation_id), result)


@pytest.mark.postgres
async def test_confirmed_result_selector_is_owner_conversation_scope_and_subject_bound(
    database_engine: AsyncEngine,
) -> None:
    tenant, conversation_id, result = await _seed_result(
        database_engine,
        key="task011d-visible",
        generated_at=datetime(2026, 8, 14, tzinfo=UTC),
    )
    factory = create_session_factory(database_engine)
    query = IntelligentAnswerQuery(
        turn_ref="turn:task011d:db-visible",
        conversation_id=conversation_id,
        user_query="CN5C 的 AG23 基础档位是多少？",
        subjects=["CN5C"],
        turn_kind=AdvisoryTurnKind.KNOWLEDGE,
    )
    context = AdvisorySecurityContext(
        tenant_id=tenant.tenant_id,
        user_id=tenant.user_id,
        allowed_scope_ids=frozenset({tenant.scope_id}),
    )
    async with factory() as session:
        found = await SqlAlchemyConfirmedResultGateway(
            session, cursor_signing_key=CURSOR_KEY
        ).retrieve(query, context)
        hidden_owner = await SqlAlchemyConfirmedResultGateway(
            session, cursor_signing_key=CURSOR_KEY
        ).retrieve(
            query,
            AdvisorySecurityContext(
                tenant_id=tenant.tenant_id,
                user_id=synthetic_uuid("user:other-task011d"),
                allowed_scope_ids=frozenset({tenant.scope_id}),
            ),
        )

    assert found.total_count == 1
    assert found.candidates[0].locator_value == f"result:{result.result_id}"
    assert BASE_TIER_LIMITATION in found.candidates[0].summary
    assert hidden_owner.total_count == 0


@pytest.mark.postgres
async def test_selector_ignores_query_uuid_and_excludes_invalid_stored_result(
    database_engine: AsyncEngine,
) -> None:
    tenant, conversation_id, result = await _seed_result(
        database_engine,
        key="task011d-latest",
        generated_at=datetime(2026, 8, 13, tzinfo=UTC),
    )
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        existing = await session.scalar(
            select(ScoringResultRow).where(
                ScoringResultRow.id == UUID(result.result_id)
            )
        )
        assert existing is not None
        replacement = dict(existing.result_json)
        replacement["resultId"] = str(synthetic_uuid("result:task011d-latest-new"))
        replacement["generatedAt"] = datetime(2026, 8, 14, tzinfo=UTC).isoformat()
        session.add(
            ScoringResultRow(
                id=UUID(replacement["resultId"]),
                tenant_id=existing.tenant_id,
                owner_user_id=existing.owner_user_id,
                permission_scope_id=existing.permission_scope_id,
                classification=existing.classification,
                query_kind=existing.query_kind,
                idempotency_key="synthetic-task011d-latest",
                request_fingerprint="b" * 64,
                calculation_hash=existing.calculation_hash,
                result_json=replacement,
                created_at=existing.created_at + timedelta(seconds=1),
            )
        )
    query = IntelligentAnswerQuery(
        turn_ref="turn:task011d:latest",
        conversation_id=conversation_id,
        user_query=f"查看 {result.result_id} 和其它结果",
        subjects=["CN5C"],
        turn_kind=AdvisoryTurnKind.ANALYSIS,
    )
    context = AdvisorySecurityContext(
        tenant_id=tenant.tenant_id,
        user_id=tenant.user_id,
        allowed_scope_ids=frozenset({tenant.scope_id}),
    )
    async with factory() as session:
        found = await SqlAlchemyConfirmedResultGateway(
            session, cursor_signing_key=CURSOR_KEY
        ).retrieve(query, context)

    assert found.total_count == 1
    assert found.candidates[0].locator_value == f"result:{result.result_id}"
    assert found.candidates[0].locator_value != f"result:{replacement['resultId']}"


@pytest.mark.postgres
async def test_selector_is_read_only_and_paginates_complete_collection_metadata(
    database_engine: AsyncEngine,
) -> None:
    tenant, conversation_id, _ = await _seed_result(
        database_engine,
        key="task011d-readonly",
        generated_at=datetime(2026, 8, 14, tzinfo=UTC),
    )
    factory = create_session_factory(database_engine)
    query = IntelligentAnswerQuery(
        turn_ref="turn:task011d:readonly",
        conversation_id=conversation_id,
        user_query="比较已有确定结果",
        subjects=[],
        turn_kind=AdvisoryTurnKind.ANALYSIS,
    )
    context = AdvisorySecurityContext(
        tenant_id=tenant.tenant_id,
        user_id=tenant.user_id,
        allowed_scope_ids=frozenset({tenant.scope_id}),
    )
    async with factory() as session:
        before = list((await session.scalars(select(ScoringResultRow))).all())
        gateway = SqlAlchemyConfirmedResultGateway(
            session, cursor_signing_key=CURSOR_KEY, page_size=1
        )
        page = await gateway.retrieve(query, context)
        after = list((await session.scalars(select(ScoringResultRow))).all())

    assert len(before) == len(after) == 1
    assert page.total_count == 1
    assert page.candidates[0].source_type is AdvisorySourceType.CONFIRMED_RESULT
    assert page.next_cursor is None

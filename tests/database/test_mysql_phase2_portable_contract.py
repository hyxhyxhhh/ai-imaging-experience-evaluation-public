"""One portable repository behavior contract executed against real PostgreSQL and MySQL."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from contracts.domain_v1.conversation import ConversationV1, MessageV1
from database.repositories import SqlAlchemyConversationRepository, SqlAlchemyJobRepository
from database.session import create_session_factory
from imaging_domain.formal_persistence import FormalConversationApiRepository
from mysql_poc.models import Phase2Tenant, Phase2User
from mysql_poc.repositories import MySQLPhase2ConversationRepository, MySQLPhase2JobRepository
from mysql_poc.session import create_mysql_poc_engine, create_mysql_poc_session_factory
from tests.database.helpers import seed_tenant

pytestmark = pytest.mark.usefixtures("clean_database")


@pytest.mark.postgres
async def test_portable_owner_job_replay_and_claim_contract(database_engine: AsyncEngine) -> None:
    """The same idempotency and owner-filtered claim contract on both engines."""

    mysql_url = os.environ.get("MYSQL_POC_RUNTIME_URL", "")
    if not mysql_url:
        pytest.fail("MySQL opt-in profile is required for the portable dual-run contract")
    available_at = datetime.now(UTC) - timedelta(seconds=1)
    pg_seed = await seed_tenant(database_engine, "portable-dual-run")
    pg_factory = create_session_factory(database_engine)
    async with pg_factory.begin() as session:
        repository = SqlAlchemyJobRepository(session)
        first = await repository.enqueue(
            tenant_id=pg_seed.tenant_id,
            job_type="portable",
            payload={"ownerUserId": str(pg_seed.user_id)},
            idempotency_key="portable-dual-run",
            priority=1,
            available_at=available_at,
            max_attempts=1,
        )
        replay = await repository.enqueue(
            tenant_id=pg_seed.tenant_id,
            job_type="portable",
            payload={"ownerUserId": str(pg_seed.user_id)},
            idempotency_key="portable-dual-run",
            priority=1,
            available_at=available_at,
            max_attempts=1,
        )
        pg_claim = await repository.claim_next(
            tenant_id=pg_seed.tenant_id,
            worker_id="portable-worker",
            lease_duration=timedelta(seconds=30),
            owner_user_id=pg_seed.user_id,
        )
    assert replay == first
    assert pg_claim is not None and pg_claim.id == first

    mysql_engine = create_mysql_poc_engine(mysql_url)
    mysql_factory = create_mysql_poc_session_factory(mysql_engine)
    mysql_tenant = Phase2Tenant(
        id=uuid4(), tenant_key=f"portable-{uuid4().hex}", name="Portable MySQL tenant"
    )
    mysql_user = Phase2User(
        id=uuid4(), tenant_id=mysql_tenant.id, user_key="portable", display_name="Portable user"
    )
    try:
        async with mysql_factory.begin() as session:
            await session.execute(text("DELETE FROM imaging_ai_phase2_conversation_messages"))
            await session.execute(text("DELETE FROM imaging_ai_phase2_conversations"))
            await session.execute(text("DELETE FROM imaging_ai_phase2_jobs"))
            await session.execute(text("DELETE FROM imaging_ai_phase2_users"))
            await session.execute(text("DELETE FROM imaging_ai_phase2_tenants"))
            session.add_all([mysql_tenant, mysql_user])
        async with mysql_factory.begin() as session:
            repository = MySQLPhase2JobRepository(session)
            first = await repository.enqueue(
                tenant_id=mysql_tenant.id,
                job_type="portable",
                payload={"ownerUserId": str(mysql_user.id)},
                idempotency_key="portable-dual-run",
                priority=1,
                available_at=available_at,
                max_attempts=1,
            )
            replay = await repository.enqueue(
                tenant_id=mysql_tenant.id,
                job_type="portable",
                payload={"ownerUserId": str(mysql_user.id)},
                idempotency_key="portable-dual-run",
                priority=1,
                available_at=available_at,
                max_attempts=1,
            )
            mysql_claim = await repository.claim_next(
                tenant_id=mysql_tenant.id,
                worker_id="portable-worker",
                lease_duration=timedelta(seconds=30),
                owner_user_id=mysql_user.id,
            )
        assert replay == first
        assert mysql_claim is not None and mysql_claim.id == first
    finally:
        await mysql_engine.dispose()


@pytest.mark.postgres
async def test_portable_conversation_message_crud_contract(database_engine: AsyncEngine) -> None:
    """One normal Conversation/Message CRUD contract against both live engines."""
    mysql_url = os.environ.get("MYSQL_POC_RUNTIME_URL", "")
    if not mysql_url:
        pytest.fail("MySQL opt-in profile is required for the portable dual-run contract")
    created_at = datetime(2026, 8, 19, 2, 0, tzinfo=UTC)

    async def exercise(
        repository: FormalConversationApiRepository,
        *,
        tenant_id: UUID,
        user_id: UUID,
        scope_id: UUID,
    ) -> None:
        conversation = ConversationV1(
            id=str(uuid4()),
            owner_user_id=str(user_id),
            title="Portable conversation",
            status="active",
            source_channel="web",
            classification="S1",
            permission_scope_id=str(scope_id),
            row_version=0,
            created_at=created_at,
        )
        await repository.create(
            tenant_id=tenant_id, conversation=conversation, allowed_scope_ids=frozenset({scope_id})
        )
        renamed = await repository.rename_for_owner(
            tenant_id=tenant_id,
            owner_user_id=user_id,
            conversation_id=UUID(conversation.id),
            title="Portable renamed",
            expected_row_version=0,
            allowed_scope_ids=frozenset({scope_id}),
        )
        assert renamed.row_version == 1
        for suffix in ("a", "b"):
            await repository.append_message_for_owner(
                tenant_id=tenant_id,
                owner_user_id=user_id,
                message=MessageV1.model_validate(
                    {
                        "id": str(uuid4()),
                        "conversationId": conversation.id,
                        "role": "user",
                        "messageType": "user_text",
                        "content": {"kind": "user_text", "text": suffix},
                        "status": "accepted",
                        "classification": "S1",
                        "permissionScopeId": str(scope_id),
                        "correlationId": f"portable-{suffix}",
                        "createdAt": created_at + timedelta(seconds=1),
                    }
                ),
                allowed_scope_ids=frozenset({scope_id}),
            )
        messages, cursor = await repository.list_messages_for_owner(
            tenant_id=tenant_id,
            owner_user_id=user_id,
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=frozenset({scope_id}),
            limit=10,
            cursor=None,
        )
        assert len(messages) == 2 and cursor is None
        archived = await repository.archive_for_owner(
            tenant_id=tenant_id,
            owner_user_id=user_id,
            conversation_id=UUID(conversation.id),
            expected_row_version=3,
            archived_at=created_at + timedelta(minutes=1),
            allowed_scope_ids=frozenset({scope_id}),
        )
        assert archived.status.value == "archived"

    pg_seed = await seed_tenant(database_engine, "portable-conversation")
    pg_factory = create_session_factory(database_engine)
    async with pg_factory.begin() as session:
        await exercise(
            SqlAlchemyConversationRepository(session),
            tenant_id=pg_seed.tenant_id,
            user_id=pg_seed.user_id,
            scope_id=pg_seed.scope_id,
        )

    mysql_engine = create_mysql_poc_engine(mysql_url)
    mysql_factory = create_mysql_poc_session_factory(mysql_engine)
    mysql_tenant = Phase2Tenant(
        id=uuid4(), tenant_key=f"portable-{uuid4().hex}", name="Portable tenant"
    )
    mysql_user = Phase2User(
        id=uuid4(), tenant_id=mysql_tenant.id, user_key="portable-c", display_name="Portable user"
    )
    try:
        async with mysql_factory.begin() as session:
            await session.execute(text("DELETE FROM imaging_ai_phase2_conversation_messages"))
            await session.execute(text("DELETE FROM imaging_ai_phase2_conversations"))
            await session.execute(text("DELETE FROM imaging_ai_phase2_jobs"))
            await session.execute(text("DELETE FROM imaging_ai_phase2_users"))
            await session.execute(text("DELETE FROM imaging_ai_phase2_tenants"))
            session.add_all([mysql_tenant, mysql_user])
        async with mysql_factory.begin() as session:
            await exercise(
                MySQLPhase2ConversationRepository(session),
                tenant_id=mysql_tenant.id,
                user_id=mysql_user.id,
                scope_id=uuid4(),
            )
    finally:
        await mysql_engine.dispose()

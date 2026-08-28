"""Real MySQL regressions for the explicitly isolated Phase 2 repository subset."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contracts.domain_v1.conversation import ConversationV1, MessageV1
from imaging_domain.persistence import (
    ConcurrentUpdateError,
    EntityNotFoundError,
    IdempotencyConflictError,
)
from mysql_poc.models import Phase2Job, Phase2Tenant, Phase2User
from mysql_poc.repositories import (
    MySQLPhase2ConversationRepository,
    MySQLPhase2JobRepository,
    MySQLPhase2TenantRepository,
)
from mysql_poc.session import create_mysql_poc_engine, create_mysql_poc_session_factory


@pytest.fixture
async def phase2_sessions() -> async_sessionmaker[AsyncSession]:
    url = os.environ.get("MYSQL_POC_RUNTIME_URL", "")
    if not url:
        pytest.skip("MySQL 8.0 PoC profile is not enabled")
    engine = create_mysql_poc_engine(url)
    try:
        yield create_mysql_poc_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def clean_phase2(phase2_sessions: async_sessionmaker[AsyncSession]) -> None:
    async with phase2_sessions.begin() as session:
        await session.execute(text("DELETE FROM imaging_ai_phase2_conversation_messages"))
        await session.execute(text("DELETE FROM imaging_ai_phase2_conversations"))
        await session.execute(text("DELETE FROM imaging_ai_phase2_jobs"))
        await session.execute(text("DELETE FROM imaging_ai_phase2_users"))
        await session.execute(text("DELETE FROM imaging_ai_phase2_tenants"))


async def _seed_principal(
    sessions: async_sessionmaker[AsyncSession],
) -> tuple[Phase2Tenant, Phase2User]:
    tenant = Phase2Tenant(id=uuid4(), tenant_key=f"tenant-{uuid4().hex}", name="Synthetic tenant")
    user = Phase2User(tenant_id=tenant.id, user_key="synthetic", display_name="Synthetic user")
    async with sessions.begin() as session:
        session.add(tenant)
        session.add(user)
    return tenant, user


async def test_tenant_user_crud_is_tenant_scoped_and_utc(
    phase2_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant, user = await _seed_principal(phase2_sessions)
    async with phase2_sessions() as session:
        repository = MySQLPhase2TenantRepository(session)
        loaded_tenant = await repository.get_tenant(tenant_id=tenant.id)
        loaded_user = await repository.get_user(tenant_id=tenant.id, user_id=user.id)
        assert loaded_tenant.id == tenant.id
        assert loaded_user.id == user.id
        assert loaded_tenant.created_at.tzinfo is UTC
        with pytest.raises(EntityNotFoundError):
            await repository.get_user(tenant_id=uuid4(), user_id=user.id)


async def test_job_upsert_returns_same_id_and_rejects_payload_conflict(
    phase2_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant, _ = await _seed_principal(phase2_sessions)
    available_at = datetime.now(UTC) - timedelta(seconds=1)
    async with phase2_sessions.begin() as session:
        repository = MySQLPhase2JobRepository(session)
        first = await repository.enqueue(
            tenant_id=tenant.id,
            job_type="phase2",
            payload={"kind": "stable"},
            idempotency_key="phase2-key",
            priority=1,
            available_at=available_at,
            max_attempts=2,
        )
        replay = await repository.enqueue(
            tenant_id=tenant.id,
            job_type="phase2",
            payload={"kind": "stable"},
            idempotency_key="phase2-key",
            priority=1,
            available_at=available_at,
            max_attempts=2,
        )
        assert replay == first
        with pytest.raises(IdempotencyConflictError):
            await repository.enqueue(
                tenant_id=tenant.id,
                job_type="phase2",
                payload={"kind": "different"},
                idempotency_key="phase2-key",
                priority=1,
                available_at=available_at,
                max_attempts=2,
            )


async def test_two_consumers_claim_distinct_jobs_under_read_committed(
    phase2_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant, _ = await _seed_principal(phase2_sessions)
    available_at = datetime.now(UTC) - timedelta(seconds=1)
    async with phase2_sessions.begin() as session:
        repository = MySQLPhase2JobRepository(session)
        for suffix in ("a", "b"):
            await repository.enqueue(
                tenant_id=tenant.id,
                job_type="phase2",
                payload={"kind": suffix},
                idempotency_key=f"claim-{suffix}",
                priority=1,
                available_at=available_at,
                max_attempts=2,
            )
    first = phase2_sessions()
    second = phase2_sessions()
    try:
        await first.begin()
        first_claim = await MySQLPhase2JobRepository(first).claim_next(
            tenant_id=tenant.id, worker_id="worker-a", lease_duration=timedelta(seconds=30)
        )
        await second.begin()
        second_claim = await MySQLPhase2JobRepository(second).claim_next(
            tenant_id=tenant.id, worker_id="worker-b", lease_duration=timedelta(seconds=30)
        )
        assert first_claim is not None and second_claim is not None
        assert first_claim.id != second_claim.id
        assert first_claim.lease_until > datetime.now(UTC)
        assert second_claim.lease_until > datetime.now(UTC)
        await first.commit()
        await second.commit()
    finally:
        await asyncio.gather(first.close(), second.close())


async def test_phase2_engine_forces_read_committed(
    phase2_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with phase2_sessions() as session:
        isolation = await session.scalar(text("SELECT @@transaction_isolation"))
        timezone = await session.scalar(text("SELECT @@session.time_zone"))
    assert isolation == "READ-COMMITTED"
    assert timezone == "+00:00"


async def test_owner_json_filter_and_heartbeat_finish_fencing(
    phase2_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant, user = await _seed_principal(phase2_sessions)
    other_user = uuid4()
    available_at = datetime.now(UTC) - timedelta(seconds=1)
    async with phase2_sessions.begin() as session:
        repository = MySQLPhase2JobRepository(session)
        for key, owner in (("owner-a", user.id), ("owner-b", other_user)):
            await repository.enqueue(
                tenant_id=tenant.id,
                job_type="phase2",
                payload={"ownerUserId": str(owner)},
                idempotency_key=key,
                priority=1,
                available_at=available_at,
                max_attempts=1,
            )
    async with phase2_sessions.begin() as session:
        repository = MySQLPhase2JobRepository(session)
        claim = await repository.claim_next(
            tenant_id=tenant.id,
            worker_id="worker-a",
            lease_duration=timedelta(seconds=30),
            owner_user_id=other_user,
        )
        assert claim is not None
        assert claim.payload["ownerUserId"] == str(other_user)
        await repository.heartbeat(
            tenant_id=tenant.id,
            job_id=claim.id,
            worker_id="worker-a",
            lease_duration=timedelta(seconds=30),
            lease_token=claim.lease_token,
            expected_attempt=claim.attempt,
        )
        with pytest.raises(ConcurrentUpdateError):
            await repository.finish(
                tenant_id=tenant.id,
                job_id=claim.id,
                worker_id="worker-a",
                lease_token=uuid4(),
                expected_attempt=claim.attempt,
                succeeded=True,
            )
        await repository.finish(
            tenant_id=tenant.id,
            job_id=claim.id,
            worker_id="worker-a",
            lease_token=claim.lease_token,
            expected_attempt=claim.attempt,
            succeeded=True,
        )


async def test_expired_exhausted_claim_is_fenced_dead(
    phase2_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant, _ = await _seed_principal(phase2_sessions)
    async with phase2_sessions.begin() as session:
        repository = MySQLPhase2JobRepository(session)
        await repository.enqueue(
            tenant_id=tenant.id,
            job_type="phase2",
            payload={"kind": "exhaust"},
            idempotency_key="exhausted",
            priority=1,
            available_at=datetime.now(UTC) - timedelta(seconds=1),
            max_attempts=1,
        )
        claim = await repository.claim_next(
            tenant_id=tenant.id, worker_id="worker", lease_duration=timedelta(seconds=30)
        )
        assert claim is not None
        await session.execute(
            update(Phase2Job)
            .where(Phase2Job.id == claim.id)
            .values(lease_until=datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1))
        )
        expired = await repository.expire_exhausted(tenant_id=tenant.id)
    assert [row.id for row in expired] == [claim.id]
    assert expired[0].status == "dead"


async def test_conversation_message_crud_owner_scope_and_cursor(
    phase2_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant, user = await _seed_principal(phase2_sessions)
    scope_id = uuid4()
    created_at = datetime(2026, 8, 19, 1, 0, tzinfo=UTC)
    conversation = ConversationV1(
        id=str(uuid4()),
        owner_user_id=str(user.id),
        title="MySQL conversation",
        status="active",
        source_channel="web",
        classification="S1",
        permission_scope_id=str(scope_id),
        row_version=0,
        created_at=created_at,
    )
    async with phase2_sessions.begin() as session:
        repository = MySQLPhase2ConversationRepository(session)
        await repository.create(
            tenant_id=tenant.id, conversation=conversation, allowed_scope_ids=frozenset({scope_id})
        )
        renamed = await repository.rename_for_owner(
            tenant_id=tenant.id,
            owner_user_id=user.id,
            conversation_id=UUID(conversation.id),
            title="Renamed",
            expected_row_version=0,
            allowed_scope_ids=frozenset({scope_id}),
        )
        assert renamed.row_version == 1
        for suffix in ("a", "b", "c"):
            message = MessageV1.model_validate(
                {
                    "id": str(uuid4()),
                    "conversationId": conversation.id,
                    "role": "user",
                    "messageType": "user_text",
                    "content": {"kind": "user_text", "text": suffix},
                    "status": "accepted",
                    "classification": "S1",
                    "permissionScopeId": str(scope_id),
                    "correlationId": f"mysql-{suffix}",
                    "createdAt": created_at + timedelta(seconds=1),
                }
            )
            await repository.append_message_for_owner(
                tenant_id=tenant.id,
                owner_user_id=user.id,
                message=message,
                allowed_scope_ids=frozenset({scope_id}),
            )
        first, cursor = await repository.list_messages_for_owner(
            tenant_id=tenant.id,
            owner_user_id=user.id,
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=frozenset({scope_id}),
            limit=2,
            cursor=None,
        )
        second, end = await repository.list_messages_for_owner(
            tenant_id=tenant.id,
            owner_user_id=user.id,
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=frozenset({scope_id}),
            limit=2,
            cursor=cursor,
        )
        assert len(first) == 2 and cursor is not None
        assert len(second) == 1 and end is None
        with pytest.raises(ConcurrentUpdateError):
            await repository.rename_for_owner(
                tenant_id=tenant.id,
                owner_user_id=user.id,
                conversation_id=UUID(conversation.id),
                title="stale",
                expected_row_version=0,
                allowed_scope_ids=frozenset({scope_id}),
            )
        archived = await repository.archive_for_owner(
            tenant_id=tenant.id,
            owner_user_id=user.id,
            conversation_id=UUID(conversation.id),
            expected_row_version=4,
            archived_at=created_at + timedelta(minutes=1),
            allowed_scope_ids=frozenset({scope_id}),
        )
    assert archived.status.value == "archived"

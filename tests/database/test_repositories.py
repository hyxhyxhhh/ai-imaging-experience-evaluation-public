"""Repository behavior against real PostgreSQL 16."""

import time
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import event, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from contracts.domain_v1.conversation import ConversationV1, MessageV1
from database.models import ConversationRow, JobRow, OutboxEventRow, PermissionScopeRow
from database.repositories import (
    SqlAlchemyConversationRepository,
    SqlAlchemyJobRepository,
    SqlAlchemyTenantRepository,
)
from database.session import create_session_factory
from database.unit_of_work import SqlAlchemyUnitOfWork
from imaging_domain.persistence import (
    ConcurrentUpdateError,
    EntityNotFoundError,
    IdempotencyConflictError,
    RepositoryError,
)
from tests.database.helpers import TenantSeed, seed_tenant, synthetic_uuid

pytestmark = pytest.mark.usefixtures("clean_database")


def _conversation(
    seed: TenantSeed,
    name: str,
    *,
    created_at: datetime,
    classification: str = "S2",
) -> ConversationV1:
    return ConversationV1(
        id=str(synthetic_uuid(f"conversation:{name}")),
        owner_user_id=str(seed.user_id),
        title=f"Synthetic conversation {name}",
        status="active",
        source_channel="web",
        classification=classification,
        permission_scope_id=str(seed.scope_id),
        row_version=0,
        created_at=created_at,
    )


def _message(
    seed: TenantSeed,
    conversation_id: str,
    name: str,
    *,
    created_at: datetime,
    scope_id: UUID | None = None,
    classification: str = "S2",
) -> MessageV1:
    return MessageV1.model_validate(
        {
            "id": str(synthetic_uuid(f"message:{name}")),
            "conversationId": conversation_id,
            "role": "user",
            "messageType": "user_text",
            "content": {"kind": "user_text", "text": f"Synthetic message {name}"},
            "status": "accepted",
            "classification": classification,
            "permissionScopeId": str(scope_id or seed.scope_id),
            "correlationId": f"correlation:{name}",
            "createdAt": created_at,
        }
    )


@pytest.mark.postgres
async def test_tenant_and_user_reads_cannot_cross_tenant(database_engine: AsyncEngine) -> None:
    tenant_a = await seed_tenant(database_engine, "a")
    tenant_b = await seed_tenant(database_engine, "b")
    factory = create_session_factory(database_engine)
    async with factory() as session:
        repository = SqlAlchemyTenantRepository(session)
        assert (await repository.get_tenant(tenant_id=tenant_a.tenant_id)).tenant_key == "a"
        assert (
            await repository.get_user(tenant_id=tenant_a.tenant_id, user_id=tenant_a.user_id)
        ).user_key == "user-a"
        with pytest.raises(EntityNotFoundError):
            await repository.get_user(tenant_id=tenant_a.tenant_id, user_id=tenant_b.user_id)


@pytest.mark.postgres
async def test_conversation_sorting_optimistic_lock_and_tenant_boundary(
    database_engine: AsyncEngine,
) -> None:
    tenant_a = await seed_tenant(database_engine, "a")
    tenant_b = await seed_tenant(database_engine, "b")
    factory = create_session_factory(database_engine)
    now = datetime(2026, 8, 6, 1, 0, tzinfo=UTC)
    first = _conversation(tenant_a, "first", created_at=now)
    second = _conversation(tenant_a, "second", created_at=now + timedelta(seconds=1))
    async with factory.begin() as session:
        repository = SqlAlchemyConversationRepository(session)
        await repository.create(
            tenant_id=tenant_a.tenant_id,
            conversation=first,
            allowed_scope_ids=frozenset({tenant_a.scope_id}),
        )
        await repository.create(
            tenant_id=tenant_a.tenant_id,
            conversation=second,
            allowed_scope_ids=frozenset({tenant_a.scope_id}),
        )
    async with factory.begin() as session:
        repository = SqlAlchemyConversationRepository(session)
        listed = await repository.list(
            tenant_id=tenant_a.tenant_id,
            allowed_scope_ids=frozenset({tenant_a.scope_id}),
        )
        assert [item.id for item in listed] == [second.id, first.id]
        renamed = await repository.rename(
            tenant_id=tenant_a.tenant_id,
            conversation_id=UUID(first.id),
            title="Renamed synthetic conversation",
            expected_row_version=0,
            allowed_scope_ids=frozenset({tenant_a.scope_id}),
        )
        assert renamed.row_version == 1
        with pytest.raises(ConcurrentUpdateError):
            await repository.rename(
                tenant_id=tenant_a.tenant_id,
                conversation_id=UUID(first.id),
                title="Stale overwrite",
                expected_row_version=0,
                allowed_scope_ids=frozenset({tenant_a.scope_id}),
            )
        with pytest.raises(EntityNotFoundError):
            await repository.get(
                tenant_id=tenant_b.tenant_id,
                conversation_id=UUID(first.id),
                allowed_scope_ids=frozenset({tenant_a.scope_id}),
            )
        archived = await repository.archive(
            tenant_id=tenant_a.tenant_id,
            conversation_id=UUID(first.id),
            expected_row_version=1,
            archived_at=now + timedelta(minutes=1),
            allowed_scope_ids=frozenset({tenant_a.scope_id}),
        )
        assert archived.status.value == "archived"


@pytest.mark.postgres
async def test_message_cursor_is_stable_and_permission_scope_defaults_to_deny(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(database_engine, "a")
    factory = create_session_factory(database_engine)
    now = datetime(2026, 8, 6, 2, 0, tzinfo=UTC)
    conversation = _conversation(tenant, "messages", created_at=now)
    messages = [
        _message(tenant, conversation.id, name, created_at=now + timedelta(seconds=1))
        for name in ("a", "b", "c")
    ]
    async with factory.begin() as session:
        repository = SqlAlchemyConversationRepository(session)
        await repository.create(
            tenant_id=tenant.tenant_id,
            conversation=conversation,
            allowed_scope_ids=frozenset({tenant.scope_id}),
        )
        for message in messages:
            await repository.append_message(
                tenant_id=tenant.tenant_id,
                message=message,
                allowed_scope_ids=frozenset({tenant.scope_id}),
            )
    async with factory() as session:
        repository = SqlAlchemyConversationRepository(session)
        denied = await repository.list_messages(
            tenant_id=tenant.tenant_id,
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=frozenset(),
        )
        assert denied.items == []
        first_page = await repository.list_messages(
            tenant_id=tenant.tenant_id,
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=frozenset({tenant.scope_id}),
            limit=2,
        )
        assert len(first_page.items) == 2
        assert first_page.next_cursor is not None
        second_page = await repository.list_messages(
            tenant_id=tenant.tenant_id,
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=frozenset({tenant.scope_id}),
            limit=2,
            cursor=first_page.next_cursor,
        )
        assert len(second_page.items) == 1
        ids = [item.id for item in (*first_page.items, *second_page.items)]
        assert ids == sorted(ids)
        with pytest.raises(RepositoryError, match="cursor"):
            await repository.list_messages(
                tenant_id=tenant.tenant_id,
                conversation_id=UUID(conversation.id),
                allowed_scope_ids=frozenset({tenant.scope_id}),
                cursor="not-a-cursor",
            )
        cross_tenant = await repository.list_messages(
            tenant_id=synthetic_uuid("tenant:other"),
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=frozenset({tenant.scope_id}),
        )
        assert cross_tenant.items == []


@pytest.mark.postgres
async def test_conversation_scope_cannot_be_bypassed_by_message_scope(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(database_engine, "scope-boundary")
    factory = create_session_factory(database_engine)
    now = datetime(2026, 8, 6, 2, 30, tzinfo=UTC)
    second_scope_id = synthetic_uuid("scope:scope-boundary:second")
    conversation = _conversation(tenant, "scope-boundary", created_at=now)
    message = _message(
        tenant,
        conversation.id,
        "scope-boundary",
        created_at=now + timedelta(seconds=1),
        scope_id=second_scope_id,
    )
    both_scopes = frozenset({tenant.scope_id, second_scope_id})
    async with factory.begin() as session:
        session.add(
            PermissionScopeRow(
                id=second_scope_id,
                tenant_id=tenant.tenant_id,
                name="Synthetic second scope",
                classification_clearance="S2",
                project_ids_json=["project-scope-boundary-second"],
                scenario_ids_json=[],
                source_ids_json=[],
                document_ids_json=[],
                valid_from=now,
            )
        )
        repository = SqlAlchemyConversationRepository(session)
        await repository.create(
            tenant_id=tenant.tenant_id,
            conversation=conversation,
            allowed_scope_ids=both_scopes,
        )
        await repository.append_message(
            tenant_id=tenant.tenant_id,
            message=message,
            allowed_scope_ids=both_scopes,
        )
    async with factory.begin() as session:
        repository = SqlAlchemyConversationRepository(session)
        with pytest.raises(EntityNotFoundError):
            await repository.get(
                tenant_id=tenant.tenant_id,
                conversation_id=UUID(conversation.id),
                allowed_scope_ids=frozenset({second_scope_id}),
            )
        assert (
            await repository.list(
                tenant_id=tenant.tenant_id,
                allowed_scope_ids=frozenset({second_scope_id}),
            )
        ) == []
        with pytest.raises(EntityNotFoundError):
            await repository.rename(
                tenant_id=tenant.tenant_id,
                conversation_id=UUID(conversation.id),
                title="Unauthorized rename",
                expected_row_version=1,
                allowed_scope_ids=frozenset({second_scope_id}),
            )
        with pytest.raises(EntityNotFoundError):
            await repository.archive(
                tenant_id=tenant.tenant_id,
                conversation_id=UUID(conversation.id),
                expected_row_version=1,
                archived_at=now + timedelta(minutes=1),
                allowed_scope_ids=frozenset({second_scope_id}),
            )
        denied_messages = await repository.list_messages(
            tenant_id=tenant.tenant_id,
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=frozenset({second_scope_id}),
        )
        assert denied_messages.items == []
        visible_messages = await repository.list_messages(
            tenant_id=tenant.tenant_id,
            conversation_id=UUID(conversation.id),
            allowed_scope_ids=both_scopes,
        )
        assert [item.id for item in visible_messages.items] == [message.id]


@pytest.mark.postgres
async def test_scope_clearance_blocks_higher_classification(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(
        database_engine,
        "clearance",
        classification_clearance="S1",
    )
    factory = create_session_factory(database_engine)
    created_at = datetime(2026, 8, 6, 2, 40, tzinfo=UTC)
    high_classification = _conversation(
        tenant,
        "s4",
        created_at=created_at,
        classification="S4",
    )
    async with factory.begin() as session:
        repository = SqlAlchemyConversationRepository(session)
        with pytest.raises(EntityNotFoundError):
            await repository.create(
                tenant_id=tenant.tenant_id,
                conversation=high_classification,
                allowed_scope_ids=frozenset({tenant.scope_id}),
            )


@pytest.mark.postgres
async def test_conversation_timestamps_never_regress(database_engine: AsyncEngine) -> None:
    tenant = await seed_tenant(database_engine, "last-message")
    factory = create_session_factory(database_engine)
    created_at = datetime(2026, 8, 6, 2, 40, tzinfo=UTC)
    normal = _conversation(tenant, "last-message", created_at=created_at)
    newest = _message(
        tenant,
        normal.id,
        "newest",
        created_at=created_at + timedelta(minutes=2),
    )
    older = _message(
        tenant,
        normal.id,
        "older",
        created_at=created_at + timedelta(minutes=1),
    )
    async with factory.begin() as session:
        repository = SqlAlchemyConversationRepository(session)
        await repository.create(
            tenant_id=tenant.tenant_id,
            conversation=normal,
            allowed_scope_ids=frozenset({tenant.scope_id}),
        )
        await repository.append_message(
            tenant_id=tenant.tenant_id,
            message=newest,
            allowed_scope_ids=frozenset({tenant.scope_id}),
        )
        await repository.append_message(
            tenant_id=tenant.tenant_id,
            message=older,
            allowed_scope_ids=frozenset({tenant.scope_id}),
        )
    async with factory() as session:
        row = await session.scalar(
            select(ConversationRow).where(ConversationRow.id == UUID(normal.id))
        )
        assert row is not None
        assert row.last_message_at == newest.created_at
        assert row.updated_at == newest.created_at
    async with factory.begin() as session:
        archived = await SqlAlchemyConversationRepository(session).archive(
            tenant_id=tenant.tenant_id,
            conversation_id=UUID(normal.id),
            expected_row_version=2,
            archived_at=created_at + timedelta(minutes=1, seconds=30),
            allowed_scope_ids=frozenset({tenant.scope_id}),
        )
        assert archived.last_message_at == newest.created_at
        archived_row = await session.scalar(
            select(ConversationRow).where(ConversationRow.id == UUID(normal.id))
        )
        assert archived_row is not None
        assert archived_row.last_message_at is not None
        assert archived_row.updated_at >= newest.created_at
        assert archived_row.updated_at >= archived_row.last_message_at


@pytest.mark.postgres
async def test_job_idempotency_skip_locked_and_lease_reclaim(database_engine: AsyncEngine) -> None:
    tenant = await seed_tenant(database_engine, "a")
    other_tenant = await seed_tenant(database_engine, "b")
    factory = create_session_factory(database_engine)
    async with factory() as session:
        database_now = await session.scalar(select(func.clock_timestamp()))
    assert database_now is not None
    available_at = database_now - timedelta(seconds=1)
    async with factory.begin() as session:
        repository = SqlAlchemyJobRepository(session)
        first_job_id = await repository.enqueue(
            tenant_id=tenant.tenant_id,
            job_type="synthetic.job",
            payload={"fixture": "a"},
            idempotency_key="task003:a",
            priority=10,
            available_at=available_at,
            max_attempts=3,
        )
        replayed_job_id = await repository.enqueue(
            tenant_id=tenant.tenant_id,
            job_type="synthetic.job",
            payload={"fixture": "a"},
            idempotency_key="task003:a",
            priority=10,
            available_at=available_at,
            max_attempts=3,
        )
        assert replayed_job_id == first_job_id
        await repository.enqueue(
            tenant_id=tenant.tenant_id,
            job_type="synthetic.job",
            payload={"fixture": "b"},
            idempotency_key="task003:b",
            priority=10,
            available_at=available_at,
            max_attempts=3,
        )
        with pytest.raises(IdempotencyConflictError):
            await repository.enqueue(
                tenant_id=tenant.tenant_id,
                job_type="synthetic.job",
                payload={"fixture": "duplicate"},
                idempotency_key="task003:a",
                priority=10,
                available_at=available_at,
                max_attempts=3,
            )
        await repository.enqueue(
            tenant_id=other_tenant.tenant_id,
            job_type="synthetic.job",
            payload={"fixture": "other-tenant"},
            idempotency_key="task003:other-tenant",
            priority=100,
            available_at=available_at,
            max_attempts=3,
        )

    session_one = factory()
    session_two = factory()
    try:
        await session_one.begin()
        await session_two.begin()
        first = await SqlAlchemyJobRepository(session_one).claim_next(
            tenant_id=tenant.tenant_id,
            worker_id="worker-a",
            lease_duration=timedelta(minutes=5),
        )
        second = await SqlAlchemyJobRepository(session_two).claim_next(
            tenant_id=tenant.tenant_id,
            worker_id="worker-b",
            lease_duration=timedelta(minutes=5),
        )
        assert first is not None and second is not None
        assert first.tenant_id == tenant.tenant_id
        assert second.tenant_id == tenant.tenant_id
        assert first.id != second.id
        await session_one.commit()
        await session_two.commit()
    finally:
        await session_one.close()
        await session_two.close()

    async with factory.begin() as session:
        repository = SqlAlchemyJobRepository(session)
        unavailable = await repository.claim_next(
            tenant_id=tenant.tenant_id,
            worker_id="worker-c",
            lease_duration=timedelta(minutes=6),
        )
        assert unavailable is None
        await session.execute(
            update(JobRow)
            .where(JobRow.id == first.id)
            .values(lease_until=func.clock_timestamp() - text("interval '1 second'"))
        )
        with pytest.raises(ConcurrentUpdateError):
            await repository.finish(
                tenant_id=tenant.tenant_id,
                job_id=first.id,
                worker_id=first.lease_owner,
                lease_token=first.lease_token,
                expected_attempt=first.attempt,
                succeeded=True,
            )
        with pytest.raises(ConcurrentUpdateError):
            await repository.heartbeat(
                tenant_id=tenant.tenant_id,
                job_id=first.id,
                worker_id=first.lease_owner,
                lease_duration=timedelta(minutes=5),
                lease_token=first.lease_token,
                expected_attempt=first.attempt,
            )
        reclaimed = await repository.claim_next(
            tenant_id=tenant.tenant_id,
            worker_id="worker-c",
            lease_duration=timedelta(minutes=5),
        )
        assert reclaimed is not None
        assert reclaimed.attempt == 2
        stale_claim = first if first.id == reclaimed.id else second
        with pytest.raises(ConcurrentUpdateError):
            await repository.finish(
                tenant_id=tenant.tenant_id,
                job_id=stale_claim.id,
                worker_id=stale_claim.lease_owner,
                lease_token=stale_claim.lease_token,
                expected_attempt=stale_claim.attempt,
                succeeded=True,
            )
        await repository.finish(
            tenant_id=tenant.tenant_id,
            job_id=reclaimed.id,
            worker_id=reclaimed.lease_owner,
            lease_token=reclaimed.lease_token,
            expected_attempt=reclaimed.attempt,
            succeeded=True,
        )
        finished = await session.get(JobRow, reclaimed.id)
        assert finished is not None
        assert finished.status == "succeeded"


@pytest.mark.postgres
async def test_job_lease_duration_is_applied_in_one_delayed_database_statement(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(database_engine, "atomic-lease")
    factory = create_session_factory(database_engine)
    async with factory() as session:
        database_now = await session.scalar(select(func.clock_timestamp()))
    assert database_now is not None
    async with factory.begin() as session:
        repository = SqlAlchemyJobRepository(session)
        claimable_job_id = await repository.enqueue(
            tenant_id=tenant.tenant_id,
            job_type="synthetic.atomic-lease",
            payload={"fixture": "delayed-claim"},
            idempotency_key="task003:atomic-lease:claim",
            priority=20,
            available_at=database_now - timedelta(seconds=1),
            max_attempts=3,
        )
        invalid_job_id = await repository.enqueue(
            tenant_id=tenant.tenant_id,
            job_type="synthetic.atomic-lease",
            payload={"fixture": "invalid-duration"},
            idempotency_key="task003:atomic-lease:invalid",
            priority=10,
            available_at=database_now - timedelta(seconds=1),
            max_attempts=3,
        )

    claim_statements: list[str] = []

    def delay_claim_statement(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        if "job_claim_candidate" in statement and "UPDATE imaging_business.jobs" in statement:
            claim_statements.append(statement)
            time.sleep(0.7)

    async with factory.begin() as session:
        event.listen(database_engine.sync_engine, "before_cursor_execute", delay_claim_statement)
        try:
            claim = await SqlAlchemyJobRepository(session).claim_next(
                tenant_id=tenant.tenant_id,
                worker_id="worker-atomic",
                lease_duration=timedelta(seconds=5),
            )
        finally:
            event.remove(
                database_engine.sync_engine,
                "before_cursor_execute",
                delay_claim_statement,
            )
        assert claim is not None
        assert claim.id == claimable_job_id
        current_database_time = await session.scalar(select(func.clock_timestamp()))
        stored_claim = await session.get(JobRow, claimable_job_id)
        assert current_database_time is not None
        assert stored_claim is not None
        assert stored_claim.status == "running"
        assert stored_claim.attempt == 1
        assert stored_claim.lease_until is not None
        assert stored_claim.lease_until > current_database_time
        assert claim.lease_until == stored_claim.lease_until
    assert len(claim_statements) == 1
    normalized_claim_sql = " ".join(claim_statements[0].upper().split())
    assert "FOR UPDATE SKIP LOCKED" in normalized_claim_sql
    assert "CLOCK_TIMESTAMP" in normalized_claim_sql
    assert "CLAIM_LEASE_DURATION" in normalized_claim_sql

    async with factory.begin() as session:
        repository = SqlAlchemyJobRepository(session)
        with pytest.raises(RepositoryError, match="duration must be positive"):
            await repository.claim_next(
                tenant_id=tenant.tenant_id,
                worker_id="worker-invalid",
                lease_duration=timedelta(0),
            )
        untouched = await session.get(JobRow, invalid_job_id)
        assert untouched is not None
        assert untouched.status == "queued"
        assert untouched.attempt == 0
        assert untouched.row_version == 0

    heartbeat_statements: list[str] = []

    def delay_heartbeat_statement(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        if (
            "UPDATE imaging_business.jobs" in statement
            and "heartbeat_lease_duration" in statement
        ):
            heartbeat_statements.append(statement)
            time.sleep(0.7)

    async with factory.begin() as session:
        repository = SqlAlchemyJobRepository(session)
        event.listen(
            database_engine.sync_engine,
            "before_cursor_execute",
            delay_heartbeat_statement,
        )
        try:
            await repository.heartbeat(
                tenant_id=tenant.tenant_id,
                job_id=claim.id,
                worker_id=claim.lease_owner,
                lease_duration=timedelta(seconds=5),
                lease_token=claim.lease_token,
                expected_attempt=claim.attempt,
            )
        finally:
            event.remove(
                database_engine.sync_engine,
                "before_cursor_execute",
                delay_heartbeat_statement,
            )
        current_database_time = await session.scalar(select(func.clock_timestamp()))
        heartbeat_row = await session.get(JobRow, claim.id, populate_existing=True)
        assert current_database_time is not None
        assert heartbeat_row is not None
        assert heartbeat_row.lease_until is not None
        assert heartbeat_row.lease_until > current_database_time
        assert heartbeat_row.attempt == claim.attempt
        assert heartbeat_row.row_version == claim.row_version + 1
        valid_heartbeat_deadline = heartbeat_row.lease_until

        with pytest.raises(RepositoryError, match="duration must be positive"):
            await repository.heartbeat(
                tenant_id=tenant.tenant_id,
                job_id=claim.id,
                worker_id=claim.lease_owner,
                lease_duration=timedelta(0),
                lease_token=claim.lease_token,
                expected_attempt=claim.attempt,
            )
        unchanged = await session.get(JobRow, claim.id, populate_existing=True)
        assert unchanged is not None
        assert unchanged.lease_until == valid_heartbeat_deadline
        assert unchanged.row_version == claim.row_version + 1

        await repository.finish(
            tenant_id=tenant.tenant_id,
            job_id=claim.id,
            worker_id=claim.lease_owner,
            lease_token=claim.lease_token,
            expected_attempt=claim.attempt,
            succeeded=True,
        )
        finished = await session.get(JobRow, claim.id, populate_existing=True)
        assert finished is not None
        assert finished.status == "succeeded"
    assert len(heartbeat_statements) == 1
    normalized_heartbeat_sql = " ".join(heartbeat_statements[0].upper().split())
    assert "CLOCK_TIMESTAMP" in normalized_heartbeat_sql
    assert "HEARTBEAT_LEASE_DURATION" in normalized_heartbeat_sql


@pytest.mark.postgres
async def test_business_write_and_outbox_commit_or_rollback_together(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(database_engine, "a")
    factory = create_session_factory(database_engine)
    now = datetime(2026, 8, 6, 4, 0, tzinfo=UTC)
    async with SqlAlchemyUnitOfWork(factory) as unit:
        job_id = await unit.jobs.enqueue(
            tenant_id=tenant.tenant_id,
            job_type="synthetic.atomic",
            payload={"case": "commit"},
            idempotency_key="task003:atomic:commit",
            priority=1,
            available_at=now,
            max_attempts=1,
        )
        await unit.add_outbox_event(
            tenant_id=tenant.tenant_id,
            aggregate_type="job",
            aggregate_id=job_id,
            event_type="job.enqueued",
            payload={"jobId": str(job_id)},
        )
        await unit.commit()

    with pytest.raises(RuntimeError, match="synthetic rollback"):
        async with SqlAlchemyUnitOfWork(factory) as unit:
            rollback_job = await unit.jobs.enqueue(
                tenant_id=tenant.tenant_id,
                job_type="synthetic.atomic",
                payload={"case": "rollback"},
                idempotency_key="task003:atomic:rollback",
                priority=1,
                available_at=now,
                max_attempts=1,
            )
            await unit.add_outbox_event(
                tenant_id=tenant.tenant_id,
                aggregate_type="job",
                aggregate_id=rollback_job,
                event_type="job.enqueued",
                payload={"jobId": str(rollback_job)},
            )
            raise RuntimeError("synthetic rollback")

    async with factory() as session:
        jobs = await session.scalar(select(func.count()).select_from(JobRow))
        events = await session.scalar(select(func.count()).select_from(OutboxEventRow))
        rollback_count = await session.scalar(
            select(func.count())
            .select_from(JobRow)
            .where(JobRow.idempotency_key == "task003:atomic:rollback")
        )
    assert jobs == 1
    assert events == 1
    assert rollback_count == 0


@pytest.mark.postgres
async def test_repository_error_is_sanitized(
    postgres_urls: tuple[str, str, str],
) -> None:
    runtime_url, _, _ = postgres_urls
    marker = "task003-secret-marker"
    invalid_url = runtime_url.replace("@127.0.0.1", f"-{marker}@127.0.0.1")
    from database.config import DatabaseSettings
    from database.session import create_database_engine

    engine = create_database_engine(
        DatabaseSettings(url=invalid_url, statement_timeout_ms=1_000, ssl_mode="disable")
    )
    factory: async_sessionmaker[AsyncSession] = create_session_factory(engine)
    try:
        async with factory() as session:
            with pytest.raises(RepositoryError) as captured:
                await SqlAlchemyTenantRepository(session).get_tenant(
                    tenant_id=synthetic_uuid("tenant:error")
                )
        rendered = f"{captured.value.code} {captured.value.message} {captured.value}"
        assert marker not in rendered
        assert "postgresql" not in rendered
        assert "Users\\" not in rendered
    finally:
        await engine.dispose()

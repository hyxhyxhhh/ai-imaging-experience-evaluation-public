from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mysql_poc.scope_classification import (
    MySQLScopeClassificationRepository,
    retry_safe_mysql_transaction,
)
from mysql_poc.session import create_mysql_poc_engine, create_mysql_poc_session_factory


@pytest.fixture
async def runtime_sessions() -> async_sessionmaker[AsyncSession]:
    engine = create_mysql_poc_engine(os.environ["MYSQL_POC_RUNTIME_URL"])
    try:
        yield create_mysql_poc_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture
async def migration_sessions() -> async_sessionmaker[AsyncSession]:
    engine = create_mysql_poc_engine(os.environ["MYSQL_POC_MIGRATION_URL"])
    try:
        yield create_mysql_poc_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def clean(migration_sessions: async_sessionmaker[AsyncSession]) -> None:
    async with migration_sessions.begin() as session:
        await session.execute(text("SET @imaging_ai_scope_write = 1"))
        # Later local Phase 3 slices reference scopes.  Keep this older fixture
        # isolated without weakening the schema's runtime foreign key.
        await session.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for table in (
            "imaging_ai_phase3_scope_messages",
            "imaging_ai_phase3_scope_conversations",
            "imaging_ai_phase3_scopes",
        ):
            await session.execute(text(f"DELETE FROM {table}"))
        await session.execute(text("DELETE FROM imaging_ai_phase3_conversation_guards"))
        await session.execute(text("DELETE FROM imaging_ai_phase3_scope_guards"))
        await session.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        await session.execute(text("SET @imaging_ai_scope_write = NULL"))


async def _scope(
    sessions: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    scope_id: UUID,
    clearance: str = "S4",
    status: str = "active",
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
) -> None:
    async with sessions.begin() as session:
        await MySQLScopeClassificationRepository(session).upsert_scope(
            tenant_id=tenant_id,
            scope_id=scope_id,
            classification_clearance=clearance,
            status=status,
            valid_from=valid_from or datetime.now(UTC) - timedelta(minutes=1),
            valid_to=valid_to,
        )


async def test_scope_lifecycle_and_bidirectional_classification_invariants(
    runtime_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant_id, scope_id, conversation_id = uuid4(), uuid4(), uuid4()
    await _scope(runtime_sessions, tenant_id=tenant_id, scope_id=scope_id)
    async with runtime_sessions.begin() as session:
        repo = MySQLScopeClassificationRepository(session)
        await repo.upsert_conversation(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            permission_scope_id=scope_id,
            classification="S3",
        )
        await repo.upsert_message(
            tenant_id=tenant_id,
            message_id=uuid4(),
            conversation_id=conversation_id,
            permission_scope_id=scope_id,
            classification="S3",
        )

    async with runtime_sessions.begin() as session:
        repo = MySQLScopeClassificationRepository(session)
        with pytest.raises(OperationalError, match="existing message"):
            await repo.upsert_conversation(
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                permission_scope_id=scope_id,
                classification="S2",
            )
        with pytest.raises(OperationalError, match="existing resource"):
            await repo.upsert_scope(
                tenant_id=tenant_id,
                scope_id=scope_id,
                classification_clearance="S2",
                status="active",
                valid_from=datetime.now(UTC) - timedelta(minutes=1),
                valid_to=None,
            )

    async with runtime_sessions.begin() as session:
        with pytest.raises(OperationalError, match="scope or conversation"):
            await MySQLScopeClassificationRepository(session).upsert_message(
                tenant_id=tenant_id,
                message_id=uuid4(),
                conversation_id=conversation_id,
                permission_scope_id=scope_id,
                classification="S4",
            )


async def test_inactive_or_expired_scope_rejected_and_rollback_leaves_no_row(
    runtime_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant_id, scope_id = uuid4(), uuid4()
    await _scope(
        runtime_sessions,
        tenant_id=tenant_id,
        scope_id=scope_id,
        status="disabled",
    )
    async with runtime_sessions.begin() as session:
        with pytest.raises(OperationalError, match="active scope"):
            await MySQLScopeClassificationRepository(session).upsert_conversation(
                tenant_id=tenant_id,
                conversation_id=uuid4(),
                permission_scope_id=scope_id,
                classification="S1",
            )
    expired_scope = uuid4()
    await _scope(
        runtime_sessions,
        tenant_id=tenant_id,
        scope_id=expired_scope,
        valid_from=datetime.now(UTC) - timedelta(hours=2),
        valid_to=datetime.now(UTC) - timedelta(hours=1),
    )
    active_scope = uuid4()
    await _scope(runtime_sessions, tenant_id=tenant_id, scope_id=active_scope)
    conversation_id = uuid4()
    async with runtime_sessions() as session:
        await session.begin()
        await MySQLScopeClassificationRepository(session).upsert_conversation(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            permission_scope_id=active_scope,
            classification="S1",
        )
        await session.rollback()
    async with runtime_sessions() as session:
        assert (
            await session.scalar(text("SELECT COUNT(*) FROM imaging_ai_phase3_scope_conversations"))
            == 0
        )


async def test_procedure_serializes_concurrent_message_and_conversation_downgrade(
    runtime_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant_id, scope_id, conversation_id = uuid4(), uuid4(), uuid4()
    await _scope(runtime_sessions, tenant_id=tenant_id, scope_id=scope_id)
    async with runtime_sessions.begin() as session:
        await MySQLScopeClassificationRepository(session).upsert_conversation(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            permission_scope_id=scope_id,
            classification="S3",
        )

    async def write_message() -> bool:
        async with runtime_sessions.begin() as session:
            try:
                await MySQLScopeClassificationRepository(session).upsert_message(
                    tenant_id=tenant_id,
                    message_id=uuid4(),
                    conversation_id=conversation_id,
                    permission_scope_id=scope_id,
                    classification="S3",
                )
                return True
            except OperationalError:
                return False

    async def downgrade() -> bool:
        async with runtime_sessions.begin() as session:
            try:
                await MySQLScopeClassificationRepository(session).upsert_conversation(
                    tenant_id=tenant_id,
                    conversation_id=conversation_id,
                    permission_scope_id=scope_id,
                    classification="S2",
                )
                return True
            except OperationalError:
                return False

    assert sorted(await asyncio.gather(write_message(), downgrade())) == [False, True]


async def test_direct_dml_is_rejected_by_privilege_and_trigger(
    runtime_sessions: async_sessionmaker[AsyncSession],
    migration_sessions: async_sessionmaker[AsyncSession],
) -> None:
    values = {"tenant": uuid4().bytes, "scope": uuid4().bytes}
    statement = text(
        "INSERT INTO imaging_ai_phase3_scopes "
        "(tenant_id, id, classification_clearance, status, valid_from) "
        "VALUES (:tenant, :scope, 'S1', 'active', UTC_TIMESTAMP(6))"
    )
    async with runtime_sessions() as session:
        with pytest.raises(OperationalError):
            await session.execute(statement, values)
        await session.rollback()
    async with migration_sessions() as session:
        with pytest.raises(OperationalError, match="controlled procedure"):
            await session.execute(statement, values)
        await session.rollback()


async def test_retry_recovers_from_real_1205_with_a_fresh_transaction(
    runtime_sessions: async_sessionmaker[AsyncSession],
    migration_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant_id, scope_id = uuid4(), uuid4()
    await _scope(runtime_sessions, tenant_id=tenant_id, scope_id=scope_id)
    holder = migration_sessions()
    await holder.begin()
    await holder.execute(
        text(
            "SELECT scope_id FROM imaging_ai_phase3_scope_guards "
            "WHERE tenant_id = :tenant AND scope_id = :scope FOR UPDATE"
        ),
        {"tenant": tenant_id.bytes, "scope": scope_id.bytes},
    )
    calls = 0
    conversation_id = uuid4()

    async def operation() -> str:
        nonlocal calls
        calls += 1
        async with runtime_sessions() as session:
            await session.execute(text("SET SESSION innodb_lock_wait_timeout = 1"))
            await session.commit()
            async with session.begin():
                await MySQLScopeClassificationRepository(session).upsert_conversation(
                    tenant_id=tenant_id,
                    conversation_id=conversation_id,
                    permission_scope_id=scope_id,
                    classification="S1",
                )
        return "ok"

    async def release_holder() -> None:
        await asyncio.sleep(1.1)
        await holder.rollback()

    releaser = asyncio.create_task(release_holder())
    try:
        assert await retry_safe_mysql_transaction(operation) == "ok"
    finally:
        await releaser
        await holder.close()
    assert calls == 2

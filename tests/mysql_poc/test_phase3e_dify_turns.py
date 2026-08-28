from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mysql_poc.dify_turns import MySQLDifyTurnRepository
from mysql_poc.scope_classification import MySQLScopeClassificationRepository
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
        await session.execute(text("SET @imaging_ai_dify_write = 1"))
        await session.execute(text("DELETE FROM imaging_ai_phase3_dify_turns"))
        await session.execute(text("DELETE FROM imaging_ai_phase3_dify_provider_guards"))
        await session.execute(text("SET @imaging_ai_dify_write = NULL"))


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


async def _turn(
    runtime: async_sessionmaker[AsyncSession],
    tenant: UUID,
    scope: UUID,
    owner: UUID | None = None,
    conversation: UUID | None = None,
    ref: str = "turn",
) -> tuple[UUID, UUID, UUID]:
    owner, conversation, turn = owner or uuid4(), conversation or uuid4(), uuid4()
    async with runtime.begin() as session:
        repo = MySQLDifyTurnRepository(session)
        await repo.create(
            tenant_id=tenant,
            turn_id=turn,
            owner_id=owner,
            scope_id=scope,
            classification="S2",
            conversation_id=conversation,
            user_message_id=uuid4(),
            assistant_message_id=uuid4(),
            turn_ref=ref,
            conversation_ref=f"conversation:{ref}",
        )
    return turn, owner, conversation


async def _dispatch(runtime: async_sessionmaker[AsyncSession], tenant: UUID, turn: UUID) -> None:
    async with runtime.begin() as session:
        await MySQLDifyTurnRepository(session).dispatch(tenant, turn)


async def test_legal_state_machine_and_direct_dml_are_rejected(
    runtime: async_sessionmaker[AsyncSession],
) -> None:
    tenant, scope = uuid4(), uuid4()
    await _scope(runtime, tenant, scope)
    turn, _, _ = await _turn(runtime, tenant, scope)
    async with runtime.begin() as session:
        repo = MySQLDifyTurnRepository(session)
        with pytest.raises(OperationalError, match="illegal Dify state"):
            await repo.complete(
                tenant_id=tenant,
                turn_id=turn,
                provider_conversation_id="p",
                provider_message_id="m",
                provider_task_id="t",
                source_capability="context_read",
                query_intent="answer",
                result_id=uuid4(),
            )
    await _dispatch(runtime, tenant, turn)
    async with runtime.begin() as session:
        await MySQLDifyTurnRepository(session).complete(
            tenant_id=tenant,
            turn_id=turn,
            provider_conversation_id="p",
            provider_message_id="m",
            provider_task_id="t",
            source_capability="context_read",
            query_intent="answer",
            result_id=uuid4(),
        )
    async with runtime() as session:
        with pytest.raises(OperationalError):
            await session.execute(
                text("UPDATE imaging_ai_phase3_dify_turns SET conversation_id=conversation_id")
            )
        await session.rollback()
        with pytest.raises(OperationalError, match="illegal Dify state"):
            await MySQLDifyTurnRepository(session).fail(tenant, turn)


async def test_provider_conversation_owner_race_and_message_unique(
    runtime: async_sessionmaker[AsyncSession],
) -> None:
    tenant, scope = uuid4(), uuid4()
    await _scope(runtime, tenant, scope)
    first, _, _ = await _turn(runtime, tenant, scope, ref="first")
    second, _, _ = await _turn(runtime, tenant, scope, ref="second")
    await _dispatch(runtime, tenant, first)
    await _dispatch(runtime, tenant, second)

    async def complete(turn: UUID, message: str) -> BaseException | None:
        try:
            async with runtime.begin() as session:
                await MySQLDifyTurnRepository(session).complete(
                    tenant_id=tenant,
                    turn_id=turn,
                    provider_conversation_id="shared-provider",
                    provider_message_id=message,
                    provider_task_id=f"task-{message}",
                    source_capability="context_read",
                    query_intent="answer",
                    result_id=uuid4(),
                )
        except BaseException as error:
            return error
        return None

    results = await asyncio.gather(complete(first, "m1"), complete(second, "m2"))
    assert sum(result is None for result in results) == 1
    assert any(isinstance(result, OperationalError) for result in results)
    third, owner, conversation = await _turn(
        runtime, tenant, scope, owner=uuid4(), conversation=uuid4(), ref="third"
    )
    await _dispatch(runtime, tenant, third)
    async with runtime.begin() as session:
        with pytest.raises(OperationalError, match="belongs to another"):
            await MySQLDifyTurnRepository(session).complete(
                tenant_id=tenant,
                turn_id=third,
                provider_conversation_id="shared-provider",
                provider_message_id="m3",
                provider_task_id="task-m3",
                source_capability="context_read",
                query_intent="answer",
                result_id=uuid4(),
            )
    assert owner != conversation


async def test_duplicate_rollback_and_invalid_scope(
    runtime: async_sessionmaker[AsyncSession],
) -> None:
    tenant, scope = uuid4(), uuid4()
    await _scope(runtime, tenant, scope)
    turn, _, _ = await _turn(runtime, tenant, scope, ref="rollback")
    async with runtime() as session:
        await session.begin()
        await MySQLDifyTurnRepository(session).dispatch(tenant, turn)
        await session.rollback()
    async with runtime() as session:
        assert (
            await session.scalar(
                text(
                    "SELECT status FROM imaging_ai_phase3_dify_turns WHERE tenant_id=:t AND id=:i"
                ),
                {"t": tenant.bytes, "i": turn.bytes},
            )
            == "pending"
        )
    with pytest.raises(IntegrityError):
        await _turn(runtime, tenant, scope, ref="rollback")
    restricted_scope = uuid4()
    await _scope(runtime, tenant, restricted_scope, clearance="S1")
    with pytest.raises(OperationalError, match="exceeds active scope"):
        await _turn(runtime, tenant, restricted_scope, ref="restricted")

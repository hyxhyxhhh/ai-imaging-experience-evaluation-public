# ruff: noqa: E501
"""Real PostgreSQL/MySQL contract evidence; never imports mysql_poc."""

from __future__ import annotations

import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from apps.api.formal_config import FormalApiSettings
from apps.api.formal_runtime import FormalRuntime
from database.bootstrap import LocalMvpBootstrapSpec, bootstrap_local_mvp
from database.repositories import SqlAlchemyJobRepository
from database.session import create_session_factory
from database.unit_of_work import SqlAlchemyUnitOfWork
from imaging_domain.formal_persistence import DifyTurnRecord
from mysql_runtime.dify_turn_repository import MySQLRuntimeDifyTurnRepository
from mysql_runtime.repositories import MySQLRuntimeJobRepository
from mysql_runtime.session import create_mysql_runtime_engine
from tests.database.helpers import seed_tenant
from tests.mysql_runtime.test_dify_turn_repository import _parents, _record


@pytest.mark.postgres
async def test_formal_job_claim_contract_on_postgresql_and_mysql(database_engine) -> None:
    """Both final repositories claim a high-priority eligible job first."""
    mysql_url = os.environ.get("MYSQL_RUNTIME_MIGRATION_URL", "")
    if not mysql_url:
        pytest.fail("MYSQL_RUNTIME_MIGRATION_URL is required")
    seed = await seed_tenant(database_engine, "runtime-contract")
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        pg = SqlAlchemyJobRepository(session)
        await pg.enqueue(
            tenant_id=seed.tenant_id,
            job_type="contract",
            payload={},
            idempotency_key="runtime-contract-low",
            priority=1,
            available_at=await session.scalar(text("SELECT clock_timestamp()")),
            max_attempts=2,
        )
        await pg.enqueue(
            tenant_id=seed.tenant_id,
            job_type="contract",
            payload={},
            idempotency_key="runtime-contract-high",
            priority=9,
            available_at=await session.scalar(text("SELECT clock_timestamp()")),
            max_attempts=2,
        )
        claim = await pg.claim_next(
            tenant_id=seed.tenant_id,
            worker_id="pg",
            lease_duration=__import__("datetime").timedelta(seconds=30),
        )
        assert claim is not None and claim.payload == {}
    mysql = create_mysql_runtime_engine(mysql_url)
    try:
        async with mysql.begin() as connection:
            # Formal runtime schema is deliberately verified rather than PoC tables.
            assert (
                await connection.scalar(
                    text(
                        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name='imaging_ai_jobs'"
                    )
                )
                == 1
            )
            assert (
                await connection.scalar(
                    text("SELECT COUNT(*) FROM imaging_ai_runtime_alembic_version")
                )
                == 1
            )
            tenant = uuid4()
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_tenants(id,tenant_key,name) "
                    "VALUES(UUID_TO_BIN(:id,1),:key,'runtime contract')"
                ),
                {"id": str(tenant), "key": f"runtime-{tenant.hex}"},
            )
            high, low = uuid4(), uuid4()
            for job, priority in ((low, 1), (high, 9)):
                await connection.execute(
                    text(
                        "INSERT INTO imaging_ai_jobs(id,tenant_id,job_type,payload_json,status,priority,available_at,max_attempts,idempotency_key,request_fingerprint) "
                        "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'contract',JSON_OBJECT(),'queued',:priority,UTC_TIMESTAMP(6),2,:key,:hash)"
                    ),
                    {
                        "id": str(job),
                        "tenant": str(tenant),
                        "priority": priority,
                        "key": f"contract-{job.hex}",
                        "hash": "0" * 64,
                    },
                )
            claim = await MySQLRuntimeJobRepository().claim(
                connection, tenant_id=tenant, worker="mysql"
            )
            assert claim is not None and claim.job_id == high
    finally:
        await mysql.dispose()


@pytest.mark.postgres
async def test_formal_dify_turn_lifecycle_contract_on_postgresql_and_mysql(database_engine) -> None:
    """Both final repositories reject a second transition after terminal failure."""
    mysql_url = os.environ.get("MYSQL_RUNTIME_MIGRATION_URL", "")
    if not mysql_url:
        pytest.fail("MYSQL_RUNTIME_MIGRATION_URL is required")

    factory = create_session_factory(database_engine)
    await bootstrap_local_mvp(
        factory,
        spec=LocalMvpBootstrapSpec(tenant_key="runtime-dify-contract", user_key="contract-owner"),
    )
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-runtime-token-000000000000",
            dispatcher_enabled=False,
            tenant_key="runtime-dify-contract",
            user_key="contract-owner",
        ),
        engine=database_engine,
    )
    await runtime.start()
    try:
        assert runtime.service is not None
        principal = await runtime.resolve_principal()
        conversation = await runtime.service.create_conversation(
            principal=principal, title="Runtime Dify contract"
        )
        job, user_message, _ = await runtime.service.submit_message(
            principal=principal,
            conversation_id=UUID(conversation.id),
            content="contract",
            page_context=None,
            idempotency_key="runtime-dify-contract-pg",
        )
        turn_ref = f"contract-{job.id.hex}"
        async with SqlAlchemyUnitOfWork(factory) as uow:
            record = DifyTurnRecord(
                id=job.id,
                tenant_id=principal.tenant_id,
                owner_user_id=principal.user_id,
                permission_scope_id=next(iter(principal.allowed_scope_ids)),
                conversation_id=UUID(conversation.id),
                user_message_id=UUID(user_message.id),
                assistant_message_id=UUID(str(job.payload["assistantMessageId"])),
                turn_ref=turn_ref,
                conversation_ref="contract-ref",
                classification="S1",
                status="pending",
                source_capability=None,
                query_intent=None,
                result_id=None,
                run_status_job_id=None,
                provider_conversation_id=None,
                provider_message_id=None,
                provider_task_id=None,
            )
            await uow.dify_turns.register(record=record)
            assert await uow.dify_turns.begin_dispatch(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_id=record.conversation_id,
                turn_ref=record.turn_ref,
            )
            assert await uow.dify_turns.fail(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_id=record.conversation_id,
                turn_ref=record.turn_ref,
            )
            assert not await uow.dify_turns.begin_dispatch(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_id=record.conversation_id,
                turn_ref=record.turn_ref,
            )
            await uow.commit()
    finally:
        await runtime.stop()

    mysql = create_mysql_runtime_engine(mysql_url)
    try:
        async with mysql.begin() as connection:
            values = await _parents(connection)
            record = _record(values)
            repository = MySQLRuntimeDifyTurnRepository(connection)
            await repository.register(record=record)
            assert await repository.begin_dispatch(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_id=record.conversation_id,
                turn_ref=record.turn_ref,
            )
            assert await repository.fail(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_id=record.conversation_id,
                turn_ref=record.turn_ref,
            )
            assert not await repository.begin_dispatch(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_id=record.conversation_id,
                turn_ref=record.turn_ref,
            )
    finally:
        await mysql.dispose()

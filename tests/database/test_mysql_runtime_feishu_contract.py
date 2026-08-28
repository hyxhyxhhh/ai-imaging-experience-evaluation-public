"""Real PostgreSQL/MySQL contract evidence for deployed Feishu ingress facts."""

from __future__ import annotations

import asyncio
import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from contracts.feishu import FeishuCardDeliveryStatus, FeishuIngressDecision, FeishuIngressStatus
from database.feishu_repository import SqlAlchemyFeishuIngressRepository
from database.session import create_session_factory
from imaging_domain.feishu_persistence import FeishuIngressDraft
from imaging_domain.feishu_service import FeishuInboundService
from mysql_runtime.feishu_repository import (
    MySQLRuntimeFeishuIngressRepository,
    MySQLRuntimeFeishuOutboundRepository,
)
from mysql_runtime.session import create_mysql_runtime_engine
from mysql_runtime.unit_of_work import create_mysql_runtime_formal_uow_factory
from provider_adapters.feishu_fake import FakeFeishuSdkEventAdapter
from tests.contracts.test_feishu_contracts import feishu_event_payload
from tests.database.test_feishu_inbound import _payload, _seed_feishu, _service
from tests.database.test_feishu_outbound import _accept_ingress, _outbound_factory
from tests.mysql_runtime.test_feishu_repository import _graph


def _draft() -> FeishuIngressDraft:
    identifier = uuid4()
    return FeishuIngressDraft(
        id=identifier,
        event_id=f"event-{identifier}",
        message_id=f"message-{identifier}",
        app_id="contract-app",
        tenant_key="contract-tenant",
        sender_open_id="contract-open-id",
        sender_type="user",
        chat_id="contract-chat",
        chat_type="group",
        schema_version="2.0",
        event_type="im.message.receive_v1",
        message_type="text",
        content_sha256="a" * 64,
        event_fingerprint="b" * 64,
        message_fingerprint="c" * 64,
        trace_id=f"trace-{identifier}",
        audit={},
        received_at=datetime.now(UTC),
    )


@pytest.mark.postgres
async def test_feishu_ingress_event_replay_contract_on_postgresql_and_mysql(
    database_engine,
) -> None:
    mysql_url = os.environ.get("MYSQL_RUNTIME_MIGRATION_URL", "")
    if not mysql_url:
        pytest.fail("MYSQL_RUNTIME_MIGRATION_URL is required")
    pg_draft = _draft()
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        repository = SqlAlchemyFeishuIngressRepository(session)
        pg_first = await repository.register_event(draft=pg_draft)
        pg_replay = await repository.register_event(draft=pg_draft)
    mysql = create_mysql_runtime_engine(mysql_url)
    try:
        mysql_draft = _draft()
        async with mysql.begin() as connection:
            repository = MySQLRuntimeFeishuIngressRepository(connection)
            mysql_first = await repository.register_event(draft=mysql_draft)
            mysql_replay = await repository.register_event(draft=mysql_draft)
        assert not pg_first.replay and pg_replay.replay
        assert not mysql_first.replay and mysql_replay.replay
        assert pg_replay.replay_decision == mysql_replay.replay_decision
    finally:
        await mysql.dispose()


@pytest.mark.postgres
async def test_feishu_delivery_retry_and_attempt_contract_on_postgresql_and_mysql(
    database_engine,
    migration_engine,
) -> None:
    """Both formal repositories persist the same retryable delivery outcome."""
    mysql_url = os.environ.get("MYSQL_RUNTIME_MIGRATION_URL", "")
    runtime_url = os.environ.get("MYSQL_RUNTIME_RUNTIME_URL", "")
    if not mysql_url or not runtime_url:
        pytest.fail("MYSQL runtime URLs are required")
    _tenant, ingress = await _accept_ingress(
        database_engine, migration_engine, key=f"contract-delivery-{uuid4().hex}", group=False
    )
    now = datetime.now(UTC)
    pg_factory = _outbound_factory(database_engine)
    async with pg_factory() as uow:
        delivery = await uow.feishu_outbound.ensure_delivery(
            ingress_id=ingress.id, now=now, max_attempts=3
        )
        assert delivery is not None
        await uow.commit()
    async with pg_factory() as uow:
        pg_claim = await uow.feishu_outbound.claim_next(
            worker_id="pg-contract-worker", now=now, lease_seconds=30
        )
        assert pg_claim is not None
        pg_retry = await uow.feishu_outbound.mark_failure(
            claim=pg_claim,
            failure_code="TEMPORARY",
            retry_at=now + timedelta(seconds=1),
            now=now,
        )
        pg_attempts = await uow.feishu_outbound.list_attempts(delivery_id=pg_retry.id)
        await uow.commit()
    migration = create_mysql_runtime_engine(mysql_url)
    runtime = create_mysql_runtime_engine(runtime_url)
    try:
        async with migration.begin() as connection:
            *_parents, mysql_delivery_id = await _graph(connection)
        async with runtime.begin() as connection:
            repository = MySQLRuntimeFeishuOutboundRepository(connection)
            mysql_claim = await repository.claim_next(
                worker_id="mysql-contract-worker", now=now, lease_seconds=30
            )
            assert mysql_claim is not None and mysql_claim.delivery.id == mysql_delivery_id
            mysql_retry = await repository.mark_failure(
                claim=mysql_claim,
                failure_code="TEMPORARY",
                retry_at=now + timedelta(seconds=1),
                now=now,
            )
            mysql_attempts = await repository.list_attempts(delivery_id=mysql_delivery_id)
        assert pg_retry.status is FeishuCardDeliveryStatus.RETRYABLE
        assert mysql_retry.status is FeishuCardDeliveryStatus.RETRYABLE
        assert pg_attempts[-1].outcome == mysql_attempts[-1].outcome == "retry_scheduled"
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.postgres
async def test_feishu_ingress_ignored_transition_contract_on_postgresql_and_mysql(
    database_engine,
) -> None:
    """Both formal adapters retain the same terminal ingress decision."""
    mysql_url = os.environ.get("MYSQL_RUNTIME_MIGRATION_URL", "")
    if not mysql_url:
        pytest.fail("MYSQL_RUNTIME_MIGRATION_URL is required")
    factory = create_session_factory(database_engine)
    pg_draft = _draft()
    async with factory.begin() as session:
        repository = SqlAlchemyFeishuIngressRepository(session)
        registered = await repository.register_event(draft=pg_draft)
        pg_record = await repository.mark_decision(
            ingress_id=registered.record.id,
            tenant_id=None,
            status=FeishuIngressStatus.IGNORED,
            decision=FeishuIngressDecision.GROUP_NOT_MENTIONED,
            processed_at=datetime.now(UTC),
            content_sha256="d" * 64,
        )
    mysql = create_mysql_runtime_engine(mysql_url)
    try:
        mysql_draft = _draft()
        async with mysql.begin() as connection:
            repository = MySQLRuntimeFeishuIngressRepository(connection)
            registered = await repository.register_event(draft=mysql_draft)
            mysql_record = await repository.mark_decision(
                ingress_id=registered.record.id,
                tenant_id=None,
                status=FeishuIngressStatus.IGNORED,
                decision=FeishuIngressDecision.GROUP_NOT_MENTIONED,
                processed_at=datetime.now(UTC),
                content_sha256="d" * 64,
            )
        assert (pg_record.status, pg_record.decision, pg_record.tenant_id) == (
            mysql_record.status,
            mysql_record.decision,
            mysql_record.tenant_id,
        )
    finally:
        await mysql.dispose()


@pytest.mark.postgres
async def test_feishu_callback_command_submission_contract_on_postgresql_and_mysql(
    database_engine,
    migration_engine,
) -> None:
    """Both deployed routes atomically accept one command and expose the same ACK."""
    mysql_url = os.environ.get("MYSQL_RUNTIME_MIGRATION_URL", "")
    runtime_url = os.environ.get("MYSQL_RUNTIME_RUNTIME_URL", "")
    if not mysql_url or not runtime_url:
        pytest.fail("MYSQL runtime URLs are required")
    key = f"contract-callback-{uuid4().hex}"
    await _seed_feishu(migration_engine, key)
    pg_ack = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(_payload(key))
    migration = create_mysql_runtime_engine(mysql_url)
    runtime = create_mysql_runtime_engine(runtime_url)
    try:
        async with migration.begin() as connection:
            tenant, user, scope, _conversation, app, _ingress, _job, _delivery = await _graph(
                connection
            )
            await MySQLRuntimeFeishuIngressRepository(connection).bind_identity(
                binding_id=uuid4(),
                tenant_id=tenant,
                app_id=str(app),
                open_id="contract-callback-user",
                user_id=user,
                permission_scope_id=scope,
            )
        payload = deepcopy(feishu_event_payload())
        header, event = payload["header"], payload["event"]
        assert isinstance(header, dict) and isinstance(event, dict)
        sender, message = event["sender"], event["message"]
        assert isinstance(sender, dict) and isinstance(message, dict)
        sender_id = sender["sender_id"]
        assert isinstance(sender_id, dict)
        header.update(
            {
                "event_id": f"evt-{uuid4()}",
                "app_id": str(app),
                "tenant_key": f"feishu-{tenant.hex}",
            }
        )
        sender["tenant_key"] = f"feishu-{tenant.hex}"
        sender_id["open_id"] = "contract-callback-user"
        message.update({"message_id": f"msg-{uuid4()}", "chat_id": "contract-direct"})
        mysql_ack = await FakeFeishuSdkEventAdapter(
            FeishuInboundService(create_mysql_runtime_formal_uow_factory(runtime))
        ).handle(payload)
        assert (pg_ack.status, pg_ack.decision) == (mysql_ack.status, mysql_ack.decision)
        mysql_replay = await FakeFeishuSdkEventAdapter(
            FeishuInboundService(create_mysql_runtime_formal_uow_factory(runtime))
        ).handle(payload)
        pg_replay = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(_payload(key))
        assert (pg_replay.status, pg_replay.decision) == (
            mysql_replay.status,
            mysql_replay.decision,
        )
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.postgres
async def test_feishu_callback_budget_rollback_contract_on_postgresql_and_mysql(
    database_engine,
    migration_engine,
) -> None:
    """A callback budget expiry leaves no partial command facts in either engine."""
    mysql_url = os.environ.get("MYSQL_RUNTIME_MIGRATION_URL", "")
    runtime_url = os.environ.get("MYSQL_RUNTIME_RUNTIME_URL", "")
    if not mysql_url or not runtime_url:
        pytest.fail("MYSQL runtime URLs are required")

    async def delay() -> None:
        await asyncio.sleep(3.2)

    key = f"contract-callback-timeout-{uuid4().hex}"
    await _seed_feishu(migration_engine, key)
    pg_ack = await FakeFeishuSdkEventAdapter(
        _service(database_engine, after_command_submission=delay)
    ).handle(_payload(key))
    migration = create_mysql_runtime_engine(mysql_url)
    runtime = create_mysql_runtime_engine(runtime_url)
    try:
        async with migration.begin() as connection:
            tenant, user, scope, _conversation, app, _ingress, _job, _delivery = await _graph(
                connection
            )
            await MySQLRuntimeFeishuIngressRepository(connection).bind_identity(
                binding_id=uuid4(),
                tenant_id=tenant,
                app_id=str(app),
                open_id="contract-timeout-user",
                user_id=user,
                permission_scope_id=scope,
            )
            tables = (
                "imaging_ai_feishu_ingress",
                "imaging_ai_conversations",
                "imaging_ai_conversation_messages",
                "imaging_ai_jobs",
                "imaging_ai_outbox_events",
            )
            baseline = {
                table: int(await connection.scalar(text(f"SELECT COUNT(*) FROM {table}")) or 0)
                for table in tables
            }
        payload = deepcopy(feishu_event_payload())
        header, event = payload["header"], payload["event"]
        assert isinstance(header, dict) and isinstance(event, dict)
        sender, message = event["sender"], event["message"]
        assert isinstance(sender, dict) and isinstance(message, dict)
        sender_id = sender["sender_id"]
        assert isinstance(sender_id, dict)
        header.update(
            {
                "event_id": f"evt-{uuid4()}",
                "app_id": str(app),
                "tenant_key": f"feishu-{tenant.hex}",
            }
        )
        sender["tenant_key"] = f"feishu-{tenant.hex}"
        sender_id["open_id"] = "contract-timeout-user"
        message.update({"message_id": f"msg-{uuid4()}", "chat_id": "contract-direct"})
        mysql_ack = await FakeFeishuSdkEventAdapter(
            FeishuInboundService(
                create_mysql_runtime_formal_uow_factory(runtime),
                after_command_submission=delay,
            )
        ).handle(payload)
        assert (pg_ack.status, pg_ack.decision) == (mysql_ack.status, mysql_ack.decision)
        async with migration.connect() as connection:
            actual = {
                table: int(await connection.scalar(text(f"SELECT COUNT(*) FROM {table}")) or 0)
                for table in tables
            }
        assert actual == baseline
    finally:
        await migration.dispose()
        await runtime.dispose()

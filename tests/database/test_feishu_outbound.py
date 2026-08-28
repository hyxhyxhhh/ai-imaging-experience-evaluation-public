"""Real PostgreSQL proofs for offline Feishu card projection and delivery facts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from contracts.feishu import FeishuCardDeliveryStatus, FeishuCardProjection, FeishuCardStage
from database.models import (
    FeishuAppBindingRow,
    FeishuCardDeliveryAttemptRow,
    FeishuCardDeliveryRow,
    FeishuIngressEventRow,
    OutboxEventRow,
)
from database.session import create_session_factory
from database.unit_of_work import SqlAlchemyUnitOfWork
from imaging_domain.feishu_outbound import (
    FeishuCardDispatcher,
    FeishuCardProjector,
    FeishuDispatcherCrash,
)
from imaging_domain.feishu_outbound_persistence import FeishuOutboundUnitOfWorkFactory
from provider_adapters.feishu_delivery_fake import FakeFeishuCardClient
from provider_adapters.feishu_fake import FakeFeishuSdkEventAdapter
from tests.database.helpers import TenantSeed
from tests.database.test_feishu_inbound import _payload, _seed_feishu, _service

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("clean_database")]


class _Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 8, 11, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += timedelta(seconds=seconds)


def _outbound_factory(engine: AsyncEngine) -> FeishuOutboundUnitOfWorkFactory:
    session_factory = create_session_factory(engine)
    return cast(FeishuOutboundUnitOfWorkFactory, lambda: SqlAlchemyUnitOfWork(session_factory))


async def _accept_ingress(
    engine: AsyncEngine,
    seed_engine: AsyncEngine,
    *,
    key: str,
    group: bool,
) -> tuple[TenantSeed, FeishuIngressEventRow]:
    tenant = await _seed_feishu(seed_engine, key)
    payload = _payload(key)
    if group:
        message = cast(dict[str, object], cast(dict[str, object], payload["event"])["message"])
        message.update(
            {
                "chat_type": "group",
                "chat_id": f"oc_{key}_group",
                "content": '{"text":"@_user_1 show public result"}',
                "mentions": [
                    {
                        "key": "@_user_1",
                        "id": {"open_id": f"ou_{key}_bot"},
                        "name": "Synthetic Bot",
                        "tenant_key": f"tenant_{key}",
                    }
                ],
            }
        )
    acknowledgement = await FakeFeishuSdkEventAdapter(_service(engine)).handle(payload)
    assert acknowledgement.status == "accepted"
    async with create_session_factory(engine)() as session:
        ingress = await session.scalar(
            select(FeishuIngressEventRow).where(
                FeishuIngressEventRow.event_id == f"evt_001_{key}"
            )
        )
    assert ingress is not None
    return tenant, ingress


@pytest.mark.parametrize("group", [False, True])
async def test_direct_and_internal_group_share_one_public_initial_card(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
    group: bool,
) -> None:
    _, ingress = await _accept_ingress(
        database_engine,
        migration_engine,
        key=f"outbound-{'group' if group else 'direct'}",
        group=group,
    )
    clock = _Clock()
    factory = _outbound_factory(database_engine)
    projection = await FeishuCardProjector(factory, now=clock).project_ingress(
        ingress_id=ingress.id
    )
    assert projection is not None
    client = FakeFeishuCardClient()
    delivered = await FeishuCardDispatcher(factory, client, enabled=True, now=clock).dispatch_once()
    assert delivered is not None
    assert delivered.status is FeishuCardDeliveryStatus.DELIVERED
    assert delivered.initial_reply_message_id is not None
    assert delivered.card_message_id is not None
    assert [(call.operation, call.projection.stage) for call in client.calls] == [
        ("initial_reply_and_card", FeishuCardStage.QUEUED)
    ]
    async with create_session_factory(database_engine)() as session:
        delivery_count = await session.scalar(
            select(func.count()).select_from(FeishuCardDeliveryRow)
        )
        attempt_count = await session.scalar(
            select(func.count()).select_from(FeishuCardDeliveryAttemptRow)
        )
        can_delete = await session.scalar(
            select(
                func.has_table_privilege(
                    "imaging_business.feishu_card_deliveries", "DELETE"
                )
            )
        )
    assert delivery_count == 1
    assert attempt_count == 1
    assert can_delete is False


async def test_crash_after_platform_success_reuses_stable_uuid_on_restart(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    _, ingress = await _accept_ingress(
        database_engine,
        migration_engine,
        key="outbound-crash",
        group=False,
    )
    clock = _Clock()
    factory = _outbound_factory(database_engine)
    await FeishuCardProjector(factory, now=clock).project_ingress(ingress_id=ingress.id)
    client = FakeFeishuCardClient()

    async def crash_after_send(*_: object) -> None:
        raise FeishuDispatcherCrash

    with pytest.raises(FeishuDispatcherCrash):
        await FeishuCardDispatcher(
            factory,
            client,
            enabled=True,
            now=clock,
            after_platform_success=crash_after_send,
        ).dispatch_once()
    assert len(client.calls) == 1
    clock.advance(31)
    recovered = await FeishuCardDispatcher(factory, client, enabled=True, now=clock).dispatch_once()
    assert recovered is not None
    assert recovered.card_message_id is not None
    assert len(client.calls) == 1


async def test_worker_discovery_is_bounded_and_respects_committed_cursor_and_kill_switch(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    _, ingress = await _accept_ingress(
        database_engine,
        migration_engine,
        key="outbound-worker-discovery",
        group=False,
    )
    factory = _outbound_factory(database_engine)
    async with factory() as uow:
        discovered = await uow.feishu_outbound.list_projectable_ingress_ids(limit=1)
        await uow.commit()
    assert discovered == (ingress.id,)

    clock = _Clock()
    initial_projection = await FeishuCardProjector(factory, now=clock).project_ingress(
        ingress_id=ingress.id
    )
    assert initial_projection is not None
    assert initial_projection.last_public_event_id is not None
    async with factory() as uow:
        after_projection = await uow.feishu_outbound.list_projectable_ingress_ids(limit=1)
        await uow.commit()
    assert after_projection == ()

    assert ingress.tenant_id is not None
    assert ingress.conversation_id is not None
    async with create_session_factory(database_engine)() as session:
        anchor_created_at = await session.scalar(
            select(OutboxEventRow.created_at).where(
                OutboxEventRow.id == initial_projection.last_public_event_id
            )
        )
    assert anchor_created_at is not None
    async with create_session_factory(database_engine).begin() as session:
        session.add(
            OutboxEventRow(
                id=uuid4(),
                tenant_id=ingress.tenant_id,
                aggregate_type="Conversation",
                aggregate_id=ingress.conversation_id,
                event_type="conversation.analysis.started",
                payload_json={
                    "status": "running",
                    "correlationId": str(ingress.command_id),
                    "resourceRefs": [str(ingress.command_id)],
                    "progress": {"stage": "understanding"},
                },
                created_at=anchor_created_at + timedelta(microseconds=1),
            )
        )
    async with factory() as uow:
        with_new_event = await uow.feishu_outbound.list_projectable_ingress_ids(limit=1)
        await uow.commit()
    assert with_new_event == (ingress.id,)

    async with create_session_factory(migration_engine).begin() as session:
        await session.execute(
            update(FeishuAppBindingRow)
            .where(FeishuAppBindingRow.app_id == ingress.app_id)
            .values(status="disabled")
        )
    async with factory() as uow:
        after_disable = await uow.feishu_outbound.list_projectable_ingress_ids(limit=1)
        disabled_claim = await uow.feishu_outbound.claim_next(
            worker_id="synthetic-worker",
            now=clock() + timedelta(seconds=2),
            lease_seconds=30,
        )
        await uow.commit()
    assert after_disable == ()
    assert disabled_claim is None


async def test_migration_constraints_prevent_stage_regression_and_final_overwrite(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    _, ingress = await _accept_ingress(
        database_engine,
        migration_engine,
        key="outbound-constraints",
        group=False,
    )
    clock = _Clock()
    factory = _outbound_factory(database_engine)
    delivery = await FeishuCardProjector(factory, now=clock).project_ingress(ingress_id=ingress.id)
    assert delivery is not None
    delivered = await FeishuCardDispatcher(
        factory, FakeFeishuCardClient(), enabled=True, now=clock
    ).dispatch_once()
    assert delivered is not None
    composing = FeishuCardProjection(
        stage="composing",
        title="Composing",
        public_markdown="Public composing status.",
        trace_id=delivery.trace_id,
        request_id=delivery.request_id,
    )
    final = FeishuCardProjection(
        stage="final",
        title="Final",
        public_markdown="Approved public result.",
        trace_id=delivery.trace_id,
        request_id=delivery.request_id,
    )
    session_factory = create_session_factory(database_engine)
    async with session_factory.begin() as session:
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.execute(
                    update(FeishuCardDeliveryRow)
                    .where(FeishuCardDeliveryRow.id == delivery.id)
                    .values(status="pending")
                )
        await session.execute(
            update(FeishuCardDeliveryRow)
            .where(FeishuCardDeliveryRow.id == delivery.id)
            .values(
                stage="composing",
                stage_rank=4,
                projection_version=2,
                projection_json=composing.model_dump(mode="json", by_alias=True),
            )
        )
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.execute(
                    update(FeishuCardDeliveryRow)
                    .where(FeishuCardDeliveryRow.id == delivery.id)
                    .values(stage="retrieving", stage_rank=2)
                )

    _, terminal_ingress = await _accept_ingress(
        database_engine,
        migration_engine,
        key="outbound-terminal-constraints",
        group=False,
    )
    terminal_delivery = await FeishuCardProjector(factory, now=clock).project_ingress(
        ingress_id=terminal_ingress.id
    )
    assert terminal_delivery is not None
    assert terminal_delivery.status is FeishuCardDeliveryStatus.PENDING
    async with session_factory.begin() as session:
        lease_token = uuid4()
        await session.execute(
            update(FeishuCardDeliveryRow)
            .where(FeishuCardDeliveryRow.id == terminal_delivery.id)
            .values(
                status="leased",
                attempt=1,
                lease_owner="synthetic-worker",
                lease_until=clock() + timedelta(seconds=30),
                lease_token=lease_token,
                initial_delivery_started_at=clock(),
            )
        )
        await session.execute(
            update(FeishuCardDeliveryRow)
            .where(FeishuCardDeliveryRow.id == terminal_delivery.id)
            .values(
                status="terminal",
                lease_owner=None,
                lease_until=None,
                lease_token=None,
                terminal_code="FEISHU_PERMISSION_DENIED",
                terminal_at=clock(),
            )
        )
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.execute(
                    update(FeishuCardDeliveryRow)
                    .where(FeishuCardDeliveryRow.id == terminal_delivery.id)
                    .values(status="retryable")
                )
        await session.execute(
            update(FeishuCardDeliveryRow)
            .where(FeishuCardDeliveryRow.id == delivery.id)
            .values(
                stage="final",
                stage_rank=5,
                projection_version=3,
                projection_json=final.model_dump(mode="json", by_alias=True),
            )
        )
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.execute(
                    update(FeishuCardDeliveryRow)
                    .where(FeishuCardDeliveryRow.id == delivery.id)
                    .values(
                        projection_version=4,
                        projection_json=composing.model_dump(mode="json", by_alias=True),
                    )
                )

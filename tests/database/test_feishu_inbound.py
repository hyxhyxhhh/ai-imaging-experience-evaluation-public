"""Real PostgreSQL proof for TASK-011A inbound idempotency and rollback."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from copy import deepcopy
from datetime import UTC, datetime
from typing import cast

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from contracts.feishu import (
    FeishuIngressDecision,
    FeishuIngressStatus,
    FeishuPrincipalSource,
)
from database.feishu_repository import SqlAlchemyFeishuIngressRepository
from database.models import (
    ConversationMessageRow,
    ConversationRow,
    FeishuAppBindingRow,
    FeishuChatBindingRow,
    FeishuIdentityBindingRow,
    FeishuIngressEventRow,
    JobRow,
    OutboxEventRow,
    TenantRow,
    UserRoleRow,
)
from database.session import create_session_factory
from database.unit_of_work import SqlAlchemyUnitOfWork
from imaging_domain.feishu_persistence import FeishuInboundUnitOfWorkFactory
from imaging_domain.feishu_service import FeishuInboundService
from imaging_domain.persistence import RepositoryError
from provider_adapters.feishu_fake import FakeFeishuSdkEventAdapter
from tests.contracts.test_feishu_contracts import feishu_event_payload
from tests.database.helpers import TenantSeed, seed_tenant, synthetic_uuid


async def _seed_feishu(
    engine: AsyncEngine,
    key: str,
) -> TenantSeed:
    tenant = await seed_tenant(
        engine,
        key,
        classification_clearance="S1",
        role_codes=("feishu_reader",),
    )
    now = datetime(2026, 8, 11, tzinfo=UTC)
    async with create_session_factory(engine).begin() as session:
        session.add(
            FeishuAppBindingRow(
                id=synthetic_uuid(f"feishu-app:{key}"),
                tenant_id=tenant.tenant_id,
                app_id=f"cli_{key}",
                tenant_key=f"tenant_{key}",
                bot_open_id=f"ou_{key}_bot",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            FeishuIdentityBindingRow(
                id=synthetic_uuid(f"feishu-identity:{key}"),
                tenant_id=tenant.tenant_id,
                app_id=f"cli_{key}",
                open_id=f"ou_{key}_user",
                user_id=tenant.user_id,
                permission_scope_id=tenant.scope_id,
                classification="S1",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            FeishuChatBindingRow(
                id=synthetic_uuid(f"feishu-chat:{key}"),
                tenant_id=tenant.tenant_id,
                app_id=f"cli_{key}",
                chat_id=f"oc_{key}_group",
                internal=True,
                created_at=now,
                updated_at=now,
            )
        )
    return tenant


def _service(
    engine: AsyncEngine,
    *,
    after_command_submission: Callable[[], Awaitable[None]] | None = None,
) -> FeishuInboundService:
    session_factory = create_session_factory(engine)
    uow_factory = cast(
        FeishuInboundUnitOfWorkFactory,
        lambda: SqlAlchemyUnitOfWork(session_factory),
    )
    return FeishuInboundService(
        uow_factory,
        after_command_submission=after_command_submission,
    )


def _payload(
    key: str,
    *,
    event_id: str = "evt_001",
    message_id: str = "om_001",
) -> dict[str, object]:
    payload = feishu_event_payload()
    header = cast(dict[str, object], payload["header"])
    event = cast(dict[str, object], payload["event"])
    sender = cast(dict[str, object], event["sender"])
    sender_id = cast(dict[str, object], sender["sender_id"])
    message = cast(dict[str, object], event["message"])
    header["event_id"] = f"{event_id}_{key}"
    header["app_id"] = f"cli_{key}"
    header["tenant_key"] = f"tenant_{key}"
    sender_id["open_id"] = f"ou_{key}_user"
    sender["tenant_key"] = f"tenant_{key}"
    message["message_id"] = f"{message_id}_{key}"
    message["chat_id"] = f"oc_{key}_direct"
    return payload


async def _counts(engine: AsyncEngine) -> dict[str, int]:
    models = {
        "ingress": FeishuIngressEventRow,
        "conversations": ConversationRow,
        "messages": ConversationMessageRow,
        "jobs": JobRow,
        "outbox": OutboxEventRow,
    }
    async with create_session_factory(engine)() as session:
        return {
            key: int(await session.scalar(select(func.count()).select_from(model)) or 0)
            for key, model in models.items()
        }


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_direct_message_persists_redacted_audit_and_formal_command(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-direct"
    tenant = await _seed_feishu(migration_engine, key)
    started = time.perf_counter()
    ack = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(_payload(key))
    elapsed = time.perf_counter() - started

    assert ack.status == "accepted"
    assert elapsed < 3.0
    assert await _counts(database_engine) == {
        "ingress": 1,
        "conversations": 1,
        "messages": 1,
        "jobs": 1,
        "outbox": 1,
    }
    async with create_session_factory(database_engine)() as session:
        ingress = await session.scalar(select(FeishuIngressEventRow))
        conversation = await session.scalar(select(ConversationRow))
        can_delete_ingress = await session.scalar(
            select(
                func.has_table_privilege(
                    "imaging_business.feishu_ingress_events",
                    "DELETE",
                )
            )
        )
        can_insert_app_binding = await session.scalar(
            select(
                func.has_table_privilege(
                    "imaging_business.feishu_app_bindings",
                    "INSERT",
                )
            )
        )
    assert ingress is not None
    assert ingress.tenant_id == tenant.tenant_id
    assert ingress.status == FeishuIngressStatus.COMMAND_SUBMITTED.value
    assert ingress.decision_code == FeishuIngressDecision.ACCEPTED.value
    assert ingress.principal_source == FeishuPrincipalSource.EXPLICIT_IDENTITY.value
    assert ingress.audit_json["principalSource"] == "explicit_identity"
    assert ingress.content_sha256 is not None
    assert ingress.audit_json["payloadStored"] is False
    assert ingress.audit_json["contentStored"] is False
    assert "Show the approved" not in str(ingress.audit_json)
    assert "sdk-transport-token-never-enters-domain" not in str(ingress.audit_json)
    assert conversation is not None
    assert conversation.source_channel == "feishu"
    assert can_delete_ingress is False
    assert can_insert_app_binding is False


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_sequential_event_and_message_replays_create_one_command(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-replay"
    await _seed_feishu(migration_engine, key)
    adapter = FakeFeishuSdkEventAdapter(_service(database_engine))
    original = _payload(key)
    event_replay = deepcopy(original)
    message_replay = deepcopy(original)
    message_replay["header"]["event_id"] = f"evt_002_{key}"  # type: ignore[index]

    first = await adapter.handle(original)
    second = await adapter.handle(event_replay)
    third = await adapter.handle(message_replay)

    assert first.status == "accepted"
    assert second.status == "replayed"
    assert second.decision is FeishuIngressDecision.EVENT_REPLAYED
    assert third.status == "replayed"
    assert third.decision is FeishuIngressDecision.MESSAGE_REPLAYED
    assert {first.command_id, second.command_id, third.command_id} == {first.command_id}
    assert (await _counts(database_engine))["jobs"] == 1
    assert (await _counts(database_engine))["ingress"] == 1


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_concurrent_message_replays_are_database_idempotent(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-concurrent"
    await _seed_feishu(migration_engine, key)
    first_payload = _payload(key, event_id="evt_first")
    second_payload = _payload(key, event_id="evt_second")
    first, second = await asyncio.gather(
        FakeFeishuSdkEventAdapter(_service(database_engine)).handle(first_payload),
        FakeFeishuSdkEventAdapter(_service(database_engine)).handle(second_payload),
    )
    assert {first.status, second.status} == {"accepted", "replayed"}
    assert first.command_id == second.command_id
    counts = await _counts(database_engine)
    assert counts["ingress"] == 1
    assert counts["jobs"] == 1
    assert counts["messages"] == 1


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_concurrent_event_replays_are_database_idempotent(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-concurrent-event"
    await _seed_feishu(migration_engine, key)
    payload = _payload(key)
    first, second = await asyncio.gather(
        FakeFeishuSdkEventAdapter(_service(database_engine)).handle(deepcopy(payload)),
        FakeFeishuSdkEventAdapter(_service(database_engine)).handle(deepcopy(payload)),
    )
    assert {first.status, second.status} == {"accepted", "replayed"}
    assert first.command_id == second.command_id
    counts = await _counts(database_engine)
    assert counts["ingress"] == 1
    assert counts["jobs"] == 1
    assert counts["messages"] == 1


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_new_service_instance_replays_after_process_restart(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-restart"
    await _seed_feishu(migration_engine, key)
    payload = _payload(key)
    first = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(payload)
    replacement = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(payload)
    assert first.status == "accepted"
    assert replacement.status == "replayed"
    assert replacement.command_id == first.command_id


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_rejections_and_group_filter_never_create_commands(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-filter"
    await _seed_feishu(migration_engine, key)
    service = _service(database_engine)

    cross = _payload(key, event_id="evt_cross", message_id="om_cross")
    cross["event"]["sender"]["tenant_key"] = "tenant_other"  # type: ignore[index]
    bot = _payload(key, event_id="evt_bot", message_id="om_bot")
    bot["event"]["sender"]["sender_type"] = "bot"  # type: ignore[index]
    unmentioned = _payload(key, event_id="evt_group", message_id="om_group")
    unmentioned_message = unmentioned["event"]["message"]  # type: ignore[index]
    unmentioned_message["chat_type"] = "group"
    unmentioned_message["chat_id"] = f"oc_{key}_group"
    unknown = _payload(key, event_id="evt_unknown", message_id="om_unknown")
    unknown["header"]["app_id"] = "cli_unknown"  # type: ignore[index]

    acknowledgements = [
        await FakeFeishuSdkEventAdapter(service).handle(payload)
        for payload in (cross, bot, unmentioned, unknown)
    ]
    assert [item.decision for item in acknowledgements] == [
        FeishuIngressDecision.CROSS_TENANT,
        FeishuIngressDecision.BOT_SENDER,
        FeishuIngressDecision.GROUP_NOT_MENTIONED,
        FeishuIngressDecision.UNKNOWN_APP,
    ]
    counts = await _counts(database_engine)
    assert counts["ingress"] == 4
    assert counts["jobs"] == 0
    assert counts["messages"] == 0
    assert counts["conversations"] == 0


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_group_command_requires_internal_allowlist_and_bot_mention(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-group"
    await _seed_feishu(migration_engine, key)
    payload = _payload(key)
    message = payload["event"]["message"]  # type: ignore[index]
    message["chat_type"] = "group"
    message["chat_id"] = f"oc_{key}_group"
    message["content"] = '{"text":"@_user_1 show AG23"}'
    message["mentions"] = [
        {
            "key": "@_user_1",
            "id": {"open_id": f"ou_{key}_bot"},
            "name": "Synthetic Bot",
            "tenant_key": f"tenant_{key}",
        }
    ]
    ack = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(payload)
    assert ack.status == "accepted"
    assert (await _counts(database_engine))["jobs"] == 1


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_invalid_schema_and_message_type_are_audited_without_commands(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-invalid"
    await _seed_feishu(migration_engine, key)
    schema = _payload(key, event_id="evt_schema", message_id="om_schema")
    schema["schema"] = "1.0"
    message_type = _payload(key, event_id="evt_type", message_id="om_type")
    message_type["event"]["message"]["message_type"] = "image"  # type: ignore[index]
    adapter = FakeFeishuSdkEventAdapter(_service(database_engine))
    first = await adapter.handle(schema)
    second = await adapter.handle(message_type)
    assert first.decision is FeishuIngressDecision.UNSUPPORTED_SCHEMA
    assert second.decision is FeishuIngressDecision.UNSUPPORTED_MESSAGE_TYPE
    counts = await _counts(database_engine)
    assert counts["ingress"] == 2
    assert counts["jobs"] == 0


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_failure_after_formal_submit_rolls_back_entire_ingress_transaction(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = "feishu-rollback"
    await _seed_feishu(migration_engine, key)
    original = SqlAlchemyFeishuIngressRepository.mark_decision

    async def fail_final_decision(
        repository: SqlAlchemyFeishuIngressRepository,
        **kwargs: object,
    ) -> object:
        if kwargs.get("status") is FeishuIngressStatus.COMMAND_SUBMITTED:
            raise RepositoryError("SYNTHETIC_ROLLBACK", "Synthetic rollback.")
        return await original(repository, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(
        SqlAlchemyFeishuIngressRepository,
        "mark_decision",
        fail_final_decision,
    )
    with pytest.raises(RepositoryError, match="Synthetic rollback"):
        await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(_payload(key))
    assert await _counts(database_engine) == {
        "ingress": 0,
        "conversations": 0,
        "messages": 0,
        "jobs": 0,
        "outbox": 0,
    }


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_disabled_business_tenant_rejects_direct_and_group_without_commands(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-disabled-tenant"
    tenant = await _seed_feishu(migration_engine, key)
    async with create_session_factory(migration_engine).begin() as session:
        await session.execute(
            update(TenantRow)
            .where(TenantRow.id == tenant.tenant_id)
            .values(status="disabled")
        )

    direct = _payload(key, event_id="evt_disabled_direct", message_id="om_disabled_direct")
    group = _payload(key, event_id="evt_disabled_group", message_id="om_disabled_group")
    group_message = group["event"]["message"]  # type: ignore[index]
    group_message["chat_type"] = "group"
    group_message["chat_id"] = f"oc_{key}_group"
    group_message["content"] = '{"text":"@_user_1 show AG23"}'
    group_message["mentions"] = [
        {
            "key": "@_user_1",
            "id": {"open_id": f"ou_{key}_bot"},
            "name": "Synthetic Bot",
            "tenant_key": f"tenant_{key}",
            "mentioned_type": "bot",
        }
    ]

    adapter = FakeFeishuSdkEventAdapter(_service(database_engine))
    direct_ack = await adapter.handle(direct)
    group_ack = await adapter.handle(group)

    assert direct_ack.status == "rejected"
    assert group_ack.status == "rejected"
    assert await _counts(database_engine) == {
        "ingress": 2,
        "conversations": 0,
        "messages": 0,
        "jobs": 0,
        "outbox": 0,
    }
    async with create_session_factory(database_engine)() as session:
        ingress_rows = list((await session.scalars(select(FeishuIngressEventRow))).all())
    assert {row.status for row in ingress_rows} == {FeishuIngressStatus.REJECTED.value}


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_revoked_explicit_grant_is_audited_and_creates_no_formal_facts(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-revoked-grant"
    await _seed_feishu(migration_engine, key)
    async with create_session_factory(migration_engine).begin() as session:
        await session.execute(update(UserRoleRow).values(status="revoked"))

    ack = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(_payload(key))
    assert ack.status == "rejected"
    assert ack.decision is FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED
    assert await _counts(database_engine) == {
        "ingress": 1,
        "conversations": 0,
        "messages": 0,
        "jobs": 0,
        "outbox": 0,
    }
    async with create_session_factory(database_engine)() as session:
        ingress = await session.scalar(select(FeishuIngressEventRow))
    assert ingress is not None
    assert ingress.principal_source is None
    assert "principalSource" not in ingress.audit_json


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_disabled_explicit_identity_blocks_configured_public_fallback(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-explicit-negative"
    tenant = await _seed_feishu(migration_engine, key)
    async with create_session_factory(migration_engine).begin() as session:
        await session.execute(
            update(FeishuAppBindingRow).values(
                audience_mode="tenant_s1_public",
                public_user_id=tenant.user_id,
                public_permission_scope_id=tenant.scope_id,
            )
        )
        await session.execute(update(FeishuIdentityBindingRow).values(status="disabled"))

    ack = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(_payload(key))
    assert ack.decision is FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED
    assert (await _counts(database_engine))["jobs"] == 0


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_public_principal_separates_direct_chat_conversations_and_replays_once(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-public-direct"
    tenant = await _seed_feishu(migration_engine, key)
    async with create_session_factory(migration_engine).begin() as session:
        await session.execute(delete(FeishuIdentityBindingRow))
        await session.execute(
            update(FeishuAppBindingRow).values(
                audience_mode="tenant_s1_public",
                public_user_id=tenant.user_id,
                public_permission_scope_id=tenant.scope_id,
            )
        )

    first = _payload(key, event_id="evt_public_a", message_id="om_public_a")
    first["event"]["sender"]["sender_id"]["open_id"] = "ou_employee_a"  # type: ignore[index]
    first["event"]["message"]["chat_id"] = "oc_employee_a_direct"  # type: ignore[index]
    second = _payload(key, event_id="evt_public_b", message_id="om_public_b")
    second["event"]["sender"]["sender_id"]["open_id"] = "ou_employee_b"  # type: ignore[index]
    second["event"]["message"]["chat_id"] = "oc_employee_b_direct"  # type: ignore[index]
    adapter = FakeFeishuSdkEventAdapter(_service(database_engine))
    first_ack = await adapter.handle(first)
    second_ack = await adapter.handle(second)
    replay = await adapter.handle(second)

    assert first_ack.status == second_ack.status == "accepted"
    assert replay.status == "replayed"
    assert first_ack.conversation_id != second_ack.conversation_id
    counts = await _counts(database_engine)
    assert counts["conversations"] == 2
    assert counts["jobs"] == 2
    assert counts["ingress"] == 2
    async with create_session_factory(database_engine)() as session:
        sources = set(await session.scalars(select(FeishuIngressEventRow.principal_source)))
    assert sources == {FeishuPrincipalSource.TENANT_S1_PUBLIC.value}


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_disabled_public_app_kills_fallback_without_formal_facts(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-public-disabled-app"
    tenant = await _seed_feishu(migration_engine, key)
    async with create_session_factory(migration_engine).begin() as session:
        await session.execute(delete(FeishuIdentityBindingRow))
        await session.execute(
            update(FeishuAppBindingRow).values(
                audience_mode="tenant_s1_public",
                public_user_id=tenant.user_id,
                public_permission_scope_id=tenant.scope_id,
                status="disabled",
            )
        )

    ack = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(_payload(key))
    assert ack.status == "rejected"
    assert ack.decision is FeishuIngressDecision.UNKNOWN_APP
    assert await _counts(database_engine) == {
        "ingress": 1,
        "conversations": 0,
        "messages": 0,
        "jobs": 0,
        "outbox": 0,
    }
    async with create_session_factory(database_engine)() as session:
        ingress = await session.scalar(select(FeishuIngressEventRow))
    assert ingress is not None
    assert ingress.principal_source is None
    assert "principalSource" not in ingress.audit_json


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_callback_timeout_rolls_back_real_uow_and_retry_submits_once(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    key = "feishu-timeout-uow"
    await _seed_feishu(migration_engine, key)
    payload = _payload(key)

    async def delay_after_persisted_submission() -> None:
        await asyncio.sleep(3.2)

    started = time.perf_counter()
    timed_out = await FakeFeishuSdkEventAdapter(
        _service(
            database_engine,
            after_command_submission=delay_after_persisted_submission,
        )
    ).handle(payload)
    elapsed = time.perf_counter() - started

    assert timed_out.status == "retry"
    assert timed_out.decision is FeishuIngressDecision.CALLBACK_BUDGET_EXCEEDED
    assert elapsed < 3.5
    assert await _counts(database_engine) == {
        "ingress": 0,
        "conversations": 0,
        "messages": 0,
        "jobs": 0,
        "outbox": 0,
    }

    retried = await FakeFeishuSdkEventAdapter(_service(database_engine)).handle(payload)
    assert retried.status == "accepted"
    assert await _counts(database_engine) == {
        "ingress": 1,
        "conversations": 1,
        "messages": 1,
        "jobs": 1,
        "outbox": 1,
    }

"""Zero-network Fake SDK adapter and deterministic policy tests."""

import asyncio
import time
from copy import deepcopy
from uuid import UUID

import pytest

from contracts.feishu import (
    FeishuCallbackAck,
    FeishuIngressDecision,
    FeishuV2MessageReceiveEnvelope,
)
from imaging_domain.feishu_persistence import (
    FeishuAppBindingRecord,
    FeishuChatBindingRecord,
)
from imaging_domain.feishu_service import evaluate_feishu_policy
from imaging_domain.formal_persistence import PrincipalScopeRecord, TrustedPrincipalRecord
from provider_adapters.feishu_fake import (
    FakeFeishuSdkEventAdapter,
    normalize_sdk_message_receive,
)
from tests.contracts.test_feishu_contracts import (
    feishu_event_payload,
    official_sdk_event,
)


class _Target:
    def __init__(self, *, delay: float = 0) -> None:
        self.delay = delay
        self.received = 0
        self.rejected = 0

    async def receive(self, event: FeishuV2MessageReceiveEnvelope) -> FeishuCallbackAck:
        self.received += 1
        await asyncio.sleep(self.delay)
        return FeishuCallbackAck(
            status="accepted",
            event_id=event.header.event_id,
            message_id=event.event.message.message_id,
            trace_id="trace-synthetic",
            decision=FeishuIngressDecision.ACCEPTED,
            conversation_id="conversation-synthetic",
            command_id="command-synthetic",
        )

    async def reject_invalid(
        self,
        *,
        event_id: str | None,
        message_id: str | None,
        app_id: str | None,
        tenant_key: str | None,
        decision: FeishuIngressDecision,
        payload_fingerprint: str,
    ) -> FeishuCallbackAck:
        del app_id, tenant_key, payload_fingerprint
        self.rejected += 1
        return FeishuCallbackAck(
            status="rejected",
            event_id=event_id,
            message_id=message_id,
            trace_id="trace-synthetic",
            decision=decision,
        )


@pytest.mark.asyncio
async def test_fake_sdk_adapter_accepts_valid_event_without_network() -> None:
    target = _Target()
    ack = await FakeFeishuSdkEventAdapter(target).handle(official_sdk_event(feishu_event_payload()))
    assert ack.status == "accepted"
    assert target.received == 1
    assert target.rejected == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value", "decision"),
    [
        ("schema", "1.0", FeishuIngressDecision.UNSUPPORTED_SCHEMA),
        ("message_type", "image", FeishuIngressDecision.UNSUPPORTED_MESSAGE_TYPE),
    ],
)
async def test_fake_sdk_adapter_rejects_invalid_contracts(
    field: str,
    value: str,
    decision: FeishuIngressDecision,
) -> None:
    payload = deepcopy(feishu_event_payload())
    if field == "schema":
        payload["schema"] = value
    else:
        payload["event"]["message"][field] = value  # type: ignore[index]
    target = _Target()
    ack = await FakeFeishuSdkEventAdapter(target).handle(payload)
    assert ack.status == "rejected"
    assert ack.decision is decision
    assert target.received == 0


@pytest.mark.asyncio
async def test_fake_sdk_adapter_fail_closes_unknown_security_field() -> None:
    payload = feishu_event_payload()
    payload["header"]["signature"] = "untrusted"  # type: ignore[index]
    target = _Target()
    ack = await FakeFeishuSdkEventAdapter(target).handle(payload)
    assert ack.status == "rejected"
    assert ack.decision is FeishuIngressDecision.INVALID_EVENT
    assert target.received == 0
    assert target.rejected == 1


@pytest.mark.asyncio
async def test_fake_sdk_adapter_accepts_an_injected_sdk_marshaller() -> None:
    class OpaqueSdkCallbackObject:
        pass

    seen: list[object] = []

    def marshaller(value: object) -> dict[str, object]:
        seen.append(value)
        return feishu_event_payload()

    opaque = OpaqueSdkCallbackObject()
    target = _Target()
    ack = await FakeFeishuSdkEventAdapter(target, sdk_marshaller=marshaller).handle(opaque)
    assert ack.status == "accepted"
    assert seen == [opaque]


@pytest.mark.asyncio
async def test_callback_budget_cancels_slow_work_before_three_seconds() -> None:
    target = _Target(delay=0.2)
    adapter = FakeFeishuSdkEventAdapter(target, callback_budget_seconds=0.02)
    started = time.perf_counter()
    ack = await adapter.handle(feishu_event_payload())
    elapsed = time.perf_counter() - started
    assert ack.status == "retry"
    assert ack.decision is FeishuIngressDecision.CALLBACK_BUDGET_EXCEEDED
    assert elapsed < 0.15


def _policy_facts() -> tuple[
    FeishuV2MessageReceiveEnvelope,
    FeishuAppBindingRecord,
    TrustedPrincipalRecord,
    FeishuChatBindingRecord,
]:
    event = normalize_sdk_message_receive(feishu_event_payload())
    tenant_id = UUID("10000000-0000-0000-0000-000000000011")
    app = FeishuAppBindingRecord(
        tenant_id=tenant_id,
        tenant_key="tenant_synthetic",
        app_id="cli_synthetic",
        bot_open_id="ou_synthetic_bot",
    )
    principal = TrustedPrincipalRecord(
        tenant_id=tenant_id,
        user_id=UUID("10000000-0000-0000-0000-000000000012"),
        display_name="Synthetic User",
        roles=("feishu_employee",),
        scopes=(
            PrincipalScopeRecord(
                id=UUID("10000000-0000-0000-0000-000000000013"),
                name="Synthetic Scope",
                classification_clearance="S1",
            ),
        ),
    )
    group = FeishuChatBindingRecord(
        tenant_id=tenant_id,
        app_id=app.app_id,
        chat_id="oc_synthetic_group",
        internal=True,
    )
    return event, app, principal, group


def test_direct_chat_is_allowed_and_cross_tenant_is_rejected() -> None:
    event, app, principal, _ = _policy_facts()
    assert evaluate_feishu_policy(event, app=app, principal=principal, group=None) is None
    assert (
        evaluate_feishu_policy(event, app=app, principal=None, group=None)
        is FeishuIngressDecision.UNKNOWN_IDENTITY
    )

    payload = feishu_event_payload()
    payload["event"]["sender"]["tenant_key"] = "tenant_other"  # type: ignore[index]
    cross = normalize_sdk_message_receive(payload)
    assert (
        evaluate_feishu_policy(cross, app=app, principal=principal, group=None)
        is FeishuIngressDecision.CROSS_TENANT
    )


def test_group_requires_server_allowlist_and_explicit_bot_mention() -> None:
    _, app, principal, group = _policy_facts()
    payload = feishu_event_payload()
    message = payload["event"]["message"]  # type: ignore[index]
    message["chat_type"] = "group"
    message["chat_id"] = group.chat_id
    group_event = normalize_sdk_message_receive(payload)
    assert (
        evaluate_feishu_policy(group_event, app=app, principal=principal, group=group)
        is FeishuIngressDecision.GROUP_NOT_MENTIONED
    )
    message["content"] = '{"text":"@_user_1 show AG23"}'
    message["mentions"] = [
        {
            "key": "@_user_1",
            "id": {"open_id": app.bot_open_id},
            "name": "Synthetic Bot",
            "tenant_key": app.tenant_key,
        }
    ]
    mentioned = normalize_sdk_message_receive(payload)
    assert evaluate_feishu_policy(mentioned, app=app, principal=principal, group=group) is None
    assert mentioned.event.message.public_text(bot_open_id=app.bot_open_id) == "show AG23"
    assert (
        evaluate_feishu_policy(mentioned, app=app, principal=principal, group=None)
        is FeishuIngressDecision.GROUP_NOT_AUTHORIZED
    )


@pytest.mark.parametrize(
    ("sender_type", "decision"),
    [
        ("bot", FeishuIngressDecision.BOT_SENDER),
        ("app", FeishuIngressDecision.APP_SENDER),
    ],
)
def test_non_user_senders_are_ignored(sender_type: str, decision: FeishuIngressDecision) -> None:
    _, app, principal, _ = _policy_facts()
    payload = feishu_event_payload()
    payload["event"]["sender"]["sender_type"] = sender_type  # type: ignore[index]
    event = normalize_sdk_message_receive(payload)
    assert evaluate_feishu_policy(event, app=app, principal=principal, group=None) is decision


def test_bot_open_id_is_ignored_even_when_feishu_labels_sender_as_user() -> None:
    _, app, principal, _ = _policy_facts()
    payload = feishu_event_payload()
    sender = payload["event"]["sender"]  # type: ignore[index]
    sender["sender_type"] = "user"
    sender["sender_id"] = {"open_id": app.bot_open_id}
    event = normalize_sdk_message_receive(payload)
    assert (
        evaluate_feishu_policy(event, app=app, principal=principal, group=None)
        is FeishuIngressDecision.BOT_SENDER
    )

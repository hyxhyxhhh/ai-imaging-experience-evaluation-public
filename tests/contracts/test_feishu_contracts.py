"""Offline contract proof for the TASK-011A round-one boundary."""

from copy import deepcopy
from typing import cast

import pytest
from pydantic import ValidationError

from contracts.feishu import (
    Ag23AuthorizedRunCandidate,
    FeishuCardProjection,
    FeishuIngressAudit,
    FeishuPrincipalSource,
    FeishuV2MessageReceiveEnvelope,
    resolve_ag23_run,
)
from provider_adapters.feishu_fake import (
    FeishuSdkNormalizationError,
    normalize_sdk_message_receive,
)


def feishu_event_payload() -> dict[str, object]:
    return {
        "schema": "2.0",
        "header": {
            "event_id": "evt_synthetic_001",
            "event_type": "im.message.receive_v1",
            "create_time": "1786377600000",
            "token": "sdk-transport-token-never-enters-domain",
            "tenant_key": "tenant_synthetic",
            "app_id": "cli_synthetic",
        },
        "event": {
            "sender": {
                "sender_id": {"open_id": "ou_synthetic_user"},
                "sender_type": "user",
                "tenant_key": "tenant_synthetic",
            },
            "message": {
                "message_id": "om_synthetic_001",
                "create_time": 1786377600000,
                "update_time": 1786377600001,
                "thread_id": "omt_synthetic_thread",
                "chat_id": "oc_synthetic_direct",
                "chat_type": "p2p",
                "message_type": "text",
                "content": '{"text":"Show the approved AG23 base tier"}',
                "mentions": [],
                "user_agent": "official-sdk-fixture",
                "lark_agent_context": {"opaque": "discarded"},
            },
        },
    }


class _OfficialSdkObject:
    """Plain public-attribute object matching the generated SDK model style."""

    def __init__(self, **fields: object) -> None:
        for key, value in fields.items():
            setattr(self, key, value)


class _P2ImMessageReceiveV1Fixture(_OfficialSdkObject):
    pass


class _EventHeaderFixture(_OfficialSdkObject):
    pass


class _EventContextFixture(_OfficialSdkObject):
    pass


class _EventMessageFixture(_OfficialSdkObject):
    pass


class _MentionEventFixture(_OfficialSdkObject):
    pass


def official_sdk_event(payload: dict[str, object]) -> _P2ImMessageReceiveV1Fixture:
    """Build nested normal attribute objects with no ``to_dict`` capability."""

    header = dict(cast(dict[str, object], payload["header"]))
    event = cast(dict[str, object], payload["event"])
    sender = dict(cast(dict[str, object], event["sender"]))
    sender["sender_id"] = _OfficialSdkObject(
        **cast(dict[str, object], sender["sender_id"])
    )
    message = dict(cast(dict[str, object], event["message"]))
    mentions = cast(list[object], message.get("mentions", []))
    message["mentions"] = [
        _MentionEventFixture(
            **{
                **cast(dict[str, object], mention),
                "id": _OfficialSdkObject(
                    **cast(dict[str, object], cast(dict[str, object], mention)["id"])
                ),
            }
        )
        for mention in mentions
    ]
    context = message.get("lark_agent_context")
    if isinstance(context, dict):
        message["lark_agent_context"] = _OfficialSdkObject(**context)
    return _P2ImMessageReceiveV1Fixture(
        schema=payload["schema"],
        header=_EventHeaderFixture(**header),
        event=_EventContextFixture(
            sender=_OfficialSdkObject(**sender),
            message=_EventMessageFixture(**message),
        ),
    )


def test_sdk_typed_event_is_safely_normalized_before_strict_domain_validation() -> None:
    raw = feishu_event_payload()
    sdk_event = official_sdk_event(raw)
    assert not hasattr(sdk_event, "to_dict")
    event = normalize_sdk_message_receive(sdk_event)
    assert event.schema_ == "2.0"
    assert event.header.event_type == "im.message.receive_v1"
    assert event.event.message.create_time == "1786377600000"
    assert event.event.message.public_text() == "Show the approved AG23 base tier"
    serialized = event.model_dump(mode="json", by_alias=True)
    assert "token" not in serialized["header"]
    assert "update_time" not in serialized["event"]["message"]
    assert "thread_id" not in serialized["event"]["message"]
    assert "user_agent" not in serialized["event"]["message"]
    assert "lark_agent_context" not in serialized["event"]["message"]

    with pytest.raises(ValidationError):
        FeishuV2MessageReceiveEnvelope.model_validate(raw)

    with pytest.raises(ValidationError):
        FeishuV2MessageReceiveEnvelope.model_validate(
            {**serialized, "verification_token": "must-not-be-modeled"}
        )


def test_group_mention_official_fields_are_normalized_without_entering_domain() -> None:
    payload = feishu_event_payload()
    message = payload["event"]["message"]  # type: ignore[index]
    message["chat_type"] = "group"
    message["chat_id"] = "oc_synthetic_group"
    message["content"] = '{"text":"@_user_1 show AG23"}'
    message["mentions"] = [
        {
            "key": "@_user_1",
            "id": {"open_id": "ou_synthetic_bot"},
            "name": "Synthetic Bot",
            "tenant_key": "tenant_synthetic",
            "mentioned_type": "bot",
        }
    ]
    event = normalize_sdk_message_receive(official_sdk_event(payload))
    assert event.event.message.mentions[0].id.open_id == "ou_synthetic_bot"
    assert "mentioned_type" not in event.model_dump(mode="json")["event"]["message"]["mentions"][0]


@pytest.mark.parametrize(
    ("container", "field"),
    [
        (("header",), "signature"),
        (("event", "sender"), "is_external"),
        (("event", "message"), "authorization"),
    ],
)
def test_unknown_security_relevant_sdk_fields_fail_closed(
    container: tuple[str, ...],
    field: str,
) -> None:
    payload = feishu_event_payload()
    sdk_event = official_sdk_event(payload)
    target: object = sdk_event
    for part in container:
        target = getattr(target, part)
    setattr(target, field, "untrusted")
    with pytest.raises(FeishuSdkNormalizationError):
        normalize_sdk_message_receive(sdk_event)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema",), "1.0"),
        (("header", "event_type"), "im.message.recalled_v1"),
        (("event", "message", "message_type"), "image"),
    ],
)
def test_unsupported_version_event_and_message_type_are_rejected(
    path: tuple[str, ...],
    value: str,
) -> None:
    payload = deepcopy(feishu_event_payload())
    target: dict[str, object] = payload
    for part in path[:-1]:
        target = target[part]  # type: ignore[assignment]
    target[path[-1]] = value
    with pytest.raises(FeishuSdkNormalizationError):
        normalize_sdk_message_receive(payload)


def test_public_card_rejects_private_reasoning_markup() -> None:
    with pytest.raises(ValidationError):
        FeishuCardProjection(
            stage="final",
            title="Synthetic result",
            public_markdown="<think>private</think>",
            trace_id="trace-synthetic",
            request_id="request-synthetic",
        )


def test_ingress_audit_serializes_only_the_bounded_principal_source() -> None:
    audit = FeishuIngressAudit(
        principal_source=FeishuPrincipalSource.TENANT_S1_PUBLIC
    )
    assert audit.model_dump(mode="json", by_alias=True)["principalSource"] == (
        "tenant_s1_public"
    )


def test_public_card_rejects_payloads_above_the_30kb_platform_boundary() -> None:
    with pytest.raises(ValidationError, match="30KB"):
        FeishuCardProjection(
            stage="final",
            title="Synthetic result",
            public_markdown="测" * 8_000,
            trace_id="trace-synthetic",
            request_id="request-synthetic",
            limitations=["限" * 500 for _ in range(20)],
        )


def test_ag23_resolution_uses_only_server_authorized_candidates() -> None:
    forged_uuid_in_user_text = "00000000-0000-0000-0000-000000000999"
    del forged_uuid_in_user_text

    none = resolve_ag23_run([])
    unique = resolve_ag23_run(
        [Ag23AuthorizedRunCandidate(run_ref="run-authorized-001", subject="SYNTHETIC")]
    )
    multiple = resolve_ag23_run(
        [
            Ag23AuthorizedRunCandidate(run_ref="run-authorized-001", subject="SYNTHETIC-A"),
            Ag23AuthorizedRunCandidate(run_ref="run-authorized-002", subject="SYNTHETIC-B"),
        ]
    )

    assert none.status == "clarification_required"
    assert none.active_run_ref is None
    assert unique.status == "bound"
    assert unique.active_run_ref == "run-authorized-001"
    assert multiple.status == "clarification_required"
    assert multiple.active_run_ref is None

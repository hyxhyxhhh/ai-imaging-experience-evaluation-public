"""Offline Feishu SDK boundary with safe normalization and callback budgeting.

The official SDK owns long-connection authentication and decryption.  This module
accepts an SDK typed object through an injectable marshaller, explicitly
normalizes documented SDK fields, and only then validates the strict domain DTO.
Credentials such as ``header.token`` and SDK-only metadata never cross that DTO
boundary and are excluded from audit fingerprints.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from typing import Protocol, cast

from pydantic import ValidationError

from contracts.feishu import (
    FeishuCallbackAck,
    FeishuIngressDecision,
    FeishuV2MessageReceiveEnvelope,
)

_IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_ENVELOPE_FIELDS = frozenset({"schema", "header", "event"})
_HEADER_FIELDS = frozenset(
    {"event_id", "event_type", "create_time", "token", "app_id", "tenant_key"}
)
_EVENT_FIELDS = frozenset({"sender", "message"})
_SENDER_FIELDS = frozenset({"sender_id", "sender_type", "tenant_key"})
_SENDER_ID_FIELDS = frozenset({"open_id", "union_id", "user_id"})
_MESSAGE_FIELDS = frozenset(
    {
        "message_id",
        "root_id",
        "parent_id",
        "create_time",
        "update_time",
        "thread_id",
        "chat_id",
        "chat_type",
        "message_type",
        "content",
        "mentions",
        "user_agent",
        "lark_agent_context",
    }
)
_MENTION_FIELDS = frozenset({"key", "id", "name", "tenant_key", "mentioned_type"})
_MENTION_ID_FIELDS = frozenset({"open_id", "union_id", "user_id"})

type FeishuSdkMarshaller = Callable[[object], Mapping[str, object]]


class FeishuSdkNormalizationError(ValueError):
    """A fail-closed SDK-to-domain normalization error with no raw payload data."""

    def __init__(self, decision: FeishuIngressDecision) -> None:
        super().__init__(f"Feishu SDK normalization rejected: {decision.value}")
        self.decision = decision


class FeishuSdkCallbackTarget(Protocol):
    async def receive(self, event: FeishuV2MessageReceiveEnvelope) -> FeishuCallbackAck: ...

    async def reject_invalid(
        self,
        *,
        event_id: str | None,
        message_id: str | None,
        app_id: str | None,
        tenant_key: str | None,
        decision: FeishuIngressDecision,
        payload_fingerprint: str,
    ) -> FeishuCallbackAck: ...


def normalize_sdk_message_receive(
    sdk_event: object,
    *,
    sdk_marshaller: FeishuSdkMarshaller | None = None,
) -> FeishuV2MessageReceiveEnvelope:
    """Normalize the documented official SDK event shape into the strict DTO.

    Known SDK-only fields are deliberately discarded.  Unknown fields at every
    security-bearing level fail closed, so newly introduced transport semantics
    cannot silently alter authorization or persistence behavior.
    """

    marshalled = (sdk_marshaller or offline_sdk_marshaller)(sdk_event)
    return _normalize_marshaled_sdk_message_receive(
        _as_mapping(marshalled, location="envelope")
    )


def _normalize_marshaled_sdk_message_receive(
    sdk_event: Mapping[str, object],
) -> FeishuV2MessageReceiveEnvelope:
    envelope = _as_mapping(sdk_event, location="envelope")
    _reject_unknown_fields(envelope, allowed=_ENVELOPE_FIELDS)
    header = _required_mapping(envelope, "header", location="header")
    event = _required_mapping(envelope, "event", location="event")
    _reject_unknown_fields(header, allowed=_HEADER_FIELDS)
    _reject_unknown_fields(event, allowed=_EVENT_FIELDS)
    _validate_optional_token(header)

    sender = _required_mapping(event, "sender", location="event.sender")
    message = _required_mapping(event, "message", location="event.message")
    _reject_unknown_fields(sender, allowed=_SENDER_FIELDS)
    _reject_unknown_fields(message, allowed=_MESSAGE_FIELDS)
    sender_id = _required_mapping(sender, "sender_id", location="event.sender.sender_id")
    _reject_unknown_fields(sender_id, allowed=_SENDER_ID_FIELDS)

    mentions_value = message.get("mentions", [])
    if mentions_value is None:
        mentions_value = []
    if not isinstance(mentions_value, list):
        raise FeishuSdkNormalizationError(FeishuIngressDecision.INVALID_EVENT)
    mentions = [
        _normalize_mention(value, index=index)
        for index, value in enumerate(mentions_value)
    ]
    normalized: dict[str, object] = {
        "schema": envelope.get("schema"),
        "header": {
            "event_id": header.get("event_id"),
            "event_type": header.get("event_type"),
            "create_time": _normalize_timestamp(
                header.get("create_time"), location="header.create_time"
            ),
            "tenant_key": header.get("tenant_key"),
            "app_id": header.get("app_id"),
        },
        "event": {
            "sender": {
                "sender_id": _normalize_identifier_mapping(sender_id),
                "sender_type": sender.get("sender_type"),
                "tenant_key": sender.get("tenant_key"),
            },
            "message": {
                "message_id": message.get("message_id"),
                "root_id": message.get("root_id"),
                "parent_id": message.get("parent_id"),
                "create_time": _normalize_timestamp(
                    message.get("create_time"), location="event.message.create_time"
                ),
                "chat_id": message.get("chat_id"),
                "chat_type": message.get("chat_type"),
                "message_type": message.get("message_type"),
                "content": message.get("content"),
                "mentions": mentions,
            },
        },
    }
    try:
        return FeishuV2MessageReceiveEnvelope.model_validate(normalized)
    except ValidationError as exc:
        raise FeishuSdkNormalizationError(_validation_decision(exc)) from None


class FakeFeishuSdkEventAdapter:
    """Simulate the authenticated official SDK callback without network or credentials."""

    def __init__(
        self,
        target: FeishuSdkCallbackTarget,
        *,
        callback_budget_seconds: float = 3.0,
        sdk_marshaller: FeishuSdkMarshaller | None = None,
    ) -> None:
        if not 0 < callback_budget_seconds <= 3.0:
            raise ValueError("callback budget must be within (0, 3] seconds")
        self._target = target
        self._callback_budget_seconds = callback_budget_seconds
        self._sdk_marshaller = sdk_marshaller or offline_sdk_marshaller

    async def handle(self, sdk_event: object) -> FeishuCallbackAck:
        identifiers: dict[str, str | None] = {
            "event_id": None,
            "message_id": None,
            "app_id": None,
            "tenant_key": None,
        }
        payload_fingerprint = _fingerprint({})
        try:
            async with asyncio.timeout(self._callback_budget_seconds):
                try:
                    raw_event = await asyncio.to_thread(
                        _marshal_to_mapping,
                        self._sdk_marshaller,
                        sdk_event,
                    )
                except FeishuSdkNormalizationError as exc:
                    return await self._target.reject_invalid(
                        **identifiers,
                        decision=exc.decision,
                        payload_fingerprint=payload_fingerprint,
                    )
                identifiers = _safe_identifiers(raw_event)
                payload_fingerprint = await asyncio.to_thread(_fingerprint, raw_event)
                try:
                    event = await asyncio.to_thread(
                        _normalize_marshaled_sdk_message_receive,
                        raw_event,
                    )
                except FeishuSdkNormalizationError as exc:
                    return await self._target.reject_invalid(
                        **identifiers,
                        decision=exc.decision,
                        payload_fingerprint=payload_fingerprint,
                    )
                return await self._target.receive(event)
        except TimeoutError:
            return FeishuCallbackAck(
                status="retry",
                event_id=identifiers["event_id"],
                message_id=identifiers["message_id"],
                trace_id="fs-" + hashlib.sha256(
                    (identifiers["event_id"] or "callback-budget-exceeded").encode()
                ).hexdigest()[:32],
                decision=FeishuIngressDecision.CALLBACK_BUDGET_EXCEEDED,
            )


def _as_mapping(value: object, *, location: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        del location
        raise FeishuSdkNormalizationError(FeishuIngressDecision.INVALID_EVENT)
    return cast(Mapping[str, object], value)


def _marshal_to_mapping(
    sdk_marshaller: FeishuSdkMarshaller,
    sdk_event: object,
) -> Mapping[str, object]:
    return _as_mapping(sdk_marshaller(sdk_event), location="envelope")


def offline_sdk_marshaller(sdk_event: object) -> Mapping[str, object]:
    """Offline equivalent of the future ``lark.JSON.marshal`` integration.

    It reads only non-private, non-``None`` public attributes from SDK-shaped
    objects.  The resulting mapping still passes the strict allowlists below;
    no attribute value is sent directly to the domain or audit layers.
    """

    marshalled = _marshal_sdk_value(sdk_event)
    return _as_mapping(marshalled, location="envelope")


def _marshal_sdk_value(value: object) -> object:
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise FeishuSdkNormalizationError(FeishuIngressDecision.INVALID_EVENT)
        return {key: _marshal_sdk_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_marshal_sdk_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    namespace = getattr(value, "__dict__", None)
    if not isinstance(namespace, dict):
        raise FeishuSdkNormalizationError(FeishuIngressDecision.INVALID_EVENT)
    return {
        key: _marshal_sdk_value(item)
        for key, item in namespace.items()
        if not key.startswith("_") and item is not None
    }


def _required_mapping(
    source: Mapping[str, object],
    key: str,
    *,
    location: str,
) -> Mapping[str, object]:
    del location
    if key not in source:
        raise FeishuSdkNormalizationError(FeishuIngressDecision.INVALID_EVENT)
    return _as_mapping(source[key], location=key)


def _reject_unknown_fields(source: Mapping[str, object], *, allowed: frozenset[str]) -> None:
    if set(source).difference(allowed):
        raise FeishuSdkNormalizationError(FeishuIngressDecision.INVALID_EVENT)


def _validate_optional_token(header: Mapping[str, object]) -> None:
    token = header.get("token")
    if token is not None and not isinstance(token, str):
        raise FeishuSdkNormalizationError(FeishuIngressDecision.INVALID_EVENT)


def _normalize_identifier_mapping(source: Mapping[str, object]) -> dict[str, object]:
    return {key: source[key] for key in _SENDER_ID_FIELDS if key in source}


def _normalize_mention(value: object, *, index: int) -> dict[str, object]:
    mention = _as_mapping(value, location=f"event.message.mentions[{index}]")
    _reject_unknown_fields(mention, allowed=_MENTION_FIELDS)
    mention_id = _required_mapping(
        mention,
        "id",
        location=f"event.message.mentions[{index}].id",
    )
    _reject_unknown_fields(mention_id, allowed=_MENTION_ID_FIELDS)
    return {
        "key": mention.get("key"),
        "id": _normalize_identifier_mapping(mention_id),
        "name": mention.get("name"),
        "tenant_key": mention.get("tenant_key"),
    }


def _normalize_timestamp(value: object, *, location: str) -> str:
    del location
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise FeishuSdkNormalizationError(FeishuIngressDecision.INVALID_EVENT)
    return str(value)


def _validation_decision(exc: ValidationError) -> FeishuIngressDecision:
    locations = {tuple(str(part) for part in error["loc"]) for error in exc.errors()}
    if any(location and location[0] in {"schema", "schema_"} for location in locations):
        return FeishuIngressDecision.UNSUPPORTED_SCHEMA
    if any(location[-2:] == ("header", "event_type") for location in locations):
        return FeishuIngressDecision.UNSUPPORTED_EVENT_TYPE
    if any(location[-2:] == ("message", "message_type") for location in locations):
        return FeishuIngressDecision.UNSUPPORTED_MESSAGE_TYPE
    return FeishuIngressDecision.INVALID_EVENT


def _safe_identifiers(payload: Mapping[str, object]) -> dict[str, str | None]:
    header = _mapping_or_empty(payload.get("header"))
    event = _mapping_or_empty(payload.get("event"))
    message = _mapping_or_empty(event.get("message"))
    return {
        "event_id": _safe_identifier(header.get("event_id")),
        "message_id": _safe_identifier(message.get("message_id")),
        "app_id": _safe_identifier(header.get("app_id")),
        "tenant_key": _safe_identifier(header.get("tenant_key")),
    }


def _mapping_or_empty(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else {}


def _safe_identifier(value: object) -> str | None:
    return value if isinstance(value, str) and _IDENTIFIER.fullmatch(value) else None


def _fingerprint(payload: Mapping[str, object]) -> str:
    """Hash a credential-free projection for idempotency/audit correlation."""

    header = _mapping_or_empty(payload.get("header"))
    event = _mapping_or_empty(payload.get("event"))
    sender = _mapping_or_empty(event.get("sender"))
    sender_id = _mapping_or_empty(sender.get("sender_id"))
    message = _mapping_or_empty(event.get("message"))
    mentions = message.get("mentions")
    safe_mentions = (
        [_safe_mention_projection(value) for value in mentions]
        if isinstance(mentions, list)
        else []
    )
    content = message.get("content")
    projection = {
        "schema": _safe_scalar(payload.get("schema")),
        "header": {
            key: _safe_scalar(header.get(key))
            for key in ("event_id", "event_type", "create_time", "app_id", "tenant_key")
        },
        "event": {
            "sender": {
                "sender_id": {
                    key: _safe_scalar(sender_id.get(key))
                    for key in ("open_id", "union_id", "user_id")
                },
                "sender_type": _safe_scalar(sender.get("sender_type")),
                "tenant_key": _safe_scalar(sender.get("tenant_key")),
            },
            "message": {
                key: _safe_scalar(message.get(key))
                for key in (
                    "message_id",
                    "root_id",
                    "parent_id",
                    "create_time",
                    "chat_id",
                    "chat_type",
                    "message_type",
                )
            }
            | {
                "content_sha256": (
                    hashlib.sha256(content.encode()).hexdigest()
                    if isinstance(content, str)
                    else None
                ),
                "mentions": safe_mentions,
            },
        },
        "unknown_field_names": {
            "envelope": sorted(set(payload).difference(_ENVELOPE_FIELDS)),
            "header": sorted(set(header).difference(_HEADER_FIELDS)),
            "event": sorted(set(event).difference(_EVENT_FIELDS)),
            "sender": sorted(set(sender).difference(_SENDER_FIELDS)),
            "message": sorted(set(message).difference(_MESSAGE_FIELDS)),
        },
    }
    encoded = json.dumps(
        projection,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _safe_mention_projection(value: object) -> dict[str, object]:
    mention = _mapping_or_empty(value)
    mention_id = _mapping_or_empty(mention.get("id"))
    return {
        "key": _safe_scalar(mention.get("key")),
        "id": {
            key: _safe_scalar(mention_id.get(key))
            for key in ("open_id", "union_id", "user_id")
        },
        "name": _safe_scalar(mention.get("name")),
        "tenant_key": _safe_scalar(mention.get("tenant_key")),
        "unknown_field_names": sorted(set(mention).difference(_MENTION_FIELDS)),
    }


def _safe_scalar(value: object) -> str | int | bool | None:
    return value if isinstance(value, (str, int, bool)) or value is None else None

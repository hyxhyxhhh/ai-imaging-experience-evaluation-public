"""Strict domain DTOs for the normalized Feishu v2 message receive boundary.

The official SDK's typed event is normalized in ``provider_adapters.feishu_fake``
before it reaches these models.  These models are not SDK serialization models:
they deliberately exclude transport credentials and SDK-only metadata, and reject
any extra field that reaches the domain boundary.
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from contracts.base import CamelModel
from contracts.domain_v1.common import AwareDatetime, Identifier, reject_private_reasoning_markup

FeishuIdentifier = Annotated[
    str,
    Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"),
]
FeishuTimestamp = Annotated[str, Field(pattern=r"^[0-9]{10,16}$")]


class FeishuDomainModel(BaseModel):
    """Strict snake_case DTO for the normalized domain boundary."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FeishuSenderType(StrEnum):
    USER = "user"
    BOT = "bot"
    APP = "app"


class FeishuChatType(StrEnum):
    P2P = "p2p"
    GROUP = "group"


class FeishuMentionId(FeishuDomainModel):
    open_id: FeishuIdentifier
    union_id: FeishuIdentifier | None = None
    user_id: FeishuIdentifier | None = None


class FeishuMention(FeishuDomainModel):
    key: Annotated[str, Field(min_length=1, max_length=80)]
    id: FeishuMentionId
    name: Annotated[str, Field(min_length=1, max_length=160)]
    tenant_key: FeishuIdentifier


class FeishuSenderId(FeishuDomainModel):
    open_id: FeishuIdentifier
    union_id: FeishuIdentifier | None = None
    user_id: FeishuIdentifier | None = None


class FeishuEventSender(FeishuDomainModel):
    sender_id: FeishuSenderId
    sender_type: FeishuSenderType
    tenant_key: FeishuIdentifier


class FeishuTextMessage(FeishuDomainModel):
    message_id: FeishuIdentifier
    root_id: FeishuIdentifier | None = None
    parent_id: FeishuIdentifier | None = None
    create_time: FeishuTimestamp
    chat_id: FeishuIdentifier
    chat_type: FeishuChatType
    message_type: Literal["text"]
    content: Annotated[str, Field(min_length=2, max_length=8_192)]
    mentions: list[FeishuMention] = Field(default_factory=list, max_length=50)

    @field_validator("content")
    @classmethod
    def validate_text_content(cls, value: str) -> str:
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Feishu text content must be a JSON object") from exc
        if not isinstance(decoded, dict) or set(decoded) != {"text"}:
            raise ValueError("Feishu text content must contain only text")
        text = decoded.get("text")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 4_000:
            raise ValueError("Feishu text must contain 1 to 4000 characters")
        reject_private_reasoning_markup(text)
        return value

    def public_text(self, *, bot_open_id: str | None = None) -> str:
        decoded = json.loads(self.content)
        text = str(decoded["text"])
        if bot_open_id is not None:
            keys = {
                mention.key
                for mention in self.mentions
                if mention.id.open_id == bot_open_id
            }
            for key in keys:
                text = text.replace(key, " ")
        normalized = " ".join(text.split())
        if not normalized:
            raise ValueError("Feishu message has no text after removing the bot mention")
        return normalized


class FeishuMessageReceiveEvent(FeishuDomainModel):
    sender: FeishuEventSender
    message: FeishuTextMessage


class FeishuEventHeader(FeishuDomainModel):
    event_id: FeishuIdentifier
    event_type: Literal["im.message.receive_v1"]
    create_time: FeishuTimestamp
    tenant_key: FeishuIdentifier
    app_id: FeishuIdentifier


class FeishuV2MessageReceiveEnvelope(FeishuDomainModel):
    """Strict normalized v2.0 ``im.message.receive_v1`` domain event."""

    schema_: Literal["2.0"] = Field(alias="schema")
    header: FeishuEventHeader
    event: FeishuMessageReceiveEvent


class FeishuIngressStatus(StrEnum):
    RECEIVED = "received"
    IGNORED = "ignored"
    REJECTED = "rejected"
    COMMAND_SUBMITTED = "command_submitted"


class FeishuPrincipalSource(StrEnum):
    EXPLICIT_IDENTITY = "explicit_identity"
    TENANT_S1_PUBLIC = "tenant_s1_public"


class FeishuIngressDecision(StrEnum):
    ACCEPTED = "accepted"
    EVENT_REPLAYED = "event_replayed"
    MESSAGE_REPLAYED = "message_replayed"
    UNKNOWN_APP = "unknown_app"
    CROSS_TENANT = "cross_tenant"
    UNKNOWN_IDENTITY = "unknown_identity"
    IDENTITY_NOT_AUTHORIZED = "identity_not_authorized"
    BOT_SENDER = "bot_sender"
    APP_SENDER = "app_sender"
    GROUP_NOT_MENTIONED = "group_not_mentioned"
    GROUP_NOT_AUTHORIZED = "group_not_authorized"
    INVALID_EVENT = "invalid_event"
    UNSUPPORTED_SCHEMA = "unsupported_schema"
    UNSUPPORTED_EVENT_TYPE = "unsupported_event_type"
    UNSUPPORTED_MESSAGE_TYPE = "unsupported_message_type"
    EMPTY_MESSAGE = "empty_message"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    CALLBACK_BUDGET_EXCEEDED = "callback_budget_exceeded"


class FeishuInboundIdentityKey(CamelModel):
    """Untrusted channel identifiers that must be resolved by the server."""

    schema_version: Literal["feishu-identity-key.v1"] = "feishu-identity-key.v1"
    app_id: FeishuIdentifier
    tenant_key: FeishuIdentifier
    open_id: FeishuIdentifier
    chat_id: FeishuIdentifier
    chat_type: FeishuChatType


class FeishuIngressAudit(CamelModel):
    """Redacted audit payload stored beside indexed ingress facts."""

    schema_version: Literal["feishu-ingress-audit.v1"] = "feishu-ingress-audit.v1"
    sdk_authenticated: Literal[True] = True
    payload_stored: Literal[False] = False
    content_stored: Literal[False] = False
    invalid_envelope: bool = False
    principal_source: FeishuPrincipalSource | None = None
    policy_version: Literal["task-011a-round-1"] = "task-011a-round-1"


class FeishuCallbackAck(BaseModel):
    """Deterministic return value consumed by the SDK callback wrapper."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, str_strip_whitespace=True)

    status: Literal["accepted", "replayed", "ignored", "rejected", "retry"]
    event_id: FeishuIdentifier | None = None
    message_id: FeishuIdentifier | None = None
    trace_id: Identifier
    decision: FeishuIngressDecision
    conversation_id: Identifier | None = None
    command_id: Identifier | None = None

    @model_validator(mode="after")
    def validate_command_binding(self) -> FeishuCallbackAck:
        has_binding = self.conversation_id is not None or self.command_id is not None
        if self.status in {"accepted", "replayed"}:
            if self.conversation_id is None or self.command_id is None:
                raise ValueError("accepted and replayed callbacks require formal bindings")
        elif has_binding:
            raise ValueError("non-command callbacks cannot expose formal bindings")
        return self


FEISHU_CARD_MAX_BYTES = 30 * 1024


class FeishuCardStage(StrEnum):
    QUEUED = "queued"
    UNDERSTANDING = "understanding"
    RETRIEVING = "retrieving"
    VALIDATING = "validating"
    COMPOSING = "composing"
    FINAL = "final"


class FeishuCardOutcome(StrEnum):
    """Server-derived public outcome used only for deterministic card semantics."""

    IN_PROGRESS = "in_progress"
    SUCCEEDED = "succeeded"
    INSUFFICIENT = "insufficient"
    FAILED = "failed"


class FeishuCardDeliveryStatus(StrEnum):
    PENDING = "pending"
    LEASED = "leased"
    RETRYABLE = "retryable"
    DELIVERED = "delivered"
    TERMINAL = "terminal"


class FeishuCardDeliveryOperation(StrEnum):
    INITIAL_REPLY_AND_CARD = "initial_reply_and_card"
    UPDATE_CARD = "update_card"


class FeishuCardProjection(CamelModel):
    """Public-only interactive-card projection reconstructed from formal facts."""

    schema_version: Literal["feishu-public-card.v1"] = "feishu-public-card.v1"
    stage: FeishuCardStage
    outcome: FeishuCardOutcome = FeishuCardOutcome.IN_PROGRESS
    title: Annotated[str, Field(min_length=1, max_length=120)]
    public_markdown: Annotated[str, Field(min_length=1, max_length=8_000)]
    trace_id: Identifier
    request_id: Identifier
    citation_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    result_basis: list[Annotated[str, Field(min_length=1, max_length=240)]] = Field(
        default_factory=list, max_length=20
    )
    result_refs: list[Identifier] = Field(default_factory=list, max_length=20)
    limitations: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=20
    )

    @field_validator("public_markdown")
    @classmethod
    def validate_public_markdown(cls, value: str) -> str:
        return reject_private_reasoning_markup(value)

    @field_validator("limitations")
    @classmethod
    def validate_limitations(cls, values: list[str]) -> list[str]:
        return [reject_private_reasoning_markup(value) for value in values]

    @field_validator("result_basis")
    @classmethod
    def validate_result_basis(cls, values: list[str]) -> list[str]:
        return [reject_private_reasoning_markup(value) for value in values]

    @model_validator(mode="after")
    def validate_card_size(self) -> FeishuCardProjection:
        if self.result_basis and (
            self.stage is not FeishuCardStage.FINAL
            or self.outcome is not FeishuCardOutcome.SUCCEEDED
            or not self.result_refs
        ):
            raise ValueError("Feishu result basis requires a successful bound final result")
        encoded = json.dumps(
            self.model_dump(mode="json", by_alias=True),
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) > FEISHU_CARD_MAX_BYTES:
            raise ValueError("Feishu interactive card exceeds the 30KB boundary")
        return self


class FeishuCardDeliveryAudit(CamelModel):
    """Credential-free audit fact for one offline card delivery attempt."""

    schema_version: Literal["feishu-card-delivery-audit.v1"] = (
        "feishu-card-delivery-audit.v1"
    )
    delivery_id: Identifier
    ingress_id: Identifier
    command_id: Identifier
    operation: FeishuCardDeliveryOperation
    projection_version: int = Field(ge=1)
    attempt: int = Field(ge=1, le=100)
    status: FeishuCardDeliveryStatus
    outcome: Literal["succeeded", "retry_scheduled", "terminal"]
    failure_code: Annotated[str, Field(min_length=2, max_length=120)] | None = None
    occurred_at: AwareDatetime

    @model_validator(mode="after")
    def validate_outcome(self) -> FeishuCardDeliveryAudit:
        if self.outcome == "succeeded" and self.failure_code is not None:
            raise ValueError("successful card delivery cannot retain a failure code")
        if self.outcome != "succeeded" and self.failure_code is None:
            raise ValueError("unsuccessful card delivery requires a failure code")
        return self


class Ag23AuthorizedRunCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, str_strip_whitespace=True)

    run_ref: Identifier
    subject: Annotated[str, Field(min_length=1, max_length=120)]


class Ag23RunResolution(BaseModel):
    """Server-only AG23 candidate resolution; user UUIDs are never an input."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, str_strip_whitespace=True)

    schema_version: Literal["feishu-ag23-run-resolution.v1"] = (
        "feishu-ag23-run-resolution.v1"
    )
    status: Literal["bound", "clarification_required"]
    candidate_count: int = Field(ge=0, le=100)
    active_run_ref: Identifier | None = None
    reason: Literal[
        "unique_authorized_candidate",
        "no_authorized_candidate",
        "multiple_authorized_candidates",
    ]

    @model_validator(mode="after")
    def validate_resolution(self) -> Ag23RunResolution:
        if self.status == "bound":
            if (
                self.candidate_count != 1
                or self.active_run_ref is None
                or self.reason != "unique_authorized_candidate"
            ):
                raise ValueError("bound AG23 resolution requires one server candidate")
        elif self.active_run_ref is not None or self.candidate_count == 1:
            raise ValueError("clarification cannot bind an active run")
        return self


def resolve_ag23_run(
    candidates: list[Ag23AuthorizedRunCandidate],
) -> Ag23RunResolution:
    """Bind only the authoritative candidate set loaded by the server."""

    if len(candidates) == 1:
        return Ag23RunResolution(
            status="bound",
            candidate_count=1,
            active_run_ref=candidates[0].run_ref,
            reason="unique_authorized_candidate",
        )
    return Ag23RunResolution(
        status="clarification_required",
        candidate_count=len(candidates),
        reason=(
            "no_authorized_candidate"
            if not candidates
            else "multiple_authorized_candidates"
        ),
    )

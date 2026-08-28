"""Core conversation and provider contracts."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, JsonValue, model_validator

from contracts.base import CamelModel
from contracts.orchestration import AssistantPayload


class AgentKey(StrEnum):
    BASIC_QA = "basic_qa"
    KEI_EXPLAIN = "kei_explain"
    COMPARISON_INSIGHT = "comparison_insight"
    JIRA_ANALYSIS = "jira_analysis"
    REPORT_DRAFT = "report_draft"


class Intent(StrEnum):
    KNOWLEDGE_QUESTION = "knowledge_question"
    RULE_QUESTION = "rule_question"
    PROGRESS_QUESTION = "progress_question"
    UNSUPPORTED = "unsupported"


class CitationDataStatus(StrEnum):
    CONFIRMED = "confirmed"
    CANDIDATE = "candidate"
    INSUFFICIENT = "insufficient"
    UNVERIFIED = "unverified"


class AnswerStatus(StrEnum):
    SUCCESS = "success"
    INSUFFICIENT = "insufficient"
    CONFLICT = "conflict"
    UNSUPPORTED = "unsupported"
    UNVERIFIED = "unverified"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    BUSINESS_EVENT = "business_event"


class PublicEventType(StrEnum):
    MESSAGE_RECEIVED = "message.received"
    INPUT_VALIDATED = "input.validated"
    INTENT_PARSED = "intent.parsed"
    AGENT_ROUTED = "agent.routed"
    KNOWLEDGE_RETRIEVED = "knowledge.retrieved"
    CITATION_VALIDATED = "citation.validated"
    ANSWER_COMPLETED = "answer.completed"
    ANSWER_FAILED = "answer.failed"


class ParsedQuery(CamelModel):
    agent_key: AgentKey
    intent: Intent
    query: Annotated[str, Field(min_length=1, max_length=4000)]
    entities: dict[str, JsonValue] = Field(default_factory=dict)
    knowledge_version: Annotated[str, Field(min_length=1, max_length=128)]
    conversation_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None


class Citation(CamelModel):
    knowledge_id: Annotated[str, Field(min_length=1, max_length=512)]
    title: Annotated[str, Field(min_length=1, max_length=300)]
    source_file: Annotated[str, Field(min_length=1, max_length=500)]
    source_locator: Annotated[str, Field(min_length=1, max_length=500)]
    rule_version: Annotated[str, Field(min_length=1, max_length=128)] | None
    data_status: CitationDataStatus
    source_hash: Annotated[str, Field(pattern=r"^[a-fA-F0-9]{64}$")] | None = None
    provider_dataset_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    provider_document_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    provider_segment_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None

    @model_validator(mode="after")
    def validate_unverified_provenance(self) -> "Citation":
        provider_ids = (
            self.provider_dataset_id,
            self.provider_document_id,
            self.provider_segment_id,
        )
        if self.data_status is CitationDataStatus.UNVERIFIED:
            if self.rule_version is not None:
                raise ValueError("An unverified citation cannot claim a rule version")
            if any(value is None for value in provider_ids):
                raise ValueError("An unverified citation requires provider provenance identifiers")
        elif self.rule_version is None:
            raise ValueError("A governed citation requires a rule version")
        return self


class AssistantAnswer(CamelModel):
    status: AnswerStatus
    answer: Annotated[str, Field(min_length=1, max_length=8000)]
    citations: list[Citation] = Field(default_factory=list, max_length=20)
    knowledge_version: Annotated[str, Field(min_length=1, max_length=128)]
    provider: Annotated[str, Field(min_length=1, max_length=80)]
    provider_conversation_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    provider_message_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    limitations: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=20
    )
    trace_id: Annotated[str, Field(min_length=1, max_length=128)]
    demo_mode: bool
    assistant_payload: AssistantPayload | None = None

    @model_validator(mode="after")
    def validate_success_has_citation(self) -> "AssistantAnswer":
        if (
            self.status is AnswerStatus.SUCCESS
            and not self.citations
            and self.assistant_payload is None
        ):
            raise ValueError("A successful answer must contain at least one citation")
        if self.status is AnswerStatus.UNVERIFIED and not self.citations:
            raise ValueError("An unverified answer must contain at least one citation")
        return self


class UserMessageContent(CamelModel):
    kind: Literal["user_text"] = "user_text"
    text: Annotated[str, Field(min_length=1, max_length=4000)]


class AssistantMessageContent(CamelModel):
    kind: Literal["assistant_answer"] = "assistant_answer"
    answer: AssistantAnswer


class BusinessEventMessageContent(CamelModel):
    kind: Literal["business_event"] = "business_event"
    event_type: PublicEventType
    summary: Annotated[str, Field(min_length=1, max_length=500)]


MessageContent = UserMessageContent | AssistantMessageContent | BusinessEventMessageContent


class Conversation(CamelModel):
    id: str
    owner_user_id: str
    title: Annotated[str, Field(min_length=1, max_length=120)]
    status: Literal["active", "archived"] = "active"
    source_channel: Literal["web_demo"] = "web_demo"
    demo_mode: bool = True
    persistence: Literal["in_memory_restart_clears"] = "in_memory_restart_clears"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class Message(CamelModel):
    id: str
    conversation_id: str
    role: MessageRole
    content: MessageContent
    trace_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class PublicEvent(CamelModel):
    id: str
    conversation_id: str
    event_type: PublicEventType
    label: Annotated[str, Field(min_length=1, max_length=120)]
    status: Literal["completed", "failed"]
    details: dict[str, JsonValue] = Field(default_factory=dict)
    trace_id: str
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

"""Formal Conversation and Message contracts, separate from Demo DTOs."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from contracts.domain_v1.common import (
    AwareDatetime,
    ContractV1Model,
    Identifier,
    PermissionScopeId,
    reject_private_reasoning_markup,
)
from contracts.domain_v1.enums import Classification
from contracts.domain_v1.meta_help import META_HELP_ANSWER
from contracts.intelligent_answering import IntelligentAdvisorProjection
from contracts.models import MessageRole
from contracts.orchestration import AssistantPayload, AssistantPayloadStatus, QueryIntent

CONVERSATION_SCHEMA_VERSION: Literal["conversation.v1"] = "conversation.v1"
MESSAGE_SCHEMA_VERSION: Literal["message.v1"] = "message.v1"


class ConversationStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class SourceChannel(StrEnum):
    WEB = "web"
    FEISHU = "feishu"
    CLI = "cli"
    MCP = "mcp"


class MessageType(StrEnum):
    USER_TEXT = "user_text"
    ASSISTANT_ANSWER = "assistant_answer"
    BUSINESS_EVENT = "business_event"


class MessageStatus(StrEnum):
    ACCEPTED = "accepted"
    FAILED = "failed"
    REDACTED = "redacted"


class UserTextContentV1(ContractV1Model):
    kind: Literal["user_text"] = "user_text"
    text: Annotated[str, Field(min_length=1, max_length=4_000)]


class FormalKnowledgeCitationV1(ContractV1Model):
    """Public, source-located citation from the single approved Dify Dataset."""

    citation_id: Identifier
    dataset_id: Literal["afdc4fa9-818c-44d2-a481-f0ec9ed05442"]
    document_id: Annotated[str, Field(min_length=1, max_length=128)]
    document_name: Annotated[str, Field(min_length=1, max_length=250)]
    segment_id: Annotated[str, Field(min_length=1, max_length=128)]
    authority_status: Literal["department_approved"] = "department_approved"
    retrieval_status: Literal["source_located"] = "source_located"


class ProviderTraceV1(ContractV1Model):
    provider: Literal["dify"] = "dify"
    conversation_id: Annotated[str, Field(min_length=1, max_length=128)]
    message_id: Annotated[str, Field(min_length=1, max_length=128)]
    task_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None


class PublicAnalysisSummaryV1(ContractV1Model):
    """Deterministic public reasoning summary; never model chain-of-thought."""

    schema_version: Literal["public-analysis-summary.v1"] = "public-analysis-summary.v1"
    intent: QueryIntent
    outcome: AssistantPayloadStatus
    basis: Literal[
        "approved_knowledge",
        "postgresql_scoring_facts",
        "postgresql_run_status",
        "controlled_status",
    ]
    capability: (
        Literal[
            "context_read",
            "run_analyze",
            "score_query",
            "comparison_query",
            "score_explain",
            "quality_query",
            "report_facts",
        ]
        | None
    ) = None
    verification: Literal[
        "citation_validated",
        "result_snapshot_validated",
        "status_validated",
    ]
    citation_count: int = Field(default=0, ge=0, le=20)
    evidence_count: int = Field(default=0, ge=0, le=20)
    result_ref: Identifier | None = None

    @model_validator(mode="after")
    def validate_public_basis(self) -> "PublicAnalysisSummaryV1":
        if self.basis == "approved_knowledge":
            if (
                self.intent not in {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY}
                or self.capability is not None
                or self.citation_count < 1
                or self.evidence_count != 0
                or self.result_ref is not None
                or self.verification != "citation_validated"
            ):
                raise ValueError("approved knowledge summary requires validated citations")
        elif self.basis == "postgresql_scoring_facts":
            if (
                self.intent
                in {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY, QueryIntent.RUN_STATUS}
                or self.capability is None
                or self.citation_count != 0
                or self.evidence_count < 1
                or self.result_ref is None
                or self.verification != "result_snapshot_validated"
            ):
                raise ValueError("scoring summary requires a validated PostgreSQL result")
        elif self.basis == "postgresql_run_status":
            if (
                self.intent is not QueryIntent.RUN_STATUS
                or self.capability != "context_read"
                or self.citation_count != 0
                or self.evidence_count != 0
                or self.result_ref is None
                or self.verification != "result_snapshot_validated"
            ):
                raise ValueError("run status summary requires a validated PostgreSQL result")
        elif (
            self.outcome is AssistantPayloadStatus.OK
            or self.citation_count != 0
            or self.evidence_count != 0
            or self.result_ref is not None
            or self.verification != "status_validated"
        ):
            raise ValueError("controlled status summary cannot assert result facts")
        return self


class AssistantAnswerContentV1(ContractV1Model):
    kind: Literal["assistant_answer"] = "assistant_answer"
    markdown: Annotated[str, Field(min_length=1, max_length=8_000)]
    citation_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    score_result_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    run_status_result_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    limitations: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=20
    )
    citations: list[FormalKnowledgeCitationV1] = Field(default_factory=list, max_length=20)
    assistant_payload: AssistantPayload | None = None
    # Advisor answers persist provider trace only in the internal Dify-turn
    # fence.  When this public field is absent, omit it entirely rather than
    # serializing a misleading ``providerTrace: null`` marker.
    provider_trace: ProviderTraceV1 | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    analysis_summary: PublicAnalysisSummaryV1 | None = None
    advisor_projection: IntelligentAdvisorProjection | None = None

    @field_validator("markdown")
    @classmethod
    def validate_public_markdown(cls, markdown: str) -> str:
        return reject_private_reasoning_markup(markdown)

    @field_validator("limitations")
    @classmethod
    def validate_public_limitations(cls, limitations: list[str]) -> list[str]:
        return [reject_private_reasoning_markup(item) for item in limitations]

    @model_validator(mode="after")
    def validate_formal_result_binding(self) -> "AssistantAnswerContentV1":
        payload = self.assistant_payload
        if self.advisor_projection is not None:
            if (
                self.markdown != self.advisor_projection.main_answer
                or payload is not None
                or self.citations
                or self.citation_ids
                or self.score_result_ids
                or self.run_status_result_ids
                or self.provider_trace is not None
                or self.analysis_summary is not None
            ):
                raise ValueError("advisor projection must be the sole public answer fact")
            return self
        if payload is None:
            if self.citations or self.run_status_result_ids:
                raise ValueError("formal citations require assistantPayload")
            if self.analysis_summary is not None and (
                self.analysis_summary.basis != "postgresql_scoring_facts"
                or self.analysis_summary.result_ref is None
                or self.score_result_ids != [self.analysis_summary.result_ref]
                or self.analysis_summary.citation_count != 0
            ):
                raise ValueError("local analysis summary must bind its scoring result")
            return self
        if payload.status.value == "ok" and payload.intent.value in {
            "general_qa",
            "rule_query",
        }:
            controlled_meta_help = (
                payload.intent is QueryIntent.GENERAL_QA
                and payload.ui_view.value == "text"
                and payload.result_ref is None
                and payload.context_updates.is_empty()
                and self.markdown == META_HELP_ANSWER
                and not self.citations
                and not self.citation_ids
                and not self.score_result_ids
                and not self.run_status_result_ids
            )
            if not controlled_meta_help and (
                not self.citations or self.score_result_ids or self.run_status_result_ids
            ):
                raise ValueError("knowledge answers require citations and no score result")
        elif payload.status.value == "ok" and payload.intent.value == "run_status":
            if (
                payload.result_ref is None
                or self.run_status_result_ids != [payload.result_ref]
                or self.score_result_ids
                or self.citations
            ):
                raise ValueError("run status answers must bind exactly one run status result")
        elif payload.status.value == "ok":
            if (
                payload.result_ref is None
                or self.score_result_ids != [payload.result_ref]
                or self.run_status_result_ids
            ):
                raise ValueError("business answers must bind exactly the payload resultRef")
            if self.citations:
                raise ValueError("business evidence cannot be exposed as Dify citations")
        elif payload.status.value == "conflict":
            if payload.intent.value not in {"general_qa", "rule_query"}:
                raise ValueError("only knowledge answers can report a formal conflict")
            if len({citation.citation_id for citation in self.citations}) < 2:
                raise ValueError("knowledge conflict requires two distinct citations")
            if self.score_result_ids or self.run_status_result_ids:
                raise ValueError("knowledge conflict cannot bind score results")
        elif self.citations or self.score_result_ids or self.run_status_result_ids:
            raise ValueError("non-success answers cannot bind citations or score results")
        if self.provider_trace is None:
            raise ValueError("formal assistantPayload requires providerTrace")
        if self.analysis_summary is not None and (
            self.analysis_summary.intent is not payload.intent
            or self.analysis_summary.outcome is not payload.status
            or self.analysis_summary.result_ref != payload.result_ref
            or self.analysis_summary.citation_count != len(self.citations)
        ):
            raise ValueError("public analysis summary must match the assistant payload")
        return self


class BusinessEventContentV1(ContractV1Model):
    kind: Literal["business_event"] = "business_event"
    event_type: Annotated[
        str,
        Field(
            min_length=3,
            max_length=120,
            pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$",
        ),
    ]
    summary: Annotated[str, Field(min_length=1, max_length=500)]
    resource_refs: list[Identifier] = Field(default_factory=list, max_length=20)

    @field_validator("summary")
    @classmethod
    def validate_public_summary(cls, summary: str) -> str:
        return reject_private_reasoning_markup(summary)


MessageContentV1 = Annotated[
    UserTextContentV1 | AssistantAnswerContentV1 | BusinessEventContentV1,
    Field(discriminator="kind"),
]


class ConversationV1(ContractV1Model):
    schema_version: Literal["conversation.v1"] = CONVERSATION_SCHEMA_VERSION
    id: Identifier
    owner_user_id: Identifier
    title: Annotated[str, Field(min_length=1, max_length=120)]
    status: ConversationStatus
    source_channel: SourceChannel
    classification: Classification
    permission_scope_id: PermissionScopeId
    last_message_at: AwareDatetime | None = None
    row_version: int = Field(ge=0)
    created_at: AwareDatetime
    archived_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_archive_fields(self) -> "ConversationV1":
        if self.status is ConversationStatus.ARCHIVED and self.archived_at is None:
            raise ValueError("archived conversation requires archivedAt")
        if self.status is ConversationStatus.ACTIVE and self.archived_at is not None:
            raise ValueError("active conversation cannot have archivedAt")
        if self.archived_at is not None and self.archived_at < self.created_at:
            raise ValueError("archivedAt cannot precede createdAt")
        if self.last_message_at is not None and self.last_message_at < self.created_at:
            raise ValueError("lastMessageAt cannot precede createdAt")
        return self


class MessageV1(ContractV1Model):
    schema_version: Literal["message.v1"] = MESSAGE_SCHEMA_VERSION
    id: Identifier
    conversation_id: Identifier
    role: MessageRole
    message_type: MessageType
    content: MessageContentV1
    status: MessageStatus
    classification: Classification
    permission_scope_id: PermissionScopeId
    correlation_id: Identifier
    created_at: AwareDatetime

    @model_validator(mode="after")
    def validate_role_and_content(self) -> "MessageV1":
        expected = {
            MessageRole.USER: (MessageType.USER_TEXT, "user_text"),
            MessageRole.ASSISTANT: (MessageType.ASSISTANT_ANSWER, "assistant_answer"),
            MessageRole.BUSINESS_EVENT: (MessageType.BUSINESS_EVENT, "business_event"),
        }[self.role]
        if self.message_type is not expected[0] or self.content.kind != expected[1]:
            raise ValueError("message role, messageType, and content kind must match")
        return self

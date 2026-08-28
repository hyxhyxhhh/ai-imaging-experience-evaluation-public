"""Formal local-MVP HTTP contracts generated into OpenAPI."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, JsonValue, model_validator

from contracts.base import CamelModel
from contracts.domain_v1.common import AwareDatetime, Identifier
from contracts.domain_v1.conversation import (
    ConversationV1,
    FormalKnowledgeCitationV1,
    MessageV1,
    ProviderTraceV1,
)
from contracts.intelligent_answering import IntelligentAdvisorProjection
from contracts.orchestration import AssistantPayload, ControlledPageContext, QueryIntent
from contracts.scoring_slice import BaseTierResultRequestV1


class ComponentStatus(StrEnum):
    READY = "ready"
    DEGRADED = "degraded"
    NOT_READY = "not_ready"


class KnowledgeAuthorityStatus(StrEnum):
    DEPARTMENT_APPROVED = "department_approved"


class KnowledgePreparationStatus(StrEnum):
    SOURCE_MATERIAL_PENDING_STRUCTURING = "source_material_pending_structuring"
    STRUCTURED = "structured"


class KnowledgeRetrievalStatus(StrEnum):
    NOT_CONNECTED = "not_connected"
    READY = "ready"
    DEGRADED = "degraded"
    CONFLICT = "conflict"


class MessageCommandStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEAD = "dead"
    CANCELLED = "cancelled"


class FormalErrorBody(CamelModel):
    code: Annotated[str, Field(min_length=3, max_length=120)]
    message: Annotated[str, Field(min_length=1, max_length=500)]
    details: dict[str, JsonValue] = Field(default_factory=dict)
    retryable: bool = False
    request_id: Identifier


class FormalErrorResponse(CamelModel):
    error: FormalErrorBody


class ReadinessComponent(CamelModel):
    status: ComponentStatus
    code: Annotated[str, Field(min_length=2, max_length=120)]


class FormalLiveResponse(CamelModel):
    request_id: Identifier
    status: Literal["live"] = "live"
    api_version: Literal["v1"] = "v1"


class FormalReadyResponse(CamelModel):
    request_id: Identifier
    status: Literal["ready", "not_ready"]
    components: dict[str, ReadinessComponent] = Field(max_length=12)


class PrincipalScope(CamelModel):
    id: Identifier
    name: Annotated[str, Field(min_length=1, max_length=160)]
    classification_clearance: Literal["S1", "S2", "S3", "S4"]


class FormalPrincipal(CamelModel):
    id: Identifier
    display_name: Annotated[str, Field(min_length=1, max_length=160)]
    roles: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        min_length=1, max_length=20
    )
    scopes: list[PrincipalScope] = Field(min_length=1, max_length=50)


class FormalMeResponse(CamelModel):
    request_id: Identifier
    principal: FormalPrincipal
    capabilities: dict[str, bool] = Field(max_length=30)


class FormalKnowledgeStatus(CamelModel):
    authority_status: KnowledgeAuthorityStatus
    preparation_status: KnowledgePreparationStatus
    retrieval_status: KnowledgeRetrievalStatus
    knowledge_version: Annotated[str, Field(min_length=1, max_length=128)]


class FormalSystemStatusResponse(CamelModel):
    request_id: Identifier
    build_version: Annotated[str, Field(min_length=1, max_length=80)]
    persistence: ReadinessComponent
    provider: ReadinessComponent
    knowledge: FormalKnowledgeStatus
    capabilities: dict[str, bool] = Field(max_length=30)


class FormalCreateConversationRequest(CamelModel):
    title: Annotated[str, Field(min_length=1, max_length=120)] = "新对话"


class FormalConversationResponse(CamelModel):
    request_id: Identifier
    conversation: ConversationV1


class FormalConversationListResponse(CamelModel):
    request_id: Identifier
    items: list[ConversationV1] = Field(max_length=100)
    next_cursor: str | None = Field(default=None, max_length=500)
    has_more: bool


class FormalPatchConversationRequest(CamelModel):
    row_version: int = Field(ge=0)
    title: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    archive: Literal[True] | None = None

    @model_validator(mode="after")
    def require_one_operation(self) -> "FormalPatchConversationRequest":
        if (self.title is None) == (self.archive is None):
            raise ValueError("exactly one of title or archive is required")
        return self


class FormalMessageListResponse(CamelModel):
    request_id: Identifier
    items: list[MessageV1] = Field(
        max_length=100,
        description=(
            "Messages in chronological order within this window. Without a cursor, "
            "the window contains the newest visible messages."
        ),
    )
    next_cursor: str | None = Field(
        default=None,
        max_length=500,
        description="Opaque cursor for the next older message window.",
    )
    has_more: bool = Field(description="Whether older visible messages are available.")


class FormalSendMessageRequest(CamelModel):
    content: Annotated[str, Field(min_length=1, max_length=4_000)]
    page_context: ControlledPageContext | None = None


class MessageCommandAcceptedResponse(CamelModel):
    request_id: Identifier
    command_id: Identifier
    job_id: Identifier
    status: MessageCommandStatus
    user_message: MessageV1
    status_url: Annotated[str, Field(pattern=r"^/api/v1/message-commands/[A-Za-z0-9-]+$")]
    events_url: Annotated[str, Field(pattern=r"^/api/v1/conversations/[A-Za-z0-9-]+/events$")]
    idempotent_replay: bool


class MessageCommandStatusResponse(CamelModel):
    request_id: Identifier
    command_id: Identifier
    job_id: Identifier
    status: MessageCommandStatus
    attempt: int = Field(ge=0)
    max_attempts: int = Field(ge=1)
    user_message_id: Identifier
    assistant_message_id: Identifier
    error_code: Annotated[str, Field(min_length=2, max_length=120)] | None = None


class RunStatusResultV1(CamelModel):
    schema_version: Literal["run-status-result.v1"] = "run-status-result.v1"
    result_id: Identifier
    command_id: Identifier
    conversation_id: Identifier
    status: MessageCommandStatus
    attempt: int = Field(ge=0)
    max_attempts: int = Field(ge=1)
    error_code: Annotated[str, Field(min_length=2, max_length=120)] | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    synthetic: Literal[False] = False


class FormalRunStatusResultResponse(CamelModel):
    request_id: Identifier
    result: RunStatusResultV1


class FormalProgressContext(CamelModel):
    stage: Literal["understanding", "retrieving", "validating", "composing"]
    intent: QueryIntent | None = None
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
    basis: Literal[
        "pending",
        "approved_knowledge",
        "postgresql_scoring_facts",
        "postgresql_run_status",
        "controlled_status",
    ] = "pending"
    result_ref: Identifier | None = None
    citation_count: int = Field(default=0, ge=0, le=20)
    evidence_count: int = Field(default=0, ge=0, le=20)

    @model_validator(mode="after")
    def validate_stage_facts(self) -> "FormalProgressContext":
        if self.stage in {"understanding", "retrieving", "validating"}:
            if (
                self.intent is not None
                or self.capability is not None
                or self.basis != "pending"
                or self.result_ref is not None
                or self.citation_count
                or self.evidence_count
            ):
                raise ValueError("pre-validation progress cannot claim result provenance")
            return self
        if self.stage != "composing":
            raise ValueError("unsupported public progress stage")
        if self.intent is None:
            raise ValueError("composing progress requires a validated intent")
        if self.basis == "approved_knowledge":
            if (
                self.intent not in {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY}
                or self.capability is not None
                or self.result_ref is not None
                or self.citation_count < 1
                or self.evidence_count != 0
            ):
                raise ValueError("knowledge progress requires validated citation provenance")
        elif self.basis == "postgresql_scoring_facts":
            if (
                self.intent
                in {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY, QueryIntent.RUN_STATUS}
                or self.capability is None
                or self.result_ref is None
                or self.citation_count != 0
                or self.evidence_count < 1
            ):
                raise ValueError("scoring progress requires validated result provenance")
        elif self.basis == "postgresql_run_status":
            if (
                self.intent is not QueryIntent.RUN_STATUS
                or self.capability != "context_read"
                or self.result_ref is None
                or self.citation_count != 0
                or self.evidence_count != 0
            ):
                raise ValueError("run status progress requires validated result provenance")
        elif self.basis == "controlled_status":
            if self.result_ref is not None or self.citation_count or self.evidence_count:
                raise ValueError("controlled status progress cannot claim result provenance")
        else:
            raise ValueError("verified progress cannot remain pending")
        return self


class FormalPublicEvent(CamelModel):
    event_id: Identifier
    event_type: Annotated[
        str,
        Field(
            min_length=3,
            max_length=120,
            pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$",
        ),
    ]
    occurred_at: AwareDatetime
    correlation_id: Identifier
    status: Annotated[str, Field(min_length=2, max_length=40)]
    resource_refs: list[Identifier] = Field(default_factory=list, max_length=20)
    progress: FormalProgressContext | None = None


class FormalEventReplayResponse(CamelModel):
    request_id: Identifier
    items: list[FormalPublicEvent] = Field(max_length=200)
    last_event_id: Identifier | None = None


class LocalAssistantOutput(CamelModel):
    """Validated internal Gateway output before formal Message persistence."""

    markdown: Annotated[str, Field(min_length=1, max_length=8_000)]
    limitations: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=20
    )
    score_request: BaseTierResultRequestV1 | None = None
    assistant_payload: AssistantPayload | None = None
    citations: list[FormalKnowledgeCitationV1] = Field(default_factory=list, max_length=20)
    provider_trace: ProviderTraceV1 | None = None
    advisor_projection: IntelligentAdvisorProjection | None = None
    # A non-null value is deliberately impossible. Keeping the barrier explicit makes
    # model_construct/provider bypass attempts fail when the output is revalidated.
    score_result: None = None

    @model_validator(mode="after")
    def validate_gateway_mode(self) -> "LocalAssistantOutput":
        if self.advisor_projection is not None:
            if (
                self.markdown != self.advisor_projection.main_answer
                or self.assistant_payload is not None
                or self.score_request is not None
                or self.citations
                or self.score_result is not None
                or self.provider_trace is None
            ):
                raise ValueError(
                    "advisor output requires one projection and an internal provider trace"
                )
            return self
        if self.assistant_payload is not None and self.score_request is not None:
            raise ValueError("formal Dify output cannot use the local scoring request path")
        if len({item.citation_id for item in self.citations}) != len(self.citations):
            raise ValueError("formal citation ids must be unique")
        if self.assistant_payload is None and (self.citations or self.provider_trace is not None):
            raise ValueError("formal citation and Provider trace require assistantPayload")
        return self

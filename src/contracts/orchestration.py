"""Versioned contracts for Dify-centered orchestration."""

import json
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from contracts.base import CamelModel

QUERY_PLAN_VERSION: Literal["query-plan.v1"] = "query-plan.v1"
ASSISTANT_PAYLOAD_VERSION: Literal["assistant-payload.v1"] = "assistant-payload.v1"
PAGE_CONTEXT_VERSION: Literal["page-context.v1"] = "page-context.v1"
MAX_QUERY_PLAN_BYTES = 32_000
MAX_ASSISTANT_PAYLOAD_BYTES = 12_000
MAX_PAGE_CONTEXT_BYTES = 8_000
MAX_KNOWLEDGE_ANSWER_QUERY_CHARS = 1_000
MAX_KNOWLEDGE_ANSWER_QUERY_BYTES = 3_000
KNOWLEDGE_QUERY_PREPARATION_VERSION: Literal["knowledge-query-preparation.v2"] = (
    "knowledge-query-preparation.v2"
)

SafeRef = Annotated[
    str,
    Field(min_length=3, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"),
]
OpaqueConversationRef = Annotated[
    str,
    Field(min_length=42, max_length=42, pattern=r"^dify-user-[a-f0-9]{32}$"),
]


class QueryIntent(StrEnum):
    GENERAL_QA = "general_qa"
    RULE_QUERY = "rule_query"
    RUN_ANALYZE = "run_analyze"
    RUN_STATUS = "run_status"
    SCORE_OVERVIEW = "score_overview"
    SCORE_DETAIL = "score_detail"
    COMPARISON = "comparison"
    SCORE_EXPLAIN = "score_explain"
    DATA_QUALITY = "data_quality"
    REPORT_DRAFT = "report_draft"


class KnowledgeRetrievalAlias(StrEnum):
    PROJECT_GOAL = "project_goal"
    AG23_BASE_TIER = "ag23_base_tier"
    BASE_TIER = "base_tier"
    RULE_SOURCE = "rule_source"
    FORMULA_WEIGHT_THRESHOLD = "formula_weight_threshold"
    KEP_KEI = "kep_kei"


class KnowledgeRetrievalQueryPreparation(BaseModel):
    """Exact output emitted by the deterministic Dify knowledge-query node."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["knowledge-query-preparation.v2"] = Field(
        alias="schemaVersion"
    )
    original_query_sha256: Annotated[
        str, Field(pattern=r"^[0-9a-f]{64}$")
    ]
    retrieval_query: Annotated[str, Field(min_length=1, max_length=1_200)]
    answer_query: Annotated[
        str,
        Field(
            min_length=1,
            max_length=MAX_KNOWLEDGE_ANSWER_QUERY_CHARS,
            json_schema_extra={
                "x-maxUtf8Bytes": MAX_KNOWLEDGE_ANSWER_QUERY_BYTES,
            },
        ),
    ]
    applied_aliases: list[KnowledgeRetrievalAlias] = Field(max_length=6)

    @field_validator("answer_query")
    @classmethod
    def validate_answer_query_size(cls, value: str) -> str:
        if len(value.encode("utf-8")) > MAX_KNOWLEDGE_ANSWER_QUERY_BYTES:
            raise ValueError("answer_query exceeds the UTF-8 size limit")
        return value


class UiView(StrEnum):
    TEXT = "text"
    RULE_ANSWER = "rule_answer"
    RUN_STATUS = "run_status"
    SCORE_OVERVIEW = "score_overview"
    SCORE_DETAIL = "score_detail"
    COMPARISON_CHART = "comparison_chart"
    QUALITY_SUMMARY = "quality_summary"
    REPORT_DRAFT = "report_draft"


class AssistantPayloadStatus(StrEnum):
    OK = "ok"
    CLARIFICATION_REQUIRED = "clarification_required"
    INSUFFICIENT = "insufficient"
    CONFLICT = "conflict"
    FAILED = "failed"


KNOWLEDGE_INTENTS = frozenset({QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY})
BUSINESS_RESULT_INTENTS = frozenset(set(QueryIntent) - KNOWLEDGE_INTENTS)
SUCCESS_VIEWS_BY_INTENT: dict[QueryIntent, frozenset[UiView]] = {
    QueryIntent.GENERAL_QA: frozenset({UiView.TEXT}),
    QueryIntent.RULE_QUERY: frozenset({UiView.TEXT, UiView.RULE_ANSWER}),
    QueryIntent.RUN_ANALYZE: frozenset({UiView.RUN_STATUS, UiView.QUALITY_SUMMARY}),
    QueryIntent.RUN_STATUS: frozenset({UiView.RUN_STATUS}),
    QueryIntent.SCORE_OVERVIEW: frozenset({UiView.SCORE_OVERVIEW}),
    QueryIntent.SCORE_DETAIL: frozenset({UiView.SCORE_DETAIL}),
    QueryIntent.COMPARISON: frozenset({UiView.COMPARISON_CHART}),
    QueryIntent.SCORE_EXPLAIN: frozenset({UiView.SCORE_OVERVIEW, UiView.SCORE_DETAIL}),
    QueryIntent.DATA_QUALITY: frozenset({UiView.QUALITY_SUMMARY}),
    QueryIntent.REPORT_DRAFT: frozenset({UiView.REPORT_DRAFT}),
}


class SubjectRole(StrEnum):
    SUBJECT = "subject"
    COMPETITOR = "competitor"


class RunReference(CamelModel):
    mode: Literal["active", "explicit"]
    raw_mention: Annotated[str, Field(min_length=1, max_length=200)] | None = None


class SubjectMention(CamelModel):
    raw_mention: Annotated[str, Field(min_length=1, max_length=200)]
    role: SubjectRole


class QueryScope(CamelModel):
    phases: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=8
    )
    load_states: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=8
    )
    kep_mentions: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=20
    )
    kei_mentions: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=20
    )
    metric_mentions: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=30
    )


class QueryFilters(CamelModel):
    score_min: float | None = Field(default=None, ge=-100_000, le=100_000, allow_inf_nan=False)
    score_max: float | None = Field(default=None, ge=-100_000, le=100_000, allow_inf_nan=False)
    top_n: int = Field(default=10, ge=1, le=100)
    sort_by: Literal["score", "score_gap", "name", "quality_severity"] = "score"
    sort_order: Literal["asc", "desc"] = "desc"

    @model_validator(mode="after")
    def validate_score_range(self) -> "QueryFilters":
        if (
            self.score_min is not None
            and self.score_max is not None
            and self.score_min > self.score_max
        ):
            raise ValueError("scoreMin cannot exceed scoreMax")
        return self


class PresentationPreference(CamelModel):
    view: UiView = UiView.TEXT
    detail_level: Literal["compact", "normal", "detailed"] = "normal"
    include_explanation: bool = True
    include_evidence: bool = True


class QueryPlan(CamelModel):
    schema_version: Literal["query-plan.v1"] = QUERY_PLAN_VERSION
    intent: QueryIntent
    run_ref: RunReference | None = None
    subjects: list[SubjectMention] = Field(default_factory=list, max_length=8)
    scope: QueryScope = Field(default_factory=QueryScope)
    filters: QueryFilters = Field(default_factory=QueryFilters)
    presentation: PresentationPreference = Field(default_factory=PresentationPreference)
    ambiguities: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(
        default_factory=list, max_length=12
    )
    missing_fields: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=20
    )

    @model_validator(mode="after")
    def validate_total_size(self) -> "QueryPlan":
        if _json_size(self.model_dump(mode="json", by_alias=True)) > MAX_QUERY_PLAN_BYTES:
            raise ValueError("QueryPlan exceeds the total size limit")
        return self


class ContextUpdates(CamelModel):
    active_run_ref: SafeRef | None = None
    selected_subject_ref: SafeRef | None = None
    selected_comparison_id: SafeRef | None = None
    selected_score_result_id: SafeRef | None = None
    selected_view: UiView | None = None
    pending_upload_ref: SafeRef | None = None
    rule_version_ref: SafeRef | None = None

    def is_empty(self) -> bool:
        return all(value is None for value in self.model_dump().values())


class ControlledPageContext(CamelModel):
    schema_version: Literal["page-context.v1"] = PAGE_CONTEXT_VERSION
    active_run_ref: SafeRef | None = None
    selected_subject_refs: list[SafeRef] = Field(default_factory=list, max_length=8)
    selected_comparison_ref: SafeRef | None = None
    selected_score_result_ref: SafeRef | None = None
    selected_view: UiView | None = None

    @model_validator(mode="after")
    def validate_total_size(self) -> "ControlledPageContext":
        if _json_size(self.model_dump(mode="json", by_alias=True)) > MAX_PAGE_CONTEXT_BYTES:
            raise ValueError("Page context exceeds the total size limit")
        return self


class AssistantPayload(CamelModel):
    schema_version: Literal["assistant-payload.v1"] = ASSISTANT_PAYLOAD_VERSION
    turn_ref: SafeRef
    intent: QueryIntent
    status: AssistantPayloadStatus
    ui_view: UiView
    result_ref: SafeRef | None = None
    context_updates: ContextUpdates = Field(default_factory=ContextUpdates)

    @model_validator(mode="after")
    def validate_shape_and_size(self) -> "AssistantPayload":
        if self.status is AssistantPayloadStatus.OK:
            if self.ui_view not in SUCCESS_VIEWS_BY_INTENT[self.intent]:
                raise ValueError("intent and uiView are not compatible for an ok result")
            if self.intent in BUSINESS_RESULT_INTENTS and self.result_ref is None:
                raise ValueError("A successful business intent requires resultRef")
            if self.intent in KNOWLEDGE_INTENTS and self.result_ref is not None:
                raise ValueError("A successful knowledge intent cannot bind a business result")
        elif self.status is AssistantPayloadStatus.CLARIFICATION_REQUIRED:
            if self.ui_view is not UiView.TEXT:
                raise ValueError("clarification_required requires text uiView")
            if self.result_ref is not None:
                raise ValueError("clarification_required cannot bind a resultRef")
            if not self.context_updates.is_empty():
                raise ValueError("clarification_required cannot apply contextUpdates")
        elif self.status is AssistantPayloadStatus.CONFLICT:
            if self.intent not in KNOWLEDGE_INTENTS:
                raise ValueError("conflict is only valid for a knowledge intent")
            if self.result_ref is not None:
                raise ValueError("conflict cannot bind a resultRef")
            if self.ui_view is not UiView.TEXT:
                raise ValueError("conflict requires text uiView")
            if not self.context_updates.is_empty():
                raise ValueError("conflict cannot apply contextUpdates")
        else:
            if self.result_ref is not None:
                raise ValueError(f"{self.status.value} cannot bind a resultRef")
            if self.ui_view is not UiView.TEXT:
                raise ValueError(f"{self.status.value} requires text uiView")
            if not self.context_updates.is_empty():
                raise ValueError(f"{self.status.value} cannot apply contextUpdates")
        if self.result_ref is None and not self.context_updates.is_empty():
            raise ValueError("contextUpdates require a resultRef")
        if _json_size(self.model_dump(mode="json", by_alias=True)) > MAX_ASSISTANT_PAYLOAD_BYTES:
            raise ValueError("AssistantPayload exceeds the total size limit")
        return self


class DifyFormalAnswerEnvelope(CamelModel):
    """Exact JSON serialized through enterprise Direct Reply ``outputs.answer``."""

    schema_version: Literal["formal-chat-output.v1"] = "formal-chat-output.v1"
    assistant_payload: AssistantPayload
    public_answer: Annotated[str, Field(min_length=1, max_length=8_000)]

    @field_validator("public_answer")
    @classmethod
    def reject_private_reasoning(cls, value: str) -> str:
        normalized = value.casefold()
        if "<think" in normalized or "</think>" in normalized:
            raise ValueError("publicAnswer cannot contain private reasoning markup")
        return value

    @model_validator(mode="after")
    def validate_total_size(self) -> "DifyFormalAnswerEnvelope":
        if _json_size(self.model_dump(mode="json", by_alias=True)) > MAX_ASSISTANT_PAYLOAD_BYTES:
            raise ValueError("Formal answer envelope exceeds the total size limit")
        return self


def _json_size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

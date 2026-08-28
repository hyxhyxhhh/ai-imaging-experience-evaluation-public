"""Typed business capability and result-reference contracts."""

import json
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from contracts.base import CamelModel
from contracts.orchestration import (
    SUCCESS_VIEWS_BY_INTENT,
    ContextUpdates,
    OpaqueConversationRef,
    QueryIntent,
    QueryPlan,
    SafeRef,
    UiView,
)

MAX_BUSINESS_RESULT_BYTES = 64_000
type ScalarValue = str | int | float | bool | None


class BusinessCapability(StrEnum):
    CONTEXT_READ = "context_read"
    RUN_ANALYZE = "run_analyze"
    SCORE_QUERY = "score_query"
    COMPARISON_QUERY = "comparison_query"
    SCORE_EXPLAIN = "score_explain"
    QUALITY_QUERY = "quality_query"
    REPORT_FACTS = "report_facts"


CAPABILITY_INTENTS: dict[BusinessCapability, frozenset[QueryIntent]] = {
    BusinessCapability.CONTEXT_READ: frozenset(
        {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY, QueryIntent.RUN_STATUS}
    ),
    BusinessCapability.RUN_ANALYZE: frozenset({QueryIntent.RUN_ANALYZE}),
    BusinessCapability.SCORE_QUERY: frozenset(
        {QueryIntent.SCORE_OVERVIEW, QueryIntent.SCORE_DETAIL}
    ),
    BusinessCapability.COMPARISON_QUERY: frozenset({QueryIntent.COMPARISON}),
    BusinessCapability.SCORE_EXPLAIN: frozenset({QueryIntent.SCORE_EXPLAIN}),
    BusinessCapability.QUALITY_QUERY: frozenset({QueryIntent.DATA_QUALITY}),
    BusinessCapability.REPORT_FACTS: frozenset({QueryIntent.REPORT_DRAFT}),
}


def capability_accepts_intent(
    *, capability: BusinessCapability, intent: QueryIntent
) -> bool:
    return intent in CAPABILITY_INTENTS[capability]


class BusinessResultStatus(StrEnum):
    OK = "ok"
    CLARIFICATION_REQUIRED = "clarification_required"
    INSUFFICIENT = "insufficient"
    FAILED = "failed"


class EvidenceRef(CamelModel):
    evidence_id: SafeRef
    kind: Literal["workbook_source", "rule_atom", "result_snapshot"]
    source_ref: SafeRef
    locator: Annotated[str, Field(min_length=1, max_length=300)] | None = None


class PreviewRow(CamelModel):
    values: dict[Annotated[str, Field(min_length=1, max_length=80)], ScalarValue] = Field(
        default_factory=dict, max_length=20
    )

    @field_validator("values")
    @classmethod
    def validate_values(cls, values: dict[str, ScalarValue]) -> dict[str, ScalarValue]:
        for value in values.values():
            if isinstance(value, str) and len(value) > 300:
                raise ValueError("Preview string values are limited to 300 characters")
        return values


class ScoreOverviewData(CamelModel):
    kind: Literal["score_overview"] = "score_overview"
    label: Annotated[str, Field(min_length=1, max_length=120)]
    value: float | None = Field(default=None, ge=-100_000, le=100_000)
    scale: float | None = Field(default=None, gt=0, le=100_000)
    summary: Annotated[str, Field(min_length=1, max_length=500)]


class ComparisonSeriesItem(CamelModel):
    subject: Annotated[str, Field(min_length=1, max_length=120)]
    value: float = Field(ge=-100_000, le=100_000)


class ComparisonChartData(CamelModel):
    kind: Literal["comparison_chart"] = "comparison_chart"
    metric_label: Annotated[str, Field(min_length=1, max_length=120)]
    unit: Annotated[str, Field(min_length=1, max_length=40)]
    series: list[ComparisonSeriesItem] = Field(min_length=1, max_length=12)


class QualityIssue(CamelModel):
    code: SafeRef
    severity: Literal["blocking", "warning", "info"]
    title: Annotated[str, Field(min_length=1, max_length=160)]
    detail: Annotated[str, Field(min_length=1, max_length=500)]


class QualitySummaryData(CamelModel):
    kind: Literal["quality_summary"] = "quality_summary"
    issues: list[QualityIssue] = Field(default_factory=list, max_length=20)


class RunStatusData(CamelModel):
    kind: Literal["run_status"] = "run_status"
    command_id: SafeRef
    status: Literal["queued", "running", "succeeded", "failed", "dead", "cancelled"]
    attempt: int = Field(ge=0)
    max_attempts: int = Field(ge=1)
    error_code: SafeRef | None = None


class ClarificationData(CamelModel):
    kind: Literal["clarification"] = "clarification"
    prompt: Annotated[str, Field(min_length=1, max_length=500)]
    missing_fields: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        min_length=1, max_length=20
    )


BusinessResultData = Annotated[
    ScoreOverviewData
    | ComparisonChartData
    | QualitySummaryData
    | RunStatusData
    | ClarificationData,
    Field(discriminator="kind"),
]


class BusinessResultSnapshot(CamelModel):
    result_ref: SafeRef
    turn_ref: SafeRef
    source_capability: BusinessCapability
    query_intent: QueryIntent
    status: BusinessResultStatus
    ui_view: UiView
    title: Annotated[str, Field(min_length=1, max_length=160)]
    synthetic: bool
    data: BusinessResultData
    evidence_refs: list[EvidenceRef] = Field(default_factory=list, max_length=20)
    context_updates: ContextUpdates = Field(default_factory=ContextUpdates)
    generated_at: datetime
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def validate_view_and_size(self) -> "BusinessResultSnapshot":
        if not capability_accepts_intent(
            capability=self.source_capability,
            intent=self.query_intent,
        ):
            raise ValueError("sourceCapability does not support queryIntent")
        if self.status is BusinessResultStatus.OK:
            if isinstance(self.data, ClarificationData):
                raise ValueError("An ok result cannot contain ClarificationData")
            expected_view = {
                "score_overview": UiView.SCORE_OVERVIEW,
                "comparison_chart": UiView.COMPARISON_CHART,
                "quality_summary": UiView.QUALITY_SUMMARY,
                "run_status": UiView.RUN_STATUS,
            }[self.data.kind]
            if self.ui_view is not expected_view:
                raise ValueError("Result data kind does not match uiView")
            if self.ui_view not in SUCCESS_VIEWS_BY_INTENT[self.query_intent]:
                raise ValueError("queryIntent and uiView are not compatible for an ok result")
        elif self.status is BusinessResultStatus.CLARIFICATION_REQUIRED:
            if not isinstance(self.data, ClarificationData):
                raise ValueError("clarification_required requires ClarificationData")
            if self.ui_view is not UiView.TEXT:
                raise ValueError("clarification_required requires text uiView")
            if self.evidence_refs:
                raise ValueError("clarification_required cannot carry evidenceRefs")
            if not self.context_updates.is_empty():
                raise ValueError("clarification_required cannot apply contextUpdates")
        else:
            raise ValueError(f"{self.status.value} cannot create a result snapshot")
        if _json_size(self.model_dump(mode="json", by_alias=True)) > MAX_BUSINESS_RESULT_BYTES:
            raise ValueError("BusinessResultSnapshot exceeds the total size limit")
        return self


class BusinessCapabilityRequest(CamelModel):
    schema_version: Literal["business-capability-request.v1"] = "business-capability-request.v1"
    conversation_ref: OpaqueConversationRef
    turn_ref: SafeRef
    query_plan: QueryPlan


class BusinessCapabilityResult(CamelModel):
    schema_version: Literal["business-capability-result.v1"] = "business-capability-result.v1"
    turn_ref: SafeRef
    source_capability: BusinessCapability
    query_intent: QueryIntent
    status: BusinessResultStatus
    result_ref: SafeRef | None = None
    summary_facts: dict[
        Annotated[str, Field(min_length=1, max_length=80)], ScalarValue
    ] = Field(default_factory=dict, max_length=20)
    preview_rows: list[PreviewRow] = Field(default_factory=list, max_length=20)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list, max_length=20)
    context_updates: ContextUpdates = Field(default_factory=ContextUpdates)
    ui_view: UiView

    @field_validator("summary_facts")
    @classmethod
    def validate_summary_facts(
        cls, values: dict[str, ScalarValue]
    ) -> dict[str, ScalarValue]:
        for value in values.values():
            if isinstance(value, str) and len(value) > 300:
                raise ValueError("Summary string values are limited to 300 characters")
        return values

    @model_validator(mode="after")
    def validate_result_reference_and_size(self) -> "BusinessCapabilityResult":
        if not capability_accepts_intent(
            capability=self.source_capability,
            intent=self.query_intent,
        ):
            raise ValueError("sourceCapability does not support queryIntent")
        if self.status is BusinessResultStatus.OK:
            if self.ui_view not in SUCCESS_VIEWS_BY_INTENT[self.query_intent]:
                raise ValueError("queryIntent and uiView are not compatible for an ok result")
            if self.result_ref is None:
                raise ValueError("A successful result requires resultRef")
        elif self.status is BusinessResultStatus.CLARIFICATION_REQUIRED:
            if self.ui_view is not UiView.TEXT:
                raise ValueError("clarification_required requires text uiView")
            if self.result_ref is None:
                raise ValueError("clarification_required requires resultRef")
            if (
                self.summary_facts
                or self.preview_rows
                or self.evidence_refs
                or not self.context_updates.is_empty()
            ):
                raise ValueError("clarification_required cannot carry result facts")
        else:
            if self.result_ref is not None:
                raise ValueError(f"{self.status.value} cannot bind a resultRef")
            if self.ui_view is not UiView.TEXT:
                raise ValueError(f"{self.status.value} requires text uiView")
            if (
                self.summary_facts
                or self.preview_rows
                or self.evidence_refs
                or not self.context_updates.is_empty()
            ):
                raise ValueError(f"{self.status.value} cannot carry result facts")
        if _json_size(self.model_dump(mode="json", by_alias=True)) > MAX_BUSINESS_RESULT_BYTES:
            raise ValueError("BusinessCapabilityResult exceeds the total size limit")
        return self


class BusinessCapabilityResponse(CamelModel):
    request_id: str
    result: BusinessCapabilityResult


def _json_size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

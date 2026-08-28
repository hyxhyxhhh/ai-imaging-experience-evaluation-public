"""Contracts for the first approved deterministic base-tier scoring slice."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, model_validator

from contracts.base import CamelModel
from contracts.domain_v1.common import Identifier

SCORING_SLICE_SCHEMA_VERSION: Literal["base-tier-result.v1"] = "base-tier-result.v1"
BASE_TIER_LIMITATION = "基础档位，不含未具备变量的扣分项"
APPROVED_MEASUREMENT_BINDINGS: dict[str, tuple[str, str, str]] = {
    "measurement-vivo-v60-run-1": ("VIVO V60", "第 1 轮", "S23"),
    "measurement-vivo-v60-run-2": ("VIVO V60", "第 2 轮", "T23"),
    "measurement-cn7c-run-1": ("CN7C", "第 1 轮", "U23"),
    "measurement-cn7c-run-2": ("CN7C", "第 2 轮", "V23"),
    "measurement-cn5c-run-1": ("CN5C", "第 1 轮", "X23"),
    "measurement-cn5c-run-2": ("CN5C", "第 2 轮", "Y23"),
    "measurement-reno15-run-1": ("Reno15 5G", "第 1 轮", "Z23"),
    "measurement-reno15-run-2": ("Reno15 5G", "第 2 轮", "AA23"),
}


class RulePublicationStatus(StrEnum):
    PUBLISHED = "published"
    REGISTERED_NOT_EXECUTABLE = "registered_not_executable"


class ScoreAvailability(StrEnum):
    AVAILABLE = "available"
    SCORE_UNAVAILABLE = "score_unavailable"


class ScoreUnavailableReason(StrEnum):
    MISSING_MEASUREMENT = "missing_measurement"
    INVALID_MEASUREMENT = "invalid_measurement"
    OUTSIDE_APPROVED_TIER = "outside_approved_tier"


class SourceLocatorV1(CamelModel):
    source_id: Identifier
    file_name: Annotated[str, Field(min_length=1, max_length=240)]
    sha256: Annotated[str, Field(pattern=r"^[0-9A-F]{64}$")]
    sheet_name: Annotated[str, Field(min_length=1, max_length=160)]
    test_case_id: Annotated[str, Field(min_length=1, max_length=120)]
    cells: list[Annotated[str, Field(pattern=r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")]] = Field(
        min_length=1, max_length=30
    )
    authority_status: Literal["department_approved"] = "department_approved"


class TierBandV1(CamelModel):
    maximum_dropped_frames: int = Field(ge=0, le=4)
    base_tier_score: int = Field(ge=0, le=100)


class BaseTierRuleDslV1(CamelModel):
    schema_version: Literal["base-tier-rule-dsl.v1"] = "base-tier-rule-dsl.v1"
    operation: Literal["exact_integer_tier_lookup"] = "exact_integer_tier_lookup"
    variable: Literal["maximumDroppedFrames"] = "maximumDroppedFrames"
    bands: list[TierBandV1] = Field(min_length=5, max_length=5)
    outside_domain: Literal["score_unavailable"] = "score_unavailable"

    @model_validator(mode="after")
    def validate_complete_unique_domain(self) -> BaseTierRuleDslV1:
        mapping = {band.maximum_dropped_frames: band.base_tier_score for band in self.bands}
        if len(mapping) != len(self.bands) or mapping != {0: 100, 1: 100, 2: 90, 3: 80, 4: 70}:
            raise ValueError("base-tier bands must exactly match the approved AG23 rule")
        return self


class BaseTierResultRequestV1(CamelModel):
    """Provider-safe request for a server-authoritative scoring result."""

    query_kind: Literal["score", "comparison", "explanation", "quality"]
    subjects: list[
        Literal["VIVO V60", "CN7C", "CN5C", "Reno15 5G"]
    ] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def validate_subjects(self) -> BaseTierResultRequestV1:
        if len(set(self.subjects)) != len(self.subjects):
            raise ValueError("scoring subjects must be unique")
        if self.query_kind in {"score", "comparison"} and not self.subjects:
            raise ValueError("score and comparison requests require explicit subjects")
        return self


class RegisteredDeductionRuleV1(CamelModel):
    rule_id: Identifier
    source_cell: Literal["AI23"] = "AI23"
    publication_status: Literal["registered_not_executable"] = "registered_not_executable"
    required_variables: list[Literal["continuous33MsCount", "continuous100MsCount"]] = Field(
        min_length=2, max_length=2
    )
    reason: Literal["required_measurements_and_complete_semantics_not_available"] = (
        "required_measurements_and_complete_semantics_not_available"
    )

    @model_validator(mode="after")
    def validate_required_variables(self) -> RegisteredDeductionRuleV1:
        if self.required_variables != ["continuous33MsCount", "continuous100MsCount"]:
            raise ValueError("deduction variables must be explicit and ordered")
        return self


class BaseTierMeasurementV1(CamelModel):
    measurement_id: Identifier
    subject: Annotated[str, Field(min_length=1, max_length=120)]
    run_label: Annotated[str, Field(min_length=1, max_length=80)]
    maximum_dropped_frames: int | None = Field(default=None, ge=0, le=1_000_000)
    source_cell: Annotated[str, Field(pattern=r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")]
    source_text_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class BaseTierEvidenceV1(CamelModel):
    evidence_id: Identifier
    source_id: Identifier
    rule_id: Identifier
    measurement_id: Identifier
    locator: Annotated[str, Field(min_length=1, max_length=300)]


class BaseTierScoreItemV1(CamelModel):
    subject: Annotated[str, Field(min_length=1, max_length=120)]
    run_label: Annotated[str, Field(min_length=1, max_length=80)]
    measurement_id: Identifier
    evidence_id: Identifier
    maximum_dropped_frames: int | None = None
    availability: ScoreAvailability
    base_tier_score: int | None = Field(default=None, ge=0, le=100)
    unavailable_reason: ScoreUnavailableReason | None = None

    @model_validator(mode="after")
    def validate_availability(self) -> BaseTierScoreItemV1:
        if self.availability is ScoreAvailability.AVAILABLE:
            if self.base_tier_score is None or self.unavailable_reason is not None:
                raise ValueError("available item requires a score and no unavailable reason")
        elif self.base_tier_score is not None or self.unavailable_reason is None:
            raise ValueError("unavailable item requires a reason and no score")
        return self


class BaseTierResultV1(CamelModel):
    schema_version: Literal["base-tier-result.v1"] = SCORING_SLICE_SCHEMA_VERSION
    result_id: Identifier
    tenant_id: Identifier
    owner_user_id: Identifier
    permission_scope_id: Identifier
    classification: Literal["S1", "S2", "S3", "S4"]
    query_kind: Literal["score", "comparison", "explanation", "quality"]
    title: Annotated[str, Field(min_length=1, max_length=200)]
    metric_label: Literal["最大丢帧数基础档位"] = "最大丢帧数基础档位"
    score_semantics: Literal["base_tier_only"] = "base_tier_only"
    items: list[BaseTierScoreItemV1] = Field(min_length=1, max_length=20)
    source: SourceLocatorV1
    rule_id: Identifier
    rule_version: Annotated[str, Field(min_length=1, max_length=80)]
    rule_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    calculation_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    evidence: list[BaseTierEvidenceV1] = Field(min_length=1, max_length=20)
    limitation: Literal["基础档位，不含未具备变量的扣分项"] = "基础档位，不含未具备变量的扣分项"
    synthetic: Literal[False] = False
    generated_at: datetime

    @model_validator(mode="after")
    def validate_evidence_completeness(self) -> BaseTierResultV1:
        evidence_by_id = {evidence.evidence_id: evidence for evidence in self.evidence}
        item_evidence_ids = {item.evidence_id for item in self.items}
        item_measurement_ids = {item.measurement_id for item in self.items}
        if len(evidence_by_id) != len(self.evidence):
            raise ValueError("evidence ids must be unique")
        if len(item_evidence_ids) != len(self.items) or len(item_measurement_ids) != len(
            self.items
        ):
            raise ValueError("result items must bind unique evidence and measurements")
        if set(evidence_by_id) != item_evidence_ids:
            raise ValueError("result evidence must match items exactly")
        for item in self.items:
            evidence = evidence_by_id[item.evidence_id]
            approved_binding = APPROVED_MEASUREMENT_BINDINGS.get(item.measurement_id)
            if approved_binding is None:
                raise ValueError("result item must bind an approved measurement")
            expected_subject, expected_run_label, expected_source_cell = approved_binding
            if (item.subject, item.run_label) != (expected_subject, expected_run_label):
                raise ValueError("result item must bind its approved measurement identity")
            if evidence.measurement_id != item.measurement_id:
                raise ValueError("item evidence must bind the same measurement")
            if evidence.source_id != self.source.source_id or evidence.rule_id != self.rule_id:
                raise ValueError("item evidence must bind the result source and rule")
            expected_locator = f"{self.source.sheet_name}!{expected_source_cell}; AG23"
            if (
                evidence.locator != expected_locator
                or expected_source_cell not in self.source.cells
            ):
                raise ValueError("item evidence locator must exactly bind its measurement cell")
        return self


class FormalBaseTierResultResponse(CamelModel):
    request_id: Identifier
    result: BaseTierResultV1

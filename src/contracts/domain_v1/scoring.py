"""Formula and score-result shape contracts; no parser or calculator implementation."""

import hashlib
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from contracts.domain_v1.common import (
    AwareDatetime,
    ContractV1Model,
    Identifier,
    Sha256,
    validate_json_size,
)
from contracts.domain_v1.enums import ScenarioStage
from contracts.domain_v1.evidence import SourceLocatorV1

FORMULA_DEFINITION_SCHEMA_VERSION: Literal["formula-definition.v1"] = (
    "formula-definition.v1"
)
SCORE_RESULT_SCHEMA_VERSION: Literal["score-result.v1"] = "score-result.v1"

DecimalValue = Annotated[Decimal, Field(max_digits=18, decimal_places=6)]


def calculate_expression_hash(expression: str) -> str:
    return hashlib.sha256(expression.encode("utf-8")).hexdigest()


class FormulaVerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    REVOKED = "revoked"


class FormulaConflictStatus(StrEnum):
    NONE = "none"
    REQUIRES_REVIEW = "requires_review"
    RESOLVED = "resolved"


class FormulaValueType(StrEnum):
    DECIMAL = "decimal"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    CATEGORY = "category"


class RoundingMode(StrEnum):
    HALF_UP = "half_up"
    HALF_EVEN = "half_even"
    FLOOR = "floor"
    CEILING = "ceiling"


class FormulaScopeV1(ContractV1Model):
    stage: ScenarioStage
    scenario_ref: Identifier | None = None
    product_line: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    device_scope_refs: list[Identifier] = Field(default_factory=list, max_length=20)
    software_scope_refs: list[Identifier] = Field(default_factory=list, max_length=20)
    camera_entry: Annotated[str, Field(min_length=1, max_length=80)] | None = None


class FormulaSourceV1(ContractV1Model):
    document_id: Identifier
    document_version: Annotated[str, Field(min_length=1, max_length=80)]
    locator: SourceLocatorV1


class ExpressionSnapshotV1(ContractV1Model):
    language: Literal["approved_formula_dsl.v1"] = "approved_formula_dsl.v1"
    expression: Annotated[str, Field(min_length=1, max_length=2_000)]
    expression_hash: Sha256

    @model_validator(mode="after")
    def validate_expression_hash(self) -> "ExpressionSnapshotV1":
        if self.expression_hash != calculate_expression_hash(self.expression):
            raise ValueError("expressionHash does not match expression")
        return self


class FormulaVariableDefinitionV1(ContractV1Model):
    name: Annotated[
        str,
        Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_]*$"),
    ]
    value_type: FormulaValueType
    unit: Annotated[str, Field(min_length=1, max_length=40)] | None = None
    required: bool = True
    description: Annotated[str, Field(min_length=1, max_length=300)]


class UnitRuleV1(ContractV1Model):
    variable: Annotated[
        str,
        Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_]*$"),
    ]
    allowed_units: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(
        min_length=1, max_length=20
    )
    normalized_unit: Annotated[str, Field(min_length=1, max_length=40)]


class FormulaSegmentV1(ContractV1Model):
    key: Identifier
    condition_snapshot: Annotated[str, Field(min_length=1, max_length=500)]
    expression_snapshot: Annotated[str, Field(min_length=1, max_length=500)]


class FormulaWeightV1(ContractV1Model):
    variable: Annotated[
        str,
        Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_]*$"),
    ]
    value: DecimalValue


class FormulaCapsV1(ContractV1Model):
    floor: DecimalValue | None = None
    cap: DecimalValue | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> "FormulaCapsV1":
        if self.floor is None and self.cap is None:
            raise ValueError("caps require floor or cap")
        if self.floor is not None and self.cap is not None and self.floor > self.cap:
            raise ValueError("floor cannot exceed cap")
        return self


class FormulaFallbackV1(ContractV1Model):
    behavior: Literal["score_unavailable", "use_approved_value"]
    approved_value: DecimalValue | None = None
    reason_code: Identifier

    @model_validator(mode="after")
    def validate_value(self) -> "FormulaFallbackV1":
        if self.behavior == "use_approved_value" and self.approved_value is None:
            raise ValueError("use_approved_value requires approvedValue")
        if self.behavior == "score_unavailable" and self.approved_value is not None:
            raise ValueError("score_unavailable cannot carry approvedValue")
        return self


class RoundingRuleV1(ContractV1Model):
    mode: RoundingMode
    decimal_places: int = Field(ge=0, le=6)
    application_order: int = Field(ge=1, le=100)


class FormulaDefinitionV1(ContractV1Model):
    schema_version: Literal["formula-definition.v1"] = FORMULA_DEFINITION_SCHEMA_VERSION
    id: Identifier
    version: Annotated[str, Field(min_length=1, max_length=80)]
    scope: FormulaScopeV1
    authoritative_source: FormulaSourceV1
    quote_hash: Sha256
    display_text: Annotated[str, Field(min_length=1, max_length=2_000)]
    expression_snapshot: ExpressionSnapshotV1
    variables: list[FormulaVariableDefinitionV1] = Field(min_length=1, max_length=50)
    unit_rules: list[UnitRuleV1] = Field(default_factory=list, max_length=50)
    segments: list[FormulaSegmentV1] = Field(default_factory=list, max_length=100)
    weights: list[FormulaWeightV1] = Field(default_factory=list, max_length=50)
    caps: FormulaCapsV1 | None = None
    fallback: FormulaFallbackV1
    rounding: RoundingRuleV1
    verification_status: FormulaVerificationStatus
    conflict_status: FormulaConflictStatus

    @field_validator("variables")
    @classmethod
    def validate_unique_variables(
        cls, variables: list[FormulaVariableDefinitionV1]
    ) -> list[FormulaVariableDefinitionV1]:
        names = [item.name for item in variables]
        if len(names) != len(set(names)):
            raise ValueError("formula variable names must be unique")
        return variables

    @model_validator(mode="after")
    def validate_verification_conflict(self) -> "FormulaDefinitionV1":
        if (
            self.verification_status is FormulaVerificationStatus.VERIFIED
            and self.conflict_status is FormulaConflictStatus.REQUIRES_REVIEW
        ):
            raise ValueError("verified formula cannot have an unresolved conflict")
        variable_names = {item.name for item in self.variables}
        if any(item.variable not in variable_names for item in self.unit_rules):
            raise ValueError("unit rule references an unknown variable")
        if any(item.variable not in variable_names for item in self.weights):
            raise ValueError("weight references an unknown variable")
        validate_json_size(
            self.model_dump(mode="json", by_alias=True),
            maximum=256_000,
        )
        return self


class ScoreResultRole(StrEnum):
    CANDIDATE = "candidate"
    REVIEWED = "reviewed"


class ScoreScope(StrEnum):
    METRIC = "metric"
    KEP = "kep"
    SCENARIO = "scenario"
    OVERALL = "overall"


class CalculationStatus(StrEnum):
    CALCULATED = "calculated"
    SCORE_UNAVAILABLE = "score_unavailable"
    INVALIDATED = "invalidated"


class ScoreOfficiality(StrEnum):
    DEVELOPMENT_CANDIDATE = "development_candidate"
    REVIEWED_CANDIDATE = "reviewed_candidate"
    FORMAL = "formal"


class ScoreItemStatus(StrEnum):
    CALCULATED = "calculated"
    SCORE_UNAVAILABLE = "score_unavailable"
    INVALIDATED = "invalidated"


class ScoreVariableValueV1(ContractV1Model):
    name: Annotated[
        str,
        Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_]*$"),
    ]
    value: DecimalValue
    unit: Annotated[str, Field(min_length=1, max_length=40)] | None = None
    evidence_refs: list[Identifier] = Field(min_length=1, max_length=20)


class ScoreItemV1(ContractV1Model):
    id: Identifier
    ordinal: int = Field(ge=1, le=10_000)
    rule_atom_id: Identifier
    metric_id: Identifier
    input_value: DecimalValue | None = None
    input_unit: Annotated[str, Field(min_length=1, max_length=40)] | None = None
    evidence_refs: list[Identifier] = Field(min_length=1, max_length=20)
    formula_display: Annotated[str, Field(min_length=1, max_length=2_000)]
    expression_snapshot: ExpressionSnapshotV1
    formula_source: FormulaSourceV1
    quote_hash: Sha256
    variables: list[ScoreVariableValueV1] = Field(default_factory=list, max_length=50)
    substitution_expression: Annotated[str, Field(min_length=1, max_length=2_000)] | None = None
    raw_result: DecimalValue | None = None
    rounded_result: DecimalValue | None = None
    deduction: DecimalValue | None = None
    weight: DecimalValue | None = None
    rounding: RoundingRuleV1
    grade: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    status: ScoreItemStatus
    error_code: Identifier | None = None

    @model_validator(mode="after")
    def validate_status_values(self) -> "ScoreItemV1":
        numeric_results = (
            self.raw_result,
            self.rounded_result,
            self.deduction,
            self.weight,
        )
        if self.status is ScoreItemStatus.CALCULATED:
            if self.input_value is None or not self.variables:
                raise ValueError("calculated ScoreItem requires input and variables")
            if self.substitution_expression is None:
                raise ValueError("calculated ScoreItem requires substitutionExpression")
            if self.raw_result is None or self.rounded_result is None:
                raise ValueError("calculated ScoreItem requires raw and rounded results")
            if self.error_code is not None:
                raise ValueError("calculated ScoreItem cannot carry errorCode")
        elif any(value is not None for value in numeric_results) or self.grade is not None:
            raise ValueError("non-calculated ScoreItem cannot carry numeric results or grade")
        elif self.error_code is None:
            raise ValueError("non-calculated ScoreItem requires errorCode")
        return self


class ScoreResultV1(ContractV1Model):
    schema_version: Literal["score-result.v1"] = SCORE_RESULT_SCHEMA_VERSION
    id: Identifier
    workflow_run_id: Identifier
    test_run_id: Identifier
    result_role: ScoreResultRole
    score_scope: ScoreScope
    scope_object_id: Identifier
    rule_version_id: Identifier | None = None
    index_version: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    calculator_name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    calculator_version: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    calculator_profile: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    input_hash: Sha256 | None = None
    formula_set_hash: Sha256 | None = None
    base_score: DecimalValue | None = None
    final_score: DecimalValue | None = None
    grade: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    calculation_status: CalculationStatus
    officiality: ScoreOfficiality
    limitations: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=20
    )
    supersedes_id: Identifier | None = None
    created_at: AwareDatetime
    score_items: list[ScoreItemV1] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def validate_result_status(self) -> "ScoreResultV1":
        if self.supersedes_id == self.id:
            raise ValueError("ScoreResult cannot supersede itself")
        if self.officiality is ScoreOfficiality.FORMAL:
            raise ValueError("formal officiality requires a future approved authorization gate")
        if self.result_role is ScoreResultRole.CANDIDATE and (
            self.officiality is not ScoreOfficiality.DEVELOPMENT_CANDIDATE
        ):
            raise ValueError("candidate result requires development_candidate officiality")
        if self.result_role is ScoreResultRole.REVIEWED and (
            self.officiality is not ScoreOfficiality.REVIEWED_CANDIDATE
        ):
            raise ValueError("reviewed result requires reviewed_candidate officiality")
        if self.calculation_status is CalculationStatus.CALCULATED:
            required = (
                self.rule_version_id,
                self.index_version,
                self.calculator_name,
                self.calculator_version,
                self.calculator_profile,
                self.input_hash,
                self.formula_set_hash,
                self.base_score,
                self.final_score,
            )
            if any(value is None for value in required) or not self.score_items:
                raise ValueError(
                    "calculated ScoreResult is missing provenance or scoreItems"
                )
            if any(
                item.status is not ScoreItemStatus.CALCULATED
                for item in self.score_items
            ):
                raise ValueError("calculated ScoreResult requires calculated scoreItems")
        else:
            if (
                self.base_score is not None
                or self.final_score is not None
                or self.grade is not None
            ):
                raise ValueError("non-calculated ScoreResult cannot carry numeric results or grade")
            if any(
                item.status is ScoreItemStatus.CALCULATED for item in self.score_items
            ):
                raise ValueError("non-calculated ScoreResult cannot carry calculated scoreItems")
            if not self.limitations:
                raise ValueError("non-calculated ScoreResult requires limitations")
        ordinals = [item.ordinal for item in self.score_items]
        if len(ordinals) != len(set(ordinals)):
            raise ValueError("ScoreItem ordinals must be unique")
        validate_json_size(
            self.model_dump(mode="json", by_alias=True),
            maximum=2_000_000,
        )
        return self

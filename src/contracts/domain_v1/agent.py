"""Structured Agent output and contextual reference validation."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from contracts.domain_v1.common import (
    ContractV1Model,
    Identifier,
    PermissionScopeId,
    Sha256,
    reject_private_reasoning_markup,
    validate_json_size,
)
from contracts.domain_v1.enums import RiskLevel, Severity
from contracts.domain_v1.evidence import SourceLocatorV1

AGENT_OUTPUT_SCHEMA_VERSION: Literal["agent-output.v1"] = "agent-output.v1"
AGENT_REFERENCE_CATALOG_SCHEMA_VERSION: Literal["agent-reference-catalog.v1"] = (
    "agent-reference-catalog.v1"
)


class AgentOutputStatus(StrEnum):
    SUCCESS = "success"
    INSUFFICIENT_DATA = "insufficient_data"
    CONFLICT = "conflict"
    FAILED = "failed"


class AgentConclusionCode(StrEnum):
    ANALYSIS_COMPLETED = "analysis_completed"
    EVIDENCE_INSUFFICIENT = "evidence_insufficient"
    CONFLICT_REQUIRES_REVIEW = "conflict_requires_review"
    SCORE_RESULTS_AVAILABLE = "score_results_available"
    PROCESSING_FAILED = "processing_failed"


class AgentConclusionV1(ContractV1Model):
    """Candidate narrative; formal numeric facts remain ScoreResult references only."""

    code: AgentConclusionCode
    text: Annotated[str, Field(min_length=1, max_length=2_000)]
    subject_refs: list[Identifier] = Field(default_factory=list, max_length=20)

    @field_validator("text")
    @classmethod
    def validate_candidate_text(cls, text: str) -> str:
        return reject_private_reasoning_markup(text)


class AgentRuleReferenceV1(ContractV1Model):
    rule_atom_id: Identifier
    version: Annotated[str, Field(min_length=1, max_length=80)]


class AgentFormulaReferenceV1(ContractV1Model):
    formula_id: Identifier
    version: Annotated[str, Field(min_length=1, max_length=80)]
    formula_hash: Sha256
    source_document_id: Identifier
    source_locator: SourceLocatorV1
    source_hash: Sha256


class AgentFindingV1(ContractV1Model):
    finding_type: Identifier
    title: Annotated[str, Field(min_length=1, max_length=200)]
    severity: Severity
    evidence_refs: list[Identifier] = Field(min_length=1, max_length=50)
    rule_refs: list[AgentRuleReferenceV1] = Field(min_length=1, max_length=50)
    confidence: float = Field(ge=0, le=1)
    risk: RiskLevel
    limitations: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=20
    )

    @field_validator("title")
    @classmethod
    def validate_public_title(cls, title: str) -> str:
        return reject_private_reasoning_markup(title)

    @field_validator("limitations")
    @classmethod
    def validate_public_limitations(cls, limitations: list[str]) -> list[str]:
        return [reject_private_reasoning_markup(item) for item in limitations]

    @model_validator(mode="after")
    def validate_minimum_references(self) -> "AgentFindingV1":
        if not self.evidence_refs:
            raise ValueError("Agent finding requires Evidence references")
        if not self.rule_refs:
            raise ValueError("Agent finding requires Rule references")
        if len(self.evidence_refs) != len(set(self.evidence_refs)):
            raise ValueError("finding evidenceRefs must be unique")
        rule_keys = [(item.rule_atom_id, item.version) for item in self.rule_refs]
        if len(rule_keys) != len(set(rule_keys)):
            raise ValueError("finding ruleRefs must be unique")
        return self


class AgentOutputV1(ContractV1Model):
    schema_version: Literal["agent-output.v1"] = AGENT_OUTPUT_SCHEMA_VERSION
    run_id: Identifier
    status: AgentOutputStatus
    conclusion: AgentConclusionV1
    findings: list[AgentFindingV1] = Field(default_factory=list, max_length=100)
    formula_refs: list[AgentFormulaReferenceV1] = Field(default_factory=list, max_length=50)
    score_result_refs: list[Identifier] = Field(default_factory=list, max_length=50)
    needs_human_review: bool
    limitations: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=20
    )

    @field_validator("score_result_refs")
    @classmethod
    def validate_unique_score_refs(cls, references: list[str]) -> list[str]:
        if len(references) != len(set(references)):
            raise ValueError("scoreResultRefs must be unique")
        return references

    @field_validator("limitations")
    @classmethod
    def validate_public_limitations(cls, limitations: list[str]) -> list[str]:
        return [reject_private_reasoning_markup(item) for item in limitations]

    @model_validator(mode="after")
    def validate_conclusion_and_review(self) -> "AgentOutputV1":
        if any(
            not finding.evidence_refs or not finding.rule_refs
            for finding in self.findings
        ):
            raise ValueError(
                "every Agent finding requires both Evidence and Rule references"
            )
        allowed_conclusions = {
            AgentOutputStatus.SUCCESS: {
                AgentConclusionCode.ANALYSIS_COMPLETED,
                AgentConclusionCode.SCORE_RESULTS_AVAILABLE,
            },
            AgentOutputStatus.INSUFFICIENT_DATA: {
                AgentConclusionCode.EVIDENCE_INSUFFICIENT
            },
            AgentOutputStatus.CONFLICT: {
                AgentConclusionCode.CONFLICT_REQUIRES_REVIEW
            },
            AgentOutputStatus.FAILED: {AgentConclusionCode.PROCESSING_FAILED},
        }
        if self.conclusion.code not in allowed_conclusions[self.status]:
            raise ValueError("AgentOutput status and conclusion code are inconsistent")
        if self.status in {
            AgentOutputStatus.INSUFFICIENT_DATA,
            AgentOutputStatus.FAILED,
        } and (self.findings or self.formula_refs or self.score_result_refs):
            raise ValueError("insufficient or failed output cannot carry business results")
        if (
            self.conclusion.code is AgentConclusionCode.ANALYSIS_COMPLETED
            and not self.findings
        ):
            raise ValueError("analysis_completed requires referenced findings")
        if self.status is AgentOutputStatus.CONFLICT and not self.findings:
            raise ValueError("conflict output requires referenced findings")
        if (
            self.conclusion.code is AgentConclusionCode.SCORE_RESULTS_AVAILABLE
            and not self.score_result_refs
        ):
            raise ValueError("score conclusion requires scoreResultRefs")
        if (
            self.conclusion.code is AgentConclusionCode.SCORE_RESULTS_AVAILABLE
            and not self.formula_refs
        ):
            raise ValueError("score conclusion requires formulaRefs")
        if (
            self.conclusion.code is not AgentConclusionCode.SCORE_RESULTS_AVAILABLE
            and self.score_result_refs
        ):
            raise ValueError("scoreResultRefs require a score_results_available conclusion")
        if self.status is AgentOutputStatus.CONFLICT and not self.needs_human_review:
            raise ValueError("conflict output requires human review")
        mandatory_review_finding = any(
            finding.confidence < 0.8
            or finding.risk is RiskLevel.HIGH
            or not finding.rule_refs
            for finding in self.findings
        )
        if mandatory_review_finding and not self.needs_human_review:
            raise ValueError(
                "low-confidence, high-risk, or rule-less findings require human review"
            )
        if self.status in {
            AgentOutputStatus.INSUFFICIENT_DATA,
            AgentOutputStatus.CONFLICT,
            AgentOutputStatus.FAILED,
        } and not self.limitations:
            raise ValueError("non-success output requires limitations")
        validate_json_size(
            self.model_dump(mode="json", by_alias=True),
            maximum=256_000,
        )
        return self


class AgentEvidenceCatalogEntryV1(ContractV1Model):
    evidence_id: Identifier
    source_hash: Sha256
    permission_scope_id: PermissionScopeId
    validation_status: Literal["valid"] = "valid"


class AgentRuleCatalogEntryV1(ContractV1Model):
    rule_atom_id: Identifier
    version: Annotated[str, Field(min_length=1, max_length=80)]
    permission_scope_id: PermissionScopeId
    applicable_scope_refs: list[Identifier] = Field(min_length=1, max_length=100)
    current: Literal[True] = True


class AgentFormulaCatalogEntryV1(ContractV1Model):
    formula_id: Identifier
    version: Annotated[str, Field(min_length=1, max_length=80)]
    formula_hash: Sha256
    source_document_id: Identifier
    source_locator: SourceLocatorV1
    source_hash: Sha256
    permission_scope_id: PermissionScopeId
    applicable_scope_refs: list[Identifier] = Field(min_length=1, max_length=100)
    source_verified: Literal[True] = True
    verification_status: Literal["verified"] = "verified"
    conflict_status: Literal["none"] = "none"


class AgentScoreResultCatalogEntryV1(ContractV1Model):
    score_result_id: Identifier
    input_hash: Sha256
    formula_set_hash: Sha256
    permission_scope_id: PermissionScopeId
    scope_ref: Identifier
    calculation_status: Literal["calculated"] = "calculated"
    officiality: Literal["development_candidate", "reviewed_candidate"]
    hash_validated: Literal[True] = True


class AgentReferenceCatalogV1(ContractV1Model):
    schema_version: Literal["agent-reference-catalog.v1"] = (
        AGENT_REFERENCE_CATALOG_SCHEMA_VERSION
    )
    permission_scope_id: PermissionScopeId
    requested_scope_refs: list[Identifier] = Field(min_length=1, max_length=100)
    evidence_records: list[AgentEvidenceCatalogEntryV1] = Field(
        default_factory=list, max_length=1_000
    )
    rule_records: list[AgentRuleCatalogEntryV1] = Field(
        default_factory=list, max_length=1_000
    )
    formula_records: list[AgentFormulaCatalogEntryV1] = Field(
        default_factory=list, max_length=1_000
    )
    score_result_records: list[AgentScoreResultCatalogEntryV1] = Field(
        default_factory=list, max_length=1_000
    )

    @model_validator(mode="after")
    def validate_authorized_records(self) -> "AgentReferenceCatalogV1":
        record_groups = (
            ("Evidence", [item.evidence_id for item in self.evidence_records]),
            ("RuleAtom", [item.rule_atom_id for item in self.rule_records]),
            ("Formula", [item.formula_id for item in self.formula_records]),
            (
                "ScoreResult",
                [item.score_result_id for item in self.score_result_records],
            ),
        )
        for label, identifiers in record_groups:
            if len(identifiers) != len(set(identifiers)):
                raise ValueError(f"{label} catalog IDs must be unique")
        permission_scopes = (
            [item.permission_scope_id for item in self.evidence_records]
            + [item.permission_scope_id for item in self.rule_records]
            + [item.permission_scope_id for item in self.formula_records]
            + [item.permission_scope_id for item in self.score_result_records]
        )
        if any(scope != self.permission_scope_id for scope in permission_scopes):
            raise ValueError("catalog record is outside the authorized permission scope")
        requested = set(self.requested_scope_refs)
        applicable_scopes = [
            item.applicable_scope_refs for item in self.rule_records
        ] + [item.applicable_scope_refs for item in self.formula_records]
        if any(not requested.intersection(scopes) for scopes in applicable_scopes):
            raise ValueError("catalog record is not applicable to the requested scope")
        if any(
            item.scope_ref not in requested for item in self.score_result_records
        ):
            raise ValueError("ScoreResult is not applicable to the requested scope")
        return self


def validate_agent_output_references(
    output: AgentOutputV1,
    catalog: AgentReferenceCatalogV1,
) -> None:
    """Reject references absent from an authorized, server-supplied catalog."""

    known_evidence = {item.evidence_id for item in catalog.evidence_records}
    known_rules = {
        (item.rule_atom_id, item.version) for item in catalog.rule_records
    }
    known_formulas = {
        (
            item.formula_id,
            item.version,
            item.formula_hash,
            item.source_document_id,
            item.source_locator.model_dump_json(by_alias=True),
            item.source_hash,
        )
        for item in catalog.formula_records
    }
    known_scores = {
        item.score_result_id for item in catalog.score_result_records
    }
    for finding in output.findings:
        if not set(finding.evidence_refs).issubset(known_evidence):
            raise ValueError("AgentOutput references unknown Evidence")
        if not {
            (item.rule_atom_id, item.version) for item in finding.rule_refs
        }.issubset(known_rules):
            raise ValueError("AgentOutput references unknown RuleAtom version")
    if not {
        (
            item.formula_id,
            item.version,
            item.formula_hash,
            item.source_document_id,
            item.source_locator.model_dump_json(by_alias=True),
            item.source_hash,
        )
        for item in output.formula_refs
    }.issubset(known_formulas):
        raise ValueError("AgentOutput references unknown FormulaDefinition provenance")
    if not set(output.score_result_refs).issubset(known_scores):
        raise ValueError("AgentOutput references unknown ScoreResult")

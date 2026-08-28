"""Versioned contracts for TASK-011D three-source intelligent answering."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from ipaddress import ip_address
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from contracts.base import CamelModel
from contracts.domain_v1.common import Identifier

SafeText = Annotated[str, Field(min_length=1, max_length=2_000)]
SafeRef = Annotated[
    str,
    Field(min_length=3, max_length=240, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]+$"),
]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
DEFAULT_SYNTHETIC_DATASET_ID = "synthetic-task011d-approved-dataset"
MAX_ADVISOR_CITATIONS = 60
MAX_ADVISOR_CONFLICTS = 20
MAX_TRI_SOURCE_CONFLICTS = 50


class AdvisorySourceType(StrEnum):
    CONFIRMED_RESULT = "confirmed_result"
    APPROVED_KNOWLEDGE = "approved_knowledge"
    PUBLIC_WEB = "public_web"
    FORMAL_TOOL_RESULT = "formal_tool_result"


class RetrievalStatus(StrEnum):
    SUCCEEDED = "succeeded"
    EMPTY = "empty"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    NOT_CONFIGURED = "not_configured"


class EvidenceLocatorKind(StrEnum):
    RESULT_REF = "result_ref"
    DATASET_CITATION = "dataset_citation"
    PUBLIC_URL = "public_url"
    FORMAL_TOOL_REF = "formal_tool_ref"


class AnswerPreference(StrEnum):
    AUTO = "auto"
    DIRECT = "direct"
    DETAILED = "detailed"
    GUIDE = "guide"
    EXECUTIVE = "executive"


class AdvisoryTurnKind(StrEnum):
    KNOWLEDGE = "knowledge"
    ANALYSIS = "analysis"
    FORMAL_OPERATION = "formal_operation"


class TruncationReason(StrEnum):
    SOURCE_LIMIT = "source_limit"
    MODEL_CONTEXT_BUDGET = "model_context_budget"


class AdvisorConflictTruncationReason(StrEnum):
    BUDGET = "advisor_conflict_budget"


class AdvisorAnswerMode(StrEnum):
    PROFESSIONAL_DIRECT = "professional_direct"
    DEEP_ANALYSIS = "deep_analysis"
    MACRO_GUIDE = "macro_guide"
    EXECUTIVE_BRIEF = "executive_brief"


def explicit_answer_mode(preference: AnswerPreference) -> AdvisorAnswerMode | None:
    """Return the server-owned mode for an explicit answer preference."""

    return {
        AnswerPreference.DIRECT: AdvisorAnswerMode.PROFESSIONAL_DIRECT,
        AnswerPreference.DETAILED: AdvisorAnswerMode.DEEP_ANALYSIS,
        AnswerPreference.GUIDE: AdvisorAnswerMode.MACRO_GUIDE,
        AnswerPreference.EXECUTIVE: AdvisorAnswerMode.EXECUTIVE_BRIEF,
    }.get(preference)


class ConfidenceLevel(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ProjectionChannel(StrEnum):
    WEB = "web"
    FEISHU = "feishu"


class IntelligentAnswerQuery(CamelModel):
    schema_version: Literal["intelligent-answer-query.v1"] = "intelligent-answer-query.v1"
    turn_ref: SafeRef
    conversation_id: Identifier
    user_query: Annotated[str, Field(min_length=1, max_length=4_000)]
    subjects: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=20
    )
    preference: AnswerPreference = AnswerPreference.AUTO
    turn_kind: AdvisoryTurnKind
    substantive: Literal[True] = True

    @field_validator("subjects")
    @classmethod
    def validate_unique_subjects(cls, value: list[str]) -> list[str]:
        if len({item.casefold() for item in value}) != len(value):
            raise ValueError("query subjects must be unique")
        return value


class EvidenceLocator(CamelModel):
    kind: EvidenceLocatorKind
    value: Annotated[str, Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def validate_locator(self) -> EvidenceLocator:
        if self.kind is EvidenceLocatorKind.PUBLIC_URL:
            parsed = urlsplit(self.value)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.fragment
                or any(marker in self.value for marker in ("\n", "\r"))
            ):
                raise ValueError("public evidence locator must be a safe HTTP(S) URL")
            host = parsed.hostname.casefold()
            if host == "localhost" or host.endswith((".localhost", ".local")):
                raise ValueError("public evidence locator must not target a local host")
            try:
                address = ip_address(host)
            except ValueError:
                pass
            else:
                if not address.is_global:
                    raise ValueError("public evidence locator must use a public address")
        elif self.value.startswith(("http://", "https://")):
            raise ValueError("non-web evidence locator must not be a URL")
        return self


class EvidenceClaim(CamelModel):
    key: Annotated[
        str,
        Field(min_length=1, max_length=160, pattern=r"^[a-z0-9][a-z0-9._:-]*$"),
    ]
    value: Annotated[str, Field(min_length=1, max_length=240)]
    unit: Annotated[str, Field(min_length=1, max_length=40)] | None = None


class AdvisorModelEvidence(CamelModel):
    evidence_id: SafeRef
    source_type: AdvisorySourceType
    title: Annotated[str, Field(min_length=1, max_length=240)]
    summary: SafeText
    claims: list[EvidenceClaim] = Field(default_factory=list, max_length=30)


class AdvisorModelSourceState(CamelModel):
    source_type: AdvisorySourceType
    attempted: Literal[True] = True
    status: RetrievalStatus
    match_count: int = Field(ge=0, le=100_000)
    truncated: bool


class AdvisorModelConflict(CamelModel):
    conflict_id: SafeRef
    claim_key: Annotated[str, Field(min_length=1, max_length=160)]
    evidence_refs: list[SafeRef] = Field(min_length=2, max_length=20)
    observed_values: list[Annotated[str, Field(min_length=1, max_length=240)]] = Field(
        min_length=2, max_length=20
    )


class AdvisorModelInput(CamelModel):
    schema_version: Literal["advisor-model-input.v1"] = "advisor-model-input.v1"
    user_query: Annotated[str, Field(min_length=1, max_length=4_000)]
    preference: AnswerPreference
    turn_kind: AdvisoryTurnKind
    evidence_items: list[AdvisorModelEvidence] = Field(
        default_factory=list, max_length=MAX_ADVISOR_CITATIONS
    )
    source_states: list[AdvisorModelSourceState] = Field(min_length=3, max_length=3)
    conflict_total_count: int = Field(ge=0, le=MAX_TRI_SOURCE_CONFLICTS)
    conflict_included_count: int = Field(ge=0, le=MAX_ADVISOR_CONFLICTS)
    conflict_omitted_count: int = Field(ge=0, le=MAX_TRI_SOURCE_CONFLICTS)
    conflict_truncated: bool
    conflict_truncation_reason: AdvisorConflictTruncationReason | None
    conflicts: list[AdvisorModelConflict] = Field(
        default_factory=list, max_length=MAX_ADVISOR_CONFLICTS
    )

    @model_validator(mode="after")
    def validate_model_boundary(self) -> AdvisorModelInput:
        if [state.source_type for state in self.source_states] != [
            AdvisorySourceType.CONFIRMED_RESULT,
            AdvisorySourceType.APPROVED_KNOWLEDGE,
            AdvisorySourceType.PUBLIC_WEB,
        ]:
            raise ValueError("model input source states must contain the fixed three slots")
        evidence_ids = [item.evidence_id for item in self.evidence_items]
        if len(evidence_ids) != len(set(evidence_ids)):
            raise ValueError("model input evidence ids must be unique")
        available = set(evidence_ids)
        conflict_ids = [item.conflict_id for item in self.conflicts]
        if len(conflict_ids) != len(set(conflict_ids)):
            raise ValueError("model input conflict ids must be unique")
        if self.conflicts != sorted(
            self.conflicts,
            key=lambda item: (item.claim_key, item.conflict_id),
        ):
            raise ValueError("model input conflicts must use canonical server order")
        if (
            self.conflict_total_count != self.conflict_included_count + self.conflict_omitted_count
            or self.conflict_included_count != len(self.conflicts)
        ):
            raise ValueError("model conflict budget counts must be complete")
        if self.conflict_truncated != (self.conflict_omitted_count > 0):
            raise ValueError("model conflict truncation must reflect omitted conflicts")
        expected_reason = (
            AdvisorConflictTruncationReason.BUDGET if self.conflict_truncated else None
        )
        if self.conflict_truncation_reason is not expected_reason:
            raise ValueError("model conflict truncation reason must match the advisor budget")
        for conflict in self.conflicts:
            if not set(conflict.evidence_refs).issubset(available):
                raise ValueError("model conflict must use only budgeted evidence")
            if (
                len(conflict.evidence_refs) != len(conflict.observed_values)
                or len(conflict.evidence_refs) != len(set(conflict.evidence_refs))
                or len({value.casefold() for value in conflict.observed_values}) < 2
            ):
                raise ValueError("model conflict evidence and values must align")
        return self


class AdvisoryEvidenceItem(CamelModel):
    evidence_id: SafeRef
    source_type: AdvisorySourceType
    source_ref: SafeRef
    title: Annotated[str, Field(min_length=1, max_length=240)]
    summary: SafeText
    locator: EvidenceLocator
    retrieved_at: datetime
    fingerprint: Sha256
    claims: list[EvidenceClaim] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def validate_source_locator_pair(self) -> AdvisoryEvidenceItem:
        expected = {
            AdvisorySourceType.CONFIRMED_RESULT: EvidenceLocatorKind.RESULT_REF,
            AdvisorySourceType.APPROVED_KNOWLEDGE: EvidenceLocatorKind.DATASET_CITATION,
            AdvisorySourceType.PUBLIC_WEB: EvidenceLocatorKind.PUBLIC_URL,
            AdvisorySourceType.FORMAL_TOOL_RESULT: EvidenceLocatorKind.FORMAL_TOOL_REF,
        }[self.source_type]
        if self.locator.kind is not expected:
            raise ValueError("evidence source type and locator kind must match")
        if len({claim.key for claim in self.claims}) != len(self.claims):
            raise ValueError("evidence claim keys must be unique per item")
        return self


class SourceRetrievalResult(CamelModel):
    schema_version: Literal["source-retrieval-result.v1"] = "source-retrieval-result.v1"
    source_type: AdvisorySourceType
    attempted: Literal[True] = True
    status: RetrievalStatus
    latency_ms: int = Field(ge=0, le=120_000)
    match_count: int = Field(ge=0, le=100_000)
    total_count: int = Field(ge=0, le=100_000)
    included_count: int = Field(ge=0, le=200)
    omitted_count: int = Field(ge=0, le=100_000)
    truncated: bool = False
    truncation_reason: TruncationReason | None = None
    collection_ref: SafeRef
    cursor: SafeRef | None = None
    snapshot_version: SafeRef
    items: list[AdvisoryEvidenceItem] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def validate_status_and_items(self) -> SourceRetrievalResult:
        if any(item.source_type is not self.source_type for item in self.items):
            raise ValueError("retrieval items must match their source slot")
        if (
            self.match_count != self.total_count
            or self.included_count != len(self.items)
            or self.omitted_count != self.total_count - self.included_count
        ):
            raise ValueError("retrieval collection counts must be complete and consistent")
        if self.status is RetrievalStatus.SUCCEEDED:
            if not self.items or self.match_count == 0:
                raise ValueError("succeeded retrieval requires evidence")
            if self.truncated != (self.match_count > len(self.items)):
                raise ValueError("retrieval truncation must reflect omitted matches")
            if self.truncated != (self.truncation_reason is not None):
                raise ValueError("truncated retrieval requires one explicit reason")
            if self.truncated != (self.cursor is not None):
                raise ValueError("truncated retrieval requires an opaque cursor")
        elif self.status is RetrievalStatus.EMPTY:
            if (
                self.items
                or self.match_count
                or self.truncated
                or self.truncation_reason is not None
                or self.cursor is not None
            ):
                raise ValueError("empty retrieval cannot contain matches")
        elif (
            self.items
            or self.match_count
            or self.truncated
            or self.truncation_reason is not None
            or self.cursor is not None
        ):
            raise ValueError("failed retrieval states cannot contain evidence")
        return self


class EvidenceCollectionPage(CamelModel):
    schema_version: Literal["evidence-collection-page.v1"] = "evidence-collection-page.v1"
    source_type: AdvisorySourceType
    collection_ref: SafeRef
    snapshot_version: SafeRef
    total_count: int = Field(ge=0, le=100_000)
    page_count: int = Field(ge=0, le=200)
    remaining_count: int = Field(ge=0, le=100_000)
    next_cursor: SafeRef | None = None
    items: list[AdvisoryEvidenceItem] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def validate_page(self) -> EvidenceCollectionPage:
        if self.page_count != len(self.items):
            raise ValueError("collection page count must match items")
        if self.page_count + self.remaining_count > self.total_count:
            raise ValueError("collection page counts exceed total")
        if (self.remaining_count > 0) != (self.next_cursor is not None):
            raise ValueError("remaining collection page requires a cursor")
        if any(item.source_type is not self.source_type for item in self.items):
            raise ValueError("collection page items must match source type")
        return self


class ExternalSearchRequest(CamelModel):
    schema_version: Literal["external-search-request.v1"] = "external-search-request.v1"
    query: Annotated[str, Field(min_length=1, max_length=300)]
    query_sha256: Sha256
    max_results: int = Field(default=10, ge=1, le=20)
    language: Literal["zh-CN"] = "zh-CN"


class EvidenceConflictCandidate(CamelModel):
    conflict_id: SafeRef
    claim_key: Annotated[str, Field(min_length=1, max_length=160)]
    evidence_refs: list[SafeRef] = Field(min_length=2, max_length=20)
    observed_values: list[Annotated[str, Field(min_length=1, max_length=240)]] = Field(
        min_length=2, max_length=20
    )

    @model_validator(mode="after")
    def validate_conflict(self) -> EvidenceConflictCandidate:
        if len(self.evidence_refs) != len(self.observed_values):
            raise ValueError("conflict evidence and values must align")
        if len(set(self.evidence_refs)) != len(self.evidence_refs):
            raise ValueError("conflict evidence references must be unique")
        if len({value.casefold() for value in self.observed_values}) < 2:
            raise ValueError("conflict requires at least two distinct values")
        return self


def detect_evidence_conflicts(
    items: Sequence[AdvisoryEvidenceItem],
) -> list[EvidenceConflictCandidate]:
    """Rebuild the canonical conflict collection from server-retained claims."""

    claims: dict[str, list[tuple[AdvisoryEvidenceItem, str]]] = {}
    for item in items:
        for claim in item.claims:
            claims.setdefault(claim.key, []).append((item, claim.value))
    conflicts: list[EvidenceConflictCandidate] = []
    for key in sorted(claims):
        observations = claims[key]
        if len({item.source_type for item, _ in observations}) < 2:
            continue
        if len({value.casefold() for _, value in observations}) < 2:
            continue
        ordered = sorted(observations, key=lambda pair: pair[0].evidence_id)
        evidence_refs = [item.evidence_id for item, _ in ordered]
        digest = hashlib.sha256("\x1f".join((key, *evidence_refs)).encode("utf-8")).hexdigest()
        conflicts.append(
            EvidenceConflictCandidate(
                conflict_id=f"conflict:{digest[:40]}",
                claim_key=key,
                evidence_refs=evidence_refs,
                observed_values=[value for _, value in ordered],
            )
        )
        if len(conflicts) > MAX_TRI_SOURCE_CONFLICTS:
            raise ValueError("evidence conflict candidate limit exceeded")
    return conflicts


class TriSourceEvidence(CamelModel):
    schema_version: Literal["tri-source-evidence.v1"] = "tri-source-evidence.v1"
    collection_ref: SafeRef
    total_count: int = Field(ge=0, le=300_000)
    included_count: int = Field(ge=0, le=600)
    omitted_count: int = Field(ge=0, le=300_000)
    truncated: bool = False
    truncation_reason: TruncationReason | None = None
    cursor: SafeRef | None = None
    snapshot_version: SafeRef
    confirmed_results: SourceRetrievalResult
    approved_knowledge: SourceRetrievalResult
    public_web: SourceRetrievalResult
    model_context_items: list[AdvisoryEvidenceItem] = Field(
        default_factory=list, max_length=MAX_ADVISOR_CITATIONS
    )
    context_truncated: bool = False
    model_context_included_count: int = Field(ge=0, le=MAX_ADVISOR_CITATIONS)
    model_context_omitted_count: int = Field(ge=0, le=600)
    model_context_truncation_reason: TruncationReason | None = None
    model_conflict_total_count: int = Field(ge=0, le=MAX_TRI_SOURCE_CONFLICTS)
    model_conflict_included_count: int = Field(ge=0, le=MAX_ADVISOR_CONFLICTS)
    model_conflict_omitted_count: int = Field(ge=0, le=MAX_TRI_SOURCE_CONFLICTS)
    model_conflict_truncated: bool
    model_conflict_truncation_reason: AdvisorConflictTruncationReason | None
    conflicts: list[EvidenceConflictCandidate] = Field(
        default_factory=list, max_length=MAX_TRI_SOURCE_CONFLICTS
    )

    @model_validator(mode="after")
    def validate_source_slots_and_context(self) -> TriSourceEvidence:
        slots = (
            (self.confirmed_results, AdvisorySourceType.CONFIRMED_RESULT),
            (self.approved_knowledge, AdvisorySourceType.APPROVED_KNOWLEDGE),
            (self.public_web, AdvisorySourceType.PUBLIC_WEB),
        )
        if any(result.source_type is not expected for result, expected in slots):
            raise ValueError("tri-source evidence slots are fixed")
        retrieved_items = [item for result, _ in slots for item in result.items]
        available_items = {item.evidence_id: item for item in retrieved_items}
        source_item_count = sum(len(result.items) for result, _ in slots)
        if len(available_items) != source_item_count:
            raise ValueError("retrieved evidence ids must be unique across sources")
        context_ids = [item.evidence_id for item in self.model_context_items]
        if (
            len(set(context_ids)) != len(context_ids)
            or not set(context_ids).issubset(available_items)
            or any(item != available_items[item.evidence_id] for item in self.model_context_items)
        ):
            raise ValueError("model context must exactly match a unique subset of evidence")
        conflict_ids = [item.conflict_id for item in self.conflicts]
        if len(conflict_ids) != len(set(conflict_ids)):
            raise ValueError("evidence conflict ids must be unique")
        if len({item.claim_key for item in self.conflicts}) != len(self.conflicts):
            raise ValueError("evidence conflict claim keys must be unique")
        if self.conflicts != detect_evidence_conflicts(retrieved_items):
            raise ValueError("evidence conflicts must match canonical retrieved claims")
        if any(not set(item.evidence_refs).issubset(available_items) for item in self.conflicts):
            raise ValueError("evidence conflicts must bind retrieved evidence")
        if (
            self.total_count != sum(result.total_count for result, _ in slots)
            or self.included_count != len(available_items)
            or self.omitted_count != self.total_count - self.included_count
        ):
            raise ValueError("combined evidence collection counts must be complete")
        if self.truncated != (self.omitted_count > 0):
            raise ValueError("combined collection truncation must reflect omitted evidence")
        if self.truncated != (self.truncation_reason is not None):
            raise ValueError("combined truncation requires an explicit reason")
        if self.truncated != (self.cursor is not None):
            raise ValueError("combined truncated collection requires a cursor")
        context_omitted = self.included_count - len(context_ids)
        if (
            self.model_context_included_count != len(context_ids)
            or self.model_context_omitted_count != context_omitted
            or self.context_truncated != (context_omitted > 0)
        ):
            raise ValueError("model context budget counts must be complete")
        if self.context_truncated != (self.model_context_truncation_reason is not None):
            raise ValueError("context truncation requires an explicit reason")
        budgeted_conflicts = budget_advisor_conflicts(self.conflicts, set(context_ids))
        model_conflict_total = len(self.conflicts)
        model_conflict_omitted = model_conflict_total - len(budgeted_conflicts)
        if (
            self.model_conflict_total_count != model_conflict_total
            or self.model_conflict_included_count != len(budgeted_conflicts)
            or self.model_conflict_omitted_count != model_conflict_omitted
        ):
            raise ValueError("advisor conflict budget counts must match model context")
        if self.model_conflict_truncated != (model_conflict_omitted > 0):
            raise ValueError("advisor conflict truncation must reflect omitted conflicts")
        expected_model_reason = (
            AdvisorConflictTruncationReason.BUDGET if self.model_conflict_truncated else None
        )
        if self.model_conflict_truncation_reason is not expected_model_reason:
            raise ValueError("advisor conflict truncation reason must match the model budget")
        return self


def budget_advisor_conflicts(
    conflicts: Sequence[EvidenceConflictCandidate],
    context_ids: Collection[str],
) -> list[EvidenceConflictCandidate]:
    """Return the deterministic conflict subset that may cross the model boundary."""

    available = set(context_ids)
    return [conflict for conflict in conflicts if set(conflict.evidence_refs).issubset(available)][
        :MAX_ADVISOR_CONFLICTS
    ]


class AdvisorCitation(CamelModel):
    evidence_id: SafeRef
    source_type: AdvisorySourceType
    title: Annotated[str, Field(min_length=1, max_length=240)]
    locator: EvidenceLocator
    retrieved_at: datetime


class AdvisorConflict(CamelModel):
    conflict_id: SafeRef
    evidence_refs: list[SafeRef] = Field(min_length=2, max_length=20)
    judgement: Annotated[str, Field(min_length=1, max_length=800)]
    rationale: Annotated[str, Field(min_length=1, max_length=1_200)]

    @field_validator("evidence_refs")
    @classmethod
    def validate_unique_evidence_refs(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("advisor conflict evidence references must be unique")
        return value


class AdvisorDraft(CamelModel):
    schema_version: Literal["advisor-draft.v1"] = "advisor-draft.v1"
    answer_mode: AdvisorAnswerMode
    # The formal Message contract persists the same Markdown value with an
    # 8,000-character ceiling. Keep the model boundary no wider than the
    # durable/public boundary so a valid draft can never fail only at save time.
    main_answer: Annotated[str, Field(min_length=1, max_length=8_000)]
    judgement_summary: Annotated[str, Field(min_length=1, max_length=1_500)]
    confidence: ConfidenceLevel
    confidence_note: Annotated[str, Field(min_length=1, max_length=600)]
    cited_evidence_refs: list[SafeRef] = Field(
        default_factory=list, max_length=MAX_ADVISOR_CITATIONS
    )
    conflicts: list[AdvisorConflict] = Field(default_factory=list, max_length=MAX_ADVISOR_CONFLICTS)
    next_steps: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(
        default_factory=list, max_length=3
    )

    @model_validator(mode="after")
    def validate_mode_shape(self) -> AdvisorDraft:
        if len(set(self.cited_evidence_refs)) != len(self.cited_evidence_refs):
            raise ValueError("advisor citations must be unique")
        conflict_ids = [item.conflict_id for item in self.conflicts]
        if len(conflict_ids) != len(set(conflict_ids)):
            raise ValueError("advisor conflict ids must be unique")
        if self.answer_mode is AdvisorAnswerMode.MACRO_GUIDE and len(self.next_steps) < 2:
            raise ValueError("macro guide requires at least two exploration directions")
        return self


class RetrievalState(CamelModel):
    source_type: AdvisorySourceType
    attempted: Literal[True] = True
    status: RetrievalStatus
    latency_ms: int = Field(ge=0, le=120_000)
    match_count: int = Field(ge=0, le=100_000)
    total_count: int = Field(ge=0, le=100_000)
    included_count: int = Field(ge=0, le=200)
    omitted_count: int = Field(ge=0, le=100_000)
    truncated: bool
    truncation_reason: TruncationReason | None
    collection_ref: SafeRef
    cursor: SafeRef | None
    snapshot_version: SafeRef

    @model_validator(mode="after")
    def validate_collection_state(self) -> RetrievalState:
        if (
            self.match_count != self.total_count
            or self.omitted_count != self.total_count - self.included_count
        ):
            raise ValueError("retrieval state counts must be complete and consistent")
        if self.status is RetrievalStatus.SUCCEEDED:
            if self.included_count == 0:
                raise ValueError("succeeded retrieval state requires included evidence")
            if self.truncated != (self.omitted_count > 0):
                raise ValueError("retrieval state truncation must reflect omitted evidence")
            if self.truncated != (self.truncation_reason is not None):
                raise ValueError("truncated retrieval state requires one explicit reason")
            if self.truncated != (self.cursor is not None):
                raise ValueError("truncated retrieval state requires an opaque cursor")
        elif (
            self.match_count
            or self.included_count
            or self.omitted_count
            or self.truncated
            or self.truncation_reason is not None
            or self.cursor is not None
        ):
            raise ValueError("non-success retrieval state cannot contain evidence")
        return self


class IntelligentAdvisorAnswer(CamelModel):
    schema_version: Literal["intelligent-advisor-answer.v1"] = "intelligent-advisor-answer.v1"
    turn_ref: SafeRef
    answer_mode: AdvisorAnswerMode
    main_answer: Annotated[str, Field(min_length=1, max_length=8_000)]
    judgement_summary: Annotated[str, Field(min_length=1, max_length=1_500)]
    confidence: ConfidenceLevel
    confidence_note: Annotated[str, Field(min_length=1, max_length=600)]
    citations: list[AdvisorCitation] = Field(default_factory=list, max_length=MAX_ADVISOR_CITATIONS)
    conflict_total_count: int = Field(ge=0, le=MAX_TRI_SOURCE_CONFLICTS)
    conflict_included_count: int = Field(ge=0, le=MAX_ADVISOR_CONFLICTS)
    conflict_omitted_count: int = Field(ge=0, le=MAX_TRI_SOURCE_CONFLICTS)
    conflict_truncated: bool
    conflict_truncation_reason: AdvisorConflictTruncationReason | None
    conflicts: list[AdvisorConflict] = Field(default_factory=list, max_length=MAX_ADVISOR_CONFLICTS)
    next_steps: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(
        default_factory=list, max_length=3
    )
    source_states: list[RetrievalState] = Field(min_length=3, max_length=3)
    evidence_collection_ref: SafeRef
    model_version: Annotated[str, Field(min_length=1, max_length=120)]

    @model_validator(mode="after")
    def validate_answer_sources(self) -> IntelligentAdvisorAnswer:
        if [state.source_type for state in self.source_states] != [
            AdvisorySourceType.CONFIRMED_RESULT,
            AdvisorySourceType.APPROVED_KNOWLEDGE,
            AdvisorySourceType.PUBLIC_WEB,
        ]:
            raise ValueError("answer source states must contain the fixed three slots")
        if self.answer_mode is AdvisorAnswerMode.MACRO_GUIDE and len(self.next_steps) < 2:
            raise ValueError("macro guide requires at least two exploration directions")
        if (
            self.conflict_total_count != self.conflict_included_count + self.conflict_omitted_count
            or self.conflict_included_count != len(self.conflicts)
        ):
            raise ValueError("answer conflict budget counts must be complete")
        if self.conflict_truncated != (self.conflict_omitted_count > 0):
            raise ValueError("answer conflict truncation must reflect omitted conflicts")
        expected_reason = (
            AdvisorConflictTruncationReason.BUDGET if self.conflict_truncated else None
        )
        if self.conflict_truncation_reason is not expected_reason:
            raise ValueError("answer conflict truncation reason must match the advisor budget")
        return self


class IntelligentAdvisorTurn(CamelModel):
    schema_version: Literal["intelligent-advisor-turn.v1"] = "intelligent-advisor-turn.v1"
    query: IntelligentAnswerQuery
    evidence: TriSourceEvidence
    answer: IntelligentAdvisorAnswer
    created_at: datetime
    snapshot_sha256: Sha256

    @model_validator(mode="after")
    def validate_turn_binding(self) -> IntelligentAdvisorTurn:
        if self.answer.turn_ref != self.query.turn_ref:
            raise ValueError("answer must bind the current turn")
        if self.answer.evidence_collection_ref != self.evidence.collection_ref:
            raise ValueError("answer must bind the current evidence collection")
        required_mode = explicit_answer_mode(self.query.preference)
        if required_mode is not None and self.answer.answer_mode is not required_mode:
            raise ValueError("answer mode must bind the explicit query preference")
        evidence_by_id = {
            item.evidence_id: item
            for source in (
                self.evidence.confirmed_results,
                self.evidence.approved_knowledge,
                self.evidence.public_web,
            )
            for item in source.items
        }
        context_ids = {item.evidence_id for item in self.evidence.model_context_items}
        citation_ids = [item.evidence_id for item in self.answer.citations]
        if len(citation_ids) != len(set(citation_ids)) or not set(citation_ids).issubset(
            context_ids
        ):
            raise ValueError("answer citations must bind unique budgeted evidence")
        for citation in self.answer.citations:
            evidence_item = evidence_by_id[citation.evidence_id]
            expected = AdvisorCitation(
                evidence_id=evidence_item.evidence_id,
                source_type=evidence_item.source_type,
                title=evidence_item.title,
                locator=evidence_item.locator,
                retrieved_at=evidence_item.retrieved_at,
            )
            if citation != expected:
                raise ValueError("answer citation does not match server evidence")
        sources = (
            self.evidence.confirmed_results,
            self.evidence.approved_knowledge,
            self.evidence.public_web,
        )
        expected_states = [_retrieval_state_contract(source) for source in sources]
        if self.answer.source_states != expected_states:
            raise ValueError("answer source states do not match evidence")
        if (
            self.answer.conflict_total_count != self.evidence.model_conflict_total_count
            or self.answer.conflict_included_count != self.evidence.model_conflict_included_count
            or self.answer.conflict_omitted_count != self.evidence.model_conflict_omitted_count
            or self.answer.conflict_truncated != self.evidence.model_conflict_truncated
            or self.answer.conflict_truncation_reason
            is not self.evidence.model_conflict_truncation_reason
        ):
            raise ValueError("answer conflict budget metadata must exactly bind evidence")
        budgeted_conflicts = budget_advisor_conflicts(self.evidence.conflicts, context_ids)
        known_conflicts = {item.conflict_id: item for item in budgeted_conflicts}
        conflict_ids = [item.conflict_id for item in self.answer.conflicts]
        if conflict_ids != [item.conflict_id for item in budgeted_conflicts]:
            raise ValueError("answer conflicts must exactly bind budgeted evidence conflicts")
        cited_ids = set(citation_ids)
        for conflict in self.answer.conflicts:
            known = known_conflicts.get(conflict.conflict_id)
            if (
                known is None
                or conflict.evidence_refs != known.evidence_refs
                or not set(conflict.evidence_refs).issubset(context_ids)
                or not set(conflict.evidence_refs).issubset(cited_ids)
            ):
                raise ValueError("answer conflict does not match budgeted evidence")
        if self.snapshot_sha256 != canonical_advisor_snapshot_sha256(
            query=self.query,
            evidence=self.evidence,
            answer=self.answer,
            created_at=self.created_at,
        ):
            raise ValueError("turn snapshot digest does not match canonical content")
        return self


class IntelligentAdvisorProjection(CamelModel):
    schema_version: Literal["intelligent-advisor-projection.v1"] = (
        "intelligent-advisor-projection.v1"
    )
    channel: ProjectionChannel
    turn_ref: SafeRef
    snapshot_sha256: Sha256
    answer_mode: AdvisorAnswerMode
    main_answer: Annotated[str, Field(min_length=1, max_length=8_000)]
    judgement_summary: Annotated[str, Field(min_length=1, max_length=1_500)]
    citations: list[AdvisorCitation] = Field(default_factory=list, max_length=MAX_ADVISOR_CITATIONS)
    conflict_total_count: int = Field(ge=0, le=MAX_TRI_SOURCE_CONFLICTS)
    conflict_included_count: int = Field(ge=0, le=MAX_ADVISOR_CONFLICTS)
    conflict_omitted_count: int = Field(ge=0, le=MAX_TRI_SOURCE_CONFLICTS)
    conflict_truncated: bool
    conflict_truncation_reason: AdvisorConflictTruncationReason | None
    conflicts: list[AdvisorConflict] = Field(default_factory=list, max_length=MAX_ADVISOR_CONFLICTS)
    next_steps: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(
        default_factory=list, max_length=3
    )
    result_refs: list[SafeRef] = Field(default_factory=list, max_length=MAX_ADVISOR_CITATIONS)
    external_links: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=MAX_ADVISOR_CITATIONS
    )
    source_states: list[RetrievalState] = Field(min_length=3, max_length=3)

    @field_validator("external_links")
    @classmethod
    def validate_external_links(cls, value: list[str]) -> list[str]:
        for item in value:
            EvidenceLocator(kind=EvidenceLocatorKind.PUBLIC_URL, value=item)
        return value

    @model_validator(mode="after")
    def validate_derived_references(self) -> IntelligentAdvisorProjection:
        expected_results = [
            citation.locator.value
            for citation in self.citations
            if citation.source_type is AdvisorySourceType.CONFIRMED_RESULT
        ]
        expected_links = [
            citation.locator.value
            for citation in self.citations
            if citation.source_type is AdvisorySourceType.PUBLIC_WEB
        ]
        if self.result_refs != expected_results or self.external_links != expected_links:
            raise ValueError("projection references must be derived from citations")
        if (
            self.conflict_total_count != self.conflict_included_count + self.conflict_omitted_count
            or self.conflict_included_count != len(self.conflicts)
        ):
            raise ValueError("projection conflict budget counts must be complete")
        if self.conflict_truncated != (self.conflict_omitted_count > 0):
            raise ValueError("projection conflict truncation must reflect omitted conflicts")
        expected_reason = (
            AdvisorConflictTruncationReason.BUDGET if self.conflict_truncated else None
        )
        if self.conflict_truncation_reason is not expected_reason:
            raise ValueError("projection conflict truncation reason must match the advisor budget")
        if [state.source_type for state in self.source_states] != [
            AdvisorySourceType.CONFIRMED_RESULT,
            AdvisorySourceType.APPROVED_KNOWLEDGE,
            AdvisorySourceType.PUBLIC_WEB,
        ]:
            raise ValueError("projection source states must contain the fixed three slots")
        return self


def validate_advisor_projection_binding(
    turn: IntelligentAdvisorTurn,
    projection: IntelligentAdvisorProjection,
) -> IntelligentAdvisorProjection:
    """Fail closed unless a public projection is exactly derived from one validated turn."""

    validated_turn = IntelligentAdvisorTurn.model_validate(
        turn.model_dump(mode="json", by_alias=True)
    )
    validated_projection = IntelligentAdvisorProjection.model_validate(
        projection.model_dump(mode="json", by_alias=True)
    )
    answer = validated_turn.answer
    expected_result_refs = [
        citation.locator.value
        for citation in answer.citations
        if citation.source_type is AdvisorySourceType.CONFIRMED_RESULT
    ]
    expected_external_links = [
        citation.locator.value
        for citation in answer.citations
        if citation.source_type is AdvisorySourceType.PUBLIC_WEB
    ]
    if (
        validated_projection.turn_ref != validated_turn.query.turn_ref
        or validated_projection.snapshot_sha256 != validated_turn.snapshot_sha256
        or validated_projection.answer_mode is not answer.answer_mode
        or validated_projection.main_answer != answer.main_answer
        or validated_projection.judgement_summary != answer.judgement_summary
        or validated_projection.citations != answer.citations
        or validated_projection.conflict_total_count != answer.conflict_total_count
        or validated_projection.conflict_included_count != answer.conflict_included_count
        or validated_projection.conflict_omitted_count != answer.conflict_omitted_count
        or validated_projection.conflict_truncated != answer.conflict_truncated
        or validated_projection.conflict_truncation_reason is not answer.conflict_truncation_reason
        or validated_projection.conflicts != answer.conflicts
        or validated_projection.next_steps != answer.next_steps
        or validated_projection.result_refs != expected_result_refs
        or validated_projection.external_links != expected_external_links
        or validated_projection.source_states != answer.source_states
    ):
        raise ValueError("advisor projection must exactly derive from the validated turn")
    return validated_projection


def _retrieval_state_contract(source: SourceRetrievalResult) -> RetrievalState:
    return RetrievalState(
        source_type=source.source_type,
        status=source.status,
        latency_ms=source.latency_ms,
        match_count=source.match_count,
        total_count=source.total_count,
        included_count=source.included_count,
        omitted_count=source.omitted_count,
        truncated=source.truncated,
        truncation_reason=source.truncation_reason,
        collection_ref=source.collection_ref,
        cursor=source.cursor,
        snapshot_version=source.snapshot_version,
    )


def canonical_advisor_snapshot_sha256(
    *,
    query: IntelligentAnswerQuery,
    evidence: TriSourceEvidence,
    answer: IntelligentAdvisorAnswer,
    created_at: datetime,
) -> str:
    payload = {
        "query": query.model_dump(mode="json", by_alias=True),
        "evidence": evidence.model_dump(mode="json", by_alias=True),
        "answer": answer.model_dump(mode="json", by_alias=True),
        "createdAt": created_at.astimezone(UTC).isoformat(),
    }
    return hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()

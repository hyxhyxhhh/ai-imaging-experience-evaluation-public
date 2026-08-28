"""Formal auditable Evidence contract; never an alias for a Dify Citation."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, model_validator

from contracts.domain_v1.common import (
    ContractV1Model,
    Identifier,
    PermissionScopeId,
    Sha256,
)
from contracts.domain_v1.enums import Classification

EVIDENCE_SCHEMA_VERSION: Literal["evidence.v1"] = "evidence.v1"


class EvidenceType(StrEnum):
    MEASUREMENT = "measurement"
    DOCUMENT_EXCERPT = "document_excerpt"
    ISSUE_RECORD = "issue_record"
    MEDIA_EXCERPT = "media_excerpt"
    KNOWLEDGE_EXCERPT = "knowledge_excerpt"
    REVIEW_RECORD = "review_record"


class EvidenceSourceKind(StrEnum):
    LAB_RESULT_CELL = "lab_result_cell"
    LAB_REPORT_SECTION = "lab_report_section"
    JIRA_ISSUE = "jira_issue"
    OPTIONAL_ATTACHMENT = "optional_attachment"
    KNOWLEDGE_DOCUMENT = "knowledge_document"
    REVIEW = "review"


class EvidenceCreatorType(StrEnum):
    USER = "user"
    SYSTEM = "system"
    AGENT = "agent"


class EvidenceValidationStatus(StrEnum):
    PENDING = "pending"
    VALID = "valid"
    INVALID = "invalid"
    REVOKED = "revoked"


class DocumentSectionLocatorV1(ContractV1Model):
    kind: Literal["document_section"] = "document_section"
    section: Annotated[str, Field(min_length=1, max_length=300)]
    page: int | None = Field(default=None, ge=1, le=100_000)


class SheetCellLocatorV1(ContractV1Model):
    kind: Literal["sheet_cell"] = "sheet_cell"
    sheet: Annotated[str, Field(min_length=1, max_length=200)]
    cell_range: Annotated[
        str,
        Field(
            min_length=2,
            max_length=40,
            pattern=r"^[A-Z]{1,3}[1-9][0-9]*(?::[A-Z]{1,3}[1-9][0-9]*)?$",
        ),
    ]


class TimeRangeLocatorV1(ContractV1Model):
    kind: Literal["time_range"] = "time_range"
    start_ms: int = Field(ge=0, le=86_400_000)
    end_ms: int = Field(gt=0, le=86_400_000)

    @model_validator(mode="after")
    def validate_order(self) -> "TimeRangeLocatorV1":
        if self.end_ms <= self.start_ms:
            raise ValueError("time range endMs must be greater than startMs")
        return self


class KnowledgeDocumentLocatorV1(ContractV1Model):
    kind: Literal["knowledge_document"] = "knowledge_document"
    document_id: Identifier
    segment_id: Identifier | None = None
    section: Annotated[str, Field(min_length=1, max_length=300)] | None = None

    @model_validator(mode="after")
    def validate_specific_location(self) -> "KnowledgeDocumentLocatorV1":
        if self.segment_id is None and self.section is None:
            raise ValueError("knowledge locator requires segmentId or section")
        return self


SourceLocatorV1 = Annotated[
    DocumentSectionLocatorV1
    | SheetCellLocatorV1
    | TimeRangeLocatorV1
    | KnowledgeDocumentLocatorV1,
    Field(discriminator="kind"),
]


_ALLOWED_LOCATORS: dict[EvidenceSourceKind, frozenset[str]] = {
    EvidenceSourceKind.LAB_RESULT_CELL: frozenset({"sheet_cell"}),
    EvidenceSourceKind.LAB_REPORT_SECTION: frozenset({"document_section"}),
    EvidenceSourceKind.JIRA_ISSUE: frozenset({"document_section"}),
    EvidenceSourceKind.OPTIONAL_ATTACHMENT: frozenset(
        {"document_section", "time_range"}
    ),
    EvidenceSourceKind.KNOWLEDGE_DOCUMENT: frozenset({"knowledge_document"}),
    EvidenceSourceKind.REVIEW: frozenset({"document_section"}),
}


class EvidenceV1(ContractV1Model):
    schema_version: Literal["evidence.v1"] = EVIDENCE_SCHEMA_VERSION
    id: Identifier
    test_run_id: Identifier
    evidence_type: EvidenceType
    source_kind: EvidenceSourceKind
    source_id: Identifier
    source_locator: SourceLocatorV1
    excerpt: Annotated[str, Field(min_length=1, max_length=2_000)]
    confidence: float = Field(ge=0, le=1)
    source_hash: Sha256
    classification: Classification
    permission_scope_id: PermissionScopeId
    created_by_type: EvidenceCreatorType
    created_by_id: Identifier
    validation_status: EvidenceValidationStatus

    @model_validator(mode="after")
    def validate_locator_compatibility(self) -> "EvidenceV1":
        if self.source_locator.kind not in _ALLOWED_LOCATORS[self.source_kind]:
            raise ValueError("sourceKind and sourceLocator kind are incompatible")
        return self

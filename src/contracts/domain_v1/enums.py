"""Single-source formal domain enums for contracts v1."""

from enum import StrEnum


class Classification(StrEnum):
    S1 = "S1"
    S2 = "S2"
    S3 = "S3"
    S4 = "S4"


class ScenarioStage(StrEnum):
    PRE_CAPTURE = "pre_capture"
    CAPTURE = "capture"


class PublicationZone(StrEnum):
    OFFICIAL_RULE = "official_rule"
    CONTROLLED_REFERENCE = "controlled_reference"
    CASE_EVIDENCE = "case_evidence"
    CANDIDATE_QUARANTINE = "candidate_quarantine"
    EVALUATION_GOLD = "evaluation_gold"


class MeasurementValidity(StrEnum):
    VALID = "valid"
    INVALID = "invalid"
    MISSING = "missing"
    DISPUTED = "disputed"
    NOT_APPLICABLE = "not_applicable"


class DataQualityStatus(StrEnum):
    PASS = "pass"
    WARN = "warn"
    BLOCK = "block"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Severity(StrEnum):
    BLOCKER = "blocker"
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"
    INFO = "info"


class ReviewDecision(StrEnum):
    ACCEPTED = "accepted"
    CORRECTED = "corrected"
    REJECTED = "rejected"
    INSUFFICIENT_DATA = "insufficient_data"


class ReportStatus(StrEnum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    RETURNED = "returned"
    APPROVED = "approved"
    PUBLISHED = "published"
    REVOKED = "revoked"
    ARCHIVED = "archived"
    VOID = "void"


class ComparisonType(StrEnum):
    VERTICAL_VERSION = "vertical_version"
    HORIZONTAL_COMPETITOR = "horizontal_competitor"
    MIXED = "mixed"


class ComparisonRole(StrEnum):
    BASELINE = "baseline"
    CANDIDATE = "candidate"
    COMPETITOR = "competitor"


class ComparabilityStatus(StrEnum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    NOT_AVAILABLE = "not_available"


class NormalizationStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    CALCULATED = "calculated"
    UNAVAILABLE = "unavailable"
    INVALIDATED = "invalidated"


class IssueEvidenceLinkStatus(StrEnum):
    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    REVOKED = "revoked"


class TemplateValidationStatus(StrEnum):
    DRAFT = "draft"
    VALID = "valid"
    APPROVED = "approved"
    INVALID = "invalid"
    RETIRED = "retired"

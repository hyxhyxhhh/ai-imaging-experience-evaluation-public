"""Strict provider-neutral wire contracts for TASK-011D Round 2."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from contracts.base import CamelModel
from contracts.domain_v1.common import AwareDatetime
from contracts.intelligent_answering import (
    AdvisorySourceType,
    EvidenceClaim,
    EvidenceLocator,
    EvidenceLocatorKind,
)

ProviderId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$",
    ),
]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
BoundedQuery = Annotated[str, Field(min_length=1, max_length=300)]
BoundedTitle = Annotated[str, Field(min_length=1, max_length=240)]
BoundedContent = Annotated[str, Field(min_length=1, max_length=2_000)]
SnapshotVersion = Annotated[
    str,
    Field(
        min_length=1,
        max_length=160,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$",
    ),
]


class ControlledKnowledgeRequest(CamelModel):
    schema_version: Literal["controlled-approved-knowledge-request.v1"] = (
        "controlled-approved-knowledge-request.v1"
    )
    query: BoundedQuery
    query_sha256: Sha256
    dataset_id: ProviderId
    max_results: int = Field(default=10, ge=1, le=20)
    language: Literal["zh-CN"] = "zh-CN"


class ControlledKnowledgeSegment(CamelModel):
    document_id: ProviderId
    segment_id: ProviderId
    title: BoundedTitle
    content: BoundedContent
    retrieved_at: AwareDatetime
    claims: list[EvidenceClaim] = Field(default_factory=list, max_length=30)


class ControlledKnowledgeResponse(CamelModel):
    schema_version: Literal["controlled-approved-knowledge-response.v1"] = (
        "controlled-approved-knowledge-response.v1"
    )
    query_sha256: Sha256
    dataset_id: ProviderId
    snapshot_version: SnapshotVersion
    total_count: int = Field(
        ge=0,
        le=20,
        description="Complete bounded result count; must equal items length.",
    )
    items: list[ControlledKnowledgeSegment] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_counts_and_provenance(self) -> ControlledKnowledgeResponse:
        # Round 2 deliberately freezes a complete bounded top-N response rather
        # than advertising a provider cursor the server cannot consume.
        if self.total_count != len(self.items):
            raise ValueError("knowledge totalCount must equal the complete returned collection")
        identities = [(item.document_id, item.segment_id) for item in self.items]
        if len(identities) != len(set(identities)):
            raise ValueError("knowledge segment provenance must be unique")
        return self


class ControlledPublicSearchRequest(CamelModel):
    schema_version: Literal["controlled-public-search-request.v1"] = (
        "controlled-public-search-request.v1"
    )
    query: BoundedQuery
    query_sha256: Sha256
    max_results: int = Field(default=10, ge=1, le=20)
    language: Literal["zh-CN"] = "zh-CN"


class ControlledPublicSearchItem(CamelModel):
    title: BoundedTitle
    summary: BoundedContent
    url: Annotated[str, Field(min_length=1, max_length=500)]
    retrieved_at: AwareDatetime
    claims: list[EvidenceClaim] = Field(default_factory=list, max_length=30)

    @field_validator("url")
    @classmethod
    def validate_public_url(cls, value: str) -> str:
        EvidenceLocator(kind=EvidenceLocatorKind.PUBLIC_URL, value=value)
        return value


class ControlledPublicSearchResponse(CamelModel):
    schema_version: Literal["controlled-public-search-response.v1"] = (
        "controlled-public-search-response.v1"
    )
    query_sha256: Sha256
    snapshot_version: SnapshotVersion
    total_count: int = Field(
        ge=0,
        le=20,
        description="Complete bounded result count; must equal items length.",
    )
    items: list[ControlledPublicSearchItem] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_counts_and_urls(self) -> ControlledPublicSearchResponse:
        # The controlled Provider response is the complete bounded result set;
        # no synthetic, non-consumable continuation cursor is permitted.
        if self.total_count != len(self.items):
            raise ValueError("public search totalCount must equal the complete returned collection")
        urls = [item.url for item in self.items]
        if len(urls) != len(set(urls)):
            raise ValueError("public search URLs must be unique")
        return self


class Round2VerificationQueryPlan(CamelModel):
    status: Literal["succeeded"] = "succeeded"
    bounded_limit_present: Literal[True] = True
    plan_sha256: Sha256


class Round2VerificationSourceState(CamelModel):
    source_type: AdvisorySourceType
    attempted: Literal[True] = True
    status: Literal["succeeded", "empty"]
    match_count: int = Field(ge=0, le=100_000)
    included_count: int = Field(ge=0, le=200)
    latency_ms: int = Field(ge=0, le=120_000)

    @model_validator(mode="after")
    def validate_status_counts(self) -> Round2VerificationSourceState:
        if self.match_count < self.included_count:
            raise ValueError("verification source included count exceeds matches")
        if self.status == "succeeded" and self.included_count == 0:
            raise ValueError("successful verification source requires included evidence")
        if self.status == "empty" and (self.match_count or self.included_count):
            raise ValueError("empty verification source cannot contain evidence")
        return self


class Task011dRound2VerificationArtifact(CamelModel):
    """Redacted opt-in evidence; deliberately has no external identifier/body fields."""

    schema_version: Literal["task011d-round2-verification.v1"] = "task011d-round2-verification.v1"
    case_id: Literal["task011d-round2-controlled-profile"] = "task011d-round2-controlled-profile"
    synthetic_query_sha256: Sha256
    profile_status: Literal["configured"] = "configured"
    query_plan: Round2VerificationQueryPlan
    response_mode: Literal["streaming", "blocking"]
    source_states: list[Round2VerificationSourceState] = Field(min_length=3, max_length=3)
    citation_count: int = Field(ge=0, le=60)
    result_ref_count: int = Field(ge=0, le=60)
    external_link_count: int = Field(ge=0, le=60)
    formal_projection_status: Literal["validated"] = "validated"
    formal_api_lifecycle_status: Literal["validated"] = "validated"
    idempotency_replay_status: Literal["validated"] = "validated"
    provider_trace_exposed: Literal[False] = False
    external_identifiers_in_artifact: Literal[False] = False
    raw_messages_in_artifact: Literal[False] = False
    artifact_sha256: Sha256

    @model_validator(mode="after")
    def validate_source_order_and_digest(self) -> Task011dRound2VerificationArtifact:
        if [state.source_type for state in self.source_states] != [
            AdvisorySourceType.CONFIRMED_RESULT,
            AdvisorySourceType.APPROVED_KNOWLEDGE,
            AdvisorySourceType.PUBLIC_WEB,
        ]:
            raise ValueError("verification artifact requires the fixed three source slots")
        if any(state.status not in {"succeeded", "empty"} for state in self.source_states):
            raise ValueError("successful verification artifact requires connected sources")
        payload = self.model_dump(mode="json", by_alias=True, exclude={"artifact_sha256"})
        expected = hashlib.sha256(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        if self.artifact_sha256 != expected:
            raise ValueError("verification artifact digest does not match its redacted payload")
        return self

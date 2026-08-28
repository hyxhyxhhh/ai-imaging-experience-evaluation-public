"""Formal Dify transport/provenance contracts without network behavior."""

import json
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from contracts.domain_v1.common import (
    ContractV1Model,
    Identifier,
    canonical_json_bytes,
    reject_private_reasoning_markup,
    validate_json_size,
)
from contracts.models import (
    AnswerStatus,
    Citation,
    CitationDataStatus,
)
from contracts.orchestration import ControlledPageContext

DIFY_CHAT_REQUEST_SCHEMA_VERSION: Literal["dify-chat-request.v1"] = (
    "dify-chat-request.v1"
)
DIFY_ANSWER_SCHEMA_VERSION: Literal["dify-answer.v1"] = "dify-answer.v1"


class DifyInputsV1(ContractV1Model):
    client_contract_version: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    page_context_json: Annotated[str, Field(min_length=2, max_length=8_000)] | None = None
    turn_ref: Identifier | None = None

    @field_validator("page_context_json", mode="before")
    @classmethod
    def validate_and_canonicalize_page_context(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str) or not 2 <= len(value) <= 8_000:
            raise ValueError("pageContextJson must be a bounded JSON object string")
        try:
            decoded = json.loads(value)
            context = ControlledPageContext.model_validate(decoded)
        except (json.JSONDecodeError, ValueError, TypeError):
            raise ValueError(
                "pageContextJson must match ControlledPageContext"
            ) from None
        return canonical_json_bytes(
            context.model_dump(mode="json", by_alias=True)
        ).decode("utf-8")


class DifyChatRequestV1(ContractV1Model):
    inputs: DifyInputsV1 = Field(default_factory=DifyInputsV1)
    query: Annotated[str, Field(min_length=1, max_length=4_000)]
    response_mode: Literal["streaming"] = "streaming"
    user: Annotated[str, Field(min_length=3, max_length=128)]
    conversation_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    auto_generate_name: Literal[False] = False

    def to_provider_payload(self) -> dict[str, object]:
        """Return the exact Dify transport body without internal or null fields."""

        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


class DifyProviderProvenanceV1(ContractV1Model):
    provider: Annotated[str, Field(min_length=1, max_length=80)]
    app_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    dataset_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    conversation_id: Annotated[str, Field(min_length=1, max_length=256)]
    message_id: Annotated[str, Field(min_length=1, max_length=256)]


class DifyAnswerV1(ContractV1Model):
    schema_version: Literal["dify-answer.v1"] = DIFY_ANSWER_SCHEMA_VERSION
    status: AnswerStatus
    answer: Annotated[str, Field(min_length=1, max_length=8_000)]
    citations: list[Citation] = Field(default_factory=list, max_length=20)
    knowledge_version: Annotated[str, Field(min_length=1, max_length=128)]
    provenance: DifyProviderProvenanceV1
    limitations: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=20
    )

    @field_validator("answer")
    @classmethod
    def validate_public_answer(cls, answer: str) -> str:
        return reject_private_reasoning_markup(answer)

    @field_validator("limitations")
    @classmethod
    def validate_public_limitations(cls, limitations: list[str]) -> list[str]:
        return [reject_private_reasoning_markup(item) for item in limitations]

    @field_validator("citations")
    @classmethod
    def validate_unique_citations(cls, citations: list[Citation]) -> list[Citation]:
        ids = [citation.knowledge_id for citation in citations]
        if len(ids) != len(set(ids)):
            raise ValueError("citation knowledgeId values must be unique")
        return citations

    @model_validator(mode="after")
    def validate_answer_provenance(self) -> "DifyAnswerV1":
        citation_statuses = {citation.data_status for citation in self.citations}
        if self.status is AnswerStatus.SUCCESS:
            if not self.citations or citation_statuses != {CitationDataStatus.CONFIRMED}:
                raise ValueError("success requires confirmed citations")
        elif self.status is AnswerStatus.UNVERIFIED:
            if not self.citations or citation_statuses != {CitationDataStatus.UNVERIFIED}:
                raise ValueError("unverified answer requires unverified citations")
        elif self.status is AnswerStatus.CONFLICT:
            if len(self.citations) < 2:
                raise ValueError("conflict answer requires at least two distinct citations")
            if CitationDataStatus.INSUFFICIENT in citation_statuses:
                raise ValueError("conflict citations cannot be insufficient")
        elif self.citations:
            raise ValueError("non-evidenced answer cannot carry citations")
        if self.citations and self.provenance.dataset_id is None:
            raise ValueError("evidenced Dify answer requires Dataset provenance")
        if any(
            citation.provider_dataset_id != self.provenance.dataset_id
            for citation in self.citations
        ):
            raise ValueError("citation Dataset must match Provider provenance")
        if any(
            citation.provider_document_id is None
            or citation.provider_segment_id is None
            or citation.provider_dataset_id is None
            for citation in self.citations
        ):
            raise ValueError("Dify citation requires Dataset/document/segment provenance")
        validate_json_size(
            self.model_dump(mode="json", by_alias=True),
            maximum=128_000,
        )
        return self

"""Formal persistence boundaries for TASK-011D advisor projections."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.domain_v1.conversation import (
    AssistantAnswerContentV1,
    ProviderTraceV1,
)
from contracts.formal_api import LocalAssistantOutput
from contracts.intelligent_answering import (
    AdvisorAnswerMode,
    AdvisorCitation,
    AdvisorDraft,
    AdvisorySourceType,
    ConfidenceLevel,
    EvidenceLocator,
    EvidenceLocatorKind,
    IntelligentAdvisorProjection,
    ProjectionChannel,
    RetrievalState,
    RetrievalStatus,
)

SNAPSHOT_SHA256 = "1" * 64
NOW = datetime(2026, 8, 14, tzinfo=UTC)


def test_advisor_main_answer_limit_matches_formal_persistence_boundary() -> None:
    boundary = "x" * 8_000
    AdvisorDraft(
        answer_mode=AdvisorAnswerMode.PROFESSIONAL_DIRECT,
        main_answer=boundary,
        judgement_summary="Synthetic judgement.",
        confidence=ConfidenceLevel.MEDIUM,
        confidence_note="Synthetic confidence.",
    )
    LocalAssistantOutput(markdown=boundary)
    AssistantAnswerContentV1(markdown=boundary)

    with pytest.raises(ValidationError, match="at most 8000"):
        AdvisorDraft(
            answer_mode=AdvisorAnswerMode.PROFESSIONAL_DIRECT,
            main_answer="x" * 8_001,
            judgement_summary="Synthetic judgement.",
            confidence=ConfidenceLevel.MEDIUM,
            confidence_note="Synthetic confidence.",
        )
    with pytest.raises(ValidationError, match="at most 8000"):
        LocalAssistantOutput(markdown="x" * 8_001)


def _empty_source_state(source_type: AdvisorySourceType) -> RetrievalState:
    suffix = source_type.value.replace("_", "-")
    return RetrievalState(
        source_type=source_type,
        status=RetrievalStatus.EMPTY,
        latency_ms=2,
        match_count=0,
        total_count=0,
        included_count=0,
        omitted_count=0,
        truncated=False,
        truncation_reason=None,
        collection_ref=f"collection:synthetic:{suffix}",
        cursor=None,
        snapshot_version=f"snapshot:synthetic:{suffix}",
    )


def _projection() -> IntelligentAdvisorProjection:
    citations = [
        AdvisorCitation(
            evidence_id="evidence:synthetic:confirmed",
            source_type=AdvisorySourceType.CONFIRMED_RESULT,
            title="Synthetic confirmed result",
            locator=EvidenceLocator(
                kind=EvidenceLocatorKind.RESULT_REF,
                value="result:synthetic-confirmed",
            ),
            retrieved_at=NOW,
        ),
        AdvisorCitation(
            evidence_id="evidence:synthetic:knowledge",
            source_type=AdvisorySourceType.APPROVED_KNOWLEDGE,
            title="Synthetic approved knowledge",
            locator=EvidenceLocator(
                kind=EvidenceLocatorKind.DATASET_CITATION,
                value="citation:synthetic-approved",
            ),
            retrieved_at=NOW,
        ),
        AdvisorCitation(
            evidence_id="evidence:synthetic:web",
            source_type=AdvisorySourceType.PUBLIC_WEB,
            title="Synthetic public source",
            locator=EvidenceLocator(
                kind=EvidenceLocatorKind.PUBLIC_URL,
                value="https://example.com/public-source",
            ),
            retrieved_at=NOW,
        ),
    ]
    return IntelligentAdvisorProjection(
        channel=ProjectionChannel.WEB,
        turn_ref="turn:synthetic:formal-contract",
        snapshot_sha256=SNAPSHOT_SHA256,
        answer_mode=AdvisorAnswerMode.PROFESSIONAL_DIRECT,
        main_answer="Synthetic direct advisor answer.",
        judgement_summary="Synthetic evidence supports this answer.",
        citations=citations,
        conflict_total_count=0,
        conflict_included_count=0,
        conflict_omitted_count=0,
        conflict_truncated=False,
        conflict_truncation_reason=None,
        conflicts=[],
        next_steps=["Validate the synthetic conclusion."],
        result_refs=["result:synthetic-confirmed"],
        external_links=["https://example.com/public-source"],
        source_states=[
            _empty_source_state(AdvisorySourceType.CONFIRMED_RESULT),
            _empty_source_state(AdvisorySourceType.APPROVED_KNOWLEDGE),
            _empty_source_state(AdvisorySourceType.PUBLIC_WEB),
        ],
    )


def _provider_trace() -> ProviderTraceV1:
    return ProviderTraceV1(
        conversation_id="synthetic-provider-conversation",
        message_id="synthetic-provider-message",
        task_id="synthetic-provider-task",
    )


def test_local_advisor_output_is_one_projection_mode_with_internal_trace() -> None:
    projection = _projection()
    output = LocalAssistantOutput(
        markdown=projection.main_answer,
        limitations=["Synthetic limitation."],
        advisor_projection=projection,
        provider_trace=_provider_trace(),
    )

    assert output.advisor_projection == projection
    assert output.provider_trace is not None
    assert output.assistant_payload is None
    assert output.score_request is None
    assert output.citations == []
    assert output.score_result is None

    without_trace = output.model_dump(mode="json", by_alias=True)
    without_trace["providerTrace"] = None
    with pytest.raises(ValidationError, match="internal provider trace"):
        LocalAssistantOutput.model_validate(without_trace)

    mismatched_markdown = output.model_dump(mode="json", by_alias=True)
    mismatched_markdown["markdown"] = "Forged public answer."
    with pytest.raises(ValidationError, match="one projection"):
        LocalAssistantOutput.model_validate(mismatched_markdown)


def test_persisted_advisor_answer_contains_projection_but_not_provider_trace() -> None:
    projection = _projection()
    gateway_output = LocalAssistantOutput(
        markdown=projection.main_answer,
        advisor_projection=projection,
        provider_trace=_provider_trace(),
    )

    persisted = AssistantAnswerContentV1(
        markdown=gateway_output.markdown,
        advisor_projection=gateway_output.advisor_projection,
    )
    payload = persisted.model_dump(mode="json", by_alias=True)

    assert payload["advisorProjection"] == projection.model_dump(mode="json", by_alias=True)
    assert "providerTrace" not in payload
    assert AssistantAnswerContentV1.model_validate(payload) == persisted

    payload_with_trace = deepcopy(payload)
    payload_with_trace["providerTrace"] = _provider_trace().model_dump(mode="json", by_alias=True)
    with pytest.raises(ValidationError, match="sole public answer fact"):
        AssistantAnswerContentV1.model_validate(payload_with_trace)


def _forge_markdown(payload: dict[str, Any]) -> None:
    payload["markdown"] = "Forged public answer."


def _forge_snapshot_format(payload: dict[str, Any]) -> None:
    payload["advisorProjection"]["snapshotSha256"] = "forged-snapshot"


def _forge_citation_locator(payload: dict[str, Any]) -> None:
    payload["advisorProjection"]["citations"][0]["locator"]["value"] = "result:forged"


def _forge_result_refs(payload: dict[str, Any]) -> None:
    payload["advisorProjection"]["resultRefs"].append("result:forged")


def _forge_external_links(payload: dict[str, Any]) -> None:
    payload["advisorProjection"]["externalLinks"].append("https://example.com/forged")


@pytest.mark.parametrize(
    "tamper",
    [
        _forge_markdown,
        _forge_snapshot_format,
        _forge_citation_locator,
        _forge_result_refs,
        _forge_external_links,
    ],
    ids=[
        "markdown",
        "snapshot",
        "citation",
        "result-refs",
        "external-links",
    ],
)
def test_persisted_projection_tampering_fails_closed(
    tamper: Callable[[dict[str, Any]], None],
) -> None:
    projection = _projection()
    payload = AssistantAnswerContentV1(
        markdown=projection.main_answer,
        advisor_projection=projection,
    ).model_dump(mode="json", by_alias=True)

    tamper(payload)

    with pytest.raises(ValidationError):
        AssistantAnswerContentV1.model_validate(payload)


def test_task011a_plain_outputs_remain_valid_without_advisor_projection() -> None:
    gateway_output = LocalAssistantOutput(markdown="Legacy local answer remains valid.")
    persisted = AssistantAnswerContentV1(markdown=gateway_output.markdown)

    assert gateway_output.advisor_projection is None
    assert gateway_output.provider_trace is None
    assert persisted.advisor_projection is None
    assert persisted.provider_trace is None
    assert (
        LocalAssistantOutput.model_validate(gateway_output.model_dump(mode="json", by_alias=True))
        == gateway_output
    )
    assert (
        AssistantAnswerContentV1.model_validate(persisted.model_dump(mode="json", by_alias=True))
        == persisted
    )

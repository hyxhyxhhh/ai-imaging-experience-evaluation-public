"""Public progress and analysis-summary trust-boundary regressions."""

from typing import Literal

import pytest
from pydantic import ValidationError

from contracts.domain_v1.conversation import PublicAnalysisSummaryV1
from contracts.formal_api import FormalProgressContext


def test_public_summary_encodes_only_verified_knowledge_provenance() -> None:
    summary = PublicAnalysisSummaryV1(
        intent="general_qa",
        outcome="ok",
        basis="approved_knowledge",
        verification="citation_validated",
        citation_count=2,
    )
    assert summary.model_dump(mode="json", by_alias=True) == {
        "schemaVersion": "public-analysis-summary.v1",
        "intent": "general_qa",
        "outcome": "ok",
        "basis": "approved_knowledge",
        "capability": None,
        "verification": "citation_validated",
        "citationCount": 2,
        "evidenceCount": 0,
        "resultRef": None,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"citationCount": 0},
        {"evidenceCount": 1},
        {"resultRef": "forged-result"},
        {"verification": "status_validated"},
        {"capability": "score_query"},
    ],
)
def test_public_knowledge_summary_rejects_result_or_tool_fact_laundering(
    changes: dict[str, object],
) -> None:
    value: dict[str, object] = {
        "intent": "general_qa",
        "outcome": "ok",
        "basis": "approved_knowledge",
        "verification": "citation_validated",
        "citationCount": 1,
    }
    value.update(changes)
    with pytest.raises(ValidationError):
        PublicAnalysisSummaryV1.model_validate(value)


def test_scoring_summary_requires_exact_result_and_evidence_provenance() -> None:
    with pytest.raises(ValidationError, match="validated PostgreSQL result"):
        PublicAnalysisSummaryV1(
            intent="score_overview",
            outcome="ok",
            basis="postgresql_scoring_facts",
            capability="score_query",
            verification="result_snapshot_validated",
            evidence_count=0,
            result_ref="result-1",
        )


@pytest.mark.parametrize("stage", ["understanding", "retrieving", "validating"])
def test_public_progress_cannot_claim_provenance_before_validation(
    stage: Literal["understanding", "retrieving", "validating"],
) -> None:
    with pytest.raises(ValidationError, match="cannot claim result provenance"):
        FormalProgressContext(
            stage=stage,
            intent="score_overview",
            basis="postgresql_scoring_facts",
            result_ref="forged-result",
            evidence_count=1,
        )


def test_pre_validation_progress_is_pending_and_contains_no_free_text_channel() -> None:
    assert FormalProgressContext(stage="validating").basis == "pending"
    with pytest.raises(ValidationError, match="requires a validated intent"):
        FormalProgressContext(stage="composing", basis="controlled_status")
    schema = FormalProgressContext.model_json_schema(by_alias=True)
    assert set(schema["properties"]) == {
        "stage",
        "intent",
        "capability",
        "basis",
        "resultRef",
        "citationCount",
        "evidenceCount",
    }
    serialized = str(schema).casefold()
    assert all(marker not in serialized for marker in ("prompt", "thought", "reasoning", "raw"))


def test_public_progress_rejects_cross_source_provenance_laundering() -> None:
    with pytest.raises(ValidationError, match="knowledge progress"):
        FormalProgressContext(
            stage="composing",
            intent="general_qa",
            basis="approved_knowledge",
            result_ref="forged-result",
            citation_count=1,
            evidence_count=1,
        )
    with pytest.raises(ValidationError, match="scoring progress"):
        FormalProgressContext(
            stage="composing",
            intent="score_overview",
            capability="score_query",
            basis="postgresql_scoring_facts",
            result_ref="result-1",
            evidence_count=0,
        )

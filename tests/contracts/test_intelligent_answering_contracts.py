"""TASK-011D public contracts stay strict, complete, and server-bindable."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from contracts.intelligent_answering import (
    MAX_ADVISOR_CITATIONS,
    MAX_ADVISOR_CONFLICTS,
    MAX_TRI_SOURCE_CONFLICTS,
    AdvisorAnswerMode,
    AdvisorConflict,
    AdvisorDraft,
    AdvisorModelInput,
    AdvisoryEvidenceItem,
    AdvisorySourceType,
    ConfidenceLevel,
    EvidenceClaim,
    EvidenceLocator,
    EvidenceLocatorKind,
    IntelligentAdvisorAnswer,
    IntelligentAdvisorProjection,
    RetrievalStatus,
    SourceRetrievalResult,
    TriSourceEvidence,
    TruncationReason,
)


def _item(source: AdvisorySourceType, *, suffix: str = "1") -> AdvisoryEvidenceItem:
    kind = {
        AdvisorySourceType.CONFIRMED_RESULT: EvidenceLocatorKind.RESULT_REF,
        AdvisorySourceType.APPROVED_KNOWLEDGE: EvidenceLocatorKind.DATASET_CITATION,
        AdvisorySourceType.PUBLIC_WEB: EvidenceLocatorKind.PUBLIC_URL,
        AdvisorySourceType.FORMAL_TOOL_RESULT: EvidenceLocatorKind.FORMAL_TOOL_REF,
    }[source]
    value = (
        f"https://example.com/evidence/{suffix}"
        if source is AdvisorySourceType.PUBLIC_WEB
        else f"source-ref:{suffix}"
    )
    return AdvisoryEvidenceItem(
        evidence_id=f"evidence:{source.value}:{suffix}",
        source_type=source,
        source_ref=f"source:{source.value}:{suffix}",
        title="Synthetic evidence",
        summary="Synthetic bounded summary.",
        locator=EvidenceLocator(kind=kind, value=value),
        retrieved_at=datetime(2026, 8, 14, tzinfo=UTC),
        fingerprint="a" * 64,
        claims=[EvidenceClaim(key="ag23.cn5c.run1.score", value="100", unit="points")],
    )


def test_retrieval_collection_requires_complete_pagination_metadata() -> None:
    item = _item(AdvisorySourceType.CONFIRMED_RESULT)
    result = SourceRetrievalResult(
        source_type=AdvisorySourceType.CONFIRMED_RESULT,
        status=RetrievalStatus.SUCCEEDED,
        latency_ms=8,
        match_count=3,
        total_count=3,
        included_count=1,
        omitted_count=2,
        truncated=True,
        truncation_reason=TruncationReason.SOURCE_LIMIT,
        collection_ref="collection:confirmed:turn1",
        cursor="cursor:confirmed:page2",
        snapshot_version="snapshot:confirmed:v1",
        items=[item],
    )
    assert result.attempted is True
    assert result.total_count == result.included_count + result.omitted_count

    payload = result.model_dump(mode="json", by_alias=True)
    for field, value in (
        ("includedCount", 2),
        ("omittedCount", 1),
        ("cursor", None),
        ("truncationReason", None),
    ):
        broken = dict(payload)
        broken[field] = value
        with pytest.raises(ValidationError):
            SourceRetrievalResult.model_validate(broken)


@pytest.mark.parametrize(
    "value",
    [
        "file:///private/result",
        "https://user:secret@example.com/result",
        "http://127.0.0.1/internal",
        "http://localhost/internal",
        "https://example.com/result#hidden",
    ],
)
def test_public_web_locator_rejects_unsafe_or_non_public_urls(value: str) -> None:
    with pytest.raises(ValidationError):
        EvidenceLocator(kind=EvidenceLocatorKind.PUBLIC_URL, value=value)


@pytest.mark.parametrize(
    "value", ["https://example.com/source?id=1", "http://example.org/public/article"]
)
def test_public_web_locator_allows_safe_http_and_https(value: str) -> None:
    assert EvidenceLocator(kind=EvidenceLocatorKind.PUBLIC_URL, value=value).value == value


def test_model_draft_can_only_name_evidence_ids_not_create_locators() -> None:
    schema = AdvisorDraft.model_json_schema(by_alias=True)
    assert "citedEvidenceRefs" in schema["properties"]
    serialized = str(schema)
    assert "locator" not in serialized.casefold()
    assert "url" not in serialized.casefold()
    assert "collectionRef" not in serialized


def test_model_input_schema_contains_only_budgeted_locator_free_evidence() -> None:
    schema = AdvisorModelInput.model_json_schema(by_alias=True)
    assert set(schema["properties"]) == {
        "schemaVersion",
        "userQuery",
        "preference",
        "turnKind",
        "evidenceItems",
        "sourceStates",
        "conflictTotalCount",
        "conflictIncludedCount",
        "conflictOmittedCount",
        "conflictTruncated",
        "conflictTruncationReason",
        "conflicts",
    }
    assert schema["properties"]["conflicts"]["maxItems"] == MAX_ADVISOR_CONFLICTS
    assert schema["properties"]["evidenceItems"]["maxItems"] == MAX_ADVISOR_CITATIONS
    assert {
        "conflictTotalCount",
        "conflictIncludedCount",
        "conflictOmittedCount",
        "conflictTruncated",
        "conflictTruncationReason",
    }.issubset(schema["required"])
    tri_source_schema = TriSourceEvidence.model_json_schema(by_alias=True)
    assert tri_source_schema["properties"]["conflicts"]["maxItems"] == MAX_TRI_SOURCE_CONFLICTS
    assert {
        "modelConflictTotalCount",
        "modelConflictIncludedCount",
        "modelConflictOmittedCount",
        "modelConflictTruncated",
        "modelConflictTruncationReason",
    }.issubset(tri_source_schema["required"])
    for contract in (AdvisorDraft, IntelligentAdvisorAnswer, IntelligentAdvisorProjection):
        assert (
            contract.model_json_schema(by_alias=True)["properties"]["conflicts"]["maxItems"]
            == MAX_ADVISOR_CONFLICTS
        )
    for contract in (IntelligentAdvisorAnswer, IntelligentAdvisorProjection):
        assert {
            "conflictTotalCount",
            "conflictIncludedCount",
            "conflictOmittedCount",
            "conflictTruncated",
            "conflictTruncationReason",
        }.issubset(contract.model_json_schema(by_alias=True)["required"])
    serialized = str(schema).casefold()
    for forbidden in (
        "locator",
        "sourceref",
        "fingerprint",
        "cursor",
        "collectionref",
        "resultref",
        "url",
        "provider",
    ):
        assert forbidden not in serialized


def test_macro_guide_requires_multiple_directions_without_fixed_sections() -> None:
    with pytest.raises(ValidationError, match="at least two"):
        AdvisorDraft(
            answer_mode=AdvisorAnswerMode.MACRO_GUIDE,
            main_answer="可以先从画质目标、测量方法和产品权衡建立问题地图。",
            judgement_summary="当前问题范围较宽。",
            confidence=ConfidenceLevel.LOW,
            confidence_note="尚未指定对象。",
            next_steps=["先看画质目标"],
        )
    draft = AdvisorDraft(
        answer_mode=AdvisorAnswerMode.MACRO_GUIDE,
        main_answer="可以先从画质目标、测量方法和产品权衡建立问题地图。",
        judgement_summary="当前问题范围较宽。",
        confidence=ConfidenceLevel.LOW,
        confidence_note="尚未指定对象。",
        next_steps=["深入画质目标", "深入测量与评分"],
    )
    assert not draft.main_answer.startswith("## 结论")


def test_model_draft_rejects_duplicate_conflict_ids_and_evidence_refs() -> None:
    conflict = AdvisorConflict(
        conflict_id="conflict:synthetic-1",
        evidence_refs=["evidence:synthetic-1", "evidence:synthetic-2"],
        judgement="保留两路合成证据。",
        rationale="当前存在合成口径差异。",
    )
    with pytest.raises(ValidationError, match="conflict ids"):
        AdvisorDraft(
            answer_mode=AdvisorAnswerMode.DEEP_ANALYSIS,
            main_answer="两路合成证据存在差异。",
            judgement_summary="保留冲突并继续核对。",
            confidence=ConfidenceLevel.MEDIUM,
            confidence_note="当前不确定性为中等。",
            conflicts=[conflict, conflict],
        )
    with pytest.raises(ValidationError, match="evidence references"):
        AdvisorConflict(
            conflict_id="conflict:synthetic-2",
            evidence_refs=["evidence:synthetic-1", "evidence:synthetic-1"],
            judgement="保留冲突。",
            rationale="引用不得重复。",
        )


def test_source_type_and_locator_kind_cannot_be_cross_wired() -> None:
    payload = _item(AdvisorySourceType.CONFIRMED_RESULT).model_dump(mode="json", by_alias=True)
    payload["locator"] = {
        "kind": "public_url",
        "value": "https://example.com/forged",
    }
    with pytest.raises(ValidationError, match="must match"):
        AdvisoryEvidenceItem.model_validate(payload)

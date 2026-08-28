"""Execute every synthetic TASK-011D acceptance case through the coordinator."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from contracts.intelligent_answering import (
    DEFAULT_SYNTHETIC_DATASET_ID,
    AdvisorySourceType,
    AdvisoryTurnKind,
    AnswerPreference,
    EvidenceClaim,
    IntelligentAnswerQuery,
    RetrievalStatus,
)
from imaging_domain.intelligent_answering import (
    AdvisorySecurityContext,
    EvidenceCandidate,
    FakeAdvisorModel,
    FakeExternalSearchGateway,
    FakeKnowledgeGateway,
    GatewayResult,
    InMemoryAdvisoryTurnStore,
    IntelligentAnswerCoordinator,
    build_external_search_request,
)

ROOT = Path(__file__).resolve().parents[2]
MATRIX_PATH = ROOT / "tests" / "fixtures" / "intelligent_answering" / "task011d-round1-cases.json"
MATRIX = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
CASES = MATRIX["cases"]
NOW = datetime(2026, 8, 14, tzinfo=UTC)
TENANT_ID = UUID("11111111-1111-4111-8111-111111111111")
USER_ID = UUID("22222222-2222-4222-8222-222222222222")
SCOPE_ID = UUID("33333333-3333-4333-8333-333333333333")
CONVERSATION_ID = UUID("44444444-4444-4444-8444-444444444444")


class _ConfirmedGateway:
    def __init__(self, result: GatewayResult) -> None:
        self.result = result

    async def retrieve(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        *,
        collection_ref: str | None = None,
        cursor: str | None = None,
    ) -> GatewayResult:
        del query, context, collection_ref, cursor
        return self.result


def _candidate(
    source: AdvisorySourceType,
    *,
    case_id: str,
    index: int,
    claim_value: str,
) -> EvidenceCandidate:
    is_knowledge = source is AdvisorySourceType.APPROVED_KNOWLEDGE
    locator = {
        AdvisorySourceType.CONFIRMED_RESULT: f"result:synthetic-{case_id}-{index}",
        AdvisorySourceType.APPROVED_KNOWLEDGE: f"provider-citation:{case_id}:{index}",
        AdvisorySourceType.PUBLIC_WEB: f"https://example.com/{case_id}/{index}",
    }[source]
    return EvidenceCandidate(
        source_type=source,
        source_ref=f"synthetic:{source.value}:{case_id}:{index}",
        title=f"Synthetic {source.value} evidence {index}",
        summary=f"Synthetic bounded evidence {index} for {case_id}.",
        locator_value=locator,
        retrieved_at=NOW,
        claims=(EvidenceClaim(key="ag23.synthetic.score", value=claim_value, unit="points"),),
        provider_dataset_id=DEFAULT_SYNTHETIC_DATASET_ID if is_knowledge else None,
        provider_document_id=f"document-{case_id}" if is_knowledge else None,
        provider_segment_id=f"segment-{index}" if is_knowledge else None,
    )


def _gateway_result(
    source: AdvisorySourceType,
    fixture: dict[str, Any],
    *,
    case_id: str,
) -> GatewayResult:
    key = {
        AdvisorySourceType.CONFIRMED_RESULT: "confirmedResult",
        AdvisorySourceType.APPROVED_KNOWLEDGE: "approvedKnowledge",
        AdvisorySourceType.PUBLIC_WEB: "publicWeb",
    }[source]
    source_fixture = fixture["sources"][key]
    status = RetrievalStatus(source_fixture["status"])
    count = int(source_fixture["itemCount"])
    candidates = tuple(
        _candidate(
            source,
            case_id=case_id,
            index=index,
            claim_value=source_fixture["claimValue"],
        )
        for index in range(1, count + 1)
    )
    return GatewayResult(
        status=status,
        candidates=candidates,
        total_count=len(candidates),
        snapshot_version=f"synthetic-{source.value}-{case_id}",
    )


def test_case_matrix_has_50_unique_behavioral_inputs_and_required_coverage() -> None:
    queries = [case["fixture"]["syntheticQuery"] for case in CASES]
    outbound_queries = [build_external_search_request(query).query for query in queries]
    assert len(queries) == len(set(queries)) == 50
    assert len(outbound_queries) == len(set(outbound_queries)) == 50
    assert all(query.startswith("合成验收 ") for query in queries)
    assert all("queryTemplate" not in case["fixture"] for case in CASES)
    assert all("variant" not in case["fixture"] for case in CASES)
    categories: dict[str, int] = {}
    for case in CASES:
        category = case["caseId"].removeprefix("task011d-").rsplit("-", 1)[0]
        categories[category] = categories.get(category, 0) + 1
    assert categories == {
        "professional": 10,
        "analysis": 10,
        "macro": 10,
        "multi_result": 5,
        "conflict": 5,
        "knowledge_zero_web": 5,
        "web_failure": 5,
    }


@pytest.mark.parametrize("case", CASES, ids=[case["caseId"] for case in CASES])
@pytest.mark.asyncio
async def test_synthetic_acceptance_case_executes_with_expected_result(
    case: dict[str, Any],
) -> None:
    fixture = case["fixture"]
    expected = case["expected"]
    canonical_fixture = json.dumps(
        fixture,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    assert hashlib.sha256(canonical_fixture).hexdigest() == case["fixtureSha256"]
    query = IntelligentAnswerQuery(
        turn_ref=f"turn:{case['caseId']}",
        conversation_id=str(CONVERSATION_ID),
        user_query=fixture["syntheticQuery"],
        subjects=["CN5C"],
        preference=AnswerPreference(fixture["preference"]),
        turn_kind=AdvisoryTurnKind(fixture["turnKind"]),
    )
    confirmed = _gateway_result(
        AdvisorySourceType.CONFIRMED_RESULT,
        fixture,
        case_id=case["caseId"],
    )
    knowledge = _gateway_result(
        AdvisorySourceType.APPROVED_KNOWLEDGE,
        fixture,
        case_id=case["caseId"],
    )
    web = _gateway_result(
        AdvisorySourceType.PUBLIC_WEB,
        fixture,
        case_id=case["caseId"],
    )
    model = FakeAdvisorModel(model_version="synthetic-advisor-v1")
    external_search = FakeExternalSearchGateway(web)
    coordinator = IntelligentAnswerCoordinator(
        confirmed_results=_ConfirmedGateway(confirmed),
        knowledge=FakeKnowledgeGateway(knowledge),
        external_search=external_search,
        model=model,
        turn_store=InMemoryAdvisoryTurnStore(),
        max_context_items=int(fixture["maxContextItems"]),
        max_context_utf8_bytes=12_000,
    )
    turn = await coordinator.answer(
        query,
        AdvisorySecurityContext(
            tenant_id=TENANT_ID,
            user_id=USER_ID,
            allowed_scope_ids=frozenset({SCOPE_ID}),
        ),
    )

    assert model.calls == 1
    assert model.last_input is not None
    assert model.last_input.user_query == fixture["syntheticQuery"]
    assert external_search.calls == 1
    assert len(external_search.requests) == 1
    assert (
        external_search.requests[0].query
        == build_external_search_request(fixture["syntheticQuery"]).query
    )
    assert turn.answer.answer_mode.value == expected["answerMode"]
    assert len(turn.answer.citations) == expected["citationCount"]
    citation_counts = {
        "confirmedResult": sum(
            citation.source_type is AdvisorySourceType.CONFIRMED_RESULT
            for citation in turn.answer.citations
        ),
        "approvedKnowledge": sum(
            citation.source_type is AdvisorySourceType.APPROVED_KNOWLEDGE
            for citation in turn.answer.citations
        ),
        "publicWeb": sum(
            citation.source_type is AdvisorySourceType.PUBLIC_WEB
            for citation in turn.answer.citations
        ),
    }
    assert citation_counts == expected["citationCountBySource"]
    assert expected["result"] == "answered"
    assert turn.answer.main_answer.strip()
    states = {state.source_type.value: state for state in turn.answer.source_states}
    assert set(states) == {"confirmed_result", "approved_knowledge", "public_web"}
    assert states["confirmed_result"].status.value == expected["sourceStatuses"]["confirmedResult"]
    assert (
        states["approved_knowledge"].status.value == expected["sourceStatuses"]["approvedKnowledge"]
    )
    assert states["public_web"].status.value == expected["sourceStatuses"]["publicWeb"]
    assert states["public_web"].attempted is expected["externalAttempted"]
    assert all(state.attempted for state in states.values())
    assert all(0 <= state.latency_ms <= expected["maxSourceLatencyMs"] for state in states.values())

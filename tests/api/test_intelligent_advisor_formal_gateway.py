"""Offline formal-gateway integration gates for TASK-011D Round 2."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx
import pytest

from contracts.intelligent_answering import (
    DEFAULT_SYNTHETIC_DATASET_ID,
    AdvisorAnswerMode,
    AdvisorDraft,
    AdvisorySourceType,
    AdvisoryTurnKind,
    AnswerPreference,
    ConfidenceLevel,
    IntelligentAnswerQuery,
    RetrievalStatus,
)
from imaging_domain.formal_service import FormalGatewayRequestContext
from imaging_domain.intelligent_advisor_formal import (
    IntelligentAdvisorFormalGateway,
    _answer_preference,
)
from imaging_domain.intelligent_answering import (
    AdvisorySecurityContext,
    EvidenceCandidate,
    ExternalSearchRequest,
    GatewayResult,
    InMemoryAdvisoryPreparationStore,
    InMemoryAdvisoryTurnStore,
    IntelligentAnswerCoordinator,
    ModelOutputRejected,
)
from imaging_domain.persistence import RepositoryError
from provider_adapters.intelligent_answering import (
    DifyAdvisorDraftClient,
    DifyAdvisorResponseMode,
)

NOW = datetime(2026, 8, 14, tzinfo=UTC)
TENANT_ID = UUID("11111111-1111-4111-8111-111111111111")
USER_ID = UUID("22222222-2222-4222-8222-222222222222")
SCOPE_ID = UUID("33333333-3333-4333-8333-333333333333")
CONVERSATION_ID = UUID("44444444-4444-4444-8444-444444444444")
ENDPOINT = "https://provider.example.test/v1/advisor"
TOKEN = "synthetic-token-0000000000000000"


def _candidate(source: AdvisorySourceType, suffix: str) -> EvidenceCandidate:
    locator = {
        AdvisorySourceType.CONFIRMED_RESULT: f"result:synthetic-{suffix}",
        AdvisorySourceType.APPROVED_KNOWLEDGE: f"segment:synthetic-{suffix}",
        AdvisorySourceType.PUBLIC_WEB: f"https://example.com/public/{suffix}",
    }[source]
    is_knowledge = source is AdvisorySourceType.APPROVED_KNOWLEDGE
    return EvidenceCandidate(
        source_type=source,
        source_ref=f"candidate:{source.value}:{suffix}",
        title=f"Synthetic {source.value} evidence",
        summary=f"Bounded synthetic summary for {source.value}.",
        locator_value=locator,
        retrieved_at=NOW,
        provider_dataset_id=DEFAULT_SYNTHETIC_DATASET_ID if is_knowledge else None,
        provider_document_id=f"document-{suffix}" if is_knowledge else None,
        provider_segment_id=f"segment-{suffix}" if is_knowledge else None,
    )


def _result(source: AdvisorySourceType) -> GatewayResult:
    return GatewayResult(
        status=RetrievalStatus.SUCCEEDED,
        candidates=(_candidate(source, source.value.replace("_", "-")),),
        total_count=1,
        snapshot_version=f"snapshot:{source.value}:v1",
    )


class _ConfirmedProbe:
    def __init__(self, *, delay: float = 0) -> None:
        self.result = _result(AdvisorySourceType.CONFIRMED_RESULT)
        self.delay = delay
        self.calls = 0
        self.completed = False
        self.cancelled = False
        self.queries: list[IntelligentAnswerQuery] = []
        self.contexts: list[AdvisorySecurityContext] = []

    async def retrieve(
        self,
        query: IntelligentAnswerQuery,
        context: AdvisorySecurityContext,
        *,
        collection_ref: str | None = None,
        cursor: str | None = None,
    ) -> GatewayResult:
        assert collection_ref is None
        assert cursor is None
        self.calls += 1
        self.queries.append(query)
        self.contexts.append(context)
        try:
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        self.completed = True
        return self.result


class _KnowledgeProbe:
    def __init__(self, *, delay: float = 0) -> None:
        self.result = _result(AdvisorySourceType.APPROVED_KNOWLEDGE)
        self.delay = delay
        self.calls = 0
        self.completed = False
        self.cancelled = False
        self.queries: list[IntelligentAnswerQuery] = []

    async def retrieve(self, query: IntelligentAnswerQuery) -> GatewayResult:
        self.calls += 1
        self.queries.append(query)
        try:
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        self.completed = True
        return self.result


class _ExternalProbe:
    def __init__(self, *, delay: float = 0) -> None:
        self.result = _result(AdvisorySourceType.PUBLIC_WEB)
        self.delay = delay
        self.calls = 0
        self.completed = False
        self.cancelled = False
        self.requests: list[ExternalSearchRequest] = []

    async def search(self, request: ExternalSearchRequest) -> GatewayResult:
        self.calls += 1
        self.requests.append(request)
        try:
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        self.completed = True
        return self.result


def _coordinator(
    confirmed: _ConfirmedProbe,
    knowledge: _KnowledgeProbe,
    external: _ExternalProbe,
    *,
    source_timeouts: dict[AdvisorySourceType, float] | None = None,
    turn_store: InMemoryAdvisoryTurnStore | None = None,
    preparation_store: InMemoryAdvisoryPreparationStore | None = None,
) -> IntelligentAnswerCoordinator:
    return IntelligentAnswerCoordinator(
        confirmed_results=confirmed,
        knowledge=knowledge,
        external_search=external,
        model=None,
        turn_store=turn_store or InMemoryAdvisoryTurnStore(),
        preparation_store=preparation_store,
        source_timeout_seconds=0.3,
        source_timeouts=source_timeouts,
        max_context_items=12,
        max_context_utf8_bytes=9_000,
    )


def _request_context(turn_ref: str) -> FormalGatewayRequestContext:
    return FormalGatewayRequestContext(
        trace_id=f"trace:{turn_ref}",
        turn_ref=turn_ref,
        provider_user="untrusted-provider-user-must-not-cross-boundary",
        provider_conversation_id="old-provider-conversation-must-not-be-reused",
        tenant_id=TENANT_ID,
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        allowed_scope_ids=frozenset({SCOPE_ID}),
    )


def _query(turn_ref: str) -> IntelligentAnswerQuery:
    return IntelligentAnswerQuery(
        turn_ref=turn_ref,
        conversation_id=str(CONVERSATION_ID),
        user_query="Compare synthetic camera evidence",
        subjects=[],
        preference=AnswerPreference.AUTO,
        turn_kind=AdvisoryTurnKind.KNOWLEDGE,
    )


def _security_context() -> AdvisorySecurityContext:
    return AdvisorySecurityContext(
        tenant_id=TENANT_ID,
        user_id=USER_ID,
        allowed_scope_ids=frozenset({SCOPE_ID}),
    )


def _blocking_response(cited_evidence_refs: list[str], sequence: int) -> httpx.Response:
    draft = AdvisorDraft(
        answer_mode=AdvisorAnswerMode.PROFESSIONAL_DIRECT,
        main_answer=f"Synthetic direct answer {sequence}.",
        judgement_summary="Synthetic evidence was compared by source.",
        confidence=ConfidenceLevel.HIGH,
        confidence_note="Current-turn synthetic evidence is available.",
        cited_evidence_refs=cited_evidence_refs,
        conflicts=[],
        next_steps=["Validate with another synthetic fixture."],
    )
    return httpx.Response(
        200,
        json={
            "event": "message",
            "task_id": f"synthetic-task-{sequence}",
            "message_id": f"synthetic-message-{sequence}",
            "conversation_id": f"synthetic-conversation-{sequence}",
            "answer": draft.model_dump_json(by_alias=True),
            "metadata": {"retriever_resources": []},
            "mode": "advanced-chat",
            "created_at": sequence,
        },
    )


def _model_input_from_request(request: httpx.Request) -> tuple[dict[str, Any], dict[str, Any]]:
    outer = json.loads(request.content)
    model_input = json.loads(outer["inputs"]["advisor_model_input_json"])
    return outer, model_input


def _gateway(
    coordinator: IntelligentAnswerCoordinator,
    client: httpx.AsyncClient,
) -> IntelligentAdvisorFormalGateway:
    return IntelligentAdvisorFormalGateway(
        coordinator=coordinator,
        draft_client=DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.BLOCKING,
            client=client,
        ),
        model_version="synthetic-advisor-model-v1",
    )


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("直接回答：合成问题", AnswerPreference.DIRECT),
        ("请直接回答: 合成问题", AnswerPreference.DIRECT),
        ("详细分析：合成问题", AnswerPreference.DETAILED),
        ("请 详细分析 : 合成问题", AnswerPreference.DETAILED),
        ("帮我梳理：合成问题", AnswerPreference.GUIDE),
        ("请帮我梳理: 合成问题", AnswerPreference.GUIDE),
        ("给领导看的版本：合成问题", AnswerPreference.EXECUTIVE),
        ("请给领导看的版本: 合成问题", AnswerPreference.EXECUTIVE),
        ("领导版本: 合成问题", AnswerPreference.EXECUTIVE),
        ("请领导版本：合成问题", AnswerPreference.EXECUTIVE),
        ("关于请直接回答：合成问题", AnswerPreference.AUTO),
        ("Compare synthetic evidence", AnswerPreference.AUTO),
    ],
)
def test_formal_gateway_parses_shared_optional_polite_preference_prefix(
    question: str,
    expected: AnswerPreference,
) -> None:
    assert _answer_preference(question) is expected


@pytest.mark.asyncio
async def test_gateway_binds_trusted_context_and_rebuilds_one_shot_projection() -> None:
    confirmed = _ConfirmedProbe()
    knowledge = _KnowledgeProbe()
    external = _ExternalProbe()
    captured: list[tuple[dict[str, Any], dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        outer, model_input = _model_input_from_request(request)
        captured.append((outer, model_input))
        evidence_ids = [item["evidenceId"] for item in model_input["evidenceItems"]]
        return _blocking_response(evidence_ids, len(captured))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gateway = _gateway(
            _coordinator(confirmed, knowledge, external),
            client,
        )
        output = await gateway.generate(
            question="Compare CN5C synthetic camera evidence",
            page_context=None,
            request_context=_request_context("turn:synthetic:formal-gateway"),
        )

    assert gateway.formal_orchestration is True
    assert gateway.reuse_provider_conversation is False
    assert confirmed.calls == knowledge.calls == external.calls == 1
    assert confirmed.queries[0].turn_ref == "turn:synthetic:formal-gateway"
    assert confirmed.queries[0].conversation_id == str(CONVERSATION_ID)
    assert confirmed.queries[0].user_query == "Compare CN5C synthetic camera evidence"
    assert confirmed.queries[0].subjects == ["CN5C"]
    assert confirmed.contexts == [_security_context()]
    assert knowledge.queries == confirmed.queries
    assert external.requests[0].query == "Compare CN5C synthetic camera evidence"

    outer, model_input = captured[0]
    assert "conversation_id" not in outer
    assert outer["user"] == "task011d-advisor"
    serialized_input = json.dumps(model_input, sort_keys=True)
    assert all(
        forbidden not in serialized_input
        for forbidden in (
            '"locator"',
            '"sourceRef"',
            '"fingerprint"',
            '"cursor"',
            '"collectionRef"',
            '"resultRef"',
            '"url"',
            '"providerDatasetId"',
        )
    )
    assert output.advisor_projection is not None
    assert output.markdown == output.advisor_projection.main_answer
    assert len(output.advisor_projection.citations) == 3
    assert output.advisor_projection.result_refs == ["result:synthetic-confirmed-result"]
    assert output.advisor_projection.external_links == ["https://example.com/public/public-web"]
    assert output.provider_trace is not None
    assert output.provider_trace.message_id == "synthetic-message-1"


@pytest.mark.asyncio
async def test_repeated_prepare_reuses_snapshot_without_repeating_web() -> None:
    confirmed = _ConfirmedProbe()
    knowledge = _KnowledgeProbe()
    external = _ExternalProbe()
    coordinator = _coordinator(confirmed, knowledge, external)
    query = _query("turn:synthetic:repeat-prepare")

    first = await coordinator.prepare(query, _security_context())
    second = await coordinator.prepare(query, _security_context())

    assert first == second
    assert first.completed_turn is None
    assert confirmed.calls == knowledge.calls == external.calls == 1
    assert len(external.requests) == 1


@pytest.mark.asyncio
async def test_shared_application_stores_reuse_preparation_across_coordinators() -> None:
    turn_store = InMemoryAdvisoryTurnStore()
    preparation_store = InMemoryAdvisoryPreparationStore()
    first_sources = (_ConfirmedProbe(), _KnowledgeProbe(), _ExternalProbe())
    second_sources = (_ConfirmedProbe(), _KnowledgeProbe(), _ExternalProbe())
    first = _coordinator(
        *first_sources,
        turn_store=turn_store,
        preparation_store=preparation_store,
    )
    second = _coordinator(
        *second_sources,
        turn_store=turn_store,
        preparation_store=preparation_store,
    )
    query = _query("turn:synthetic:shared-application-store")

    prepared = await first.prepare(query, _security_context())
    reused = await second.prepare(query, _security_context())

    assert reused == prepared
    assert [source.calls for source in first_sources] == [1, 1, 1]
    assert [source.calls for source in second_sources] == [0, 0, 0]


@pytest.mark.asyncio
async def test_gateway_rejects_missing_formal_context_before_any_source_or_http() -> None:
    confirmed = _ConfirmedProbe()
    knowledge = _KnowledgeProbe()
    external = _ExternalProbe()
    http_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gateway = _gateway(_coordinator(confirmed, knowledge, external), client)
        with pytest.raises(RepositoryError) as raised:
            await gateway.generate(
                question="Compare synthetic camera evidence",
                page_context=None,
                request_context=None,
            )

    assert raised.value.code == "ADVISOR_FORMAL_CONTEXT_REQUIRED"
    assert confirmed.calls == knowledge.calls == external.calls == http_calls == 0


@pytest.mark.asyncio
async def test_gateway_rejects_unknown_evidence_id_from_dify() -> None:
    confirmed = _ConfirmedProbe()
    knowledge = _KnowledgeProbe()
    external = _ExternalProbe()

    def handler(request: httpx.Request) -> httpx.Response:
        _model_input_from_request(request)
        return _blocking_response(["evidence:unknown-current-turn"], 1)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gateway = _gateway(_coordinator(confirmed, knowledge, external), client)
        with pytest.raises(ModelOutputRejected):
            await gateway.generate(
                question="Compare synthetic camera evidence",
                page_context=None,
                request_context=_request_context("turn:synthetic:unknown-evidence"),
            )


@pytest.mark.asyncio
async def test_gateway_rejects_evidence_id_signed_for_another_turn() -> None:
    confirmed = _ConfirmedProbe()
    knowledge = _KnowledgeProbe()
    external = _ExternalProbe()
    first_turn_ids: list[str] = []
    provider_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal provider_calls
        provider_calls += 1
        _, model_input = _model_input_from_request(request)
        current_ids = [item["evidenceId"] for item in model_input["evidenceItems"]]
        if not first_turn_ids:
            first_turn_ids.extend(current_ids)
            cited_ids = current_ids
        else:
            assert set(current_ids).isdisjoint(first_turn_ids)
            cited_ids = first_turn_ids
        return _blocking_response(cited_ids, provider_calls)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gateway = _gateway(_coordinator(confirmed, knowledge, external), client)
        await gateway.generate(
            question="Compare synthetic camera evidence",
            page_context=None,
            request_context=_request_context("turn:synthetic:signed-first"),
        )
        with pytest.raises(ModelOutputRejected):
            await gateway.generate(
                question="Compare synthetic camera evidence",
                page_context=None,
                request_context=_request_context("turn:synthetic:signed-second"),
            )

    assert provider_calls == 2


@pytest.mark.asyncio
async def test_one_source_timeout_does_not_cancel_sibling_sources() -> None:
    confirmed = _ConfirmedProbe(delay=0.08)
    knowledge = _KnowledgeProbe(delay=0.04)
    external = _ExternalProbe(delay=0.04)
    timeouts = {
        AdvisorySourceType.CONFIRMED_RESULT: 0.02,
        AdvisorySourceType.APPROVED_KNOWLEDGE: 0.15,
        AdvisorySourceType.PUBLIC_WEB: 0.15,
    }
    captured_input: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        _, model_input = _model_input_from_request(request)
        captured_input.update(model_input)
        evidence_ids = [item["evidenceId"] for item in model_input["evidenceItems"]]
        return _blocking_response(evidence_ids, 1)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gateway = _gateway(
            _coordinator(
                confirmed,
                knowledge,
                external,
                source_timeouts=timeouts,
            ),
            client,
        )
        output = await gateway.generate(
            question="Compare synthetic camera evidence",
            page_context=None,
            request_context=_request_context("turn:synthetic:source-timeout"),
        )

    assert confirmed.calls == knowledge.calls == external.calls == 1
    assert confirmed.cancelled is True
    assert confirmed.completed is False
    assert knowledge.completed is external.completed is True
    assert knowledge.cancelled is external.cancelled is False
    assert [state["status"] for state in captured_input["sourceStates"]] == [
        RetrievalStatus.TIMED_OUT.value,
        RetrievalStatus.SUCCEEDED.value,
        RetrievalStatus.SUCCEEDED.value,
    ]
    assert output.advisor_projection is not None
    assert [state.status for state in output.advisor_projection.source_states] == [
        RetrievalStatus.TIMED_OUT,
        RetrievalStatus.SUCCEEDED,
        RetrievalStatus.SUCCEEDED,
    ]
    assert len(output.limitations) == 1

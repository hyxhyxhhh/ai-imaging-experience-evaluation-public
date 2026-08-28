from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from contracts.intelligent_answering import (
    AdvisorDraft,
    AdvisorModelEvidence,
    AdvisorModelInput,
    AdvisorModelSourceState,
    AdvisorySourceType,
    AdvisoryTurnKind,
    AnswerPreference,
    ConfidenceLevel,
    IntelligentAnswerQuery,
    RetrievalStatus,
)
from imaging_domain.formal_failure import is_fixed_formal_error_code
from imaging_domain.intelligent_answering import build_external_search_request
from provider_adapters.intelligent_answering import (
    ControlledKnowledgeHttpGateway,
    ControlledPublicSearchHttpGateway,
    DifyAdvisorDraftClient,
    DifyAdvisorResponseMode,
    IntelligentAnswerProviderError,
    ProviderHttpLimits,
)

ENDPOINT = "https://provider.example.test/v1/execute"
TOKEN = "synthetic-token-0000000000000000"
DATASET_ID = "synthetic-approved-dataset"
NOW = datetime(2026, 8, 14, tzinfo=UTC)


class _DripStream(httpx.AsyncByteStream):
    async def __aiter__(self):  # type: ignore[no-untyped-def]
        yield b": keepalive\n\n"
        await asyncio.sleep(0.05)
        yield _sse(
            _workflow_event(json.dumps(_draft_payload())),
            _message_end(),
        )


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), float("-inf")])
def test_provider_limits_reject_non_finite_timeout(timeout: float) -> None:
    with pytest.raises(ValueError, match="provider timeout"):
        ProviderHttpLimits(timeout_seconds=timeout)


def _knowledge_response(**updates: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schemaVersion": "controlled-approved-knowledge-response.v1",
        "querySha256": hashlib.sha256("CN5C 基础档位是什么?".encode()).hexdigest(),
        "datasetId": DATASET_ID,
        "snapshotVersion": "knowledge-snapshot-v1",
        "totalCount": 1,
        "items": [
            {
                "documentId": "document-1",
                "segmentId": "segment-1",
                "title": "合成正式知识",
                "content": "这是有界的合成知识片段。",
                "retrievedAt": NOW.isoformat(),
                "claims": [],
            }
        ],
    }
    payload.update(updates)
    return payload


def _public_response(query_hash: str, **updates: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schemaVersion": "controlled-public-search-response.v1",
        "querySha256": query_hash,
        "snapshotVersion": "public-snapshot-v1",
        "totalCount": 1,
        "items": [
            {
                "title": "合成公开资料",
                "summary": "这是有界的合成公开摘要。",
                "url": "https://public.example.test/reference",
                "retrievedAt": NOW.isoformat(),
                "claims": [],
            }
        ],
    }
    payload.update(updates)
    return payload


def _model_input(*, summary: str = "当前有一条合成证据。") -> AdvisorModelInput:
    return AdvisorModelInput(
        user_query="CN5C 基础档位是什么？",
        preference=AnswerPreference.DIRECT,
        turn_kind=AdvisoryTurnKind.KNOWLEDGE,
        evidence_items=[
            AdvisorModelEvidence(
                evidence_id="evidence:synthetic-current-turn",
                source_type=AdvisorySourceType.CONFIRMED_RESULT,
                title="合成确定结果",
                summary=summary,
                claims=[],
            )
        ],
        source_states=[
            AdvisorModelSourceState(
                source_type=source,
                status=(
                    RetrievalStatus.SUCCEEDED
                    if source is AdvisorySourceType.CONFIRMED_RESULT
                    else RetrievalStatus.EMPTY
                ),
                match_count=(1 if source is AdvisorySourceType.CONFIRMED_RESULT else 0),
                truncated=False,
            )
            for source in (
                AdvisorySourceType.CONFIRMED_RESULT,
                AdvisorySourceType.APPROVED_KNOWLEDGE,
                AdvisorySourceType.PUBLIC_WEB,
            )
        ],
        conflict_total_count=0,
        conflict_included_count=0,
        conflict_omitted_count=0,
        conflict_truncated=False,
        conflict_truncation_reason=None,
        conflicts=[],
    )


def _knowledge_query(text: str = "CN5C 基础档位是什么?") -> IntelligentAnswerQuery:
    return IntelligentAnswerQuery(
        turn_ref="turn:synthetic-provider-test",
        conversation_id="00000000-0000-4000-8000-000000000001",
        user_query=text,
        subjects=["CN5C"],
        preference=AnswerPreference.DIRECT,
        turn_kind=AdvisoryTurnKind.KNOWLEDGE,
    )


def _draft_payload(**updates: object) -> dict[str, object]:
    payload: dict[str, object] = AdvisorDraft(
        answer_mode="professional_direct",
        main_answer="直接回答：当前合成结果支持该结论。",
        judgement_summary="采用当前可见的合成证据。",
        confidence=ConfidenceLevel.HIGH,
        confidence_note="存在合成确定结果。",
        cited_evidence_refs=["evidence:synthetic-current-turn"],
        conflicts=[],
        next_steps=[],
    ).model_dump(mode="json", by_alias=True)
    payload.update(updates)
    return payload


def _sse(*events: dict[str, object]) -> bytes:
    return "".join(
        f"data: {json.dumps(event, ensure_ascii=False, separators=(',', ':'))}\n\n"
        for event in events
    ).encode()


def _workflow_event(
    answer: object,
    *,
    task_id: str = "task-1",
    status: str = "succeeded",
    error: object = None,
    workflow_run_id: str = "workflow-run-1",
    workflow_id: str = "workflow-1",
) -> dict[str, object]:
    return {
        "event": "workflow_finished",
        "task_id": task_id,
        "workflow_run_id": workflow_run_id,
        "data": {
            "id": workflow_run_id,
            "workflow_id": workflow_id,
            "status": status,
            "outputs": {"answer": answer},
            "error": error,
        },
    }


def _message_end(*, task_id: str = "task-1") -> dict[str, object]:
    return {
        "event": "message_end",
        "task_id": task_id,
        "message_id": "message-1",
        "conversation_id": "conversation-1",
        "metadata": {"retriever_resources": []},
    }


@pytest.mark.asyncio
async def test_controlled_knowledge_gateway_uses_strict_wire_contract() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, json=_knowledge_response())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await ControlledKnowledgeHttpGateway(
            endpoint=ENDPOINT,
            api_token=TOKEN,
            dataset_id=DATASET_ID,
            client=client,
        ).retrieve(_knowledge_query("CN5C   基础档位是什么?"))

    assert set(captured) == {
        "schemaVersion",
        "query",
        "querySha256",
        "datasetId",
        "maxResults",
        "language",
    }
    assert captured["query"] == "CN5C 基础档位是什么?"
    assert captured["datasetId"] == DATASET_ID
    assert result.status is RetrievalStatus.SUCCEEDED
    assert result.total_count == 1
    assert result.candidates[0].provider_dataset_id == DATASET_ID
    assert result.candidates[0].provider_document_id == "document-1"
    assert result.candidates[0].provider_segment_id == "segment-1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected_code"),
    [
        (
            httpx.Response(503, json={}),
            "CONTROLLED_KNOWLEDGE_HTTP_ERROR",
        ),
        (
            httpx.Response(
                200,
                content=b"{}",
                headers={"content-type": "text/plain"},
            ),
            "CONTROLLED_KNOWLEDGE_CONTENT_TYPE_INVALID",
        ),
        (
            httpx.Response(
                200,
                content=gzip.compress(b"{}"),
                headers={
                    "content-type": "application/json",
                    "content-encoding": "gzip",
                },
            ),
            "CONTROLLED_KNOWLEDGE_CONTENT_ENCODING_UNSUPPORTED",
        ),
        (
            httpx.Response(200, json={**_knowledge_response(), "unexpected": True}),
            "CONTROLLED_KNOWLEDGE_RESPONSE_INVALID",
        ),
        (
            httpx.Response(200, json=_knowledge_response(totalCount=2)),
            "CONTROLLED_KNOWLEDGE_RESPONSE_INVALID",
        ),
        (
            httpx.Response(
                200,
                json=_knowledge_response(datasetId="other-dataset"),
            ),
            "CONTROLLED_KNOWLEDGE_BINDING_INVALID",
        ),
    ],
)
async def test_controlled_knowledge_gateway_fails_closed(
    response: httpx.Response,
    expected_code: str,
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response)) as client:
        gateway = ControlledKnowledgeHttpGateway(
            endpoint=ENDPOINT,
            api_token=TOKEN,
            dataset_id=DATASET_ID,
            client=client,
        )
        with pytest.raises(IntelligentAnswerProviderError) as raised:
            await gateway.retrieve(_knowledge_query())
    assert raised.value.code == expected_code
    assert raised.value.details == {}


@pytest.mark.asyncio
async def test_controlled_public_search_sends_only_sanitized_request_fields() -> None:
    request_contract = build_external_search_request(" 请直接回答：CN5C 影像体验怎么改进？ ")
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json=_public_response(request_contract.query_sha256))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await ControlledPublicSearchHttpGateway(
            endpoint=ENDPOINT,
            api_token=TOKEN,
            client=client,
        ).search(request_contract)

    assert set(captured) == {
        "schemaVersion",
        "query",
        "querySha256",
        "maxResults",
        "language",
    }
    serialized = json.dumps(captured)
    assert all(
        marker not in serialized
        for marker in ("tenant", "conversation", "turnRef", "resultRef", "userId")
    )
    assert result.status is RetrievalStatus.SUCCEEDED
    assert result.candidates[0].locator_value == "https://public.example.test/reference"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload_update", "expected_code"),
    [
        ({"querySha256": "0" * 64}, "CONTROLLED_PUBLIC_SEARCH_BINDING_INVALID"),
        ({"totalCount": 2}, "CONTROLLED_PUBLIC_SEARCH_RESPONSE_INVALID"),
        (
            {
                "items": [
                    {
                        "title": "合成公开资料",
                        "summary": "摘要",
                        "url": "http://127.0.0.1/private",
                        "retrievedAt": NOW.isoformat(),
                        "claims": [],
                    }
                ]
            },
            "CONTROLLED_PUBLIC_SEARCH_RESPONSE_INVALID",
        ),
        ({"unexpected": True}, "CONTROLLED_PUBLIC_SEARCH_RESPONSE_INVALID"),
    ],
)
async def test_controlled_public_search_rejects_unbound_or_unsafe_response(
    payload_update: dict[str, object],
    expected_code: str,
) -> None:
    request_contract = build_external_search_request("CN5C 影像体验怎么改进？")
    response = _public_response(request_contract.query_sha256, **payload_update)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=response))
    ) as client:
        gateway = ControlledPublicSearchHttpGateway(
            endpoint=ENDPOINT,
            api_token=TOKEN,
            client=client,
        )
        with pytest.raises(IntelligentAnswerProviderError) as raised:
            await gateway.search(request_contract)
    assert raised.value.code == expected_code


@pytest.mark.asyncio
async def test_provider_network_error_is_fixed_and_redacted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret host detail", request=request)

    request_contract = build_external_search_request("CN5C 影像体验怎么改进？")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gateway = ControlledPublicSearchHttpGateway(
            endpoint=ENDPOINT,
            api_token=TOKEN,
            client=client,
        )
        with pytest.raises(IntelligentAnswerProviderError) as raised:
            await gateway.search(request_contract)
    assert raised.value.code == "CONTROLLED_PUBLIC_SEARCH_NETWORK_ERROR"
    assert "secret host" not in str(raised.value)
    assert raised.value.details == {}


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://provider.example.test/v1/search",
        "https://localhost/v1/search",
        "https://127.0.0.1/v1/search",
        "https://provider.example.test/v1/search?token=secret",
        "https://user:password@provider.example.test/v1/search",
    ],
)
def test_provider_endpoints_require_credential_free_public_https(endpoint: str) -> None:
    with pytest.raises(ValueError):
        ControlledPublicSearchHttpGateway(endpoint=endpoint, api_token=TOKEN)


@pytest.mark.asyncio
async def test_dify_streaming_sends_locator_free_canonical_input_once() -> None:
    calls = 0
    captured: dict[str, Any] = {}
    draft_json = json.dumps(_draft_payload(), ensure_ascii=False, separators=(",", ":"))

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            content=_sse(_workflow_event(draft_json), _message_end()),
            headers={"content-type": "text/event-stream"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.STREAMING,
            client=client,
        ).generate(_model_input())

    assert calls == 1
    assert set(captured) == {
        "inputs",
        "query",
        "response_mode",
        "user",
        "auto_generate_name",
    }
    assert "conversation_id" not in captured
    assert captured["response_mode"] == "streaming"
    assert set(captured["inputs"]) == {"advisor_model_input_json"}
    model_payload = json.loads(captured["inputs"]["advisor_model_input_json"])
    serialized = json.dumps(model_payload)
    assert all(
        forbidden not in serialized
        for forbidden in (
            '"locator"',
            '"sourceRef"',
            '"fingerprint"',
            '"cursor"',
            '"collectionRef"',
            '"resultRef"',
            '"url"',
        )
    )
    assert result.task_id == "task-1"
    assert result.message_id == "message-1"
    assert result.conversation_id == "conversation-1"
    assert result.draft.main_answer.startswith("直接回答")


@pytest.mark.asyncio
async def test_dify_blocking_uses_same_strict_draft_contract_once() -> None:
    calls = 0
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "event": "message",
                "task_id": "task-2",
                "message_id": "message-2",
                "conversation_id": "conversation-2",
                "answer": json.dumps(_draft_payload(), ensure_ascii=False),
                "metadata": {"retriever_resources": []},
                "mode": "advanced-chat",
                "created_at": 1,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.BLOCKING,
            client=client,
        ).generate(_model_input())

    assert calls == 1
    assert captured["response_mode"] == "blocking"
    assert "conversation_id" not in captured
    assert result.task_id == "task-2"
    assert result.draft.schema_version == "advisor-draft.v1"


def _stream_response(*events: dict[str, object]) -> httpx.Response:
    return httpx.Response(
        200,
        content=_sse(*events),
        headers={"content-type": "text/event-stream"},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("events", "expected_code"),
    [
        (
            [
                {"event": "unknown", "task_id": "task-1"},
                _workflow_event(json.dumps(_draft_payload())),
                _message_end(),
            ],
            "DIFY_ADVISOR_STREAM_UNKNOWN_EVENT",
        ),
        (
            [
                _workflow_event(json.dumps(_draft_payload())),
                _workflow_event(json.dumps(_draft_payload())),
                _message_end(),
            ],
            "DIFY_ADVISOR_STREAM_DUPLICATE",
        ),
        (
            [_workflow_event(json.dumps(_draft_payload()))],
            "DIFY_ADVISOR_STREAM_INCOMPLETE",
        ),
        (
            [{"event": "error", "task_id": "task-1", "message": "private"}],
            "DIFY_ADVISOR_STREAM_ERROR",
        ),
        (
            [{"event": "agent_thought", "task_id": "task-1", "thought": "private"}],
            "DIFY_ADVISOR_PRIVATE_REASONING_REJECTED",
        ),
        (
            [
                {
                    "event": "workflow_finished",
                    "task_id": "task-1",
                    "data": {
                        "id": "workflow-run-1",
                        "workflow_id": "workflow-1",
                        "status": "succeeded",
                        "outputs": {
                            "answer": json.dumps(_draft_payload()),
                            "unexpected": "value",
                        },
                        "error": None,
                    },
                },
                _message_end(),
            ],
            "DIFY_ADVISOR_OUTPUT_INVALID",
        ),
        (
            [
                _workflow_event(json.dumps(_draft_payload(unexpected="value"))),
                _message_end(),
            ],
            "DIFY_ADVISOR_OUTPUT_INVALID",
        ),
        (
            [
                _workflow_event(
                    json.dumps(_draft_payload(mainAnswer="<think>private</think>answer"))
                ),
                _message_end(),
            ],
            "DIFY_ADVISOR_PRIVATE_REASONING_REJECTED",
        ),
        (
            [
                _workflow_event(json.dumps(_draft_payload()), task_id="task-1"),
                _message_end(task_id="task-2"),
            ],
            "DIFY_ADVISOR_TRACE_MISMATCH",
        ),
        (
            [
                {
                    "event": "agent_message",
                    "task_id": "task-1",
                    "message_id": "message-1",
                    "conversation_id": "conversation-1",
                    "answer": "Synthetic public partial answer.",
                },
                _workflow_event(json.dumps(_draft_payload())),
                {
                    "event": "message_end",
                    "task_id": "task-1",
                    "conversation_id": "conversation-1",
                    "metadata": {"retriever_resources": []},
                },
            ],
            "DIFY_ADVISOR_TRACE_INVALID",
        ),
        (
            [
                _workflow_event(
                    json.dumps(_draft_payload()),
                    status="failed",
                    error="synthetic failure",
                ),
                _message_end(),
            ],
            "DIFY_ADVISOR_STREAM_ERROR",
        ),
        (
            [
                _workflow_event(
                    json.dumps(_draft_payload()),
                    status="stopped",
                ),
                _message_end(),
            ],
            "DIFY_ADVISOR_STREAM_ERROR",
        ),
        (
            [
                _workflow_event(
                    json.dumps(_draft_payload()),
                    error="synthetic error despite output",
                ),
                _message_end(),
            ],
            "DIFY_ADVISOR_STREAM_ERROR",
        ),
        (
            [
                {
                    "event": "workflow_finished",
                    "task_id": "task-1",
                    "workflow_run_id": "workflow-run-1",
                    "data": {
                        "id": "workflow-run-1",
                        "workflow_id": "workflow-1",
                        "outputs": {"answer": json.dumps(_draft_payload())},
                        "error": None,
                    },
                },
                _message_end(),
            ],
            "DIFY_ADVISOR_STREAM_INVALID",
        ),
        (
            [
                _workflow_event(
                    json.dumps(_draft_payload()),
                    error={"untrusted": "shape"},
                ),
                _message_end(),
            ],
            "DIFY_ADVISOR_STREAM_ERROR",
        ),
        (
            [
                _workflow_event(json.dumps(_draft_payload())),
                {
                    "event": "message_replace",
                    "task_id": "task-1",
                    "message_id": "message-1",
                    "conversation_id": "conversation-1",
                    "answer": json.dumps(_draft_payload()),
                },
                _message_end(),
            ],
            "DIFY_ADVISOR_STREAM_ERROR",
        ),
        (
            [
                {
                    **_workflow_event(json.dumps(_draft_payload())),
                    "conversation_id": "conversation-other",
                },
                _message_end(),
            ],
            "DIFY_ADVISOR_TRACE_MISMATCH",
        ),
        (
            [
                {
                    **_workflow_event(json.dumps(_draft_payload())),
                    "message_id": "message-other",
                },
                _message_end(),
            ],
            "DIFY_ADVISOR_TRACE_MISMATCH",
        ),
        (
            [
                {
                    "event": "agent_message",
                    "task_id": "task-1",
                    "message_id": "message-passive-other",
                    "conversation_id": "conversation-1",
                    "answer": "Synthetic public partial answer.",
                },
                _workflow_event(json.dumps(_draft_payload())),
                _message_end(),
            ],
            "DIFY_ADVISOR_TRACE_MISMATCH",
        ),
        (
            [
                {
                    "event": "agent_message",
                    "task_id": "task-1",
                    "message_id": "message-1",
                    "conversation_id": "conversation-passive-other",
                    "answer": "Synthetic public partial answer.",
                },
                _workflow_event(json.dumps(_draft_payload())),
                _message_end(),
            ],
            "DIFY_ADVISOR_TRACE_MISMATCH",
        ),
        (
            [
                {
                    "event": "workflow_started",
                    "task_id": "task-1",
                    "workflow_run_id": "workflow-run-other",
                    "data": {
                        "id": "workflow-run-other",
                        "workflow_id": "workflow-1",
                    },
                },
                _workflow_event(json.dumps(_draft_payload())),
                _message_end(),
            ],
            "DIFY_ADVISOR_TRACE_MISMATCH",
        ),
        (
            [
                {
                    "event": "workflow_started",
                    "task_id": "task-1",
                    "workflow_run_id": "workflow-run-1",
                    "data": {
                        "id": "workflow-run-1",
                        "workflow_id": "workflow-other",
                    },
                },
                _workflow_event(json.dumps(_draft_payload())),
                _message_end(),
            ],
            "DIFY_ADVISOR_TRACE_MISMATCH",
        ),
    ],
)
async def test_dify_streaming_fails_closed_without_retry(
    events: list[dict[str, object]],
    expected_code: str,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _stream_response(*events)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.STREAMING,
            client=client,
        )
        with pytest.raises(IntelligentAnswerProviderError) as raised:
            await provider.generate(_model_input())
    assert calls == 1
    assert raised.value.code == expected_code
    assert raised.value.details == {}


@pytest.mark.asyncio
async def test_dify_streaming_accepts_bound_real_event_shape() -> None:
    answer = json.dumps(_draft_payload(), ensure_ascii=False, separators=(",", ":"))
    events: list[dict[str, object]] = [
        {
            "event": "workflow_started",
            "task_id": "task-real-shape",
            "workflow_run_id": "workflow-run-real-shape",
            "data": {
                "id": "workflow-run-real-shape",
                "workflow_id": "workflow-real-shape",
                "sequence_number": 1,
                "created_at": 1,
            },
        },
        {
            "event": "node_started",
            "task_id": "task-real-shape",
            "workflow_run_id": "workflow-run-real-shape",
            "data": {
                "id": "node-execution-1",
                "workflow_run_id": "workflow-run-real-shape",
                "workflow_id": "workflow-real-shape",
                "node_id": "node-1",
            },
        },
        {
            "event": "agent_message",
            "task_id": "task-real-shape",
            "workflow_run_id": "workflow-run-real-shape",
            "message_id": "message-real-shape",
            "conversation_id": "conversation-real-shape",
            "answer": "Synthetic public partial answer.",
            "created_at": 1,
        },
        {
            "event": "node_finished",
            "task_id": "task-real-shape",
            "workflow_run_id": "workflow-run-real-shape",
            "data": {
                "id": "node-execution-1",
                "workflow_run_id": "workflow-run-real-shape",
                "workflow_id": "workflow-real-shape",
                "node_id": "node-1",
                "status": "succeeded",
            },
        },
        {
            "event": "workflow_finished",
            "task_id": "task-real-shape",
            "workflow_run_id": "workflow-run-real-shape",
            "message_id": "message-real-shape",
            "conversation_id": "conversation-real-shape",
            "data": {
                "id": "workflow-run-real-shape",
                "workflow_id": "workflow-real-shape",
                "status": "succeeded",
                "outputs": {"answer": answer},
                "error": None,
                "elapsed_time": 0.1,
                "total_tokens": 20,
                "total_steps": 2,
                "created_at": 1,
                "finished_at": 2,
            },
        },
        {
            "event": "message_end",
            "task_id": "task-real-shape",
            "workflow_run_id": "workflow-run-real-shape",
            "message_id": "message-real-shape",
            "conversation_id": "conversation-real-shape",
            "metadata": {"retriever_resources": []},
        },
    ]

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: _stream_response(*events))
    ) as client:
        result = await DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.STREAMING,
            client=client,
        ).generate(_model_input())

    assert result.task_id == "task-real-shape"
    assert result.message_id == "message-real-shape"
    assert result.conversation_id == "conversation-real-shape"
    assert result.draft.schema_version == "advisor-draft.v1"


@pytest.mark.asyncio
@pytest.mark.parametrize("error_shape", ["missing", "empty_string"])
@pytest.mark.parametrize("message_id_shape", ["id_only", "matching_aliases"])
async def test_dify_streaming_accepts_official_optional_error_and_message_id_aliases(
    error_shape: str,
    message_id_shape: str,
) -> None:
    workflow_finished = _workflow_event(json.dumps(_draft_payload()))
    data = workflow_finished["data"]
    assert isinstance(data, dict)
    if error_shape == "missing":
        data.pop("error")
    else:
        data["error"] = ""
    message_end = _message_end()
    if message_id_shape == "id_only":
        message_end["id"] = message_end.pop("message_id")
    else:
        message_end["id"] = message_end["message_id"]

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: _stream_response(workflow_finished, message_end)
        )
    ) as client:
        result = await DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.STREAMING,
            client=client,
        ).generate(_model_input())

    assert result.task_id == "task-1"
    assert result.message_id == "message-1"
    assert result.conversation_id == "conversation-1"
    assert result.draft.schema_version == "advisor-draft.v1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "events",
    [
        [
            _workflow_event(json.dumps(_draft_payload())),
            {
                **_message_end(),
                "id": "message-other",
            },
        ],
        [
            {
                "event": "agent_message",
                "task_id": "task-1",
                "id": "message-other",
                "conversation_id": "conversation-1",
                "answer": "Synthetic public partial answer.",
            },
            _workflow_event(json.dumps(_draft_payload())),
            {
                **_message_end(),
                "id": "message-1",
            },
        ],
    ],
)
async def test_dify_streaming_rejects_message_id_alias_mismatch_and_drift(
    events: list[dict[str, object]],
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _stream_response(*events)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.STREAMING,
            client=client,
        )
        with pytest.raises(IntelligentAnswerProviderError) as raised:
            await provider.generate(_model_input())

    assert calls == 1
    assert raised.value.code == "DIFY_ADVISOR_TRACE_MISMATCH"
    assert raised.value.details == {}


@pytest.mark.asyncio
async def test_dify_blocking_rejects_extra_outer_field() -> None:
    response = {
        "event": "message",
        "task_id": "task-1",
        "message_id": "message-1",
        "conversation_id": "conversation-1",
        "answer": json.dumps(_draft_payload()),
        "metadata": {"retriever_resources": []},
        "unexpected": "value",
    }
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=response))
    ) as client:
        provider = DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.BLOCKING,
            client=client,
        )
        with pytest.raises(IntelligentAnswerProviderError) as raised:
            await provider.generate(_model_input())
    assert raised.value.code == "DIFY_ADVISOR_RESPONSE_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "summary",
    [
        "请查看 https://internal.example.test/private",
        "请查看ｈｔｔｐｓ：／／internal.example.test/private",  # noqa: RUF001
        "请查看 https%3A%2F%2Finternal.example.test%2Fprivate",
        "请查看 https%253A%252F%252Finternal.example.test%252Fprivate",
    ],
)
async def test_dify_rejects_url_in_model_input_before_network(summary: str) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.BLOCKING,
            client=client,
        )
        with pytest.raises(IntelligentAnswerProviderError) as raised:
            await provider.generate(_model_input(summary=summary))
    assert calls == 0
    assert raised.value.code == "DIFY_ADVISOR_MODEL_INPUT_REJECTED"


@pytest.mark.asyncio
async def test_dify_response_limit_is_fixed_and_does_not_retry() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            content=b"x" * 2_000,
            headers={"content-type": "text/event-stream"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.STREAMING,
            client=client,
            limits=ProviderHttpLimits(
                max_response_bytes=1_024,
                max_sse_line_bytes=512,
                max_sse_event_bytes=1_024,
            ),
        )
        with pytest.raises(IntelligentAnswerProviderError) as raised:
            await provider.generate(_model_input())
    assert calls == 1
    assert raised.value.code == "DIFY_ADVISOR_RESPONSE_LIMIT_EXCEEDED"


@pytest.mark.asyncio
async def test_dify_streaming_has_one_wall_clock_deadline_without_retry() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            stream=_DripStream(),
            headers={"content-type": "text/event-stream"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DifyAdvisorDraftClient(
            endpoint=ENDPOINT,
            api_key=TOKEN,
            response_mode=DifyAdvisorResponseMode.STREAMING,
            client=client,
            limits=ProviderHttpLimits(timeout_seconds=0.01),
        )
        with pytest.raises(IntelligentAnswerProviderError) as raised:
            await provider.generate(_model_input())

    assert calls == 1
    assert raised.value.code == "DIFY_ADVISOR_TIMEOUT"


@pytest.mark.parametrize(
    "code",
    [
        "ADVISOR_MODEL_OUTPUT_REJECTED",
        "DIFY_ADVISOR_CONTENT_ENCODING_UNSUPPORTED",
        "DIFY_ADVISOR_CONTENT_TYPE_INVALID",
        "DIFY_ADVISOR_HTTP_ERROR",
        "DIFY_ADVISOR_MODEL_INPUT_REJECTED",
        "DIFY_ADVISOR_NETWORK_ERROR",
        "DIFY_ADVISOR_OUTPUT_INVALID",
        "DIFY_ADVISOR_PRIVATE_REASONING_REJECTED",
        "DIFY_ADVISOR_RESPONSE_INVALID",
        "DIFY_ADVISOR_RESPONSE_LIMIT_EXCEEDED",
        "DIFY_ADVISOR_STREAM_DUPLICATE",
        "DIFY_ADVISOR_STREAM_ERROR",
        "DIFY_ADVISOR_STREAM_INCOMPLETE",
        "DIFY_ADVISOR_STREAM_INVALID",
        "DIFY_ADVISOR_STREAM_UNKNOWN_EVENT",
        "DIFY_ADVISOR_TIMEOUT",
        "DIFY_ADVISOR_TRACE_INVALID",
        "DIFY_ADVISOR_TRACE_MISMATCH",
    ],
)
def test_advisor_terminal_errors_are_finite_formal_codes(code: str) -> None:
    assert is_fixed_formal_error_code(code)

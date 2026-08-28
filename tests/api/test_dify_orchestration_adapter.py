"""Dify workflow output allowlist and result binding regressions."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import cast

import httpx
import pytest

from contracts.business import (
    BusinessCapability,
    BusinessResultSnapshot,
    BusinessResultStatus,
    ScoreOverviewData,
)
from contracts.orchestration import (
    AssistantPayload,
    ContextUpdates,
    ControlledPageContext,
    QueryIntent,
    UiView,
)
from imaging_domain.business import InMemoryBusinessResultRepository
from imaging_domain.errors import DomainError
from provider_adapters import (
    DIFY_CHATFLOW_API_BASE_URL,
    DifyApiAdapter,
    DifySseConsumer,
    DifyStreamLimits,
)

EXPECTED_DATASET = "dataset-allowed"
SYNTHETIC_KEY = "synthetic-dify-key-for-tests"
PROVIDER_USER = "dify-user-0123456789abcdef0123456789abcdef"
PRIVATE_NODE_OUTPUT = "PRIVATE_NODE_OUTPUT_MUST_NOT_ESCAPE"
TURN_REF = "turn-adapter-synthetic-001"


class ByteStream(httpx.AsyncByteStream):
    def __init__(self, content: bytes) -> None:
        self._content = content

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._content

    async def aclose(self) -> None:
        return None


async def _chunks(content: str) -> AsyncIterator[bytes]:
    yield content.encode("utf-8")


def _sse(*events: dict[str, object]) -> str:
    return "".join(
        f"data: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events
    )


def _resource(*, dataset_id: str = EXPECTED_DATASET) -> dict[str, object]:
    return {
        "dataset_id": dataset_id,
        "document_id": "document-synthetic",
        "document_name": "Synthetic document.md",
        "segment_id": "segment-synthetic",
        "content": "PRIVATE_RETRIEVER_CONTENT",
        "score": 0.9,
    }


def _message_end(*, resources: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {
        "event": "message_end",
        "conversation_id": "provider-conversation-synthetic",
        "message_id": "provider-message-synthetic",
        "metadata": {"retriever_resources": resources or []},
    }


def _payload(result_ref: str, *, turn_ref: str = TURN_REF) -> dict[str, object]:
    return {
        "schemaVersion": "assistant-payload.v1",
        "turnRef": turn_ref,
        "intent": "score_overview",
        "status": "ok",
        "uiView": "score_overview",
        "resultRef": result_ref,
        "contextUpdates": {
            "selectedScoreResultId": result_ref,
            "selectedView": "score_overview",
        },
    }


def _workflow_finished(assistant_payload: object) -> dict[str, object]:
    return {
        "event": "workflow_finished",
        "data": {
            "outputs": {
                "assistant_payload": assistant_payload,
                "provider_raw_output": PRIVATE_NODE_OUTPUT,
            }
        },
    }


def _snapshot(result_ref: str, *, turn_ref: str = TURN_REF) -> BusinessResultSnapshot:
    return BusinessResultSnapshot(
        result_ref=result_ref,
        turn_ref=turn_ref,
        source_capability=BusinessCapability.SCORE_QUERY,
        query_intent=QueryIntent.SCORE_OVERVIEW,
        status=BusinessResultStatus.OK,
        ui_view=UiView.SCORE_OVERVIEW,
        title="Synthetic score result",
        synthetic=True,
        data=ScoreOverviewData(
            label="Synthetic value",
            value=83,
            scale=100,
            summary="Synthetic contract fixture only.",
        ),
        context_updates=ContextUpdates(
            selected_score_result_id=result_ref,
            selected_view=UiView.SCORE_OVERVIEW,
        ),
        generated_at=datetime(2026, 8, 5, tzinfo=UTC),
    )


def _adapter(
    client: httpx.AsyncClient, repository: InMemoryBusinessResultRepository
) -> DifyApiAdapter:
    return DifyApiAdapter(
        api_base_url=DIFY_CHATFLOW_API_BASE_URL,
        api_key=SYNTHETIC_KEY,
        expected_dataset_id=EXPECTED_DATASET,
        knowledge_status="uncleaned_test",
        client=client,
        orchestration_mode=True,
        result_repository=repository,
        expected_knowledge_version="DIFY-ORCHESTRATION-SYNTHETIC",
    )


@pytest.mark.asyncio
async def test_orchestration_request_uses_whitelisted_inputs_and_bound_payload() -> None:
    result_ref = "score-synthetic-adapter-001"
    repository = InMemoryBusinessResultRepository()
    repository.put(owner_ref=PROVIDER_USER, snapshot=_snapshot(result_ref))
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        captured.update(cast(dict[str, object], json.loads(request.content)))
        stream = _sse(
            {"event": "workflow_started", "data": {"outputs": PRIVATE_NODE_OUTPUT}},
            {
                "event": "node_finished",
                "data": {
                    "outputs": {
                        "retriever_resources": [_resource(dataset_id="dataset-not-allowed")],
                        "assistant_payload": _payload("score-forged-node-output"),
                    }
                },
            },
            _workflow_finished(_payload(result_ref)),
            {"event": "message", "answer": "<think>private</think>公开编排回答"},
            _message_end(resources=[_resource()]),
        )
        return httpx.Response(200, stream=ByteStream(stream.encode("utf-8")))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _adapter(client, repository).answer_orchestrated(
            question="用户原始问题：查看结果",
            trace_id="req-orchestration-adapter",
            provider_conversation_id=None,
            provider_user=PROVIDER_USER,
            page_context=ControlledPageContext(
                active_run_ref="run-synthetic-001",
                selected_subject_refs=["subject-synthetic-a"],
            ),
            turn_ref=TURN_REF,
        )

    assert captured["query"] == "用户原始问题：查看结果"
    assert captured["user"] == PROVIDER_USER
    assert captured["response_mode"] == "streaming"
    assert captured["auto_generate_name"] is False
    assert set(cast(dict[str, object], captured["inputs"])) == {
        "client_contract_version",
        "page_context_json",
        "turn_ref",
    }
    assert cast(dict[str, str], captured["inputs"])["turn_ref"] == TURN_REF
    page_context = json.loads(
        cast(dict[str, str], captured["inputs"])["page_context_json"]
    )
    assert page_context == {
        "schemaVersion": "page-context.v1",
        "activeRunRef": "run-synthetic-001",
        "selectedSubjectRefs": ["subject-synthetic-a"],
        "selectedComparisonRef": None,
        "selectedScoreResultRef": None,
        "selectedView": None,
    }
    assert answer.answer == "公开编排回答"
    assert answer.assistant_payload is not None
    assert answer.assistant_payload.result_ref == result_ref
    assert len(answer.citations) == 1
    assert answer.citations[0].provider_dataset_id == EXPECTED_DATASET
    assert "score-forged-node-output" not in answer.model_dump_json()
    assert PRIVATE_NODE_OUTPUT not in answer.model_dump_json()


@pytest.mark.asyncio
async def test_message_end_before_workflow_finished_keeps_node_outputs_untrusted() -> None:
    result_ref = "score-synthetic-order-001"
    consumer = DifySseConsumer(
        limits=DifyStreamLimits(), require_assistant_payload=True
    )
    result = await consumer.consume(
        _chunks(
            _sse(
                {"event": "message", "answer": "回答"},
                _message_end(resources=[_resource()]),
                {"event": "node_finished", "data": {"outputs": PRIVATE_NODE_OUTPUT}},
                _workflow_finished(_payload(result_ref)),
            )
        )
    )

    assert result.message_id == "provider-message-synthetic"
    assert result.assistant_payload is not None
    assert result.assistant_payload.result_ref == result_ref


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("workflow_events", "expected_reason"),
    [
        ([], "AssistantPayloadMissing"),
        ([_workflow_finished("json-string-is-not-accepted")], "AssistantPayloadShape"),
        (
            [_workflow_finished({**_payload("score-synthetic-001"), "schemaVersion": "v0"})],
            "AssistantPayloadValidation",
        ),
        (
            [_workflow_finished({**_payload("score-synthetic-001"), "uiView": "raw_html"})],
            "AssistantPayloadValidation",
        ),
        (
            [_workflow_finished(_payload("bad ref with spaces"))],
            "AssistantPayloadValidation",
        ),
        (
            [
                _workflow_finished(_payload("score-synthetic-001")),
                _workflow_finished(_payload("score-synthetic-002")),
            ],
            "DuplicateWorkflowFinished",
        ),
    ],
)
async def test_workflow_assistant_payload_is_exactly_once_strict_object(
    workflow_events: list[dict[str, object]], expected_reason: str
) -> None:
    consumer = DifySseConsumer(
        limits=DifyStreamLimits(), require_assistant_payload=True
    )
    events: list[dict[str, object]] = [
        {"event": "message", "answer": "回答"},
        *workflow_events,
        _message_end(resources=[_resource()]),
    ]
    with pytest.raises(DomainError) as error:
        await consumer.consume(_chunks(_sse(*events)))

    assert error.value.code in {"DIFY_STREAM_INVALID", "DIFY_STREAM_INCOMPLETE"}
    assert error.value.details.get("reason", expected_reason) == expected_reason


@pytest.mark.asyncio
async def test_oversized_assistant_payload_is_rejected_by_dedicated_limit() -> None:
    raw_payload = _payload("score-synthetic-limit-001")
    raw_payload["contextUpdates"] = {
        "selectedScoreResultId": "x" * 1_000,
    }
    consumer = DifySseConsumer(
        limits=DifyStreamLimits(max_assistant_payload_bytes=100),
        require_assistant_payload=True,
    )
    with pytest.raises(DomainError) as error:
        await consumer.consume(
            _chunks(_sse(_workflow_finished(raw_payload), _message_end()))
        )

    assert error.value.code == "DIFY_STREAM_LIMIT_EXCEEDED"
    assert error.value.details == {"limit": "assistantPayloadBytes"}


@pytest.mark.asyncio
async def test_adapter_rejects_cross_owner_result_binding_before_returning_answer() -> None:
    result_ref = "score-synthetic-cross-owner-001"
    repository = InMemoryBusinessResultRepository()
    repository.put(
        owner_ref="dify-user-fedcba9876543210fedcba9876543210",
        snapshot=_snapshot(result_ref),
    )
    stream = _sse(
        _workflow_finished(_payload(result_ref)),
        {"event": "message", "answer": "不可返回"},
        _message_end(resources=[_resource()]),
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, stream=ByteStream(stream.encode("utf-8")))
        ),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _adapter(client, repository).answer_orchestrated(
                question="跨会话伪造",
                trace_id="req-cross-owner",
                provider_conversation_id=None,
                provider_user=PROVIDER_USER,
                page_context=ControlledPageContext(),
                turn_ref=TURN_REF,
            )

    assert error.value.code == "DIFY_ASSISTANT_PAYLOAD_INVALID"
    assert result_ref not in error.value.message


def test_assistant_payload_model_rejects_tool_evidence_as_frontend_directive() -> None:
    with pytest.raises(ValueError):
        AssistantPayload.model_validate(
            {
                **_payload("score-synthetic-evidence-001"),
                "evidenceRefs": [{"sourceRef": "must-not-become-citation"}],
            }
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variables", "expected_ready"),
    [
        (
            ["client_contract_version", "page_context_json", "turn_ref"],
            True,
        ),
        (["client_contract_version", "page_context_json"], False),
    ],
)
async def test_orchestration_readiness_requires_exact_versioned_inputs(
    variables: list[str], expected_ready: bool
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/info":
            return httpx.Response(
                200,
                stream=ByteStream(
                    json.dumps({"mode": "advanced-chat"}).encode("utf-8")
                ),
            )
        if request.url.path == "/v1/parameters":
            return httpx.Response(
                200,
                stream=ByteStream(
                    json.dumps(
                        {
                            "retriever_resource": {"enabled": True},
                            "user_input_form": [
                                {"text-input": {"variable": variable}}
                                for variable in variables
                            ],
                        }
                    ).encode("utf-8")
                ),
            )
        raise AssertionError(f"unexpected readiness path: {request.url.path}")

    repository = InMemoryBusinessResultRepository()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        ready = await _adapter(client, repository).check_ready()

    assert ready is expected_ready

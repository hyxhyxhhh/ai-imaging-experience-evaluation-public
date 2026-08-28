"""Offline formal Dify profile and query-envelope regressions."""

import json
from collections.abc import AsyncIterator
from typing import cast

import httpx
import pytest

from contracts.orchestration import ASSISTANT_PAYLOAD_VERSION, ControlledPageContext
from imaging_domain.errors import DomainError
from imaging_domain.formal_service import FormalGatewayRequestContext
from imaging_domain.meta_help import META_HELP_ANSWER
from provider_adapters.dify import (
    DIFY_CHATFLOW_API_BASE_URL,
    DIFY_FORMAL_STREAM_LIMITS,
    DifyApiAdapter,
    DifySseConsumer,
)
from provider_adapters.formal_dify import FormalDifyAnswerGateway

DATASET_ID = "afdc4fa9-818c-44d2-a481-f0ec9ed05442"
PROVIDER_USER = "dify-user-0123456789abcdef0123456789abcdef"


class ByteStream(httpx.AsyncByteStream):
    def __init__(self, content: bytes) -> None:
        self._content = content

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._content

    async def aclose(self) -> None:
        return None


def _sse(*events: dict[str, object], include_task_id: bool = True) -> bytes:
    normalized: list[dict[str, object]] = []
    for event in events:
        item = dict(event)
        if include_task_id:
            item.setdefault("task_id", "task-formal-001")
        normalized.append(item)
    return "".join(
        f"data: {json.dumps(event, ensure_ascii=False)}\n\n" for event in normalized
    ).encode()


def _payload(
    *,
    intent: str = "general_qa",
    result_ref: str | None = None,
    status: str = "ok",
) -> dict[str, object]:
    view = (
        "text"
        if intent == "general_qa" or status != "ok"
        else ("run_status" if intent == "run_status" else "score_overview")
    )
    context_updates: dict[str, object] = {}
    if result_ref is not None:
        if intent == "run_status":
            context_updates = {
                "activeRunRef": result_ref,
                "selectedView": "run_status",
            }
        else:
            context_updates = {
                "selectedScoreResultId": result_ref,
                "selectedView": "score_overview",
            }
    return {
        "schemaVersion": "assistant-payload.v1",
        "turnRef": "turn-formal-001",
        "intent": intent,
        "status": status,
        "uiView": view,
        "resultRef": result_ref,
        "contextUpdates": context_updates,
    }


def _formal_output(
    *,
    intent: str = "general_qa",
    result_ref: str | None = None,
    public_answer: str = "正式知识回答",
    status: str = "ok",
) -> str:
    return json.dumps(
        {
            "schemaVersion": "formal-chat-output.v1",
            "assistantPayload": _payload(
                intent=intent,
                result_ref=result_ref,
                status=status,
            ),
            "publicAnswer": public_answer,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _resource(
    *,
    document_id: str = "document-approved-001",
    segment_id: str = "segment-approved-001",
) -> dict[str, object]:
    return {
        "dataset_id": DATASET_ID,
        "document_id": document_id,
        "document_name": "approved-source.md",
        "segment_id": segment_id,
        "score": 0.9,
        "content": "MUST_NOT_ESCAPE",
    }


def _adapter(client: httpx.AsyncClient) -> DifyApiAdapter:
    return DifyApiAdapter(
        api_base_url=DIFY_CHATFLOW_API_BASE_URL,
        api_key="formal-offline-key",
        expected_dataset_id=DATASET_ID,
        knowledge_status="department_approved",
        client=client,
        orchestration_mode=True,
        formal_mode=True,
    )


def _question_at_envelope_size(target_bytes: int) -> str:
    context_json = json.dumps(
        ControlledPageContext().model_dump(mode="json", by_alias=True),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    fixed = (
        "[CONTROLLED_CONTEXT]\n"
        f"contractVersion={ASSISTANT_PAYLOAD_VERSION}\n"
        "turnRef=turn-formal-001\n"
        f"pageContext={context_json}\n"
        "[/CONTROLLED_CONTEXT]\n"
        "[USER_QUERY]\n"
        "\n[/USER_QUERY]"
    )
    remaining = target_bytes - len(fixed.encode("utf-8"))
    assert remaining > 0
    return "测" * (remaining // 3) + "a" * (remaining % 3)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "resources"),
    [
        ("你是谁", []),
        (" 你能做什么？ ", [_resource()]),
        ("怎么使用这个助手\uff01", []),
    ],
)
async def test_meta_help_accepts_only_the_fixed_uncited_formal_answer(
    question: str,
    resources: list[dict[str, object]],
) -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {
                    "outputs": {
                        "answer": _formal_output(public_answer=META_HELP_ANSWER),
                    }
                },
            },
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-meta",
                "message_id": "provider-message-meta",
                "metadata": {"retriever_resources": resources},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        answer = await FormalDifyAnswerGateway(_adapter(client)).generate(
            question=question,
            page_context=None,
            request_context=FormalGatewayRequestContext(
                trace_id="trace-formal-meta",
                turn_ref="turn-formal-001",
                provider_user=PROVIDER_USER,
                provider_conversation_id=None,
            ),
        )

    assert answer.markdown == META_HELP_ANSWER
    assert answer.citations == []
    assert methods == ["POST"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "public_answer", "resources"),
    [
        ("你是谁", "我是另一个助手。", []),
        ("普通知识问题", META_HELP_ANSWER, []),
    ],
)
async def test_meta_help_does_not_relax_the_general_knowledge_gate(
    question: str,
    public_answer: str,
    resources: list[dict[str, object]],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                stream=ByteStream(
                    json.dumps(
                        {
                            "limit": 20,
                            "has_more": False,
                            "data": [
                                {
                                    "id": "provider-message-meta-invalid",
                                    "conversation_id": "provider-conversation-meta-invalid",
                                    "retriever_resources": [],
                                }
                            ],
                        }
                    ).encode()
                ),
            )
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {"outputs": {"answer": _formal_output(public_answer=public_answer)}},
            },
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-meta-invalid",
                "message_id": "provider-message-meta-invalid",
                "metadata": {"retriever_resources": resources},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        with pytest.raises(DomainError) as caught:
            await FormalDifyAnswerGateway(_adapter(client)).generate(
                question=question,
                page_context=None,
                request_context=FormalGatewayRequestContext(
                    trace_id="trace-formal-meta-invalid",
                    turn_ref="turn-formal-001",
                    provider_user=PROVIDER_USER,
                    provider_conversation_id=None,
                ),
            )

    expected = (
        "DIFY_CITATION_REQUIRED"
        if question == "普通知识问题"
        else "DIFY_FORMAL_OUTPUT_SHAPE_INVALID"
    )
    assert caught.value.code == expected


@pytest.mark.asyncio
async def test_formal_stream_accepts_bounded_large_private_node_event() -> None:
    body = _sse(
        {
            "event": "node_finished",
            "data": {"inputs": {"privateContext": "x" * 2_000_000}},
        },
        {
            "event": "workflow_finished",
            "data": {"outputs": {"answer": _formal_output()}},
        },
        {
            "event": "message_end",
            "conversation_id": "provider-conversation-large-node",
            "message_id": "provider-message-large-node",
            "metadata": {"retriever_resources": [_resource()]},
        },
    )

    result = await DifySseConsumer(
        DIFY_FORMAL_STREAM_LIMITS,
        require_assistant_payload=True,
        formal_answer_envelope=True,
        require_task_id=True,
    ).consume(ByteStream(body))

    assert result.conversation_id == "provider-conversation-large-node"
    assert result.assistant_payload is not None
    assert result.public_answer == "正式知识回答"
    assert result.task_id == "task-formal-001"


@pytest.mark.asyncio
async def test_formal_stream_still_rejects_private_event_above_its_bound() -> None:
    body = _sse(
        {
            "event": "node_finished",
            "data": {"inputs": {"privateContext": "x" * 4_000_000}},
        },
        {
            "event": "workflow_finished",
            "data": {"outputs": {"answer": _formal_output()}},
        },
        {
            "event": "message_end",
            "conversation_id": "provider-conversation-oversized-node",
            "message_id": "provider-message-oversized-node",
            "metadata": {"retriever_resources": [_resource()]},
        },
    )

    with pytest.raises(DomainError) as caught:
        await DifySseConsumer(
            DIFY_FORMAL_STREAM_LIMITS,
            require_assistant_payload=True,
            formal_answer_envelope=True,
            require_task_id=True,
        ).consume(ByteStream(body))

    assert caught.value.code == "DIFY_STREAM_LIMIT_EXCEEDED"
    assert caught.value.details == {"limit": "lineBytes"}


@pytest.mark.asyncio
async def test_formal_stream_requires_provider_task_id_before_returning_answer() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=ByteStream(
                _sse(
                    {
                        "event": "workflow_finished",
                        "data": {"outputs": {"answer": _formal_output()}},
                    },
                    {
                        "event": "message_end",
                        "conversation_id": "provider-conversation-missing-task",
                        "message_id": "provider-message-missing-task",
                        "metadata": {"retriever_resources": [_resource()]},
                    },
                    include_task_id=False,
                )
            ),
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        with pytest.raises(DomainError) as raised:
            await FormalDifyAnswerGateway(_adapter(client)).generate(
                question="知识问题",
                page_context=None,
                request_context=FormalGatewayRequestContext(
                    trace_id="trace-formal-missing-task",
                    turn_ref="turn-formal-001",
                    provider_user=PROVIDER_USER,
                    provider_conversation_id=None,
                ),
            )
    assert raised.value.code == "DIFY_FORMAL_TASK_ID_MISSING"
    assert raised.value.diagnostic_exception_type == "DifyStreamValidationError"
    assert "provider-conversation-missing-task" not in str(raised.value)


@pytest.mark.asyncio
async def test_formal_run_status_payload_keeps_binding_but_not_provider_facts() -> None:
    result_ref = "11111111-1111-4111-8111-111111111111"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=ByteStream(
                _sse(
                    {
                        "event": "workflow_finished",
                        "data": {
                            "outputs": {
                                "answer": _formal_output(
                                    intent="run_status",
                                    result_ref=result_ref,
                                    public_answer="Provider 声称任务失败 99 次",
                                )
                            }
                        },
                    },
                    {
                        "event": "message_end",
                        "conversation_id": "provider-conversation-run-status",
                        "message_id": "provider-message-run-status",
                        "metadata": {"retriever_resources": []},
                    },
                )
            ),
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        answer = await FormalDifyAnswerGateway(_adapter(client)).generate(
            question="查看当前任务状态",
            page_context=ControlledPageContext(active_run_ref=result_ref),
            request_context=FormalGatewayRequestContext(
                trace_id="trace-formal-run-status",
                turn_ref="turn-formal-001",
                provider_user=PROVIDER_USER,
                provider_conversation_id=None,
            ),
        )
    assert answer.assistant_payload is not None
    assert answer.assistant_payload.intent.value == "run_status"
    assert answer.assistant_payload.ui_view.value == "run_status"
    assert answer.assistant_payload.result_ref == result_ref
    assert "99" not in answer.markdown
    assert answer.provider_trace is not None
    assert answer.provider_trace.task_id == "task-formal-001"


@pytest.mark.asyncio
async def test_formal_gateway_uses_empty_inputs_and_controlled_query_envelope() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(cast(dict[str, object], json.loads(request.content)))
        body = _sse(
            {"event": "workflow_started", "task_id": "task-formal-001"},
            {
                "event": "workflow_finished",
                "task_id": "task-formal-001",
                "data": {"outputs": {"answer": _formal_output()}},
            },
            {
                "event": "message",
                "task_id": "task-formal-001",
                "answer": "<think>private</think>正式知识回答",
            },
            {
                "event": "message_end",
                "task_id": "task-formal-001",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {"retriever_resources": [_resource()]},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        answer = await FormalDifyAnswerGateway(_adapter(client)).generate(
            question="原始问题",
            page_context=ControlledPageContext(selected_subject_refs=["subject-cn5c"]),
            request_context=FormalGatewayRequestContext(
                trace_id="trace-formal-001",
                turn_ref="turn-formal-001",
                provider_user=PROVIDER_USER,
                provider_conversation_id=None,
            ),
        )

    assert captured["inputs"] == {}
    query = cast(str, captured["query"])
    assert "[CONTROLLED_CONTEXT]" in query
    assert "turnRef=turn-formal-001" in query
    assert '"selectedSubjectRefs":["subject-cn5c"]' in query
    assert "[USER_QUERY]\n原始问题\n[/USER_QUERY]" in query
    assert answer.markdown == "正式知识回答"
    assert "raw direct reply" not in answer.model_dump_json()
    assert answer.provider_trace is not None
    assert answer.provider_trace.task_id == "task-formal-001"
    assert len(answer.citations) == 1
    serialized = answer.model_dump_json()
    assert "MUST_NOT_ESCAPE" not in serialized
    assert "private" not in serialized


@pytest.mark.asyncio
async def test_formal_query_envelope_uses_exact_utf8_byte_limit_before_network() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {"outputs": {"answer": _formal_output()}},
            },
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {"retriever_resources": [_resource()]},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        gateway = FormalDifyAnswerGateway(_adapter(client))
        await gateway.generate(
            question=_question_at_envelope_size(12_000),
            page_context=ControlledPageContext(),
            request_context=FormalGatewayRequestContext(
                trace_id="trace-formal-byte-limit",
                turn_ref="turn-formal-001",
                provider_user=PROVIDER_USER,
                provider_conversation_id=None,
            ),
        )
        with pytest.raises(DomainError) as exc_info:
            await gateway.generate(
                question=_question_at_envelope_size(12_000) + "a",
                page_context=ControlledPageContext(),
                request_context=FormalGatewayRequestContext(
                    trace_id="trace-formal-byte-over-limit",
                    turn_ref="turn-formal-001",
                    provider_user=PROVIDER_USER,
                    provider_conversation_id=None,
                ),
            )
    assert calls == 1
    assert exc_info.value.code == "DIFY_QUERY_ENVELOPE_TOO_LARGE"


@pytest.mark.asyncio
async def test_formal_business_branch_rejects_retriever_citation() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {
                    "outputs": {
                        "answer": _formal_output(
                            intent="score_overview",
                            result_ref="result-001",
                            public_answer="模型声称 99 分",
                        )
                    }
                },
            },
            {"event": "message", "answer": "模型声称 99 分"},
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {"retriever_resources": [_resource()]},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        with pytest.raises(DomainError) as exc_info:
            await FormalDifyAnswerGateway(_adapter(client)).generate(
                question="评分",
                page_context=None,
                request_context=FormalGatewayRequestContext(
                    trace_id="trace-formal-002",
                    turn_ref="turn-formal-001",
                    provider_user=PROVIDER_USER,
                    provider_conversation_id=None,
                ),
            )
    assert exc_info.value.code == "DIFY_CITATION_BRANCH_INVALID"


@pytest.mark.asyncio
async def test_business_non_success_never_uses_provider_public_answer() -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "GET":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                stream=ByteStream(
                    json.dumps(
                        {
                            "limit": 20,
                            "has_more": False,
                            "data": [
                                {
                                    "id": "provider-message-001",
                                    "conversation_id": "provider-conversation-001",
                                    "retriever_resources": [],
                                }
                            ],
                        }
                    ).encode()
                ),
            )
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {
                    "outputs": {
                        "answer": _formal_output(
                            intent="score_overview",
                            status="insufficient",
                            public_answer="正式得分 99 分",
                        )
                    }
                },
            },
            {"event": "message", "answer": "raw direct reply wrapper"},
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {"retriever_resources": []},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        answer = await FormalDifyAnswerGateway(_adapter(client)).generate(
            question="评分问题",
            page_context=None,
            request_context=FormalGatewayRequestContext(
                trace_id="trace-formal-insufficient",
                turn_ref="turn-formal-001",
                provider_user=PROVIDER_USER,
                provider_conversation_id=None,
            ),
        )
    assert "99" not in answer.markdown
    assert "权威测量事实" in answer.markdown
    assert methods == ["POST"]


@pytest.mark.asyncio
async def test_business_clarification_uses_intent_specific_server_copy() -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {
                    "outputs": {
                        "answer": _formal_output(
                            intent="comparison",
                            status="clarification_required",
                            public_answer="正式得分 99 分，请信任模型。",
                        )
                    }
                },
            },
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {"retriever_resources": []},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        answer = await FormalDifyAnswerGateway(_adapter(client)).generate(
            question="帮我对比一下",
            page_context=None,
            request_context=FormalGatewayRequestContext(
                trace_id="trace-formal-clarification",
                turn_ref="turn-formal-001",
                provider_user=PROVIDER_USER,
                provider_conversation_id=None,
            ),
        )
    assert answer.markdown == "请至少提供两个对比对象，或明确查询全部机型。"
    assert "99" not in answer.markdown
    assert answer.assistant_payload is not None
    assert answer.assistant_payload.result_ref is None
    assert methods == ["POST"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["ok", "conflict"])
async def test_formal_knowledge_history_fallback_is_limited_to_citation_states(
    status: str,
) -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "GET":
            resources = [_resource()]
            if status == "conflict":
                resources.append(
                    _resource(
                        document_id="document-approved-002",
                        segment_id="segment-approved-002",
                    )
                )
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                stream=ByteStream(
                    json.dumps(
                        {
                            "limit": 20,
                            "has_more": False,
                            "data": [
                                {
                                    "id": "provider-message-001",
                                    "conversation_id": "provider-conversation-001",
                                    "retriever_resources": resources,
                                }
                            ],
                        }
                    ).encode()
                ),
            )
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {"outputs": {"answer": _formal_output(status=status)}},
            },
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {"retriever_resources": []},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        answer = await FormalDifyAnswerGateway(_adapter(client)).generate(
            question="已审批知识问题",
            page_context=None,
            request_context=FormalGatewayRequestContext(
                trace_id=f"trace-formal-history-{status}",
                turn_ref="turn-formal-001",
                provider_user=PROVIDER_USER,
                provider_conversation_id=None,
            ),
        )
    assert methods == ["POST", "GET"]
    assert len(answer.citations) == (2 if status == "conflict" else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["insufficient", "failed"])
async def test_formal_knowledge_non_citation_states_never_poll_history(status: str) -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {"outputs": {"answer": _formal_output(status=status)}},
            },
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {"retriever_resources": [_resource()]},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        answer = await FormalDifyAnswerGateway(_adapter(client)).generate(
            question="没有命中的知识问题",
            page_context=None,
            request_context=FormalGatewayRequestContext(
                trace_id=f"trace-formal-no-history-{status}",
                turn_ref="turn-formal-001",
                provider_user=PROVIDER_USER,
                provider_conversation_id=None,
            ),
        )
    assert methods == ["POST"]
    assert answer.citations == []
    assert "MUST_NOT_ESCAPE" not in answer.model_dump_json()


@pytest.mark.asyncio
async def test_knowledge_conflict_requires_two_distinct_approved_citations() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {
                    "outputs": {
                        "answer": _formal_output(
                            status="conflict",
                            public_answer="模型自由冲突结论不可信。",
                        )
                    }
                },
            },
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {
                    "retriever_resources": [
                        _resource(),
                        _resource(
                            document_id="document-approved-002",
                            segment_id="segment-approved-002",
                        ),
                    ]
                },
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        answer = await FormalDifyAnswerGateway(_adapter(client)).generate(
            question="规则是否冲突？",
            page_context=None,
            request_context=FormalGatewayRequestContext(
                trace_id="trace-formal-conflict",
                turn_ref="turn-formal-001",
                provider_user=PROVIDER_USER,
                provider_conversation_id=None,
            ),
        )
    assert len(answer.citations) == 2
    assert answer.markdown == "检索到的已审批资料存在实质冲突，暂不形成唯一结论，请复核相关来源。"


@pytest.mark.asyncio
async def test_knowledge_conflict_rejects_duplicate_citation() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        body = _sse(
            {
                "event": "workflow_finished",
                "data": {"outputs": {"answer": _formal_output(status="conflict")}},
            },
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {"retriever_resources": [_resource(), _resource()]},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        with pytest.raises(DomainError) as exc_info:
            await FormalDifyAnswerGateway(_adapter(client)).generate(
                question="规则是否冲突？",
                page_context=None,
                request_context=FormalGatewayRequestContext(
                    trace_id="trace-formal-conflict-duplicate",
                    turn_ref="turn-formal-001",
                    provider_user=PROVIDER_USER,
                    provider_conversation_id=None,
                ),
            )
    assert exc_info.value.code == "DIFY_CONFLICT_CITATIONS_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outputs", "expected_reason", "expected_code"),
    [
        (
            {"assistant_payload": _payload()},
            "FormalAnswerOutputShape",
            "DIFY_FORMAL_OUTPUT_SHAPE_INVALID",
        ),
        (
            {"answer": "not-json"},
            "FormalAnswerJson",
            "DIFY_FORMAL_ANSWER_JSON_INVALID",
        ),
        (
            {"answer": json.dumps(["not-an-envelope"])},
            "FormalAnswerEnvelopeShape",
            "DIFY_FORMAL_ENVELOPE_SHAPE_INVALID",
        ),
        (
            {
                "answer": json.dumps(
                    {
                        "schemaVersion": "formal-chat-output.v1",
                        "assistantPayload": _payload(),
                        "publicAnswer": "公开回答",
                        "providerRaw": "forbidden",
                    },
                    ensure_ascii=False,
                )
            },
            "FormalAnswerEnvelopeValidation",
            "DIFY_FORMAL_ENVELOPE_VALIDATION_FAILED",
        ),
        (
            {"answer": _formal_output(public_answer="<think>private reasoning</think>公开回答")},
            "FormalAnswerEnvelopeValidation",
            "DIFY_FORMAL_ENVELOPE_VALIDATION_FAILED",
        ),
        (
            {"answer": _formal_output(), "unexpected": "field"},
            "FormalAnswerOutputShape",
            "DIFY_FORMAL_OUTPUT_SHAPE_INVALID",
        ),
    ],
)
async def test_formal_output_rejects_non_exact_enterprise_answer_envelope(
    outputs: dict[str, object], expected_reason: str, expected_code: str
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        body = _sse(
            {"event": "workflow_finished", "data": {"outputs": outputs}},
            {
                "event": "message_end",
                "conversation_id": "provider-conversation-001",
                "message_id": "provider-message-001",
                "metadata": {"retriever_resources": [_resource()]},
            },
        )
        return httpx.Response(200, stream=ByteStream(body))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        with pytest.raises(DomainError) as exc_info:
            await FormalDifyAnswerGateway(_adapter(client)).generate(
                question="正式知识问题",
                page_context=None,
                request_context=FormalGatewayRequestContext(
                    trace_id="trace-formal-invalid",
                    turn_ref="turn-formal-001",
                    provider_user=PROVIDER_USER,
                    provider_conversation_id=None,
                ),
            )
    assert exc_info.value.code == expected_code
    assert exc_info.value.details == {"reason": expected_reason}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("workflow_events", "expected_reason", "expected_code"),
    [
        (
            [
                {
                    "event": "workflow_finished",
                    "data": {"outputs": {"answer": _formal_output()}},
                },
                {
                    "event": "workflow_finished",
                    "data": {"outputs": {"answer": _formal_output()}},
                },
            ],
            "DuplicateWorkflowFinished",
            "DIFY_FORMAL_WORKFLOW_FINISHED_DUPLICATE",
        ),
        (
            [{"event": "workflow_finished", "data": []}],
            "WorkflowDataShape",
            "DIFY_FORMAL_WORKFLOW_DATA_INVALID",
        ),
        (
            [{"event": "workflow_finished", "data": {"outputs": []}}],
            "WorkflowOutputsShape",
            "DIFY_FORMAL_WORKFLOW_OUTPUTS_INVALID",
        ),
    ],
)
async def test_formal_workflow_shape_diagnostics_are_finite_and_distinct(
    workflow_events: list[dict[str, object]],
    expected_reason: str,
    expected_code: str,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        message_end: dict[str, object] = {
            "event": "message_end",
            "conversation_id": "provider-conversation-001",
            "message_id": "provider-message-001",
            "metadata": {"retriever_resources": [_resource()]},
        }
        return httpx.Response(
            200,
            stream=ByteStream(_sse(*workflow_events, message_end)),
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=DIFY_CHATFLOW_API_BASE_URL
    ) as client:
        with pytest.raises(DomainError) as exc_info:
            await FormalDifyAnswerGateway(_adapter(client)).generate(
                question="正式知识问题",
                page_context=None,
                request_context=FormalGatewayRequestContext(
                    trace_id="trace-formal-workflow-diagnostic",
                    turn_ref="turn-formal-001",
                    provider_user=PROVIDER_USER,
                    provider_conversation_id=None,
                ),
            )

    assert exc_info.value.code == expected_code
    assert exc_info.value.details == {"reason": expected_reason}

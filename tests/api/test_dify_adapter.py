"""MockTransport coverage for the explicit uncleaned Dify Chatflow profile."""

import asyncio
import gzip
import json
import logging
import zlib
from collections.abc import AsyncIterator
from typing import Any, cast

import httpx
import pytest

from apps.api.config import Settings
from apps.api.main import create_app
from contracts.models import AgentKey, AnswerStatus, Intent, ParsedQuery
from imaging_domain.errors import DomainError
from imaging_domain.repository import InMemoryConversationRepository
from provider_adapters import (
    DIFY_CHATFLOW_API_BASE_URL,
    DIFY_CHATFLOW_MODE,
    DIFY_TEST_USER,
    DifyApiAdapter,
    DifyStreamLimits,
    DifyTestCitationRegistry,
)

EXPECTED_DATASET = "dataset-allowed"
SYNTHETIC_KEY = "synthetic-dify-key-for-tests"
PRIVATE_RETRIEVAL_CONTENT = "PRIVATE_RETRIEVAL_CONTENT_MUST_NOT_ESCAPE"
PRIVATE_THOUGHT = "PRIVATE_AGENT_THOUGHT_MUST_NOT_ESCAPE"
PRIVATE_HISTORY_ANSWER = "PRIVATE_HISTORY_ANSWER_MUST_NOT_ESCAPE"
PRIVATE_HISTORY_QUERY = "PRIVATE_HISTORY_QUERY_MUST_NOT_ESCAPE"
PRIVATE_HISTORY_INPUT = "PRIVATE_HISTORY_INPUT_MUST_NOT_ESCAPE"


class CountingByteStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.yield_count = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            self.yield_count += 1
            yield chunk

    async def aclose(self) -> None:
        return None


def _raw_response(
    body: str | bytes,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    content = body.encode("utf-8") if isinstance(body, str) else body
    return httpx.Response(
        status_code,
        stream=CountingByteStream([content]),
        headers=headers,
    )


def _json_response(payload: object) -> httpx.Response:
    return _raw_response(
        json.dumps(payload, ensure_ascii=False),
        headers={"Content-Type": "application/json"},
    )


def _compressed_bomb(encoding: str) -> bytes:
    payload = b"x" * 2_000_000
    compressed = gzip.compress(payload) if encoding == "gzip" else zlib.compress(payload)
    assert len(compressed) < 5_000
    return compressed


def _resource(
    *,
    dataset_id: str = EXPECTED_DATASET,
    document_id: str = "document-1",
    segment_id: str = "segment-1",
) -> dict[str, object]:
    return {
        "position": 1,
        "dataset_id": dataset_id,
        "dataset_name": "未清洗测试知识库",
        "document_id": document_id,
        "document_name": "测试文档.md",
        "segment_id": segment_id,
        "score": 0.75,
        "content": PRIVATE_RETRIEVAL_CONTENT,
    }


def _sse(*events: dict[str, object]) -> str:
    return "".join(
        f"data: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events
    )


def _message_end(
    *,
    resources: list[dict[str, object]] | None = None,
    conversation_id: str = "provider-conversation-1",
    message_id: str = "provider-message-1",
) -> dict[str, object]:
    return {
        "event": "message_end",
        "conversation_id": conversation_id,
        "message_id": message_id,
        "metadata": {"retriever_resources": resources or []},
    }


def _history_message(
    *,
    message_id: str = "provider-message-1",
    conversation_id: str = "provider-conversation-1",
    resources: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "id": message_id,
        "conversation_id": conversation_id,
        "answer": PRIVATE_HISTORY_ANSWER,
        "query": PRIVATE_HISTORY_QUERY,
        "inputs": {"private": PRIVATE_HISTORY_INPUT},
        "retriever_resources": resources or [],
    }


def _history_response(*messages: dict[str, object]) -> dict[str, object]:
    return {"limit": 20, "has_more": False, "data": list(messages)}


def _query(
    question: str = "首期覆盖哪些体验阶段？",
    *,
    intent: Intent = Intent.KNOWLEDGE_QUESTION,
) -> ParsedQuery:
    return ParsedQuery(
        agent_key=AgentKey.BASIC_QA,
        intent=intent,
        query=question,
        entities={},
        knowledge_version="DIFY-UNCLEANED-TEST",
        conversation_id="local-conversation",
    )


def _adapter(
    client: httpx.AsyncClient,
    *,
    limits: DifyStreamLimits | None = None,
) -> DifyApiAdapter:
    return DifyApiAdapter(
        api_base_url=DIFY_CHATFLOW_API_BASE_URL,
        api_key=SYNTHETIC_KEY,
        expected_dataset_id=EXPECTED_DATASET,
        knowledge_status="uncleaned_test",
        limits=limits,
        client=client,
    )


@pytest.mark.parametrize(
    "api_base_url",
    [
        "https://dify.example.com/v1",
        "http://dify-service.example.com/v1",
        "https://dify-service.example.com/v1?unexpected=true",
    ],
)
def test_adapter_rejects_unconfirmed_service_base_url(
    api_base_url: str,
) -> None:
    adapter = DifyApiAdapter(
        api_base_url=api_base_url,
        api_key=SYNTHETIC_KEY,
        expected_dataset_id=EXPECTED_DATASET,
        knowledge_status="uncleaned_test",
    )

    assert adapter.configured is False


async def _answer(
    adapter: DifyApiAdapter,
    *,
    query: ParsedQuery | None = None,
    provider_conversation_id: str | None = None,
) -> Any:
    return await adapter.answer(
        parsed_query=query or _query(),
        trace_id="req-dify-test",
        provider_conversation_id=provider_conversation_id,
        provider_user=DIFY_TEST_USER,
    )


@pytest.mark.asyncio
async def test_first_and_followup_messages_use_confirmed_request_contract_and_repository_context(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="imaging_demo.dify")
    captured: list[tuple[dict[str, object], dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat-messages"
        body = cast(dict[str, object], json.loads(request.content))
        captured.append((body, dict(request.headers)))
        call = len(captured)
        resource = _resource(segment_id=f"segment-{call}")
        stream = _sse(
            {"event": "ping"},
            {"event": "agent_thought", "thought": PRIVATE_THOUGHT},
            {"event": "message_file", "url": PRIVATE_RETRIEVAL_CONTENT},
            {"event": "tts_message", "audio": PRIVATE_RETRIEVAL_CONTENT},
            {
                "event": "agent_message",
                "answer": f"<think>{PRIVATE_THOUGHT}</think>回答{call}-A",
            },
            {"event": "message", "answer": "B"},
            {"event": "future_event<bad>", "raw": PRIVATE_RETRIEVAL_CONTENT},
            _message_end(
                resources=[resource, dict(resource)],
                message_id=f"provider-message-{call}",
            ),
        )
        return _raw_response(
            stream,
            headers={"Content-Type": "text/event-stream"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as provider_client:
        adapter = _adapter(provider_client)
        settings = Settings(
            app_env="dify_test",
            dify_provider="dify_test",
            knowledge_version="DIFY-UNCLEANED-TEST",
            dify_api_base_url=DIFY_CHATFLOW_API_BASE_URL,
            dify_api_key=SYNTHETIC_KEY,
            dify_expected_dataset_id=EXPECTED_DATASET,
        )
        app = create_app(
            settings=settings,
            repository=InMemoryConversationRepository(),
            dify_gateway=adapter,
        )
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as api:
            created = await api.post("/api/v1/conversations", json={"title": "Dify 上下文"})
            conversation_id = created.json()["conversation"]["id"]
            first = await api.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                json={"content": "首期覆盖哪些体验阶段？"},
            )
            second = await api.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                json={"content": "继续说明拍中阶段"},
            )
            messages = await api.get(f"/api/v1/conversations/{conversation_id}/messages")
            events = await api.get(f"/api/v1/conversations/{conversation_id}/events")

    assert first.status_code == second.status_code == 200
    first_answer = first.json()["assistantMessage"]["content"]["answer"]
    assert first_answer["status"] == "unverified"
    assert first_answer["answer"] == "回答1-AB"
    assert first_answer["provider"] == "DifyTest"
    assert first_answer["providerConversationId"] == "provider-conversation-1"
    assert len(first_answer["citations"]) == 1
    citation = first_answer["citations"][0]
    assert citation["dataStatus"] == "unverified"
    assert citation["ruleVersion"] is None
    assert citation["providerDatasetId"] == EXPECTED_DATASET
    assert "平台检索定位，不是原始文档正式定位" in citation["sourceLocator"]

    assert captured[0][0] == {
        "inputs": {},
        "query": "首期覆盖哪些体验阶段？",
        "response_mode": "streaming",
        "user": DIFY_TEST_USER,
        "auto_generate_name": False,
    }
    assert captured[1][0]["conversation_id"] == "provider-conversation-1"
    assert captured[1][0]["query"] == "继续说明拍中阶段"
    assert "files" not in captured[0][0]
    assert "workflow_id" not in captured[0][0]
    assert captured[0][1]["x-trace-id"] == first.json()["requestId"]
    assert captured[1][1]["x-trace-id"] == second.json()["requestId"]
    assert captured[0][1]["accept-encoding"] == "identity"
    assert captured[1][1]["accept-encoding"] == "identity"
    assert captured[0][1]["authorization"] == f"Bearer {SYNTHETIC_KEY}"

    serialized = first.text + second.text + messages.text + events.text
    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert PRIVATE_THOUGHT not in serialized
    assert PRIVATE_RETRIEVAL_CONTENT not in serialized
    assert PRIVATE_THOUGHT not in log_text
    assert PRIVATE_RETRIEVAL_CONTENT not in log_text
    assert "future_event_bad_" in log_text
    assert [item["role"] for item in messages.json()["items"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]


@pytest.mark.asyncio
async def test_followup_rejects_provider_conversation_switch_before_saving_assistant() -> None:
    captured_bodies: list[dict[str, object]] = []
    responses = iter(
        (
            _sse(
                {"event": "agent_message", "answer": "首次回答"},
                _message_end(
                    resources=[_resource()],
                    conversation_id="provider-conversation-expected",
                    message_id="provider-message-first",
                ),
            ),
            _sse(
                {"event": "agent_message", "answer": "不可保存的串线回答"},
                _message_end(
                    resources=[_resource(segment_id="segment-2")],
                    conversation_id="provider-conversation-hijacked",
                    message_id="provider-message-hijacked",
                ),
            ),
        )
    )

    def handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(cast(dict[str, object], json.loads(request.content)))
        return _raw_response(next(responses))

    repository = InMemoryConversationRepository()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as provider_client:
        app = create_app(
            settings=Settings(
                app_env="dify_test",
                dify_provider="dify_test",
                knowledge_version="DIFY-UNCLEANED-TEST",
                dify_api_base_url=DIFY_CHATFLOW_API_BASE_URL,
                dify_api_key=SYNTHETIC_KEY,
                dify_expected_dataset_id=EXPECTED_DATASET,
            ),
            repository=repository,
            dify_gateway=_adapter(provider_client),
        )
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as api:
            created = await api.post("/api/v1/conversations", json={"title": "会话防串线"})
            conversation_id = created.json()["conversation"]["id"]
            first = await api.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                json={"content": "首期覆盖哪些体验阶段？"},
            )
            switched = await api.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                json={"content": "继续说明拍中阶段"},
            )
            messages = await api.get(f"/api/v1/conversations/{conversation_id}/messages")

    assert first.status_code == 200
    assert captured_bodies[1]["conversation_id"] == "provider-conversation-expected"
    assert switched.status_code == 502
    assert switched.json()["error"]["code"] == "DIFY_CONVERSATION_MISMATCH"
    assert "provider-conversation-expected" not in switched.text
    assert "provider-conversation-hijacked" not in switched.text
    assert [item["role"] for item in messages.json()["items"]] == [
        "user",
        "assistant",
        "user",
    ]


@pytest.mark.asyncio
async def test_message_replace_discards_previous_answer_text() -> None:
    stream = _sse(
        {"event": "agent_message", "answer": "旧内容"},
        {"event": "message_replace", "answer": "替换后的完整内容"},
        _message_end(resources=[_resource()]),
    )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: _raw_response(stream)),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(_adapter(client))

    assert answer.status is AnswerStatus.UNVERIFIED
    assert answer.answer == "替换后的完整内容"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider_answer", "expected_answer"),
    [
        (
            f"<think>{PRIVATE_THOUGHT}",
            "未清洗 Dify 测试知识库返回了检索命中。",
        ),
        ("公开回答</think>", "公开回答"),
    ],
    ids=["unclosed-reasoning", "stray-end-tag"],
)
async def test_provider_reasoning_markup_never_leaves_adapter(
    provider_answer: str,
    expected_answer: str,
) -> None:
    stream = _sse(
        {"event": "message", "answer": provider_answer},
        _message_end(resources=[_resource()]),
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: _raw_response(stream)),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(_adapter(client))

    assert answer.status is AnswerStatus.UNVERIFIED
    assert answer.answer == expected_answer
    assert "<think" not in answer.answer.casefold()
    assert "</think" not in answer.answer.casefold()


@pytest.mark.asyncio
async def test_sse_citations_take_priority_without_history_request() -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method != "POST":
            raise AssertionError("SSE citations must not trigger GET /messages")
        return _raw_response(
            _sse(
                {"event": "message", "answer": "SSE 命中"},
                _message_end(resources=[_resource()]),
            )
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(_adapter(client))

    assert answer.status is AnswerStatus.UNVERIFIED
    assert methods == ["POST"]


@pytest.mark.asyncio
async def test_history_fallback_uses_exact_message_and_discards_sensitive_fields(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="imaging_demo.dify")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST":
            return _raw_response(
                _sse(
                    {"event": "message", "answer": "只使用当前 SSE 回答"},
                    _message_end(),
                )
            )
        assert request.url.path == "/v1/messages"
        return _json_response(
            _history_response(
                _history_message(
                    message_id="newer-unrelated-message",
                    resources=[_resource(segment_id="wrong-segment")],
                ),
                _history_message(resources=[_resource(segment_id="exact-segment")]),
            )
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(_adapter(client))

    assert answer.status is AnswerStatus.UNVERIFIED
    assert answer.answer == "只使用当前 SSE 回答"
    assert len(answer.citations) == 1
    assert (
        answer.citations[0].knowledge_id
        == f"dify:{EXPECTED_DATASET}:document-1:exact-segment"
    )
    assert answer.citations[0].provider_segment_id == "exact-segment"
    assert answer.provider_conversation_id == "provider-conversation-1"
    assert answer.provider_message_id == "provider-message-1"
    assert [request.method for request in requests] == ["POST", "GET"]
    query = requests[1].url.params
    assert query["conversation_id"] == "provider-conversation-1"
    assert query["user"] == DIFY_TEST_USER
    assert query["limit"] == "20"
    assert requests[1].headers["x-trace-id"] == "req-dify-test"
    assert requests[1].headers["accept-encoding"] == "identity"

    serialized = answer.model_dump_json()
    log_text = "\n".join(record.getMessage() for record in caplog.records)
    for private_value in (
        PRIVATE_HISTORY_ANSWER,
        PRIVATE_HISTORY_QUERY,
        PRIVATE_HISTORY_INPUT,
        PRIVATE_RETRIEVAL_CONTENT,
    ):
        assert private_value not in serialized
        assert private_value not in log_text


@pytest.mark.asyncio
async def test_history_fallback_polls_at_most_three_times_until_exact_message_exists() -> None:
    post_count = 0
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_count, get_count
        if request.method == "POST":
            post_count += 1
            return _raw_response(_sse({"event": "message", "answer": "延迟引用"}, _message_end()))
        get_count += 1
        if get_count < 3:
            return _json_response(
                _history_response(
                    _history_message(message_id=f"unrelated-{get_count}")
                )
            )
        return _json_response(
            _history_response(_history_message(resources=[_resource()]))
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(
            _adapter(
                client,
                limits=DifyStreamLimits(history_poll_interval_seconds=0.001),
            )
        )

    assert answer.status is AnswerStatus.UNVERIFIED
    assert post_count == 1
    assert get_count == 3


@pytest.mark.asyncio
async def test_history_fallback_never_uses_same_message_id_from_other_conversation() -> None:
    post_count = 0
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_count, get_count
        if request.method == "POST":
            post_count += 1
            return _raw_response(_sse({"event": "message", "answer": "不可放行"}, _message_end()))
        get_count += 1
        return _json_response(
            _history_response(
                _history_message(
                    conversation_id="other-conversation",
                    resources=[_resource()],
                )
            )
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(
            _adapter(
                client,
                limits=DifyStreamLimits(history_poll_interval_seconds=0.001),
            )
        )

    assert answer.status is AnswerStatus.INSUFFICIENT
    assert answer.citations == []
    assert post_count == 1
    assert get_count == 3


@pytest.mark.asyncio
async def test_exact_history_message_without_citations_is_immediately_insufficient() -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "POST":
            return _raw_response(_sse({"event": "message", "answer": "无引用"}, _message_end()))
        return _json_response(_history_response(_history_message()))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(_adapter(client))

    assert answer.status is AnswerStatus.INSUFFICIENT
    assert answer.citations == []
    assert methods == ["POST", "GET"]


@pytest.mark.asyncio
async def test_node_and_workflow_outputs_are_never_treated_as_citations(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="imaging_demo.dify")
    hidden_node_content = "PRIVATE_NODE_OUTPUT_MUST_NOT_ESCAPE"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return _raw_response(
                _sse(
                    {
                        "event": "node_finished",
                        "data": {
                            "outputs": {
                                "retriever_resources": [
                                    {**_resource(), "content": hidden_node_content}
                                ]
                            }
                        },
                    },
                    {"event": "message", "answer": "节点输出不可作为引用"},
                    _message_end(),
                )
            )
        return _json_response(_history_response(_history_message()))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(_adapter(client))

    assert answer.status is AnswerStatus.INSUFFICIENT
    assert answer.citations == []
    assert hidden_node_content not in answer.model_dump_json()
    assert hidden_node_content not in "\n".join(
        record.getMessage() for record in caplog.records
    )


@pytest.mark.asyncio
async def test_uncleaned_citation_registry_binds_the_server_knowledge_version() -> None:
    stream = _sse(
        {"event": "agent_message", "answer": "测试命中"},
        _message_end(resources=[_resource()]),
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: _raw_response(stream)),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(_adapter(client))

    registry = DifyTestCitationRegistry(
        expected_dataset_id=EXPECTED_DATASET,
        expected_knowledge_version="DIFY-UNCLEANED-TEST",
    )
    assert registry.validate(
        knowledge_version="DIFY-UNCLEANED-TEST",
        citation=answer.citations[0],
    )
    assert not registry.validate(
        knowledge_version="EXTERNAL-KNOWLEDGE-VERSION",
        citation=answer.citations[0],
    )


@pytest.mark.asyncio
async def test_stream_error_is_sanitized_and_post_is_not_retried() -> None:
    request_count = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return _raw_response(
            _sse(
                {
                    "event": "error",
                    "message": f"Bearer {SYNTHETIC_KEY} at C:\\private\\raw.json",
                }
            ),
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _answer(_adapter(client))

    assert error.value.code == "DIFY_STREAM_ERROR"
    assert SYNTHETIC_KEY not in error.value.message
    assert "C:\\private" not in error.value.message
    assert request_count == 1


@pytest.mark.asyncio
async def test_http_error_does_not_leak_provider_body_key_or_path(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="imaging_demo.api")
    private_body = f"Bearer {SYNTHETIC_KEY} at C:\\private\\provider.json"

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(401, text=private_body)
        ),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as provider_client:
        adapter = _adapter(provider_client)
        settings = Settings(
            app_env="dify_test",
            dify_provider="dify_test",
            knowledge_version="DIFY-UNCLEANED-TEST",
            dify_api_base_url=DIFY_CHATFLOW_API_BASE_URL,
            dify_api_key=SYNTHETIC_KEY,
            dify_expected_dataset_id=EXPECTED_DATASET,
        )
        app = create_app(
            settings=settings,
            repository=InMemoryConversationRepository(),
            dify_gateway=adapter,
        )
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as api:
            created = await api.post("/api/v1/conversations", json={"title": "脱敏错误"})
            conversation_id = created.json()["conversation"]["id"]
            response = await api.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                json={"content": "首期覆盖哪些阶段？"},
            )

    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "DIFY_HTTP_ERROR"
    assert response.json()["error"]["details"] == {"statusCode": 401}
    assert SYNTHETIC_KEY not in response.text
    assert private_body not in response.text
    assert SYNTHETIC_KEY not in log_text
    assert private_body not in log_text


@pytest.mark.asyncio
async def test_unexpected_dataset_is_rejected_without_returning_provider_content() -> None:
    stream = _sse(
        {"event": "agent_message", "answer": "不可展示的回答"},
        _message_end(resources=[_resource(dataset_id="dataset-not-allowed")]),
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: _raw_response(stream)),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _answer(_adapter(client))

    assert error.value.code == "DIFY_DATASET_MISMATCH"
    assert "dataset-not-allowed" not in error.value.message
    assert "不可展示" not in error.value.message


@pytest.mark.asyncio
async def test_history_dataset_mismatch_returns_502_without_saving_assistant(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="imaging_demo.api")
    repository = InMemoryConversationRepository()
    post_count = 0
    get_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_count, get_count
        if request.method == "POST":
            post_count += 1
            return _raw_response(
                _sse({"event": "message", "answer": "不可保存的回答"}, _message_end())
            )
        get_count += 1
        return _json_response(
            _history_response(
                _history_message(
                    resources=[_resource(dataset_id="dataset-not-allowed")]
                )
            )
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as provider_client:
        app = create_app(
            settings=Settings(
                app_env="dify_test",
                dify_provider="dify_test",
                knowledge_version="DIFY-UNCLEANED-TEST",
                dify_api_base_url=DIFY_CHATFLOW_API_BASE_URL,
                dify_api_key=SYNTHETIC_KEY,
                dify_expected_dataset_id=EXPECTED_DATASET,
            ),
            repository=repository,
            dify_gateway=_adapter(provider_client),
        )
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as api:
            created = await api.post(
                "/api/v1/conversations",
                json={"title": "历史引用 Dataset 防护"},
            )
            conversation_id = created.json()["conversation"]["id"]
            response = await api.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                json={"content": "查询知识库"},
            )
            messages = await api.get(
                f"/api/v1/conversations/{conversation_id}/messages"
            )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "DIFY_DATASET_MISMATCH"
    assert [item["role"] for item in messages.json()["items"]] == ["user"]
    assert post_count == 1
    assert get_count == 1
    serialized = response.text + messages.text + "\n".join(
        record.getMessage() for record in caplog.records
    )
    assert "dataset-not-allowed" not in serialized
    assert PRIVATE_HISTORY_ANSWER not in serialized
    assert PRIVATE_RETRIEVAL_CONTENT not in serialized


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("history_response", "limits", "expected_code"),
    [
        (_raw_response("{not-json}"), DifyStreamLimits(), "DIFY_HISTORY_INVALID"),
        (
            _json_response({"data": "not-a-list"}),
            DifyStreamLimits(),
            "DIFY_HISTORY_INVALID",
        ),
        (
            _json_response(
                _history_response(
                    _history_message(resources=[{"dataset_id": EXPECTED_DATASET}])
                )
            ),
            DifyStreamLimits(),
            "DIFY_HISTORY_INVALID",
        ),
    ],
    ids=["malformed-json", "invalid-envelope", "invalid-resource"],
)
async def test_history_invalid_responses_are_sanitized(
    history_response: httpx.Response,
    limits: DifyStreamLimits,
    expected_code: str,
) -> None:
    post_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_count
        if request.method == "POST":
            post_count += 1
            return _raw_response(_sse({"event": "message", "answer": "回答"}, _message_end()))
        return history_response

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _answer(_adapter(client, limits=limits))

    assert error.value.code == expected_code
    assert error.value.status_code == 502
    assert PRIVATE_HISTORY_ANSWER not in error.value.message
    assert PRIVATE_RETRIEVAL_CONTENT not in error.value.message
    assert post_count == 1


@pytest.mark.asyncio
async def test_history_response_size_is_bounded_on_raw_bytes() -> None:
    provider_stream = CountingByteStream([b"12345678", b"abcdefgh", b"x" * 102_400])
    post_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_count
        if request.method == "POST":
            post_count += 1
            return _raw_response(_sse({"event": "message", "answer": "回答"}, _message_end()))
        return httpx.Response(200, stream=provider_stream)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _answer(
                _adapter(
                    client,
                    limits=DifyStreamLimits(max_history_response_bytes=10),
                )
            )

    assert error.value.code == "DIFY_HISTORY_LIMIT_EXCEEDED"
    assert error.value.details == {"limit": "responseBytes"}
    assert post_count == 1
    assert provider_stream.yield_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("content_encoding", ["gzip", "deflate"])
async def test_history_rejects_compression_before_reading_body(
    content_encoding: str,
) -> None:
    provider_stream = CountingByteStream([_compressed_bomb(content_encoding)])
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "POST":
            return _raw_response(_sse({"event": "message", "answer": "回答"}, _message_end()))
        return httpx.Response(
            200,
            stream=provider_stream,
            headers={"Content-Encoding": content_encoding},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _answer(_adapter(client))

    assert error.value.code == "DIFY_HISTORY_CONTENT_ENCODING_UNSUPPORTED"
    assert methods == ["POST", "GET"]
    assert provider_stream.yield_count == 0


@pytest.mark.asyncio
async def test_history_timeout_is_bounded_and_post_is_not_retried() -> None:
    post_count = 0
    get_count = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_count, get_count
        if request.method == "POST":
            post_count += 1
            return _raw_response(_sse({"event": "message", "answer": "回答"}, _message_end()))
        get_count += 1
        await asyncio.sleep(0.05)
        return _json_response(_history_response(_history_message()))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _answer(
                _adapter(
                    client,
                    limits=DifyStreamLimits(history_poll_budget_seconds=0.01),
                )
            )

    assert error.value.code == "DIFY_HISTORY_TIMEOUT"
    assert post_count == 1
    assert get_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "limits", "expected_code"),
    [
        ("data: {not-json}\n\n", DifyStreamLimits(), "DIFY_STREAM_INVALID"),
        (
            _sse({"event": "agent_message", "answer": "没有结束"}),
            DifyStreamLimits(),
            "DIFY_STREAM_INCOMPLETE",
        ),
        (
            _sse(
                {"event": "agent_message", "answer": "超过四个字符"},
                _message_end(resources=[_resource()]),
            ),
            DifyStreamLimits(max_answer_chars=4),
            "DIFY_STREAM_LIMIT_EXCEEDED",
        ),
        (
            _sse({"event": "ping"}, {"event": "ping"}, _message_end()),
            DifyStreamLimits(max_events=2),
            "DIFY_STREAM_LIMIT_EXCEEDED",
        ),
        (
            _sse(_message_end(resources=[_resource(), _resource(segment_id="segment-2")])),
            DifyStreamLimits(max_citations=1),
            "DIFY_STREAM_LIMIT_EXCEEDED",
        ),
        (
            _sse({"event": "ping"}, _message_end()),
            DifyStreamLimits(max_response_bytes=10),
            "DIFY_STREAM_LIMIT_EXCEEDED",
        ),
        (
            "data: 123456789\n\n",
            DifyStreamLimits(max_line_bytes=10),
            "DIFY_STREAM_LIMIT_EXCEEDED",
        ),
        (
            "data: 1234\ndata: 5678\n\n",
            DifyStreamLimits(max_line_bytes=100, max_event_bytes=8),
            "DIFY_STREAM_LIMIT_EXCEEDED",
        ),
        (
            "data: 1234\nignored-line\n\n",
            DifyStreamLimits(
                max_buffered_bytes=10,
                max_line_bytes=100,
                max_event_bytes=100,
            ),
            "DIFY_STREAM_LIMIT_EXCEEDED",
        ),
    ],
    ids=[
        "malformed-json",
        "missing-end",
        "answer-limit",
        "event-limit",
        "citation-limit",
        "response-size-limit",
        "line-buffer-limit",
        "event-buffer-limit",
        "total-buffer-limit",
    ],
)
async def test_stream_validation_and_limits(
    body: str,
    limits: DifyStreamLimits,
    expected_code: str,
) -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: _raw_response(body)),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _answer(_adapter(client, limits=limits))
    assert error.value.code == expected_code


@pytest.mark.asyncio
async def test_no_newline_stream_is_rejected_before_httpx_can_buffer_full_response() -> None:
    provider_stream = CountingByteStream(
        [b"12345678", b"abcdefgh", b"x" * 102_400]
    )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                stream=provider_stream,
                headers={"Content-Type": "text/event-stream"},
            )
        ),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _answer(
                _adapter(
                    client,
                    limits=DifyStreamLimits(
                        max_response_bytes=10,
                        max_line_bytes=1_000,
                    ),
                )
            )

    assert error.value.code == "DIFY_STREAM_LIMIT_EXCEEDED"
    assert error.value.details == {"limit": "responseBytes"}
    assert provider_stream.yield_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("content_encoding", ["gzip", "deflate"])
async def test_sse_rejects_compressed_bomb_before_reading_response_body(
    content_encoding: str,
) -> None:
    provider_stream = CountingByteStream([_compressed_bomb(content_encoding)])
    request_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        request_headers.update(request.headers)
        return httpx.Response(
            200,
            stream=provider_stream,
            headers={
                "Content-Encoding": content_encoding,
                "Content-Type": "text/event-stream",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        with pytest.raises(DomainError) as error:
            await _answer(_adapter(client))

    assert error.value.code == "DIFY_CONTENT_ENCODING_UNSUPPORTED"
    assert error.value.details == {}
    assert request_headers["accept-encoding"] == "identity"
    assert provider_stream.yield_count == 0


@pytest.mark.asyncio
async def test_uncleaned_status_mapping_never_promotes_hits_to_confirmed_success() -> None:
    responses = iter(
        (
            _sse(
                {"event": "agent_message", "answer": "Dify 给出的正式数值"},
                _message_end(resources=[_resource()]),
            ),
            _sse(
                {"event": "agent_message", "answer": "重复片段"},
                _message_end(resources=[_resource(), _resource()]),
            ),
            _sse(
                {"event": "agent_message", "answer": "两个不同片段"},
                _message_end(
                    resources=[_resource(), _resource(segment_id="segment-2")]
                ),
            ),
        )
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return _raw_response(next(responses))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        adapter = _adapter(client)
        formal = await _answer(
            adapter,
            query=_query("请给出正式阈值和具体正式分数", intent=Intent.RULE_QUESTION),
        )
        duplicate_conflict = await _answer(
            adapter,
            query=_query("测试规则冲突：两个版本哪个正确？", intent=Intent.RULE_QUESTION),
        )
        distinct_conflict = await _answer(
            adapter,
            query=_query("测试规则冲突：两个版本哪个正确？", intent=Intent.RULE_QUESTION),
        )

    assert formal.status is AnswerStatus.INSUFFICIENT
    assert formal.citations == []
    assert "Dify 给出的正式数值" not in formal.answer
    assert duplicate_conflict.status is AnswerStatus.INSUFFICIENT
    assert duplicate_conflict.citations == []
    assert distinct_conflict.status is AnswerStatus.CONFLICT
    assert len({item.knowledge_id for item in distinct_conflict.citations}) == 2
    assert {item.data_status.value for item in distinct_conflict.citations} == {"unverified"}


@pytest.mark.asyncio
async def test_unsupported_action_is_blocked_locally_without_dify_post() -> None:
    request_count = 0

    def forbidden_handler(_: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        raise AssertionError("Unsupported action must not call Dify")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(forbidden_handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        answer = await _answer(
            _adapter(client),
            query=_query("请直接发布正式报告", intent=Intent.UNSUPPORTED),
        )

    assert answer.status is AnswerStatus.UNSUPPORTED
    assert answer.citations == []
    assert request_count == 0


@pytest.mark.asyncio
async def test_readiness_requires_chatflow_mode_retriever_and_empty_inputs() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        assert request.headers["authorization"] == f"Bearer {SYNTHETIC_KEY}"
        assert request.headers["accept-encoding"] == "identity"
        assert "x-trace-id" not in request.headers
        if request.url.path == "/v1/info":
            return _json_response({"mode": DIFY_CHATFLOW_MODE})
        if request.url.path == "/v1/parameters":
            return _json_response(
                {
                    "retriever_resource": {"enabled": True},
                    "user_input_form": [],
                }
            )
        raise AssertionError(f"Unexpected readiness URL: {request.url.path}")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        adapter = _adapter(client)
        assert await adapter.check_ready() is True

    assert paths == ["/v1/info", "/v1/parameters"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "info,parameters",
    [
        (
            {"mode": "chat"},
            {"retriever_resource": {"enabled": True}, "user_input_form": []},
        ),
        (
            {"mode": "agent-chat"},
            {"retriever_resource": {"enabled": True}, "user_input_form": []},
        ),
        (
            {"mode": DIFY_CHATFLOW_MODE},
            {"retriever_resource": {"enabled": False}, "user_input_form": []},
        ),
        (
            {"mode": DIFY_CHATFLOW_MODE},
            {"retriever_resource": {"enabled": True}, "user_input_form": [{"text": {}}]},
        ),
    ],
)
async def test_readiness_rejects_incompatible_app_contract(
    info: dict[str, object],
    parameters: dict[str, object],
) -> None:
    responses = iter((info, parameters))

    def handler(_: httpx.Request) -> httpx.Response:
        return _json_response(next(responses))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        assert await _adapter(client).check_ready() is False


@pytest.mark.asyncio
async def test_readiness_body_is_bounded_while_streaming_without_newlines() -> None:
    provider_stream = CountingByteStream(
        [b"12345678", b"abcdefgh", b"x" * 102_400]
    )
    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        return httpx.Response(200, stream=provider_stream)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        assert await _adapter(
            client,
            limits=DifyStreamLimits(max_event_bytes=10),
        ).check_ready() is False

    assert requested_paths == ["/v1/info"]
    assert provider_stream.yield_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("content_encoding", ["gzip", "deflate"])
async def test_readiness_rejects_compressed_bomb_before_reading_response_body(
    content_encoding: str,
) -> None:
    provider_stream = CountingByteStream([_compressed_bomb(content_encoding)])
    requested_paths: list[str] = []
    request_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        request_headers.update(request.headers)
        return httpx.Response(
            200,
            stream=provider_stream,
            headers={"Content-Encoding": content_encoding},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url=DIFY_CHATFLOW_API_BASE_URL,
    ) as client:
        assert await _adapter(client).check_ready() is False

    assert requested_paths == ["/v1/info"]
    assert request_headers["accept-encoding"] == "identity"
    assert provider_stream.yield_count == 0


@pytest.mark.asyncio
async def test_dify_provider_requires_explicit_profile_before_any_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    network_calls = 0

    def forbidden_network(request: httpx.Request) -> httpx.Response:
        nonlocal network_calls
        network_calls += 1
        raise AssertionError(f"Unexpected network request: {request.method}")

    monkeypatch.setattr(
        httpx,
        "AsyncHTTPTransport",
        lambda *args, **kwargs: httpx.MockTransport(forbidden_network),
    )
    app = create_app(
        settings=Settings(
            app_env="development",
            dify_provider="dify_test",
            dify_api_base_url=DIFY_CHATFLOW_API_BASE_URL,
            dify_api_key=SYNTHETIC_KEY,
            dify_expected_dataset_id=EXPECTED_DATASET,
        ),
        repository=InMemoryConversationRepository(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        ready = await client.get("/api/v1/health/ready")

    assert ready.status_code == 503
    assert ready.json()["provider"] == "Dify (未配置)"
    assert network_calls == 0


def test_settings_repr_does_not_expose_dify_key() -> None:
    settings = Settings(dify_api_key=SYNTHETIC_KEY)
    assert SYNTHETIC_KEY not in repr(settings)


def test_dify_knowledge_version_default_requires_both_profile_switches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DIFY_PROVIDER", "dify_test")
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("KNOWLEDGE_VERSION", raising=False)
    assert Settings.from_env().knowledge_version == "DEMO-KNOWLEDGE-2026-08-04"

    monkeypatch.setenv("APP_ENV", "dify_test")
    assert Settings.from_env().knowledge_version == "DIFY-UNCLEANED-TEST"

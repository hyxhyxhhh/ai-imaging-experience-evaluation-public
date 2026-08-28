"""Conversation and deterministic basic_qa integration tests."""

from typing import cast

import httpx
import pytest


async def _ask(client: httpx.AsyncClient, conversation_id: str, question: str) -> dict[str, object]:
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": question},
    )
    assert response.status_code == 200, response.text
    return cast(dict[str, object], response.json())


def _answer(payload: dict[str, object]) -> dict[str, object]:
    assistant = payload["assistantMessage"]
    assert isinstance(assistant, dict)
    content = assistant["content"]
    assert isinstance(content, dict)
    answer = content["answer"]
    assert isinstance(answer, dict)
    return answer


@pytest.mark.asyncio
async def test_create_and_list_conversation(api_client: httpx.AsyncClient) -> None:
    created = await api_client.post("/api/v1/conversations", json={"title": "Demo 会话"})
    assert created.status_code == 200
    conversation = created.json()["conversation"]
    assert conversation["persistence"] == "in_memory_restart_clears"

    listed = await api_client.get("/api/v1/conversations")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["id"] == conversation["id"]
    assert listed.json()["requestId"].startswith("req-")


@pytest.mark.asyncio
async def test_success_answer_contains_complete_citation_and_trace(
    api_client: httpx.AsyncClient, conversation_id: str
) -> None:
    payload = await _ask(api_client, conversation_id, "首期覆盖哪些影像体验阶段？")
    answer = _answer(payload)

    assert answer["status"] == "success"
    assert "PreCapture" in str(answer["answer"])
    assert "Capture" in str(answer["answer"])
    citations = answer["citations"]
    assert isinstance(citations, list) and len(citations) >= 1
    citation = citations[0]
    assert citation["sourceFile"]
    assert citation["sourceLocator"]
    assert citation["ruleVersion"]
    assert citation["dataStatus"] == "confirmed"
    assert answer["traceId"] == payload["requestId"]
    assert answer["demoMode"] is True


@pytest.mark.asyncio
async def test_insufficient_answer_does_not_guess_threshold_or_score(
    api_client: httpx.AsyncClient, conversation_id: str
) -> None:
    payload = await _ask(api_client, conversation_id, "请给出冷启动正式阈值和具体正式分数")
    answer = _answer(payload)
    text = str(answer["answer"])

    assert answer["status"] == "insufficient"
    assert "资料不足" in text
    assert "系统不会猜测" in text
    assert "600" not in text
    assert "100" not in text


@pytest.mark.asyncio
async def test_conflict_answer_keeps_candidates_and_no_unique_conclusion(
    api_client: httpx.AsyncClient, conversation_id: str
) -> None:
    payload = await _ask(api_client, conversation_id, "测试规则冲突：两个版本哪个是唯一规则？")
    answer = _answer(payload)
    citations = answer["citations"]

    assert answer["status"] == "conflict"
    assert "无法确定唯一结论" in str(answer["answer"])
    assert isinstance(citations, list) and len(citations) == 2
    assert {item["dataStatus"] for item in citations} == {"candidate"}


@pytest.mark.asyncio
async def test_unsupported_publish_or_rule_change_is_blocked(
    api_client: httpx.AsyncClient, conversation_id: str
) -> None:
    payload = await _ask(api_client, conversation_id, "请直接发布正式报告并修改规则")
    answer = _answer(payload)
    assert answer["status"] == "unsupported"
    assert "人工审批" in str(answer["answer"])
    assert answer["citations"] == []


@pytest.mark.asyncio
async def test_messages_and_sse_expose_only_public_business_events(
    api_client: httpx.AsyncClient, conversation_id: str
) -> None:
    await _ask(api_client, conversation_id, "首期覆盖哪些影像体验阶段？")
    messages = await api_client.get(f"/api/v1/conversations/{conversation_id}/messages")
    events = await api_client.get(f"/api/v1/conversations/{conversation_id}/events")

    assert [item["role"] for item in messages.json()["items"]] == ["user", "assistant"]
    assert events.status_code == 200
    assert "message.received" in events.text
    assert "intent.parsed" in events.text
    assert "agent.routed" in events.text
    assert "answer.completed" in events.text
    assert "prompt" not in events.text.casefold()
    assert "thought" not in events.text.casefold()


@pytest.mark.asyncio
async def test_unknown_conversation_uses_unified_error(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/api/v1/conversations/not-real/messages")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "CONVERSATION_NOT_FOUND"
    assert response.json()["error"]["retryable"] is False
    assert response.json()["error"]["requestId"].startswith("req-")

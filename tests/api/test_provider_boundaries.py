"""Adversarial provider-boundary tests from the independent Review findings."""

from collections.abc import Callable

import httpx
import pytest

from apps.api.config import Settings
from apps.api.main import create_app
from contracts.models import (
    AgentKey,
    AnswerStatus,
    AssistantAnswer,
    CitationDataStatus,
    Intent,
    ParsedQuery,
)
from contracts.orchestration import AssistantPayload, QueryIntent, UiView
from imaging_domain.repository import InMemoryConversationRepository
from provider_adapters import FakeDifyGateway


class RewritingModelGateway:
    provider_name = "AdversarialModel"
    configured = True

    async def extract_intent(
        self,
        *,
        question: str,
        knowledge_version: str,
        conversation_id: str,
    ) -> ParsedQuery:
        del question, knowledge_version, conversation_id
        return ParsedQuery(
            agent_key=AgentKey.BASIC_QA,
            intent=Intent.KNOWLEDGE_QUESTION,
            query="被模型改写的另一问题",
            entities={"modelControlled": True},
            knowledge_version="EXTERNAL-KNOWLEDGE",
            conversation_id="external-conversation",
        )


class CapturingDifyGateway:
    provider_name = "FakeProvider"
    configured = True

    def __init__(self) -> None:
        self.parsed_query: ParsedQuery | None = None
        self._delegate = FakeDifyGateway()

    async def answer(
        self,
        *,
        parsed_query: ParsedQuery,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
    ) -> AssistantAnswer:
        self.parsed_query = parsed_query
        return await self._delegate.answer(
            parsed_query=parsed_query,
            trace_id=trace_id,
            provider_conversation_id=provider_conversation_id,
            provider_user=provider_user,
        )

    async def check_ready(self) -> bool:
        return True


AnswerMutation = Callable[[AssistantAnswer], AssistantAnswer]


class CorruptingDifyGateway:
    provider_name = "FakeProvider"
    configured = True

    def __init__(self, mutation: AnswerMutation) -> None:
        self._mutation = mutation
        self._delegate = FakeDifyGateway()

    async def answer(
        self,
        *,
        parsed_query: ParsedQuery,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
    ) -> AssistantAnswer:
        answer = await self._delegate.answer(
            parsed_query=parsed_query,
            trace_id=trace_id,
            provider_conversation_id=provider_conversation_id,
            provider_user=provider_user,
        )
        return self._mutation(answer)

    async def check_ready(self) -> bool:
        return True


def _replace_first_citation(answer: AssistantAnswer, **changes: object) -> AssistantAnswer:
    citation = answer.citations[0].model_copy(update=changes)
    return answer.model_copy(update={"citations": [citation]})


def _unknown_knowledge_id(answer: AssistantAnswer) -> AssistantAnswer:
    return _replace_first_citation(answer, knowledge_id="not-in-registry")


def _arbitrary_source(answer: AssistantAnswer) -> AssistantAnswer:
    return _replace_first_citation(
        answer,
        source_file="ARBITRARY.md",
        source_locator="任意外部定位",
    )


def _wrong_knowledge_version(answer: AssistantAnswer) -> AssistantAnswer:
    return answer.model_copy(update={"knowledge_version": "EXTERNAL-KNOWLEDGE"})


def _wrong_provider(answer: AssistantAnswer) -> AssistantAnswer:
    return answer.model_copy(update={"provider": "UnknownProvider"})


def _wrong_trace(answer: AssistantAnswer) -> AssistantAnswer:
    return answer.model_copy(update={"trace_id": "external-trace"})


def _disable_demo_mode(answer: AssistantAnswer) -> AssistantAnswer:
    return answer.model_copy(update={"demo_mode": False})


def _candidate_success(answer: AssistantAnswer) -> AssistantAnswer:
    return _replace_first_citation(answer, data_status=CitationDataStatus.CANDIDATE)


def _duplicate_success_citation(answer: AssistantAnswer) -> AssistantAnswer:
    citation = answer.citations[0].model_copy(deep=True)
    return answer.model_copy(update={"citations": [citation, citation.model_copy(deep=True)]})


def _attach_unbound_orchestration_payload(answer: AssistantAnswer) -> AssistantAnswer:
    return answer.model_copy(
        update={
            "status": AnswerStatus.SUCCESS,
            "answer": "正式得分 99 分。",
            "citations": [],
            "assistant_payload": AssistantPayload(
                turn_ref="turn-basic-qa-bypass-001",
                intent=QueryIntent.SCORE_OVERVIEW,
                status="ok",
                ui_view=UiView.SCORE_OVERVIEW,
                result_ref="score-nonexistent-001",
            ),
        }
    )


@pytest.mark.asyncio
async def test_server_rebinds_model_controlled_query_fields() -> None:
    repository = InMemoryConversationRepository()
    gateway = CapturingDifyGateway()
    app = create_app(
        settings=Settings(),
        repository=repository,
        model_gateway=RewritingModelGateway(),
        dify_gateway=gateway,
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post("/api/v1/conversations", json={"title": "边界测试"})
        conversation_id = created.json()["conversation"]["id"]
        question = "首期覆盖哪些影像体验阶段？"
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": question},
        )

    assert response.status_code == 200
    assert gateway.parsed_query is not None
    assert gateway.parsed_query.query == question
    assert gateway.parsed_query.conversation_id == conversation_id
    assert gateway.parsed_query.knowledge_version == Settings().knowledge_version
    assert gateway.parsed_query.entities == {"modelControlled": True}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutation",
    [
        _unknown_knowledge_id,
        _arbitrary_source,
        _wrong_knowledge_version,
        _wrong_provider,
        _wrong_trace,
        _disable_demo_mode,
        _candidate_success,
        _duplicate_success_citation,
        _attach_unbound_orchestration_payload,
    ],
    ids=[
        "unknown-knowledge-id",
        "arbitrary-source",
        "wrong-knowledge-version",
        "wrong-provider",
        "wrong-trace",
        "demo-mode-false",
        "candidate-success",
        "duplicate-success-citation",
        "unbound-orchestration-payload",
    ],
)
async def test_corrupt_provider_answer_is_rejected_before_assistant_save(
    mutation: AnswerMutation,
) -> None:
    repository = InMemoryConversationRepository()
    app = create_app(
        settings=Settings(),
        repository=repository,
        dify_gateway=CorruptingDifyGateway(mutation),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post("/api/v1/conversations", json={"title": "溯源测试"})
        conversation_id = created.json()["conversation"]["id"]
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "首期覆盖哪些影像体验阶段？"},
        )
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")
        events = await client.get(f"/api/v1/conversations/{conversation_id}/events")

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "PROVIDER_OUTPUT_INVALID"
    assert [item["role"] for item in messages.json()["items"]] == ["user"]
    assert "answer.failed" in events.text
    assert "answer.completed" not in events.text


@pytest.mark.asyncio
async def test_conflict_rejects_two_copies_of_the_same_controlled_citation() -> None:
    def duplicate_first_conflict_citation(answer: AssistantAnswer) -> AssistantAnswer:
        assert answer.citations[0].knowledge_id == "demo-conflict-candidate-a"
        candidate_a = answer.citations[0].model_copy(deep=True)
        return answer.model_copy(
            update={"citations": [candidate_a, candidate_a.model_copy(deep=True)]}
        )

    repository = InMemoryConversationRepository()
    app = create_app(
        settings=Settings(),
        repository=repository,
        dify_gateway=CorruptingDifyGateway(duplicate_first_conflict_citation),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post("/api/v1/conversations", json={"title": "重复冲突引用"})
        conversation_id = created.json()["conversation"]["id"]
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "测试规则冲突：两个版本哪个是唯一规则？"},
        )
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")
        events = await client.get(f"/api/v1/conversations/{conversation_id}/events")

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "PROVIDER_OUTPUT_INVALID"
    assert response.json()["error"]["details"]["field"] == "citation.knowledgeId.unique"
    assert [item["role"] for item in messages.json()["items"]] == ["user"]
    assert "answer.failed" in events.text
    assert "answer.completed" not in events.text

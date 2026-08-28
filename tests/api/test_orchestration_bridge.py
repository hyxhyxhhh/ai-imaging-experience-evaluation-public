"""Adversarial coverage for the Dify-centered orchestration bridge."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import NoReturn, cast

import httpx
import pytest

from apps.api.config import Settings
from apps.api.main import create_app
from contracts.business import (
    BusinessCapability,
    BusinessCapabilityResult,
    BusinessResultSnapshot,
    BusinessResultStatus,
    ClarificationData,
    ScoreOverviewData,
)
from contracts.models import AnswerStatus, AssistantAnswer
from contracts.orchestration import (
    AssistantPayload,
    AssistantPayloadStatus,
    ContextUpdates,
    ControlledPageContext,
    QueryIntent,
    UiView,
)
from imaging_domain.business import (
    FakeBusinessCapabilityGateway,
    InMemoryBusinessResultRepository,
)
from imaging_domain.errors import DomainError
from imaging_domain.identity import derive_provider_user
from imaging_domain.repository import InMemoryConversationRepository
from provider_adapters.orchestration_fake import FakeOrchestrationDifyGateway

SYNTHETIC_TOOL_TOKEN = "synthetic-tool-token-that-is-long-enough"
SYNTHETIC_PROVIDER_SECRET = "synthetic-provider-user-secret"


def _settings(*, tool_enabled: bool = False) -> Settings:
    return Settings(
        app_env="orchestration_demo",
        dify_provider="fake_orchestration",
        knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
        orchestration_enabled=True,
        provider_user_secret=SYNTHETIC_PROVIDER_SECRET,
        dify_tool_api_enabled=tool_enabled,
        dify_tool_api_token=SYNTHETIC_TOOL_TOKEN if tool_enabled else "",
    )


class ForbiddenModelGateway:
    provider_name = "ForbiddenModel"
    configured = True

    async def extract_intent(self, **_: object) -> NoReturn:
        raise AssertionError("orchestration profile must not call ModelGateway.extract_intent")


class InvalidNonOkBusinessGateway:
    async def execute(self, **_: object) -> BusinessCapabilityResult:
        return BusinessCapabilityResult.model_construct(
            schema_version="business-capability-result.v1",
            turn_ref="turn-synthetic-tool-001",
            source_capability=BusinessCapability.SCORE_QUERY,
            query_intent=QueryIntent.SCORE_OVERVIEW,
            status=BusinessResultStatus.CLARIFICATION_REQUIRED,
            result_ref="score-must-not-display-001",
            summary_facts={"resultValue": 99},
            preview_rows=[],
            evidence_refs=[],
            context_updates=ContextUpdates(),
            ui_view=UiView.SCORE_OVERVIEW,
        )


class CapturingOrchestrationGateway:
    provider_name = "FakeOrchestration"
    configured = True

    def __init__(self, delegate: FakeOrchestrationDifyGateway) -> None:
        self._delegate = delegate
        self.provider_users: list[str] = []
        self.provider_conversations: list[str | None] = []
        self.turn_refs: list[str] = []

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer:
        self.provider_users.append(provider_user)
        self.provider_conversations.append(provider_conversation_id)
        self.turn_refs.append(turn_ref)
        return await self._delegate.answer_orchestrated(
            question=question,
            trace_id=trace_id,
            provider_conversation_id=provider_conversation_id,
            provider_user=provider_user,
            page_context=page_context,
            turn_ref=turn_ref,
        )

    async def check_ready(self) -> bool:
        return True


class ForgingOrchestrationGateway:
    provider_name = "ForgingOrchestration"
    configured = True

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer:
        del question, provider_conversation_id, provider_user, page_context
        return AssistantAnswer(
            status=AnswerStatus.SUCCESS,
            answer="不可保存的伪造结果引用。",
            citations=[],
            knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
            provider=self.provider_name,
            provider_conversation_id="provider-forged",
            provider_message_id="message-forged",
            limitations=[],
            trace_id=trace_id,
            demo_mode=True,
            assistant_payload=AssistantPayload(
                turn_ref=turn_ref,
                intent=QueryIntent.SCORE_OVERVIEW,
                status="ok",
                ui_view=UiView.SCORE_OVERVIEW,
                result_ref="score-forged-001",
                context_updates={
                    "selectedScoreResultId": "score-forged-001",
                    "selectedView": "score_overview",
                },
            ),
        )

    async def check_ready(self) -> bool:
        return True


class BusinessClaimWithoutResultGateway:
    provider_name = "BypassOrchestration"
    configured = True

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer:
        del question, provider_conversation_id, provider_user, page_context
        bypass_payload = AssistantPayload.model_construct(
            schema_version="assistant-payload.v1",
            turn_ref=turn_ref,
            intent=QueryIntent.SCORE_OVERVIEW,
            status=AssistantPayloadStatus.OK,
            ui_view=UiView.TEXT,
            result_ref=None,
            context_updates=ContextUpdates(),
        )
        return AssistantAnswer(
            status=AnswerStatus.SUCCESS,
            answer="正式得分 99 分。",
            citations=[],
            knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
            provider=self.provider_name,
            provider_conversation_id="provider-bypass",
            provider_message_id="message-bypass",
            limitations=[],
            trace_id=trace_id,
            demo_mode=True,
            assistant_payload=bypass_payload,
        )

    async def check_ready(self) -> bool:
        return True


class PriorResultGateway:
    provider_name = "PriorResultOrchestration"
    configured = True

    def __init__(self, result_ref: str) -> None:
        self._result_ref = result_ref

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer:
        del question, provider_conversation_id, provider_user, page_context
        return AssistantAnswer(
            status=AnswerStatus.SUCCESS,
            answer="不可复用上一轮结构化结果。",
            citations=[],
            knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
            provider=self.provider_name,
            provider_conversation_id="provider-prior-result",
            provider_message_id="message-prior-result",
            limitations=[],
            trace_id=trace_id,
            demo_mode=True,
            assistant_payload=AssistantPayload(
                turn_ref=turn_ref,
                intent=QueryIntent.SCORE_OVERVIEW,
                status="ok",
                ui_view=UiView.SCORE_OVERVIEW,
                result_ref=self._result_ref,
                context_updates={
                    "selectedScoreResultId": self._result_ref,
                    "selectedView": "score_overview",
                },
            ),
        )

    async def check_ready(self) -> bool:
        return True


class KnowledgeWithoutCitationGateway:
    provider_name = "KnowledgeWithoutCitation"
    configured = True

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer:
        del question, provider_conversation_id, provider_user, page_context
        return AssistantAnswer(
            status=AnswerStatus.SUCCESS,
            answer="没有来源的知识结论。",
            citations=[],
            knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
            provider=self.provider_name,
            provider_conversation_id="provider-knowledge-no-citation",
            provider_message_id="message-knowledge-no-citation",
            limitations=[],
            trace_id=trace_id,
            demo_mode=True,
            assistant_payload=AssistantPayload(
                turn_ref=turn_ref,
                intent=QueryIntent.RULE_QUERY,
                status="ok",
                ui_view=UiView.RULE_ANSWER,
            ),
        )

    async def check_ready(self) -> bool:
        return True


class FailingOrchestrationGateway:
    provider_name = "FailingOrchestration"
    configured = True

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> NoReturn:
        del (
            question,
            trace_id,
            provider_conversation_id,
            provider_user,
            page_context,
            turn_ref,
        )
        raise DomainError(
            code="SYNTHETIC_GATEWAY_FAILURE",
            message="受控 synthetic Gateway 失败。",
            status_code=502,
        )

    async def check_ready(self) -> bool:
        return True


class SuccessAnswerWithClarificationPayloadGateway:
    provider_name = "MismatchedStatusOrchestration"
    configured = True

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer:
        del question, provider_conversation_id, provider_user, page_context
        return AssistantAnswer(
            status=AnswerStatus.SUCCESS,
            answer="不得把澄清状态伪装成成功业务结论。",
            citations=[],
            knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
            provider=self.provider_name,
            provider_conversation_id="provider-status-mismatch",
            provider_message_id="message-status-mismatch",
            limitations=[],
            trace_id=trace_id,
            demo_mode=True,
            assistant_payload=AssistantPayload(
                turn_ref=turn_ref,
                intent=QueryIntent.SCORE_OVERVIEW,
                status=AssistantPayloadStatus.CLARIFICATION_REQUIRED,
                ui_view=UiView.TEXT,
                result_ref="clarification-status-mismatch-001",
            ),
        )

    async def check_ready(self) -> bool:
        return True


class NonOkScorePayloadGateway:
    provider_name = "NonOkScoreOrchestration"
    configured = True

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer:
        del question, provider_conversation_id, provider_user, page_context
        invalid_payload = AssistantPayload.model_construct(
            schema_version="assistant-payload.v1",
            turn_ref=turn_ref,
            intent=QueryIntent.SCORE_OVERVIEW,
            status=AssistantPayloadStatus.CLARIFICATION_REQUIRED,
            ui_view=UiView.SCORE_OVERVIEW,
            result_ref="score-must-not-display-001",
            context_updates=ContextUpdates(),
        )
        return AssistantAnswer(
            status=AnswerStatus.INSUFFICIENT,
            answer="资料不足，但不得展示正式得分 99 分。",
            citations=[],
            knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
            provider=self.provider_name,
            provider_conversation_id="provider-non-ok-score",
            provider_message_id="message-non-ok-score",
            limitations=[],
            trace_id=trace_id,
            demo_mode=True,
            assistant_payload=invalid_payload,
        )

    async def check_ready(self) -> bool:
        return True


class ConflictingProviderTextGateway:
    provider_name = "ConflictingTextOrchestration"
    configured = True

    def __init__(self, repository: InMemoryBusinessResultRepository) -> None:
        self._repository = repository

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer:
        del question, provider_conversation_id, page_context
        result_ref = "score-authoritative-text-001"
        context_updates = ContextUpdates(
            selected_score_result_id=result_ref,
            selected_view=UiView.SCORE_OVERVIEW,
        )
        self._repository.put(
            owner_ref=provider_user,
            snapshot=BusinessResultSnapshot(
                result_ref=result_ref,
                turn_ref=turn_ref,
                source_capability=BusinessCapability.SCORE_QUERY,
                query_intent=QueryIntent.SCORE_OVERVIEW,
                status=BusinessResultStatus.OK,
                ui_view=UiView.SCORE_OVERVIEW,
                title="Synthetic authoritative score",
                synthetic=True,
                data=ScoreOverviewData(
                    label="Synthetic authoritative score",
                    value=83,
                    scale=100,
                    summary="Backend-controlled summary",
                ),
                context_updates=context_updates,
                generated_at=datetime.now(UTC),
            ),
        )
        return AssistantAnswer(
            status=AnswerStatus.SUCCESS,
            answer="正式得分 99 分。",
            citations=[],
            knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
            provider=self.provider_name,
            provider_conversation_id="provider-conflicting-text",
            provider_message_id="message-conflicting-text",
            limitations=["正式得分仍然是 99 分。"],
            trace_id=trace_id,
            demo_mode=True,
            assistant_payload=AssistantPayload(
                turn_ref=turn_ref,
                intent=QueryIntent.SCORE_OVERVIEW,
                status=AssistantPayloadStatus.OK,
                ui_view=UiView.SCORE_OVERVIEW,
                result_ref=result_ref,
                context_updates=context_updates,
            ),
        )

    async def check_ready(self) -> bool:
        return True


async def _create_conversation(client: httpx.AsyncClient, title: str = "编排测试") -> str:
    response = await client.post("/api/v1/conversations", json={"title": title})
    assert response.status_code == 200
    return str(response.json()["conversation"]["id"])


def _tool_payload(
    conversation_ref: str,
    *,
    intent: str = "score_overview",
    view: str = "score_overview",
    turn_ref: str = "turn-synthetic-tool-001",
) -> dict[str, object]:
    return {
        "schemaVersion": "business-capability-request.v1",
        "conversationRef": conversation_ref,
        "turnRef": turn_ref,
        "queryPlan": {
            "schemaVersion": "query-plan.v1",
            "intent": intent,
            "runRef": None,
            "subjects": [],
            "scope": {
                "phases": [],
                "loadStates": [],
                "kepMentions": [],
                "keiMentions": [],
                "metricMentions": [],
            },
            "filters": {
                "scoreMin": None,
                "scoreMax": None,
                "topN": 10,
                "sortBy": "score",
                "sortOrder": "desc",
            },
            "presentation": {
                "view": view,
                "detailLevel": "normal",
                "includeExplanation": True,
                "includeEvidence": True,
            },
            "ambiguities": [],
            "missingFields": [],
        },
    }


@pytest.mark.asyncio
async def test_orchestration_profile_skips_model_and_fetches_typed_result_by_ref() -> None:
    app = create_app(settings=_settings(), model_gateway=ForbiddenModelGateway())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation_id = await _create_conversation(client)
        submitted = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={
                "content": "展示 synthetic 分数总览结构",
                "pageContext": {
                    "schemaVersion": "page-context.v1",
                    "activeRunRef": "run-synthetic-001",
                    "selectedSubjectRefs": ["subject-synthetic-a"],
                },
            },
        )
        payload = submitted.json()["assistantMessage"]["content"]["answer"]
        result_ref = payload["assistantPayload"]["resultRef"]
        fetched = await client.get(
            f"/api/v1/conversations/{conversation_id}/results/{result_ref}"
        )

    assert submitted.status_code == 200
    assert payload["status"] == "success"
    assert payload["citations"] == []
    assert payload["assistantPayload"]["schemaVersion"] == "assistant-payload.v1"
    assert fetched.status_code == 200
    assert fetched.json()["result"]["data"]["kind"] == "score_overview"
    assert fetched.json()["result"]["synthetic"] is True
    assert "formula" not in fetched.text.casefold()
    assert "weight" not in fetched.text.casefold()


@pytest.mark.asyncio
async def test_opaque_provider_user_is_stable_isolated_and_not_frontend_controlled() -> None:
    result_repository = InMemoryBusinessResultRepository()
    delegate = FakeOrchestrationDifyGateway(
        FakeBusinessCapabilityGateway(result_repository),
        knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
    )
    gateway = CapturingOrchestrationGateway(delegate)
    app = create_app(
        settings=_settings(),
        model_gateway=ForbiddenModelGateway(),
        orchestration_gateway=gateway,
        result_repository=result_repository,
        business_gateway=FakeBusinessCapabilityGateway(result_repository),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        first_conversation = await _create_conversation(client, "会话一")
        second_conversation = await _create_conversation(client, "会话二")
        for conversation_id in (first_conversation, first_conversation, second_conversation):
            response = await client.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                json={"content": "查看 synthetic 对比", "providerUser": "attacker"},
            )
            assert response.status_code == 422
            response = await client.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                json={"content": "查看 synthetic 对比"},
            )
            assert response.status_code == 200

    assert gateway.provider_users[0] == gateway.provider_users[1]
    assert gateway.provider_users[0] != gateway.provider_users[2]
    assert all(
        value.startswith("dify-user-") and len(value) == 42
        for value in gateway.provider_users
    )
    assert first_conversation not in gateway.provider_users[0]
    assert second_conversation not in gateway.provider_users[2]
    assert gateway.provider_conversations[0] is None
    assert gateway.provider_conversations[1] is not None


@pytest.mark.asyncio
async def test_forged_result_ref_is_rejected_before_assistant_message_is_saved() -> None:
    repository = InMemoryConversationRepository()
    app = create_app(
        settings=_settings(),
        repository=repository,
        model_gateway=ForbiddenModelGateway(),
        orchestration_gateway=ForgingOrchestrationGateway(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation_id = await _create_conversation(client)
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "伪造结果"},
        )
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "PROVIDER_OUTPUT_INVALID"
    assert response.json()["error"]["details"] == {
        "field": "assistantPayload.resultBinding"
    }
    assert [item["role"] for item in messages.json()["items"]] == ["user"]


@pytest.mark.asyncio
async def test_business_claim_cannot_switch_to_text_and_bypass_result_ref() -> None:
    app = create_app(
        settings=_settings(),
        model_gateway=ForbiddenModelGateway(),
        orchestration_gateway=BusinessClaimWithoutResultGateway(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation_id = await _create_conversation(client)
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "给出正式分数"},
        )
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "PROVIDER_OUTPUT_INVALID"
    assert response.json()["error"]["details"] == {"field": "answer.schema"}
    assert "正式得分 99 分" not in messages.text
    assert [item["role"] for item in messages.json()["items"]] == ["user"]


@pytest.mark.asyncio
async def test_knowledge_answer_without_result_ref_still_requires_citation() -> None:
    app = create_app(
        settings=_settings(),
        model_gateway=ForbiddenModelGateway(),
        orchestration_gateway=KnowledgeWithoutCitationGateway(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation_id = await _create_conversation(client)
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "没有来源的规则结论"},
        )
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")

    assert response.status_code == 502
    assert response.json()["error"]["details"] == {
        "field": "citations.requiredForKnowledgeAnswer"
    }
    assert [item["role"] for item in messages.json()["items"]] == ["user"]


@pytest.mark.asyncio
async def test_non_ok_payload_cannot_be_saved_as_a_success_answer() -> None:
    app = create_app(
        settings=_settings(),
        model_gateway=ForbiddenModelGateway(),
        orchestration_gateway=SuccessAnswerWithClarificationPayloadGateway(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation_id = await _create_conversation(client)
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "把澄清状态伪装成成功结论"},
        )
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")

    assert response.status_code == 502
    assert response.json()["error"]["details"] == {"field": "answer.schema"}
    assert [item["role"] for item in messages.json()["items"]] == ["user"]


@pytest.mark.asyncio
async def test_non_ok_payload_cannot_bind_or_display_a_score_result() -> None:
    app = create_app(
        settings=_settings(),
        model_gateway=ForbiddenModelGateway(),
        orchestration_gateway=NonOkScorePayloadGateway(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation_id = await _create_conversation(client)
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "澄清状态不得展示分数卡"},
        )
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")

    assert response.status_code == 502
    assert response.json()["error"]["details"] == {"field": "answer.schema"}
    assert [item["role"] for item in messages.json()["items"]] == ["user"]


@pytest.mark.asyncio
async def test_business_answer_text_is_rendered_from_the_bound_backend_snapshot() -> None:
    result_repository = InMemoryBusinessResultRepository()
    app = create_app(
        settings=_settings(),
        model_gateway=ForbiddenModelGateway(),
        orchestration_gateway=ConflictingProviderTextGateway(result_repository),
        result_repository=result_repository,
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation_id = await _create_conversation(client)
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "返回与后端快照一致的分数正文"},
        )
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")
        result = await client.get(
            f"/api/v1/conversations/{conversation_id}/results/score-authoritative-text-001"
        )

    public_answer = response.json()["assistantMessage"]["content"]["answer"]
    stored_items = messages.json()["items"]
    stored_answer = stored_items[1]["content"]["answer"]
    assert response.status_code == 200
    assert public_answer["answer"] == "Synthetic authoritative score：83 / 100。"
    assert public_answer["limitations"] == [
        "Synthetic 结果仅验证编排、契约和界面，不代表真实工作簿或正式评分。",
        "结果保存在进程内存中，服务重启后清空。",
    ]
    assert stored_answer["answer"] == public_answer["answer"]
    assert stored_answer["limitations"] == public_answer["limitations"]
    assert result.status_code == 200
    assert result.json()["result"]["data"]["value"] == 83


@pytest.mark.asyncio
async def test_prior_turn_result_ref_cannot_be_reused_in_the_same_conversation() -> None:
    result_ref = "score-prior-turn-001"
    result_repository = InMemoryBusinessResultRepository()
    app = create_app(
        settings=_settings(),
        model_gateway=ForbiddenModelGateway(),
        orchestration_gateway=PriorResultGateway(result_ref),
        result_repository=result_repository,
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation_id = await _create_conversation(client)
        owner_ref = derive_provider_user(
            conversation_id=conversation_id,
            secret=SYNTHETIC_PROVIDER_SECRET,
        )
        result_repository.put(
            owner_ref=owner_ref,
            snapshot=BusinessResultSnapshot(
                result_ref=result_ref,
                turn_ref="turn-prior-request-001",
                source_capability=BusinessCapability.SCORE_QUERY,
                query_intent=QueryIntent.SCORE_OVERVIEW,
                status=BusinessResultStatus.OK,
                ui_view=UiView.SCORE_OVERVIEW,
                title="Synthetic prior turn score",
                synthetic=True,
                data=ScoreOverviewData(
                    label="Synthetic",
                    value=1,
                    scale=100,
                    summary="Prior turn fixture",
                ),
                context_updates={
                    "selectedScoreResultId": result_ref,
                    "selectedView": "score_overview",
                },
                generated_at=datetime.now(UTC),
            ),
        )
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "当前轮次不得复用旧结果"},
        )
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")

    assert response.status_code == 502
    assert response.json()["error"]["details"] == {
        "field": "assistantPayload.resultBinding"
    }
    assert [item["role"] for item in messages.json()["items"]] == ["user"]


@pytest.mark.asyncio
async def test_failed_gateway_does_not_record_parse_or_route_as_completed() -> None:
    repository = InMemoryConversationRepository()
    app = create_app(
        settings=_settings(),
        repository=repository,
        model_gateway=ForbiddenModelGateway(),
        orchestration_gateway=FailingOrchestrationGateway(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation_id = await _create_conversation(client)
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "触发 Gateway 失败"},
        )

    event_types = [
        event.event_type.value
        for event in repository.list_events(
            conversation_id=conversation_id,
            owner_user_id="demo-user",
        )
    ]
    assert response.status_code == 502
    assert event_types == ["message.received", "input.validated", "answer.failed"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capability", "intent", "view"),
    [
        ("context_read", "general_qa", "text"),
        ("run_analyze", "run_analyze", "quality_summary"),
        ("score_query", "score_overview", "score_overview"),
        ("comparison_query", "comparison", "comparison_chart"),
        ("score_explain", "score_explain", "score_overview"),
        ("quality_query", "data_quality", "quality_summary"),
        ("report_facts", "report_draft", "report_draft"),
    ],
)
async def test_dify_tool_api_has_separate_bearer_auth_and_capability_allowlist(
    capability: str, intent: str, view: str
) -> None:
    app = create_app(settings=_settings(tool_enabled=True))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    conversation_ref = derive_provider_user(
        conversation_id="demo-conv-synthetic",
        secret=SYNTHETIC_PROVIDER_SECRET,
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        missing = await client.post(
            f"/api/v1/dify-tools/{capability}",
            json=_tool_payload(conversation_ref, intent=intent, view=view),
        )
        accepted = await client.post(
            f"/api/v1/dify-tools/{capability}",
            json=_tool_payload(conversation_ref, intent=intent, view=view),
            headers={"Authorization": f"Bearer {SYNTHETIC_TOOL_TOKEN}"},
        )
        unknown = await client.post(
            "/api/v1/dify-tools/not_a_capability",
            json=_tool_payload(conversation_ref, intent=intent, view=view),
            headers={"Authorization": f"Bearer {SYNTHETIC_TOOL_TOKEN}"},
        )

    assert missing.status_code == 401
    assert accepted.status_code == 200
    assert accepted.json()["result"]["schemaVersion"] == "business-capability-result.v1"
    assert SYNTHETIC_TOOL_TOKEN not in accepted.text
    assert unknown.status_code == 404


@pytest.mark.asyncio
async def test_dify_tool_rejects_query_intent_outside_its_capability() -> None:
    app = create_app(settings=_settings(tool_enabled=True))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    conversation_ref = derive_provider_user(
        conversation_id="demo-conv-capability-mismatch",
        secret=SYNTHETIC_PROVIDER_SECRET,
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/dify-tools/quality_query",
            json=_tool_payload(
                conversation_ref,
                intent="score_overview",
                view="score_overview",
            ),
            headers={"Authorization": f"Bearer {SYNTHETIC_TOOL_TOKEN}"},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "BUSINESS_CAPABILITY_INTENT_MISMATCH"


@pytest.mark.asyncio
async def test_tool_api_revalidates_non_ok_gateway_output_before_returning_it() -> None:
    app = create_app(
        settings=_settings(tool_enabled=True),
        business_gateway=InvalidNonOkBusinessGateway(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    conversation_ref = derive_provider_user(
        conversation_id="demo-conv-invalid-tool-output",
        secret=SYNTHETIC_PROVIDER_SECRET,
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/dify-tools/score_query",
            json=_tool_payload(conversation_ref),
            headers={"Authorization": f"Bearer {SYNTHETIC_TOOL_TOKEN}"},
        )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "OUTPUT_VALIDATION_FAILED"
    assert "resultValue" not in response.text


@pytest.mark.asyncio
async def test_tool_api_is_disabled_by_default_rejects_browser_origin_and_limits_body() -> None:
    conversation_ref = derive_provider_user(
        conversation_id="demo-conv-synthetic",
        secret=SYNTHETIC_PROVIDER_SECRET,
    )
    disabled_app = create_app(settings=_settings())
    enabled_app = create_app(settings=_settings(tool_enabled=True))

    async def chunked_tool_body() -> AsyncIterator[bytes]:
        yield json.dumps(_tool_payload(conversation_ref)).encode("utf-8")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=disabled_app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as disabled_client:
        disabled = await disabled_client.post(
            "/api/v1/dify-tools/score_query",
            json=_tool_payload(conversation_ref),
            headers={"Authorization": f"Bearer {SYNTHETIC_TOOL_TOKEN}"},
        )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=enabled_app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        browser = await client.post(
            "/api/v1/dify-tools/score_query",
            json=_tool_payload(conversation_ref),
            headers={
                "Authorization": f"Bearer {SYNTHETIC_TOOL_TOKEN}",
                "Origin": "http://127.0.0.1:5173",
            },
        )
        too_large = await client.post(
            "/api/v1/dify-tools/score_query",
            content=b"x" * 32_001,
            headers={
                "Authorization": f"Bearer {SYNTHETIC_TOOL_TOKEN}",
                "Content-Type": "application/json",
            },
        )
        missing_length = await client.post(
            "/api/v1/dify-tools/score_query",
            content=chunked_tool_body(),
            headers={
                "Authorization": f"Bearer {SYNTHETIC_TOOL_TOKEN}",
                "Content-Type": "application/json",
            },
        )

    assert disabled.status_code == 404
    assert browser.status_code == 403
    assert not any(name.casefold().startswith("access-control-") for name in browser.headers)
    assert too_large.status_code == 413
    assert missing_length.status_code == 411
    assert missing_length.json()["error"]["code"] == "TOOL_CONTENT_LENGTH_REQUIRED"


@pytest.mark.asyncio
async def test_tool_api_refuses_to_reuse_the_dify_application_key() -> None:
    shared_secret = "synthetic-shared-secret-that-must-be-refused"
    settings = Settings(
        app_env="orchestration_demo",
        dify_provider="fake_orchestration",
        knowledge_version="SYNTHETIC-ORCHESTRATION-V1",
        orchestration_enabled=True,
        provider_user_secret=SYNTHETIC_PROVIDER_SECRET,
        dify_api_key=shared_secret,
        dify_tool_api_enabled=True,
        dify_tool_api_token=shared_secret,
    )
    app = create_app(settings=settings)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/dify-tools/score_query",
            json=_tool_payload(
                derive_provider_user(
                    conversation_id="demo-conv-shared-key",
                    secret=SYNTHETIC_PROVIDER_SECRET,
                )
            ),
            headers={"Authorization": f"Bearer {shared_secret}"},
        )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "DIFY_TOOL_API_DISABLED"
    assert shared_secret not in response.text


@pytest.mark.asyncio
async def test_result_endpoint_rejects_cross_conversation_unknown_and_stale_refs() -> None:
    result_repository = InMemoryBusinessResultRepository()
    app = create_app(settings=_settings(), result_repository=result_repository)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        owner_conversation = await _create_conversation(client, "拥有者")
        other_conversation = await _create_conversation(client, "其他会话")
        owner_ref = derive_provider_user(
            conversation_id=owner_conversation,
            secret=SYNTHETIC_PROVIDER_SECRET,
        )
        stale = BusinessResultSnapshot(
            result_ref="clarification-stale-001",
            turn_ref="turn-stale-001",
            source_capability=BusinessCapability.CONTEXT_READ,
            query_intent=QueryIntent.GENERAL_QA,
            status=BusinessResultStatus.CLARIFICATION_REQUIRED,
            ui_view=UiView.TEXT,
            title="Synthetic stale clarification",
            synthetic=True,
            data=ClarificationData(
                prompt="Synthetic stale prompt",
                missing_fields=["activeRunRef"],
            ),
            generated_at=datetime.now(UTC) - timedelta(hours=2),
            expires_at=datetime.now(UTC) - timedelta(hours=1),
        )
        result_repository.put(owner_ref=owner_ref, snapshot=stale)
        stale_response = await client.get(
            f"/api/v1/conversations/{owner_conversation}/results/{stale.result_ref}"
        )
        cross_response = await client.get(
            f"/api/v1/conversations/{other_conversation}/results/{stale.result_ref}"
        )
        unknown_response = await client.get(
            f"/api/v1/conversations/{owner_conversation}/results/score-unknown-001"
        )

    assert stale_response.status_code == 410
    assert stale_response.json()["error"]["code"] == "RESULT_STALE"
    assert cross_response.status_code == 404
    assert unknown_response.status_code == 404


def test_secrets_are_redacted_from_settings_and_openapi() -> None:
    settings = _settings(tool_enabled=True)
    assert SYNTHETIC_TOOL_TOKEN not in repr(settings)
    assert SYNTHETIC_PROVIDER_SECRET not in repr(settings)
    serialized = json.dumps(create_app(settings=settings).openapi(), ensure_ascii=False)
    assert SYNTHETIC_TOOL_TOKEN not in serialized
    assert SYNTHETIC_PROVIDER_SECRET not in serialized


def test_all_dify_tool_operations_declare_bearer_security_in_openapi() -> None:
    schema = create_app(settings=_settings(tool_enabled=True)).openapi()
    security_scheme = schema["components"]["securitySchemes"]["DifyToolBearer"]
    assert security_scheme["type"] == "http"
    assert security_scheme["scheme"] == "bearer"

    for capability in BusinessCapability:
        operation = schema["paths"][f"/api/v1/dify-tools/{capability.value}"]["post"]
        assert operation["security"] == [{"DifyToolBearer": []}]


def test_business_snapshot_model_never_accepts_arbitrary_provider_output() -> None:
    with pytest.raises(ValueError):
        BusinessResultSnapshot.model_validate(
            {
                "resultRef": "score-synthetic-invalid",
                "turnRef": "turn-synthetic-invalid",
                "sourceCapability": "score_query",
                "queryIntent": "score_overview",
                "status": "ok",
                "uiView": "score_overview",
                "title": "Synthetic",
                "synthetic": True,
                "data": ScoreOverviewData(
                    label="Synthetic", value=1, scale=100, summary="Synthetic"
                ).model_dump(mode="json", by_alias=True),
                "generatedAt": datetime.now(UTC).isoformat(),
                "providerOutputs": cast(object, {"raw": "must-not-pass"}),
            }
        )


def test_result_repository_rejects_duplicate_refs_and_payload_mismatch() -> None:
    repository = InMemoryBusinessResultRepository()
    owner_ref = derive_provider_user(
        conversation_id="demo-conv-binding",
        secret=SYNTHETIC_PROVIDER_SECRET,
    )
    snapshot = BusinessResultSnapshot(
        result_ref="score-synthetic-binding-001",
        turn_ref="turn-binding-001",
        source_capability=BusinessCapability.SCORE_QUERY,
        query_intent=QueryIntent.SCORE_OVERVIEW,
        status=BusinessResultStatus.OK,
        ui_view=UiView.SCORE_OVERVIEW,
        title="Synthetic binding result",
        synthetic=True,
        data=ScoreOverviewData(
            label="Synthetic", value=1, scale=100, summary="Synthetic only"
        ),
        context_updates={
            "selectedScoreResultId": "score-synthetic-binding-001",
            "selectedView": "score_overview",
        },
        generated_at=datetime.now(UTC),
    )
    repository.put(owner_ref=owner_ref, snapshot=snapshot)

    mismatched = AssistantPayload(
        turn_ref="turn-binding-001",
        intent=QueryIntent.SCORE_OVERVIEW,
        status="ok",
        ui_view=UiView.SCORE_OVERVIEW,
        result_ref=snapshot.result_ref,
        context_updates={
            "selectedScoreResultId": "score-synthetic-binding-001",
            "selectedView": "score_detail",
        },
    )
    assert (
        repository.validates_payload(
            owner_ref=owner_ref,
            expected_turn_ref="turn-binding-001",
            payload=mismatched,
        )
        is False
    )
    wrong_intent = AssistantPayload(
        turn_ref="turn-binding-001",
        intent=QueryIntent.SCORE_EXPLAIN,
        status="ok",
        ui_view=UiView.SCORE_OVERVIEW,
        result_ref=snapshot.result_ref,
        context_updates=snapshot.context_updates,
    )
    assert (
        repository.validates_payload(
            owner_ref=owner_ref,
            expected_turn_ref="turn-binding-001",
            payload=wrong_intent,
        )
        is False
    )
    with pytest.raises(DomainError, match="结构化结果引用发生冲突"):
        repository.put(owner_ref=owner_ref, snapshot=snapshot)

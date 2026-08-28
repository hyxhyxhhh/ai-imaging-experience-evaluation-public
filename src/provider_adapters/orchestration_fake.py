"""Zero-network stand-in for the Dify-centered orchestration profile."""

from uuid import uuid4

from contracts.business import BusinessCapability, BusinessResultStatus
from contracts.models import AnswerStatus, AssistantAnswer
from contracts.orchestration import (
    AssistantPayload,
    AssistantPayloadStatus,
    ControlledPageContext,
    PresentationPreference,
    QueryIntent,
    QueryPlan,
    UiView,
)
from imaging_domain.business import BusinessCapabilityGateway

FAKE_ORCHESTRATION_PROVIDER_NAME = "FakeOrchestration"


class FakeOrchestrationDifyGateway:
    """Models one Dify-side semantic pass without external network access."""

    provider_name = FAKE_ORCHESTRATION_PROVIDER_NAME
    configured = True

    def __init__(
        self, business_gateway: BusinessCapabilityGateway, *, knowledge_version: str
    ) -> None:
        self._business_gateway = business_gateway
        self._knowledge_version = knowledge_version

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
        query_plan, capability = self._build_query_plan(question, page_context)
        result = await self._business_gateway.execute(
            capability=capability,
            query_plan=query_plan,
            conversation_ref=provider_user,
            turn_ref=turn_ref,
        )
        payload = AssistantPayload(
            turn_ref=turn_ref,
            intent=query_plan.intent,
            status=AssistantPayloadStatus(result.status.value),
            ui_view=result.ui_view,
            result_ref=result.result_ref,
            context_updates=result.context_updates,
        )
        clarification = result.status is BusinessResultStatus.CLARIFICATION_REQUIRED
        return AssistantAnswer(
            status=AnswerStatus.INSUFFICIENT if clarification else AnswerStatus.SUCCESS,
            answer=(
                "需要补充最小上下文字段后才能查询类型化结果。"
                if clarification
                else "已生成受控的 synthetic 结构化结果，请查看结果面板。"
            ),
            citations=[],
            knowledge_version=self._knowledge_version,
            provider=self.provider_name,
            provider_conversation_id=provider_conversation_id
            or f"fake-orchestration-{uuid4().hex}",
            provider_message_id=f"fake-orchestration-message-{uuid4().hex}",
            limitations=[
                "Synthetic 结果仅验证编排、契约和界面，不代表真实工作簿或正式评分。",
                "结果保存在进程内存中，服务重启后清空。",
            ],
            trace_id=trace_id,
            demo_mode=True,
            assistant_payload=payload,
        )

    async def check_ready(self) -> bool:
        return True

    @staticmethod
    def _build_query_plan(
        question: str, page_context: ControlledPageContext
    ) -> tuple[QueryPlan, BusinessCapability]:
        normalized = question.casefold()
        if any(term in normalized for term in ("缺参", "补充", "澄清")):
            intent = QueryIntent.GENERAL_QA
            capability = BusinessCapability.CONTEXT_READ
            view = UiView.TEXT
            missing_fields = ["activeRunRef", "subject"]
        elif any(term in normalized for term in ("对比", "竞品", "比较")):
            intent = QueryIntent.COMPARISON
            capability = BusinessCapability.COMPARISON_QUERY
            view = UiView.COMPARISON_CHART
            missing_fields = []
        elif any(term in normalized for term in ("质量", "异常", "缺失")):
            intent = QueryIntent.DATA_QUALITY
            capability = BusinessCapability.QUALITY_QUERY
            view = UiView.QUALITY_SUMMARY
            missing_fields = []
        else:
            intent = QueryIntent.SCORE_OVERVIEW
            capability = BusinessCapability.SCORE_QUERY
            view = UiView.SCORE_OVERVIEW
            missing_fields = []
        return (
            QueryPlan(
                schema_version="query-plan.v1",
                intent=intent,
                run_ref=None,
                subjects=[],
                scope={
                    "phases": [],
                    "loadStates": [],
                    "kepMentions": [],
                    "keiMentions": [],
                    "metricMentions": [],
                },
                filters={
                    "scoreMin": None,
                    "scoreMax": None,
                    "topN": 10,
                    "sortBy": "score",
                    "sortOrder": "desc",
                },
                presentation=PresentationPreference(
                    view=view,
                    detail_level="normal",
                    include_explanation=True,
                    include_evidence=True,
                ),
                missing_fields=missing_fields,
                ambiguities=[],
            ),
            capability,
        )

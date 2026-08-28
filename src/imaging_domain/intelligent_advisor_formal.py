"""Formal TASK-011D gateway: server evidence, Dify draft, server binding."""

from __future__ import annotations

from contracts.domain_v1.conversation import ProviderTraceV1
from contracts.formal_api import LocalAssistantOutput
from contracts.intelligent_answering import (
    AdvisoryTurnKind,
    AnswerPreference,
    IntelligentAdvisorTurn,
    IntelligentAnswerQuery,
    ProjectionChannel,
    RetrievalStatus,
)
from contracts.orchestration import ControlledPageContext
from imaging_domain.formal_service import FormalGatewayRequestContext
from imaging_domain.intelligent_answering import (
    AdvisorySecurityContext,
    IntelligentAnswerCoordinator,
    answer_preference_from_query,
    project_advisor_turn,
)
from imaging_domain.persistence import RepositoryError
from provider_adapters.intelligent_answering import DifyAdvisorDraftClient

_DEEP_ANALYSIS_MARKERS = (
    "为什么",
    "为何",
    "怎么看",
    "如何改进",
    "分析",
    "比较",
    "对比",
    "差异",
    "趋势",
    "冲突",
)
_APPROVED_SUBJECT_ALIASES = {
    "VIVO V60": ("vivo v60", "v60"),
    "CN7C": ("cn7c",),
    "CN5C": ("cn5c",),
    "Reno15 5G": ("reno15 5g", "reno15", "reno 15"),
}


class IntelligentAdvisorFormalGateway:
    """Use the unpublished memory-disabled Chatflow only as an AdvisorDraft generator."""

    formal_orchestration = True
    reuse_provider_conversation = False

    def __init__(
        self,
        *,
        coordinator: IntelligentAnswerCoordinator,
        draft_client: DifyAdvisorDraftClient,
        model_version: str,
    ) -> None:
        if not 1 <= len(model_version) <= 120:
            raise ValueError("advisor model version is outside the safe range")
        self._coordinator = coordinator
        self._draft_client = draft_client
        self._model_version = model_version

    async def check_ready(self) -> bool:
        # Construction has already validated all provider configuration. Network probes
        # are explicit integration gates and never run as an implicit startup retry.
        return True

    async def generate(
        self,
        *,
        question: str,
        page_context: ControlledPageContext | None,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        if request_context is None:
            raise RepositoryError(
                "ADVISOR_FORMAL_CONTEXT_REQUIRED",
                "Advisor formal context is required.",
            )
        query = IntelligentAnswerQuery(
            turn_ref=request_context.turn_ref,
            conversation_id=str(request_context.conversation_id),
            user_query=question,
            subjects=_selected_subjects(question),
            preference=_answer_preference(question),
            turn_kind=_turn_kind(question, page_context),
        )
        security_context = AdvisorySecurityContext(
            tenant_id=request_context.tenant_id,
            user_id=request_context.user_id,
            allowed_scope_ids=request_context.allowed_scope_ids,
            classification=request_context.classification,
        )
        preparation = await self._coordinator.prepare(query, security_context)
        if preparation.completed_turn is not None:
            raise RepositoryError(
                "ADVISOR_PROVIDER_TRACE_UNAVAILABLE",
                "Advisor replay has no new provider dispatch trace.",
            )
        provider_result = await self._draft_client.generate(preparation.model_input)
        turn = await self._coordinator.complete(
            preparation_ref=preparation.preparation_ref,
            query=query,
            context=security_context,
            draft=provider_result.draft,
            model_version=self._model_version,
        )
        projection = project_advisor_turn(turn, ProjectionChannel.WEB)
        return LocalAssistantOutput(
            markdown=projection.main_answer,
            limitations=_source_limitations(turn),
            advisor_projection=projection,
            provider_trace=ProviderTraceV1(
                conversation_id=provider_result.conversation_id,
                message_id=provider_result.message_id,
                task_id=provider_result.task_id,
            ),
        )


def _answer_preference(question: str) -> AnswerPreference:
    return answer_preference_from_query(question)


def _turn_kind(
    question: str,
    page_context: ControlledPageContext | None,
) -> AdvisoryTurnKind:
    if page_context is not None and (
        page_context.active_run_ref is not None
        or page_context.selected_score_result_ref is not None
    ):
        return AdvisoryTurnKind.FORMAL_OPERATION
    normalized = question.casefold()
    if any(marker in normalized for marker in _DEEP_ANALYSIS_MARKERS):
        return AdvisoryTurnKind.ANALYSIS
    return AdvisoryTurnKind.KNOWLEDGE


def _selected_subjects(question: str) -> list[str]:
    normalized = " ".join(question.casefold().split())
    if any(marker in normalized for marker in ("全部", "所有", "各机型", "四款")):
        return list(_APPROVED_SUBJECT_ALIASES)
    return [
        subject
        for subject, aliases in _APPROVED_SUBJECT_ALIASES.items()
        if any(alias in normalized for alias in aliases)
    ]


def _source_limitations(turn: IntelligentAdvisorTurn) -> list[str]:
    # Revalidate through the public turn contract before reading states.
    validated = IntelligentAdvisorTurn.model_validate(turn)
    labels = {
        "confirmed_result": "已有确定结果",
        "approved_knowledge": "正式知识库",
        "public_web": "公开网络",
    }
    limitations: list[str] = []
    for state in validated.answer.source_states:
        if state.status in {
            RetrievalStatus.FAILED,
            RetrievalStatus.TIMED_OUT,
            RetrievalStatus.NOT_CONFIGURED,
        }:
            limitations.append(f"{labels[state.source_type.value]}本轮不可用，回答未伪造该路来源。")
    return limitations

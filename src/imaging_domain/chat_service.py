"""Application service for the first-stage basic_qa vertical slice."""

from dataclasses import dataclass
from typing import NoReturn
from uuid import uuid4

from pydantic import ValidationError

from contracts.business import BusinessResultSnapshot
from contracts.models import (
    AnswerStatus,
    AssistantAnswer,
    AssistantMessageContent,
    CitationDataStatus,
    Message,
    MessageRole,
    ParsedQuery,
    PublicEvent,
    PublicEventType,
    UserMessageContent,
)
from contracts.orchestration import (
    KNOWLEDGE_INTENTS,
    AssistantPayloadStatus,
    ControlledPageContext,
)
from imaging_domain.business import (
    BusinessResultRepository,
    business_result_limitations,
    render_business_result_answer,
)
from imaging_domain.errors import DomainError
from imaging_domain.identity import derive_provider_user
from imaging_domain.repository import ConversationRepository
from provider_adapters.gateways import (
    AgentRouter,
    CitationRegistry,
    ModelGateway,
    OrchestrationDifyGateway,
    RoutedAgent,
)


@dataclass(frozen=True, slots=True)
class SubmissionResult:
    user_message: Message
    assistant_message: Message
    events: list[PublicEvent]


class ChatService:
    """Keeps orchestration outside HTTP controllers and provider adapters."""

    def __init__(
        self,
        *,
        repository: ConversationRepository,
        model_gateway: ModelGateway,
        agent_router: AgentRouter,
        citation_registry: CitationRegistry,
        knowledge_version: str,
        demo_mode: bool,
        orchestration_gateway: OrchestrationDifyGateway | None = None,
        result_repository: BusinessResultRepository | None = None,
        provider_user_secret: str = "",
    ) -> None:
        self._repository = repository
        self._model_gateway = model_gateway
        self._agent_router = agent_router
        self._citation_registry = citation_registry
        self._knowledge_version = knowledge_version
        self._demo_mode = demo_mode
        self._orchestration_gateway = orchestration_gateway
        self._result_repository = result_repository
        self._provider_user_secret = provider_user_secret

    async def submit_message(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
        question: str,
        trace_id: str,
        page_context: ControlledPageContext | None = None,
    ) -> SubmissionResult:
        self._repository.get_conversation(
            conversation_id=conversation_id, owner_user_id=owner_user_id
        )
        event_start = len(
            self._repository.list_events(
                conversation_id=conversation_id, owner_user_id=owner_user_id
            )
        )
        user_message = Message(
            id=f"demo-msg-{uuid4().hex}",
            conversation_id=conversation_id,
            role=MessageRole.USER,
            content=UserMessageContent(text=question),
            trace_id=trace_id,
        )
        self._repository.add_message(user_message)
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.MESSAGE_RECEIVED,
            label="消息已接收",
            details={"messageId": user_message.id},
        )

        try:
            self._append_event(
                conversation_id=conversation_id,
                trace_id=trace_id,
                event_type=PublicEventType.INPUT_VALIDATED,
                label="输入校验",
                details={"schema": "SendMessageRequest"},
            )
            if self._orchestration_gateway is not None:
                assistant_message = await self._submit_orchestrated(
                    conversation_id=conversation_id,
                    owner_user_id=owner_user_id,
                    question=question,
                    trace_id=trace_id,
                    page_context=page_context or ControlledPageContext(),
                )
            else:
                assistant_message = await self._submit_basic_qa(
                    conversation_id=conversation_id,
                    owner_user_id=owner_user_id,
                    question=question,
                    trace_id=trace_id,
                )
            if not isinstance(assistant_message.content, AssistantMessageContent):
                raise RuntimeError("Assistant message content invariant was violated")
            self._repository.add_message(assistant_message)
            self._append_event(
                conversation_id=conversation_id,
                trace_id=trace_id,
                event_type=PublicEventType.ANSWER_COMPLETED,
                label="回答完成",
                details={
                    "status": assistant_message.content.answer.status.value,
                    "messageId": assistant_message.id,
                },
            )
        except (DomainError, ValidationError):
            self._append_failed_event(conversation_id=conversation_id, trace_id=trace_id)
            raise
        except Exception as exc:
            self._append_failed_event(conversation_id=conversation_id, trace_id=trace_id)
            raise DomainError(
                code="ANSWER_GENERATION_FAILED",
                message="回答生成失败，请使用 requestId 联系维护人员。",
                status_code=500,
                retryable=False,
                diagnostic_exception_type=type(exc).__name__,
            ) from exc

        events = self._repository.list_events(
            conversation_id=conversation_id, owner_user_id=owner_user_id
        )[event_start:]
        return SubmissionResult(
            user_message=user_message,
            assistant_message=assistant_message,
            events=events,
        )

    async def _submit_basic_qa(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
        question: str,
        trace_id: str,
    ) -> Message:
        model_query = await self._model_gateway.extract_intent(
            question=question,
            knowledge_version=self._knowledge_version,
            conversation_id=conversation_id,
        )
        # The model may classify intent/entities/agentKey, but server facts are rebound here.
        model_query = ParsedQuery.model_validate(model_query.model_dump())
        parsed_query = ParsedQuery(
            agent_key=model_query.agent_key,
            intent=model_query.intent,
            entities=model_query.entities,
            query=question,
            knowledge_version=self._knowledge_version,
            conversation_id=conversation_id,
        )
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.INTENT_PARSED,
            label="自然语言解析",
            details={
                "agentKey": parsed_query.agent_key.value,
                "intent": parsed_query.intent.value,
                "provider": self._model_gateway.provider_name,
            },
        )

        routed = self._agent_router.route(parsed_query)
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.AGENT_ROUTED,
            label="Agent 路由",
            details={"agentKey": routed.agent_key.value},
        )
        provider_conversation_id = (
            self._repository.get_latest_provider_conversation_id(
                conversation_id=conversation_id,
                owner_user_id=owner_user_id,
                provider_name=routed.gateway.provider_name,
            )
        )
        answer = await routed.gateway.answer(
            parsed_query=parsed_query,
            trace_id=trace_id,
            provider_conversation_id=provider_conversation_id,
            provider_user=f"web-demo-{owner_user_id}",
        )
        answer = AssistantAnswer.model_validate(answer.model_dump())
        self._validate_answer(
            answer=answer,
            parsed_query=parsed_query,
            routed=routed,
            trace_id=trace_id,
        )
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.KNOWLEDGE_RETRIEVED,
            label="知识检索",
            details={
                "provider": answer.provider,
                "knowledgeVersion": answer.knowledge_version,
                "citationCount": len(answer.citations),
            },
        )
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.CITATION_VALIDATED,
            label="引用校验",
            details={"citationCount": len(answer.citations)},
        )
        return Message(
            id=f"demo-msg-{uuid4().hex}",
            conversation_id=conversation_id,
            role=MessageRole.ASSISTANT,
            content=AssistantMessageContent(answer=answer),
            trace_id=trace_id,
        )

    def _validate_orchestration_answer(
        self,
        *,
        answer: AssistantAnswer,
        provider_name: str,
        trace_id: str,
        provider_user: str,
        expected_turn_ref: str,
    ) -> BusinessResultSnapshot | None:
        expected_fields = {
            "knowledgeVersion": answer.knowledge_version == self._knowledge_version,
            "traceId": answer.trace_id == trace_id,
            "provider": answer.provider == provider_name,
            "demoMode": answer.demo_mode is self._demo_mode,
            "assistantPayload": answer.assistant_payload is not None,
        }
        for field, is_valid in expected_fields.items():
            if not is_valid:
                self._raise_invalid_provider_output(field)
        payload = answer.assistant_payload
        result_repository = self._result_repository
        allowed_answer_statuses = (
            {
                AnswerStatus.SUCCESS,
                AnswerStatus.UNVERIFIED,
                AnswerStatus.CONFLICT,
            }
            if payload is not None and payload.status is AssistantPayloadStatus.OK
            else {AnswerStatus.INSUFFICIENT}
        )
        if answer.status not in allowed_answer_statuses:
            self._raise_invalid_provider_output("assistantPayload.status")
        if (
            payload is None
            or result_repository is None
            or not result_repository.validates_payload(
                owner_ref=provider_user,
                expected_turn_ref=expected_turn_ref,
                payload=payload,
            )
        ):
            self._raise_invalid_provider_output("assistantPayload.resultBinding")
        self._validate_citations(answer=answer, knowledge_version=self._knowledge_version)
        if (
            payload.status is AssistantPayloadStatus.OK
            and payload.intent in KNOWLEDGE_INTENTS
            and payload.result_ref is None
            and not answer.citations
        ):
            self._raise_invalid_provider_output("citations.requiredForKnowledgeAnswer")
        if payload.result_ref is None:
            return None
        snapshot = result_repository.get(
            owner_ref=provider_user,
            result_ref=payload.result_ref,
        )
        if snapshot is None:
            self._raise_invalid_provider_output("assistantPayload.resultBinding")
        return snapshot

    async def _submit_orchestrated(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
        question: str,
        trace_id: str,
        page_context: ControlledPageContext,
    ) -> Message:
        gateway = self._orchestration_gateway
        result_repository = self._result_repository
        if gateway is None or result_repository is None:
            raise DomainError(
                code="ORCHESTRATION_NOT_CONFIGURED",
                message="受控编排 profile 尚未完整配置。",
                status_code=503,
            )
        provider_user = derive_provider_user(
            conversation_id=conversation_id,
            secret=self._provider_user_secret,
        )
        turn_ref = f"turn-{uuid4().hex}"
        provider_conversation_id = self._repository.get_latest_provider_conversation_id(
            conversation_id=conversation_id,
            owner_user_id=owner_user_id,
            provider_name=gateway.provider_name,
        )
        try:
            answer = await gateway.answer_orchestrated(
                question=question,
                trace_id=trace_id,
                provider_conversation_id=provider_conversation_id,
                provider_user=provider_user,
                page_context=page_context,
                turn_ref=turn_ref,
            )
            answer = AssistantAnswer.model_validate(answer.model_dump())
        except ValidationError:
            self._raise_invalid_provider_output("answer.schema")
        business_snapshot = self._validate_orchestration_answer(
            answer=answer,
            provider_name=gateway.provider_name,
            trace_id=trace_id,
            provider_user=provider_user,
            expected_turn_ref=turn_ref,
        )
        if business_snapshot is not None:
            answer = AssistantAnswer.model_validate(
                answer.model_copy(
                    update={
                        "answer": render_business_result_answer(business_snapshot),
                        "limitations": business_result_limitations(business_snapshot),
                    }
                ).model_dump()
            )
        payload = answer.assistant_payload
        if payload is None:
            self._raise_invalid_provider_output("assistantPayload")
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.INTENT_PARSED,
            label="Dify 单次语义解析",
            details={
                "schema": "query-plan.v1",
                "provider": gateway.provider_name,
                "intent": payload.intent.value,
            },
        )
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.AGENT_ROUTED,
            label="Dify 编排路由",
            details={
                "profile": "controlled_orchestration",
                "uiView": payload.ui_view.value,
            },
        )
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.KNOWLEDGE_RETRIEVED,
            label="结果引用与知识检索",
            details={
                "provider": answer.provider,
                "knowledgeVersion": answer.knowledge_version,
                "citationCount": len(answer.citations),
                "hasResultRef": answer.assistant_payload is not None
                and answer.assistant_payload.result_ref is not None,
            },
        )
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.CITATION_VALIDATED,
            label="引用与结果绑定校验",
            details={"citationCount": len(answer.citations)},
        )
        return Message(
            id=f"demo-msg-{uuid4().hex}",
            conversation_id=conversation_id,
            role=MessageRole.ASSISTANT,
            content=AssistantMessageContent(answer=answer),
            trace_id=trace_id,
        )

    def _validate_answer(
        self,
        *,
        answer: AssistantAnswer,
        parsed_query: ParsedQuery,
        routed: RoutedAgent,
        trace_id: str,
    ) -> None:
        expected_fields = {
            "knowledgeVersion": answer.knowledge_version == parsed_query.knowledge_version,
            "traceId": answer.trace_id == trace_id,
            "provider": answer.provider == routed.gateway.provider_name,
            "demoMode": answer.demo_mode is self._demo_mode,
        }
        for field, is_valid in expected_fields.items():
            if not is_valid:
                self._raise_invalid_provider_output(field)

        if answer.assistant_payload is not None:
            self._raise_invalid_provider_output("assistantPayload.notAllowedForBasicQa")
        if answer.status is AnswerStatus.SUCCESS and not answer.citations:
            self._raise_invalid_provider_output("citations.requiredForBasicQaSuccess")

        self._validate_citations(
            answer=answer,
            knowledge_version=parsed_query.knowledge_version,
        )

    def _validate_citations(
        self, *, answer: AssistantAnswer, knowledge_version: str
    ) -> None:
        allowed_statuses = {
            AnswerStatus.SUCCESS: {CitationDataStatus.CONFIRMED},
            AnswerStatus.INSUFFICIENT: {CitationDataStatus.INSUFFICIENT},
            AnswerStatus.CONFLICT: {
                CitationDataStatus.CANDIDATE,
                CitationDataStatus.UNVERIFIED,
            },
            AnswerStatus.UNSUPPORTED: set(),
            AnswerStatus.UNVERIFIED: {CitationDataStatus.UNVERIFIED},
        }
        citation_ids = [citation.knowledge_id for citation in answer.citations]
        unique_citation_ids = set(citation_ids)
        if len(citation_ids) != len(unique_citation_ids):
            self._raise_invalid_provider_output("citation.knowledgeId.unique")
        if answer.status is AnswerStatus.UNSUPPORTED and answer.citations:
            self._raise_invalid_provider_output("citations")
        if answer.status is AnswerStatus.CONFLICT and len(unique_citation_ids) < 2:
            self._raise_invalid_provider_output("citations")

        allowed_data_statuses = allowed_statuses[answer.status]
        for citation in answer.citations:
            if citation.data_status not in allowed_data_statuses:
                self._raise_invalid_provider_output("citation.dataStatus")
            if not self._citation_registry.validate(
                knowledge_version=knowledge_version,
                citation=citation,
            ):
                self._raise_invalid_provider_output("citation.registry")

    @staticmethod
    def _raise_invalid_provider_output(field: str) -> NoReturn:
        raise DomainError(
            code="PROVIDER_OUTPUT_INVALID",
            message="Provider 回答未通过服务端溯源校验。",
            status_code=502,
            retryable=False,
            details={"field": field},
            diagnostic_exception_type="ProviderOutputValidationError",
        )

    def _append_failed_event(self, *, conversation_id: str, trace_id: str) -> None:
        self._append_event(
            conversation_id=conversation_id,
            trace_id=trace_id,
            event_type=PublicEventType.ANSWER_FAILED,
            label="回答失败",
            status="failed",
            details={"error": "sanitized"},
        )

    def _append_event(
        self,
        *,
        conversation_id: str,
        trace_id: str,
        event_type: PublicEventType,
        label: str,
        details: dict[str, str | int | bool],
        status: str = "completed",
    ) -> None:
        event = PublicEvent(
            id=f"demo-event-{uuid4().hex}",
            conversation_id=conversation_id,
            event_type=event_type,
            label=label,
            status=status,
            details=details,
            trace_id=trace_id,
        )
        self._repository.add_event(event)

"""Formal Dify Chatflow gateway for the recoverable PostgreSQL dispatcher."""

from __future__ import annotations

import hashlib

from contracts.domain_v1.conversation import FormalKnowledgeCitationV1, ProviderTraceV1
from contracts.formal_api import LocalAssistantOutput
from contracts.orchestration import (
    AssistantPayloadStatus,
    ControlledPageContext,
    QueryIntent,
    UiView,
)
from imaging_domain.errors import DomainError
from imaging_domain.formal_copy import controlled_formal_markdown
from imaging_domain.formal_service import FormalGatewayRequestContext
from imaging_domain.meta_help import META_HELP_ANSWER, is_meta_help_question
from provider_adapters.dify import DifyApiAdapter


class FormalDifyAnswerGateway:
    """One Dify semantic pass; no local keyword routing and no Provider arithmetic."""

    formal_orchestration = True

    def __init__(self, adapter: DifyApiAdapter) -> None:
        self._adapter = adapter

    async def check_ready(self) -> bool:
        return await self._adapter.check_ready()

    async def generate(
        self,
        *,
        question: str,
        page_context: ControlledPageContext | None,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        if request_context is None:
            raise DomainError(
                code="DIFY_FORMAL_CONTEXT_REQUIRED",
                message="Formal Dify request context is missing.",
                status_code=502,
            )
        result = await self._adapter.request_formal_orchestrated(
            question=question,
            trace_id=request_context.trace_id,
            provider_conversation_id=request_context.provider_conversation_id,
            provider_user=request_context.provider_user,
            page_context=page_context or ControlledPageContext(),
            turn_ref=request_context.turn_ref,
        )
        payload = result.assistant_payload
        if payload is None:
            raise DomainError(
                code="DIFY_ASSISTANT_PAYLOAD_INVALID",
                message="Dify formal output is missing.",
                status_code=502,
            )
        if result.task_id is None:
            raise DomainError(
                code="DIFY_PROVIDER_TASK_REQUIRED",
                message="Dify formal output is missing its workflow task identifier.",
                status_code=502,
            )
        citations = [
            FormalKnowledgeCitationV1(
                citation_id=_citation_id(
                    resource.dataset_id,
                    resource.document_id,
                    resource.segment_id,
                ),
                dataset_id=resource.dataset_id,
                document_id=resource.document_id,
                document_name=resource.document_name,
                segment_id=resource.segment_id,
            )
            for resource in result.resources
        ]
        is_knowledge = payload.intent in {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY}
        is_meta_help = is_meta_help_question(question)
        if is_meta_help and (
            payload.intent is not QueryIntent.GENERAL_QA
            or payload.status is not AssistantPayloadStatus.OK
            or payload.ui_view is not UiView.TEXT
            or payload.result_ref is not None
            or not payload.context_updates.is_empty()
            or citations
            or (result.public_answer or "").strip() != META_HELP_ANSWER
        ):
            raise DomainError(
                code="DIFY_FORMAL_OUTPUT_SHAPE_INVALID",
                message="Dify meta/help output does not match the controlled contract.",
                status_code=502,
                details={"reason": "MetaHelpContract"},
            )
        if is_knowledge:
            if payload.status is AssistantPayloadStatus.OK and not citations and not is_meta_help:
                raise DomainError(
                    code="DIFY_CITATION_REQUIRED",
                    message="Knowledge answer has no approved source citation.",
                    status_code=502,
                )
            if (
                payload.status is AssistantPayloadStatus.CONFLICT
                and len({citation.citation_id for citation in citations}) < 2
            ):
                raise DomainError(
                    code="DIFY_CONFLICT_CITATIONS_INVALID",
                    message="Knowledge conflict requires at least two distinct approved sources.",
                    status_code=502,
                )
            if payload.status not in {
                AssistantPayloadStatus.OK,
                AssistantPayloadStatus.CONFLICT,
            }:
                # Retriever resources are candidates, not answer evidence, on these branches.
                citations = []
        elif citations:
            raise DomainError(
                code="DIFY_CITATION_BRANCH_INVALID",
                message="Business result cannot carry knowledge citations.",
                status_code=502,
            )
        if payload.status is AssistantPayloadStatus.OK and is_knowledge:
            markdown = (result.public_answer or "").strip()
            if not markdown:
                raise DomainError(
                    code="DIFY_PUBLIC_ANSWER_REQUIRED",
                    message="Knowledge answer text is missing.",
                    status_code=502,
                )
        else:
            markdown = controlled_formal_markdown(payload.intent, payload.status)
        return LocalAssistantOutput(
            markdown=markdown,
            citations=citations,
            assistant_payload=payload,
            provider_trace=ProviderTraceV1(
                conversation_id=result.conversation_id,
                message_id=result.message_id,
                task_id=result.task_id,
            ),
        )


def _citation_id(dataset_id: str, document_id: str, segment_id: str) -> str:
    digest = hashlib.sha256(f"{dataset_id}:{document_id}:{segment_id}".encode()).hexdigest()[:32]
    return f"dify-citation-{digest}"

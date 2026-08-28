"""Persistence guard for the fixed, non-RAG meta/help response."""

import pytest
from pydantic import ValidationError

from contracts.domain_v1.conversation import AssistantAnswerContentV1, ProviderTraceV1
from contracts.domain_v1.meta_help import META_HELP_ANSWER
from contracts.orchestration import AssistantPayload, AssistantPayloadStatus, QueryIntent, UiView


def _payload(*, intent: QueryIntent = QueryIntent.GENERAL_QA) -> AssistantPayload:
    return AssistantPayload(
        turn_ref=f"turn-{'a' * 32}",
        intent=intent,
        status=AssistantPayloadStatus.OK,
        ui_view=UiView.TEXT,
    )


def _trace() -> ProviderTraceV1:
    return ProviderTraceV1(conversation_id="conversation", message_id="message", task_id="task")


def test_exact_controlled_meta_help_persists_without_knowledge_citations() -> None:
    content = AssistantAnswerContentV1(
        markdown=META_HELP_ANSWER,
        assistant_payload=_payload(),
        provider_trace=_trace(),
    )

    assert content.citations == []


@pytest.mark.parametrize(
    ("markdown", "intent"),
    [
        (META_HELP_ANSWER + "。", QueryIntent.GENERAL_QA),
        (META_HELP_ANSWER, QueryIntent.RULE_QUERY),
    ],
)
def test_meta_help_exception_does_not_relax_ordinary_knowledge_gate(
    markdown: str, intent: QueryIntent
) -> None:
    with pytest.raises(ValidationError, match="knowledge answers require citations"):
        AssistantAnswerContentV1(
            markdown=markdown,
            assistant_payload=_payload(intent=intent),
            provider_trace=_trace(),
        )

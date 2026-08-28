"""Provider placeholders whose contracts remain unconfirmed."""

from contracts.models import AssistantAnswer, ParsedQuery
from imaging_domain.errors import ProviderNotConfiguredError


class TranAIModelAdapter:
    provider_name = "TranAI (未配置)"
    configured = False

    async def extract_intent(
        self,
        *,
        question: str,
        knowledge_version: str,
        conversation_id: str,
    ) -> ParsedQuery:
        del question, knowledge_version, conversation_id
        raise ProviderNotConfiguredError("TranAI")


class UnconfiguredDifyAdapter:
    provider_name = "Dify (未配置)"
    configured = False

    async def answer(
        self,
        *,
        parsed_query: ParsedQuery,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
    ) -> AssistantAnswer:
        del parsed_query, trace_id, provider_conversation_id, provider_user
        raise ProviderNotConfiguredError("Dify")

    async def check_ready(self) -> bool:
        return False

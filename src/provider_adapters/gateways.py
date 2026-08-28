"""Stable provider gateway protocols."""

from dataclasses import dataclass
from typing import Protocol

from contracts.models import AgentKey, AssistantAnswer, Citation, ParsedQuery
from contracts.orchestration import ControlledPageContext
from imaging_domain.errors import DomainError


class ModelGateway(Protocol):
    provider_name: str

    async def extract_intent(
        self,
        *,
        question: str,
        knowledge_version: str,
        conversation_id: str,
    ) -> ParsedQuery: ...


class DifyGateway(Protocol):
    provider_name: str
    configured: bool

    async def answer(
        self,
        *,
        parsed_query: ParsedQuery,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
    ) -> AssistantAnswer: ...

    async def check_ready(self) -> bool: ...


class OrchestrationDifyGateway(Protocol):
    provider_name: str
    configured: bool

    async def answer_orchestrated(
        self,
        *,
        question: str,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
        page_context: ControlledPageContext,
        turn_ref: str,
    ) -> AssistantAnswer: ...

    async def check_ready(self) -> bool: ...


class CitationRegistry(Protocol):
    """Validates citations against a provider-specific authoritative policy."""

    def validate(self, *, knowledge_version: str, citation: Citation) -> bool: ...


@dataclass(frozen=True, slots=True)
class RoutedAgent:
    agent_key: AgentKey
    gateway: DifyGateway


class AgentRouter(Protocol):
    def route(self, parsed_query: ParsedQuery) -> RoutedAgent: ...


class BasicAgentRouter:
    """First-stage router; only basic_qa is registered."""

    def __init__(self, gateways: dict[AgentKey, DifyGateway]) -> None:
        self._gateways = dict(gateways)

    def route(self, parsed_query: ParsedQuery) -> RoutedAgent:
        gateway = self._gateways.get(parsed_query.agent_key)
        if gateway is None:
            raise DomainError(
                code="AGENT_NOT_AVAILABLE",
                message="请求的 Agent 在当前阶段不可用。",
                status_code=422,
                details={"agentKey": parsed_query.agent_key.value},
            )
        return RoutedAgent(agent_key=parsed_query.agent_key, gateway=gateway)

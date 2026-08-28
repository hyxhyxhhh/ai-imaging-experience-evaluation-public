"""Provider boundaries and local Demo adapters."""

from provider_adapters.dify import (
    DIFY_CHATFLOW_API_BASE_URL,
    DIFY_CHATFLOW_MODE,
    DIFY_ORCHESTRATION_PROVIDER_NAME,
    DIFY_TEST_PROVIDER_NAME,
    DIFY_TEST_USER,
    DIFY_UNCLEANED_STATUS,
    DifyApiAdapter,
    DifySseConsumer,
    DifyStreamLimits,
    DifyTestCitationRegistry,
    build_dify_knowledge_id,
    build_dify_source_locator,
)
from provider_adapters.fake import FakeCitationRegistry, FakeDifyGateway, FakeModelGateway
from provider_adapters.gateways import (
    AgentRouter,
    BasicAgentRouter,
    CitationRegistry,
    DifyGateway,
    ModelGateway,
    OrchestrationDifyGateway,
    RoutedAgent,
)
from provider_adapters.orchestration_fake import (
    FAKE_ORCHESTRATION_PROVIDER_NAME,
    FakeOrchestrationDifyGateway,
)
from provider_adapters.real import TranAIModelAdapter, UnconfiguredDifyAdapter

__all__ = [
    "DIFY_CHATFLOW_API_BASE_URL",
    "DIFY_CHATFLOW_MODE",
    "DIFY_ORCHESTRATION_PROVIDER_NAME",
    "DIFY_TEST_PROVIDER_NAME",
    "DIFY_TEST_USER",
    "DIFY_UNCLEANED_STATUS",
    "FAKE_ORCHESTRATION_PROVIDER_NAME",
    "AgentRouter",
    "BasicAgentRouter",
    "CitationRegistry",
    "DifyApiAdapter",
    "DifyGateway",
    "DifySseConsumer",
    "DifyStreamLimits",
    "DifyTestCitationRegistry",
    "FakeCitationRegistry",
    "FakeDifyGateway",
    "FakeModelGateway",
    "FakeOrchestrationDifyGateway",
    "ModelGateway",
    "OrchestrationDifyGateway",
    "RoutedAgent",
    "TranAIModelAdapter",
    "UnconfiguredDifyAdapter",
    "build_dify_knowledge_id",
    "build_dify_source_locator",
]

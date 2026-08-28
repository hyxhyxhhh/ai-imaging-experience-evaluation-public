"""Versioned parsed-query and Agent routing contracts."""

from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, JsonValue, field_validator, model_validator

from contracts.domain_v1.common import ContractV1Model, Identifier, validate_json_size
from contracts.models import AgentKey, Intent
from contracts.orchestration import ControlledPageContext, QueryIntent

PARSED_QUERY_SCHEMA_VERSION: Literal["parsed-query.v1"] = "parsed-query.v1"
AGENT_ROUTE_SCHEMA_VERSION: Literal["agent-route.v1"] = "agent-route.v1"


class AgentCapability(StrEnum):
    KNOWLEDGE_SEARCH = "knowledge_search"
    RULE_EXPLAIN = "rule_explain"
    RUN_ANALYZE = "run_analyze"
    RUN_STATUS_READ = "run_status_read"
    SCORE_RESULT_READ = "score_result_read"
    COMPARISON_RESULT_READ = "comparison_result_read"
    DATA_QUALITY_READ = "data_quality_read"
    JIRA_ISSUE_READ = "jira_issue_read"
    REPORT_FACT_READ = "report_fact_read"


class RouteTargetType(StrEnum):
    DIFY_APP = "dify_app"
    BUSINESS_SERVICE = "business_service"


DEMO_INTENT_TO_QUERY_INTENT: Mapping[Intent, QueryIntent] = {
    Intent.KNOWLEDGE_QUESTION: QueryIntent.GENERAL_QA,
    Intent.RULE_QUESTION: QueryIntent.RULE_QUERY,
    Intent.PROGRESS_QUESTION: QueryIntent.RUN_STATUS,
    Intent.UNSUPPORTED: QueryIntent.GENERAL_QA,
}

AGENT_ALLOWED_INTENTS: Mapping[AgentKey, frozenset[QueryIntent]] = {
    AgentKey.BASIC_QA: frozenset(
        {QueryIntent.GENERAL_QA, QueryIntent.RULE_QUERY, QueryIntent.RUN_STATUS}
    ),
    AgentKey.KEI_EXPLAIN: frozenset(
        {
            QueryIntent.RULE_QUERY,
            QueryIntent.SCORE_OVERVIEW,
            QueryIntent.SCORE_DETAIL,
            QueryIntent.SCORE_EXPLAIN,
        }
    ),
    AgentKey.COMPARISON_INSIGHT: frozenset({QueryIntent.COMPARISON}),
    AgentKey.JIRA_ANALYSIS: frozenset(
        {
            QueryIntent.GENERAL_QA,
            QueryIntent.RUN_ANALYZE,
            QueryIntent.DATA_QUALITY,
        }
    ),
    AgentKey.REPORT_DRAFT: frozenset({QueryIntent.REPORT_DRAFT}),
}

AGENT_ALLOWED_CAPABILITIES: Mapping[AgentKey, frozenset[AgentCapability]] = {
    AgentKey.BASIC_QA: frozenset(
        {
            AgentCapability.KNOWLEDGE_SEARCH,
            AgentCapability.RULE_EXPLAIN,
            AgentCapability.RUN_STATUS_READ,
        }
    ),
    AgentKey.KEI_EXPLAIN: frozenset(
        {
            AgentCapability.KNOWLEDGE_SEARCH,
            AgentCapability.RULE_EXPLAIN,
            AgentCapability.SCORE_RESULT_READ,
        }
    ),
    AgentKey.COMPARISON_INSIGHT: frozenset(
        {
            AgentCapability.KNOWLEDGE_SEARCH,
            AgentCapability.COMPARISON_RESULT_READ,
        }
    ),
    AgentKey.JIRA_ANALYSIS: frozenset(
        {
            AgentCapability.KNOWLEDGE_SEARCH,
            AgentCapability.RUN_ANALYZE,
            AgentCapability.DATA_QUALITY_READ,
            AgentCapability.JIRA_ISSUE_READ,
        }
    ),
    AgentKey.REPORT_DRAFT: frozenset(
        {
            AgentCapability.KNOWLEDGE_SEARCH,
            AgentCapability.SCORE_RESULT_READ,
            AgentCapability.COMPARISON_RESULT_READ,
            AgentCapability.REPORT_FACT_READ,
        }
    ),
}

INTENT_REQUIRED_CAPABILITIES: Mapping[QueryIntent, frozenset[AgentCapability]] = {
    QueryIntent.GENERAL_QA: frozenset({AgentCapability.KNOWLEDGE_SEARCH}),
    QueryIntent.RULE_QUERY: frozenset(
        {AgentCapability.KNOWLEDGE_SEARCH, AgentCapability.RULE_EXPLAIN}
    ),
    QueryIntent.RUN_ANALYZE: frozenset({AgentCapability.RUN_ANALYZE}),
    QueryIntent.RUN_STATUS: frozenset({AgentCapability.RUN_STATUS_READ}),
    QueryIntent.SCORE_OVERVIEW: frozenset({AgentCapability.SCORE_RESULT_READ}),
    QueryIntent.SCORE_DETAIL: frozenset({AgentCapability.SCORE_RESULT_READ}),
    QueryIntent.COMPARISON: frozenset(
        {AgentCapability.COMPARISON_RESULT_READ}
    ),
    QueryIntent.SCORE_EXPLAIN: frozenset(
        {AgentCapability.SCORE_RESULT_READ, AgentCapability.RULE_EXPLAIN}
    ),
    QueryIntent.DATA_QUALITY: frozenset({AgentCapability.DATA_QUALITY_READ}),
    QueryIntent.REPORT_DRAFT: frozenset({AgentCapability.REPORT_FACT_READ}),
}


def map_demo_intent(intent: Intent) -> QueryIntent:
    return DEMO_INTENT_TO_QUERY_INTENT[intent]


class ParsedQueryV1(ContractV1Model):
    schema_version: Literal["parsed-query.v1"] = PARSED_QUERY_SCHEMA_VERSION
    agent_key: AgentKey
    intent: QueryIntent
    query: Annotated[str, Field(min_length=1, max_length=4_000)]
    entities: dict[
        Annotated[str, Field(min_length=1, max_length=80)], JsonValue
    ] = Field(default_factory=dict, max_length=40)
    knowledge_version: Annotated[str, Field(min_length=1, max_length=128)]
    conversation_id: Identifier
    page_context: ControlledPageContext | None = None

    @model_validator(mode="after")
    def validate_agent_intent(self) -> "ParsedQueryV1":
        if self.intent not in AGENT_ALLOWED_INTENTS[self.agent_key]:
            raise ValueError("agentKey does not support intent")
        validate_json_size(
            self.model_dump(mode="json", by_alias=True),
            maximum=32_000,
        )
        return self


class AgentRouteV1(ContractV1Model):
    schema_version: Literal["agent-route.v1"] = AGENT_ROUTE_SCHEMA_VERSION
    agent_key: AgentKey
    target_type: RouteTargetType
    target_ref: Identifier
    capabilities: list[AgentCapability] = Field(min_length=1, max_length=12)

    @field_validator("capabilities")
    @classmethod
    def validate_capabilities(
        cls, capabilities: list[AgentCapability]
    ) -> list[AgentCapability]:
        if len(capabilities) != len(set(capabilities)):
            raise ValueError("capabilities must be unique")
        return capabilities

    @model_validator(mode="after")
    def validate_agent_capabilities(self) -> "AgentRouteV1":
        if not set(self.capabilities).issubset(AGENT_ALLOWED_CAPABILITIES[self.agent_key]):
            raise ValueError("route contains a capability not allowed for agentKey")
        return self


class AgentRoutingDecisionV1(ContractV1Model):
    schema_version: Literal["agent-routing-decision.v1"] = "agent-routing-decision.v1"
    parsed_query: ParsedQueryV1
    route: AgentRouteV1

    @model_validator(mode="after")
    def validate_route_matches_query(self) -> "AgentRoutingDecisionV1":
        if self.parsed_query.agent_key is not self.route.agent_key:
            raise ValueError("route agentKey must match parsed query")
        required = INTENT_REQUIRED_CAPABILITIES[self.parsed_query.intent]
        if not required.issubset(self.route.capabilities):
            raise ValueError("route capabilities do not satisfy query intent")
        return self

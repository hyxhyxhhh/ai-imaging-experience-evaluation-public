"""Real PostgreSQL proof for the isolated seven-tool scoring ingress."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.dify_scoring_tool_app import (
    DifyScoringToolRuntimeSettings,
    create_dify_scoring_tool_app,
)
from apps.api.dify_tool_config import DifyToolIngressSettings
from contracts.business import BusinessCapability
from contracts.orchestration import QueryIntent, SubjectMention, SubjectRole, UiView
from database.bootstrap import LocalMvpBootstrapSpec, bootstrap_local_mvp
from database.config import DatabaseSettings
from database.session import create_session_factory

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("clean_database")]
TOOL_TOKEN = "synthetic-scoring-tool-token-000000000001"
CONVERSATION_REF = f"dify-user-{'a' * 32}"

CAPABILITY_CASES = {
    BusinessCapability.CONTEXT_READ: (QueryIntent.GENERAL_QA, UiView.TEXT),
    BusinessCapability.RUN_ANALYZE: (QueryIntent.RUN_ANALYZE, UiView.QUALITY_SUMMARY),
    BusinessCapability.SCORE_QUERY: (QueryIntent.SCORE_OVERVIEW, UiView.SCORE_OVERVIEW),
    BusinessCapability.COMPARISON_QUERY: (
        QueryIntent.COMPARISON,
        UiView.COMPARISON_CHART,
    ),
    BusinessCapability.SCORE_EXPLAIN: (QueryIntent.SCORE_EXPLAIN, UiView.SCORE_DETAIL),
    BusinessCapability.QUALITY_QUERY: (QueryIntent.DATA_QUALITY, UiView.QUALITY_SUMMARY),
    BusinessCapability.REPORT_FACTS: (QueryIntent.REPORT_DRAFT, UiView.REPORT_DRAFT),
}


def _ingress_settings() -> DifyToolIngressSettings:
    return DifyToolIngressSettings(
        profile="dify_tool_ingress_scoring",
        enabled=True,
        bind_host="127.0.0.1",
        port=8040,
        token=TOOL_TOKEN,
    )


def _payload(capability: BusinessCapability) -> dict[str, Any]:
    intent, view = CAPABILITY_CASES[capability]
    return {
        "schemaVersion": "business-capability-request.v1",
        "conversationRef": CONVERSATION_REF,
        "turnRef": f"turn-{capability.value}",
        "queryPlan": {
            "schemaVersion": "query-plan.v1",
            "intent": intent.value,
            "runRef": None,
            "subjects": [
                SubjectMention(raw_mention="CN5C", role=SubjectRole.SUBJECT).model_dump(
                    mode="json", by_alias=True
                )
            ],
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
                "view": view.value,
                "detailLevel": "normal",
                "includeExplanation": True,
                "includeEvidence": True,
            },
            "ambiguities": [],
            "missingFields": [],
        },
    }


@pytest.mark.asyncio
async def test_scoring_profile_backs_all_seven_tools_with_postgresql(
    database_engine: AsyncEngine,
    postgres_urls: tuple[str, str, str],
) -> None:
    await bootstrap_local_mvp(
        create_session_factory(database_engine),
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime_url, _, _ = postgres_urls
    app = create_dify_scoring_tool_app(
        ingress_settings=_ingress_settings(),
        runtime_settings=DifyScoringToolRuntimeSettings(
            database=DatabaseSettings(url=runtime_url, ssl_mode="disable")
        ),
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        responses = {
            capability: await client.post(
                f"/api/v1/dify-tools/{capability.value}",
                json=_payload(capability),
                headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
            )
            for capability in BusinessCapability
        }

    assert all(response.status_code == 200 for response in responses.values())
    for capability in {
        BusinessCapability.CONTEXT_READ,
        BusinessCapability.SCORE_QUERY,
        BusinessCapability.COMPARISON_QUERY,
        BusinessCapability.SCORE_EXPLAIN,
        BusinessCapability.QUALITY_QUERY,
    }:
        result = responses[capability].json()["result"]
        assert result["status"] == "ok"
        assert result["resultRef"]
        assert result["summaryFacts"]["scoreSemantics"] == "base_tier_only"
        assert result["evidenceRefs"]
        assert all(item["locator"].startswith("数据采集") for item in result["evidenceRefs"])
        assert "基础档位，不含未具备变量的扣分项" in result["summaryFacts"]["limitation"]

    for capability in {BusinessCapability.RUN_ANALYZE, BusinessCapability.REPORT_FACTS}:
        result = responses[capability].json()["result"]
        assert result["status"] == "insufficient"
        assert result["resultRef"] is None
        assert result["evidenceRefs"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "capability",
    [BusinessCapability.COMPARISON_QUERY, BusinessCapability.QUALITY_QUERY],
)
async def test_collection_queries_with_empty_subjects_use_all_approved_objects(
    capability: BusinessCapability,
    database_engine: AsyncEngine,
    postgres_urls: tuple[str, str, str],
) -> None:
    await bootstrap_local_mvp(
        create_session_factory(database_engine),
        spec=LocalMvpBootstrapSpec(
            tenant_key="local-mvp",
            user_key="local-mvp-principal",
        ),
    )
    runtime_url, _, _ = postgres_urls
    app = create_dify_scoring_tool_app(
        ingress_settings=_ingress_settings(),
        runtime_settings=DifyScoringToolRuntimeSettings(
            database=DatabaseSettings(url=runtime_url, ssl_mode="disable")
        ),
    )
    payload = _payload(capability)
    payload["queryPlan"]["subjects"] = []
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.post(
            f"/api/v1/dify-tools/{capability.value}",
            json=payload,
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["status"] == "ok"
    assert {row["values"]["subject"] for row in result["previewRows"]} == {
        "VIVO V60",
        "CN7C",
        "CN5C",
        "Reno15 5G",
    }

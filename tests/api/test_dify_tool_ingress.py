"""Adversarial tests for the isolated seven-tool Dify ingress."""

import asyncio
import importlib
import json
import socket
import sys
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
from fastapi.routing import APIRoute
from starlette.types import ASGIApp, Message, Receive

from apps.api.dify_scoring_tool_app import (
    DifyScoringToolRuntimeSettings,
    create_dify_scoring_tool_app,
)
from apps.api.dify_tool_app import create_dify_tool_app
from apps.api.dify_tool_config import (
    DIFY_TOOL_FORMAL_INGRESS_PROFILE,
    DIFY_TOOL_SCORING_INGRESS_PROFILE,
    DifyToolIngressSettings,
)
from apps.api.dify_tool_routes import DIFY_TOOL_PATHS, DifyToolService
from contracts.business import BusinessCapability, BusinessCapabilityResult, BusinessResultStatus
from contracts.orchestration import ContextUpdates, QueryIntent, QueryPlan, UiView
from database.config import DatabaseConfigurationError, DatabaseSettings
from database.feishu_formal_target import FeishuFormalRuntimeTarget
from scripts.run_dify_tool_ingress import main as run_ingress

TOOL_TOKEN = "tool-ingress-secret-that-is-only-synthetic-0001"
CONVERSATION_REF = f"dify-user-{'a' * 32}"

CAPABILITY_CASES = {
    BusinessCapability.CONTEXT_READ: (QueryIntent.GENERAL_QA, UiView.TEXT),
    BusinessCapability.RUN_ANALYZE: (QueryIntent.RUN_ANALYZE, UiView.QUALITY_SUMMARY),
    BusinessCapability.SCORE_QUERY: (QueryIntent.SCORE_OVERVIEW, UiView.SCORE_OVERVIEW),
    BusinessCapability.COMPARISON_QUERY: (
        QueryIntent.COMPARISON,
        UiView.COMPARISON_CHART,
    ),
    BusinessCapability.SCORE_EXPLAIN: (
        QueryIntent.SCORE_EXPLAIN,
        UiView.SCORE_OVERVIEW,
    ),
    BusinessCapability.QUALITY_QUERY: (QueryIntent.DATA_QUALITY, UiView.QUALITY_SUMMARY),
    BusinessCapability.REPORT_FACTS: (QueryIntent.REPORT_DRAFT, UiView.REPORT_DRAFT),
}


class CountingUnavailableGateway:
    def __init__(self) -> None:
        self.calls = 0

    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult:
        del conversation_ref
        self.calls += 1
        return BusinessCapabilityResult(
            turn_ref=turn_ref,
            source_capability=capability,
            query_intent=query_plan.intent,
            status=BusinessResultStatus.INSUFFICIENT,
            ui_view=UiView.TEXT,
        )


class BlockingGateway(CountingUnavailableGateway):
    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult:
        self.calls += 1
        self.entered.set()
        await self.release.wait()
        return BusinessCapabilityResult(
            turn_ref=turn_ref,
            source_capability=capability,
            query_intent=query_plan.intent,
            status=BusinessResultStatus.INSUFFICIENT,
            ui_view=UiView.TEXT,
        )


class InvalidBindingGateway(CountingUnavailableGateway):
    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult:
        del conversation_ref, turn_ref
        self.calls += 1
        return BusinessCapabilityResult(
            turn_ref="turn-wrong",
            source_capability=capability,
            query_intent=query_plan.intent,
            status=BusinessResultStatus.INSUFFICIENT,
            ui_view=UiView.TEXT,
        )


class InvalidShapeGateway(CountingUnavailableGateway):
    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult:
        del conversation_ref
        self.calls += 1
        return BusinessCapabilityResult.model_construct(
            turn_ref=turn_ref,
            source_capability=capability,
            query_intent=query_plan.intent,
            status=BusinessResultStatus.INSUFFICIENT,
            result_ref=None,
            summary_facts={"forgedScore": 83},
            preview_rows=[],
            evidence_refs=[],
            context_updates=ContextUpdates(),
            ui_view=UiView.TEXT,
        )


class InvalidTypeGateway(CountingUnavailableGateway):
    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> Any:
        del capability, query_plan, conversation_ref, turn_ref
        self.calls += 1
        return object()


def _settings(**overrides: object) -> DifyToolIngressSettings:
    values: dict[str, object] = {
        "profile": "dify_tool_ingress",
        "enabled": True,
        "bind_host": "127.0.0.1",
        "port": 8040,
        "token": TOOL_TOKEN,
        "max_body_bytes": 32 * 1024,
        "max_concurrency": 4,
        "rate_limit_requests": 30,
        "rate_limit_window_seconds": 60.0,
        "timeout_seconds": 10.0,
    }
    values.update(overrides)
    return DifyToolIngressSettings(**values)  # type: ignore[arg-type]


def _payload(
    capability: BusinessCapability, *, turn_ref: str = "turn-ingress-001"
) -> dict[str, Any]:
    intent, view = CAPABILITY_CASES[capability]
    return {
        "schemaVersion": "business-capability-request.v1",
        "conversationRef": CONVERSATION_REF,
        "turnRef": turn_ref,
        "queryPlan": {
            "schemaVersion": "query-plan.v1",
            "intent": intent.value,
            "runRef": None,
            "subjects": [],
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


def _headers(body: bytes, *, token: str = TOOL_TOKEN) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("capability", list(BusinessCapability))
async def test_each_tool_returns_only_valid_not_ready_contract(
    capability: BusinessCapability,
) -> None:
    gateway = CountingUnavailableGateway()
    app = create_dify_tool_app(settings=_settings(), gateway=gateway)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            f"/api/v1/dify-tools/{capability.value}",
            json=_payload(capability),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )

    assert response.status_code == 200
    result = response.json()["result"]
    assert result == {
        "schemaVersion": "business-capability-result.v1",
        "turnRef": "turn-ingress-001",
        "sourceCapability": capability.value,
        "queryIntent": CAPABILITY_CASES[capability][0].value,
        "status": "insufficient",
        "resultRef": None,
        "summaryFacts": {},
        "previewRows": [],
        "evidenceRefs": [],
        "contextUpdates": {
            "activeRunRef": None,
            "selectedSubjectRef": None,
            "selectedComparisonId": None,
            "selectedScoreResultId": None,
            "selectedView": None,
            "pendingUploadRef": None,
            "ruleVersionRef": None,
        },
        "uiView": "text",
    }
    assert gateway.calls == 1
    assert response.headers["cache-control"] == "no-store"
    serialized = response.text.casefold()
    for forbidden in ("synthetic", "fixturetype", "83/100", "synthetic-a", "synthetic-b"):
        assert forbidden not in serialized


def test_runtime_route_surface_is_exactly_seven_post_operations() -> None:
    app = create_dify_tool_app(settings=_settings())
    routes = [route for route in app.routes if isinstance(route, APIRoute)]

    assert {route.path for route in routes} == set(DIFY_TOOL_PATHS)
    assert all(route.methods == {"POST"} for route in routes)
    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None
    assert TOOL_TOKEN not in repr(
        DifyToolService(
            gateway=CountingUnavailableGateway(), enabled=True, token=TOOL_TOKEN
        )
    )


@pytest.mark.asyncio
async def test_unknown_docs_schema_and_non_post_never_execute_gateway() -> None:
    gateway = CountingUnavailableGateway()
    app = create_dify_tool_app(settings=_settings(), gateway=gateway)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        responses = [
            await client.get("/docs"),
            await client.get("/redoc"),
            await client.get("/openapi.json"),
            await client.get("/api/v1/health/live"),
            await client.get("/api/v1/dify-tools/context_read"),
            await client.post("/api/v1/dify-tools/not_allowed", json={}),
        ]

    assert [response.status_code for response in responses] == [404, 404, 404, 404, 405, 404]
    assert gateway.calls == 0
    assert all(response.headers["cache-control"] == "no-store" for response in responses)


@pytest.mark.asyncio
async def test_unconfigured_app_rejects_before_receiving_body_or_calling_gateway() -> None:
    gateway = CountingUnavailableGateway()
    app = create_dify_tool_app(gateway=gateway)
    body = json.dumps(_payload(BusinessCapability.CONTEXT_READ)).encode()
    response, receive_calls = await _direct_request(
        app,
        path="/api/v1/dify-tools/context_read",
        headers=_headers(body),
        receive_factory=_forbidden_receive,
    )

    assert response["status"] == 503
    assert response["json"]["error"]["code"] == "DIFY_TOOL_INGRESS_PROFILE_REQUIRED"
    assert receive_calls() == 0
    assert gateway.calls == 0


@pytest.mark.parametrize(
    ("environment", "expected_error"),
    [
        ({}, "DIFY_TOOL_INGRESS_PROFILE_REQUIRED"),
        ({"APP_ENV": "wrong"}, "DIFY_TOOL_INGRESS_PROFILE_REQUIRED"),
        (
            {"APP_ENV": "dify_tool_ingress", "DIFY_TOOL_INGRESS_ENABLED": "false"},
            "DIFY_TOOL_INGRESS_NOT_ENABLED",
        ),
        (
            {
                "APP_ENV": "dify_tool_ingress",
                "DIFY_TOOL_INGRESS_ENABLED": "true",
                "DIFY_TOOL_INGRESS_BIND_HOST": "0.0.0.0",
                "DIFY_TOOL_API_TOKEN": TOOL_TOKEN,
            },
            "DIFY_TOOL_INGRESS_LOOPBACK_REQUIRED",
        ),
        (
            {
                "APP_ENV": "dify_tool_ingress",
                "DIFY_TOOL_INGRESS_ENABLED": "true",
                "DIFY_TOOL_API_TOKEN": "short",
            },
            "DIFY_TOOL_AUTH_REQUIRED",
        ),
        (
            {
                "APP_ENV": "dify_tool_ingress",
                "DIFY_TOOL_INGRESS_ENABLED": "true",
                "DIFY_TOOL_API_TOKEN": TOOL_TOKEN,
                "LOCAL_MVP_AUTH_TOKEN": TOOL_TOKEN,
            },
            "DIFY_TOOL_AUTH_REUSE_FORBIDDEN",
        ),
        (
            {
                "APP_ENV": "dify_tool_ingress",
                "DIFY_TOOL_INGRESS_ENABLED": "true",
                "DIFY_TOOL_API_TOKEN": TOOL_TOKEN,
                "DIFY_API_KEY": TOOL_TOKEN,
            },
            "DIFY_TOOL_AUTH_REUSE_FORBIDDEN",
        ),
    ],
)
def test_profile_and_secret_configuration_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    expected_error: str,
) -> None:
    names = {
        "APP_ENV",
        "DIFY_TOOL_INGRESS_ENABLED",
        "DIFY_TOOL_INGRESS_BIND_HOST",
        "DIFY_TOOL_INGRESS_PORT",
        "DIFY_TOOL_API_TOKEN",
        "LOCAL_MVP_AUTH_TOKEN",
        "DIFY_API_KEY",
        "DB_URL",
    }
    for name in names:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DB_URL", "must-not-be-read")
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    settings = DifyToolIngressSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == expected_error
    assert TOOL_TOKEN not in repr(settings)
    assert "must-not-be-read" not in repr(settings)


@pytest.mark.parametrize("host", ["0.0.0.0", "localhost", "::1", "192.0.2.10"])
def test_every_non_ipv4_loopback_bind_is_rejected(
    monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    monkeypatch.setenv("APP_ENV", "dify_tool_ingress")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_ENABLED", "true")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_BIND_HOST", host)
    monkeypatch.setenv("DIFY_TOOL_API_TOKEN", TOOL_TOKEN)

    settings = DifyToolIngressSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "DIFY_TOOL_INGRESS_LOOPBACK_REQUIRED"


def test_explicit_ingress_profile_is_configured_without_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LOCAL_MVP_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("DIFY_API_KEY", raising=False)
    monkeypatch.setenv("APP_ENV", "dify_tool_ingress")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_ENABLED", "true")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("DIFY_TOOL_API_TOKEN", TOOL_TOKEN)
    monkeypatch.setenv("DB_URL", "must-not-be-read")

    settings = DifyToolIngressSettings.from_environment()

    assert settings.configured is True
    assert not hasattr(settings, "database")
    assert "must-not-be-read" not in repr(settings)


def test_runner_refuses_bad_profile_and_passes_only_loopback_to_uvicorn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    def capture_run(_: object, **kwargs: object) -> None:
        calls.append(kwargs)

    monkeypatch.setattr("scripts.run_dify_tool_ingress.uvicorn.run", capture_run)
    monkeypatch.setattr("scripts.run_dify_tool_ingress.sys.platform", "linux")
    monkeypatch.delenv("APP_ENV", raising=False)
    assert run_ingress() == 2
    assert calls == []

    monkeypatch.setenv("APP_ENV", "dify_tool_ingress")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_ENABLED", "true")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("DIFY_TOOL_API_TOKEN", TOOL_TOKEN)
    monkeypatch.delenv("LOCAL_MVP_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("DIFY_API_KEY", raising=False)

    assert run_ingress() == 0
    assert calls == [
        {
            "host": "127.0.0.1",
            "port": 8040,
            "access_log": False,
            "log_level": "info",
            "loop": "none",
        }
    ]


@pytest.mark.parametrize(("platform", "policy_calls"), [("win32", 1), ("linux", 0)])
def test_runner_selects_windows_psycopg_compatible_event_loop(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    policy_calls: int,
) -> None:
    selected_policy = object()
    applied: list[object] = []
    uvicorn_calls: list[dict[str, object]] = []
    monkeypatch.setenv("APP_ENV", "dify_tool_ingress")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_ENABLED", "true")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("DIFY_TOOL_API_TOKEN", TOOL_TOKEN)
    monkeypatch.delenv("LOCAL_MVP_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("DIFY_API_KEY", raising=False)
    monkeypatch.setattr("scripts.run_dify_tool_ingress.sys.platform", platform)
    monkeypatch.setattr(
        "scripts.run_dify_tool_ingress.asyncio.WindowsSelectorEventLoopPolicy",
        lambda: selected_policy,
        raising=False,
    )
    monkeypatch.setattr(
        "scripts.run_dify_tool_ingress.asyncio.set_event_loop_policy",
        applied.append,
    )
    monkeypatch.setattr(
        "scripts.run_dify_tool_ingress.uvicorn.run",
        lambda _app, **kwargs: uvicorn_calls.append(kwargs),
    )

    assert run_ingress() == 0
    assert applied == [selected_policy] * policy_calls
    assert uvicorn_calls[0]["loop"] == "none"


def test_runner_installs_windows_policy_before_app_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def policy_factory() -> object:
        calls.append("factory")
        return object()

    def build_app(**_kwargs: object) -> object:
        calls.append("app")
        return object()

    monkeypatch.setenv("APP_ENV", "dify_tool_ingress")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_ENABLED", "true")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("DIFY_TOOL_API_TOKEN", TOOL_TOKEN)
    monkeypatch.setattr("scripts.run_dify_tool_ingress.sys.platform", "win32")
    monkeypatch.setattr(
        "scripts.run_dify_tool_ingress.asyncio.WindowsSelectorEventLoopPolicy",
        policy_factory,
        raising=False,
    )
    monkeypatch.setattr(
        "scripts.run_dify_tool_ingress.asyncio.set_event_loop_policy",
        lambda _policy: calls.append("set"),
    )
    monkeypatch.setattr(
        "scripts.run_dify_tool_ingress.create_dify_tool_app",
        build_app,
    )
    monkeypatch.setattr(
        "scripts.run_dify_tool_ingress.uvicorn.run",
        lambda *_args, **_kwargs: calls.append("run"),
    )

    assert run_ingress() == 0
    assert calls == ["factory", "set", "app", "run"]


def test_scoring_ingress_profile_loads_database_only_when_explicit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", DIFY_TOOL_SCORING_INGRESS_PROFILE)
    monkeypatch.setenv("DIFY_TOOL_INGRESS_ENABLED", "true")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("DIFY_TOOL_API_TOKEN", TOOL_TOKEN)
    monkeypatch.setenv(
        "DB_URL",
        "postgresql+psycopg://synthetic@127.0.0.1/imaging_business_test?sslmode=disable",
    )
    monkeypatch.setenv("DB_SSL_MODE", "disable")
    monkeypatch.setenv("LOCAL_MVP_SCORING_SCOPE_NAME", "本地 MVP 范围")
    monkeypatch.setenv("LOCAL_MVP_SCORING_CLASSIFICATION", "S1")
    monkeypatch.delenv("LOCAL_MVP_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("DIFY_API_KEY", raising=False)

    ingress = DifyToolIngressSettings.from_environment()
    runtime = DifyScoringToolRuntimeSettings.from_environment()

    assert ingress.configured is True
    assert ingress.profile == DIFY_TOOL_SCORING_INGRESS_PROFILE
    assert runtime.database.ssl_mode == "disable"
    assert runtime.scoring_source_scope_name == "本地 MVP 范围"
    assert runtime.scoring_source_classification == "S1"
    assert "synthetic@" not in repr(runtime.database)


def test_formal_ingress_derives_principal_later_and_rejects_ambient_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", DIFY_TOOL_FORMAL_INGRESS_PROFILE)
    monkeypatch.setenv(
        "DB_URL",
        "postgresql+psycopg://synthetic@127.0.0.1/imaging_business_test?sslmode=disable",
    )
    monkeypatch.setenv("DB_SSL_MODE", "disable")
    monkeypatch.setenv("DB_RUNTIME_ROLE", "task011a_runtime")
    monkeypatch.setenv("LOCAL_MVP_TENANT_KEY", "ambient-tenant-must-not-win")
    monkeypatch.setenv("LOCAL_MVP_USER_KEY", "ambient-user-must-not-win")
    monkeypatch.setenv("LOCAL_MVP_SCORING_SCOPE_NAME", "ambient-scope-must-not-win")
    monkeypatch.setenv("LOCAL_MVP_SCORING_CLASSIFICATION", "S4")

    runtime = DifyScoringToolRuntimeSettings.from_environment()

    assert runtime.require_turn_binding is True
    assert runtime.runtime_role == "task011a_runtime"
    assert runtime.tenant_key == "local-mvp"
    assert runtime.user_key == "local-mvp-principal"
    rendered = repr(runtime)
    assert "ambient-" not in rendered
    assert "synthetic@" not in rendered


@pytest.mark.parametrize(
    ("database_url", "role"),
    [
        (
            "postgresql+psycopg://synthetic@192.0.2.8/imaging_business_test?sslmode=disable",
            "task011a_runtime",
        ),
        (
            "postgresql+psycopg://synthetic@127.0.0.1/wrong?sslmode=disable",
            "task011a_runtime",
        ),
        (
            "postgresql+psycopg://synthetic@127.0.0.1/imaging_business_test?sslmode=disable",
            "role with spaces",
        ),
    ],
)
def test_formal_ingress_rejects_non_task011a_database_or_role(
    monkeypatch: pytest.MonkeyPatch, database_url: str, role: str
) -> None:
    monkeypatch.setenv("APP_ENV", DIFY_TOOL_FORMAL_INGRESS_PROFILE)
    monkeypatch.setenv("DB_URL", database_url)
    monkeypatch.setenv("DB_SSL_MODE", "disable")
    monkeypatch.setenv("DB_RUNTIME_ROLE", role)

    with pytest.raises(DatabaseConfigurationError, match="target"):
        DifyScoringToolRuntimeSettings.from_environment()


@pytest.mark.asyncio
async def test_formal_app_lifespan_uses_only_resolved_public_s1_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []

    class Engine:
        async def dispose(self) -> None:
            calls.append("dispose")

    class Resolver:
        def __init__(self, _factory: object, *, expected_runtime_role: str) -> None:
            calls.append(("resolver", expected_runtime_role))

        async def resolve(self) -> FeishuFormalRuntimeTarget:
            return FeishuFormalRuntimeTarget(
                tenant_key="derived-tenant",
                user_key="derived-user",
                scope_name="Derived S1",
                app_id="cli_synthetic",
                tenant_id=UUID("72000000-0000-4000-8000-000000000001"),
                user_id=UUID("72000000-0000-4000-8000-000000000002"),
                permission_scope_id=UUID("72000000-0000-4000-8000-000000000003"),
                roles=("viewer",),
            )

    class Runtime:
        def __init__(self, *, settings: object, engine: object) -> None:
            calls.append(("runtime", settings, engine))
            self.settings = settings

        async def start(self) -> None:
            calls.append("start")

        async def readiness(self) -> tuple[bool, dict[str, object]]:
            return True, {}

        def build_scoring_business_gateway(self, *, require_turn_binding: bool) -> object:
            calls.append(("gateway", require_turn_binding))
            return SimpleNamespace()

        async def stop(self) -> None:
            calls.append("stop")

    engine = Engine()
    monkeypatch.setattr(
        "apps.api.dify_scoring_tool_app.create_database_engine", lambda _: engine
    )
    monkeypatch.setattr(
        "apps.api.dify_scoring_tool_app.create_session_factory", lambda _: object()
    )
    monkeypatch.setattr(
        "apps.api.dify_scoring_tool_app.SqlAlchemyFeishuFormalTargetResolver",
        Resolver,
    )
    monkeypatch.setattr("apps.api.dify_scoring_tool_app.FormalRuntime", Runtime)
    app = create_dify_scoring_tool_app(
        ingress_settings=DifyToolIngressSettings(
            profile=DIFY_TOOL_FORMAL_INGRESS_PROFILE,
            enabled=True,
            bind_host="127.0.0.1",
            port=8040,
            token=TOOL_TOKEN,
        ),
        runtime_settings=DifyScoringToolRuntimeSettings(
            database=cast(DatabaseSettings, SimpleNamespace()),
            require_turn_binding=True,
            runtime_role="task011a_runtime",
        ),
    )

    async with app.router.lifespan_context(app):
        runtime = cast(Any, app.state.scoring_runtime)
        assert runtime.settings.tenant_key == "derived-tenant"
        assert runtime.settings.user_key == "derived-user"
        assert runtime.settings.scoring_source_scope_name == "Derived S1"

    assert ("resolver", "task011a_runtime") in calls
    assert ("gateway", True) in calls
    assert calls[-2:] == ["stop", "dispose"]


def test_scoring_ingress_rejects_invalid_source_authority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", DIFY_TOOL_SCORING_INGRESS_PROFILE)
    monkeypatch.setenv("LOCAL_MVP_SCORING_SCOPE_NAME", "")

    with pytest.raises(DatabaseConfigurationError, match="source authority"):
        DifyScoringToolRuntimeSettings.from_environment()


def test_scoring_ingress_requires_source_authority_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", DIFY_TOOL_SCORING_INGRESS_PROFILE)
    monkeypatch.delenv("LOCAL_MVP_SCORING_SCOPE_NAME", raising=False)
    monkeypatch.delenv("LOCAL_MVP_SCORING_CLASSIFICATION", raising=False)

    with pytest.raises(DatabaseConfigurationError, match="source authority"):
        DifyScoringToolRuntimeSettings.from_environment()


def test_configured_default_import_does_not_read_environment_or_create_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "dify_tool_ingress")
    monkeypatch.setenv("DIFY_TOOL_INGRESS_ENABLED", "true")
    monkeypatch.setenv("DIFY_TOOL_API_TOKEN", TOOL_TOKEN)
    monkeypatch.setenv("DB_URL", "must-not-be-read")
    sys.modules.pop("apps.api.dify_tool_main", None)

    module = importlib.import_module("apps.api.dify_tool_main")

    settings = module.app.state.dify_tool_settings
    assert settings.configured is False
    assert "engine" not in module.app.state._state
    assert "must-not-be-read" not in repr(settings)
    sys.modules.pop("apps.api.dify_tool_main", None)


@pytest.mark.asyncio
async def test_default_profile_uses_zero_database_and_zero_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*_: object, **__: object) -> None:
        raise AssertionError("default Dify Tool ingress attempted an external dependency")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr("database.session.create_database_engine", forbidden)
    gateway = CountingUnavailableGateway()
    app = create_dify_tool_app(gateway=gateway)
    body = json.dumps(_payload(BusinessCapability.CONTEXT_READ)).encode()

    response, receive_calls = await _direct_request(
        app,
        path="/api/v1/dify-tools/context_read",
        headers=_headers(body),
        receive_factory=_forbidden_receive,
    )

    assert response["status"] == 503
    assert receive_calls() == 0
    assert gateway.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("headers_update", "expected_status", "expected_code"),
    [
        ({"Origin": "https://browser.invalid"}, 403, "TOOL_BROWSER_ORIGIN_FORBIDDEN"),
        (
            {"Authorization": "Bearer wrong-token-value-that-is-long-enough"},
            401,
            "DIFY_TOOL_UNAUTHORIZED",
        ),
        ({"Content-Type": "text/plain"}, 415, "TOOL_CONTENT_TYPE_UNSUPPORTED"),
        ({"Content-Encoding": "gzip"}, 415, "TOOL_CONTENT_ENCODING_UNSUPPORTED"),
        ({"Content-Encoding": "deflate"}, 415, "TOOL_CONTENT_ENCODING_UNSUPPORTED"),
        ({"Transfer-Encoding": "chunked"}, 400, "TOOL_TRANSFER_ENCODING_FORBIDDEN"),
    ],
)
async def test_header_attacks_are_rejected_before_body_consumption(
    headers_update: dict[str, str],
    expected_status: int,
    expected_code: str,
) -> None:
    gateway = CountingUnavailableGateway()
    app = create_dify_tool_app(settings=_settings(), gateway=gateway)
    body = json.dumps(_payload(BusinessCapability.CONTEXT_READ)).encode()
    headers = _headers(body) | headers_update

    response, receive_calls = await _direct_request(
        app,
        path="/api/v1/dify-tools/context_read",
        headers=headers,
        receive_factory=_forbidden_receive,
    )

    assert response["status"] == expected_status
    assert response["json"]["error"]["code"] == expected_code
    assert receive_calls() == 0
    assert gateway.calls == 0
    assert not any(name.casefold().startswith("access-control-") for name in response["headers"])


@pytest.mark.asyncio
async def test_length_attacks_and_oversized_chunk_do_not_execute_gateway() -> None:
    gateway = CountingUnavailableGateway()
    app = create_dify_tool_app(settings=_settings(), gateway=gateway)
    valid_body = json.dumps(_payload(BusinessCapability.CONTEXT_READ)).encode()

    missing, missing_calls = await _direct_request(
        app,
        path="/api/v1/dify-tools/context_read",
        headers={
            "Authorization": f"Bearer {TOOL_TOKEN}",
            "Content-Type": "application/json",
        },
        receive_factory=_forbidden_receive,
    )
    duplicate, duplicate_calls = await _direct_request(
        app,
        path="/api/v1/dify-tools/context_read",
        raw_headers=[
            (b"authorization", f"Bearer {TOOL_TOKEN}".encode()),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(valid_body)).encode()),
            (b"content-length", str(len(valid_body)).encode()),
        ],
        receive_factory=_forbidden_receive,
    )
    oversized_header, oversized_header_calls = await _direct_request(
        app,
        path="/api/v1/dify-tools/context_read",
        headers=_headers(b"x" * (32 * 1024 + 1)),
        receive_factory=_forbidden_receive,
    )
    oversized_chunk, oversized_chunk_calls = await _direct_request(
        app,
        path="/api/v1/dify-tools/context_read",
        headers=_headers(valid_body),
        receive_factory=lambda: _single_receive(b"x" * (32 * 1024 + 1)),
    )
    short_body, short_body_calls = await _direct_request(
        app,
        path="/api/v1/dify-tools/context_read",
        headers=_headers(valid_body),
        receive_factory=lambda: _single_receive(valid_body[:-1]),
    )

    assert (missing["status"], missing["json"]["error"]["code"]) == (
        411,
        "TOOL_CONTENT_LENGTH_REQUIRED",
    )
    assert (duplicate["status"], duplicate["json"]["error"]["code"]) == (
        400,
        "TOOL_CONTENT_LENGTH_INVALID",
    )
    assert oversized_header["status"] == 413
    assert oversized_chunk["status"] == 413
    assert short_body["status"] == 400
    assert short_body["json"]["error"]["code"] == "TOOL_CONTENT_LENGTH_MISMATCH"
    assert missing_calls() == duplicate_calls() == oversized_header_calls() == 0
    assert oversized_chunk_calls() == short_body_calls() == 1
    assert gateway.calls == 0


@pytest.mark.asyncio
async def test_intent_and_output_binding_are_enforced() -> None:
    app = create_dify_tool_app(settings=_settings(), gateway=InvalidBindingGateway())
    mismatched_payload = _payload(BusinessCapability.SCORE_QUERY)
    mismatched_payload["queryPlan"]["intent"] = "comparison"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        wrong_intent = await client.post(
            "/api/v1/dify-tools/score_query",
            json=mismatched_payload,
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )
        wrong_output = await client.post(
            "/api/v1/dify-tools/score_query",
            json=_payload(BusinessCapability.SCORE_QUERY),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )

    assert wrong_intent.status_code == 422
    assert wrong_intent.json()["error"]["code"] == "BUSINESS_CAPABILITY_INTENT_MISMATCH"
    assert wrong_output.status_code == 502
    assert wrong_output.json()["error"]["code"] == "BUSINESS_CAPABILITY_OUTPUT_INVALID"


@pytest.mark.asyncio
async def test_gateway_output_is_revalidated_and_forged_facts_are_not_returned() -> None:
    app = create_dify_tool_app(settings=_settings(), gateway=InvalidShapeGateway())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/v1/dify-tools/score_query",
            json=_payload(BusinessCapability.SCORE_QUERY),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "BUSINESS_CAPABILITY_OUTPUT_INVALID"
    assert "forgedScore" not in response.text
    assert response.json()["error"]["details"] == {}


@pytest.mark.asyncio
async def test_non_model_gateway_output_is_a_controlled_502() -> None:
    app = create_dify_tool_app(settings=_settings(), gateway=InvalidTypeGateway())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/v1/dify-tools/context_read",
            json=_payload(BusinessCapability.CONTEXT_READ),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "BUSINESS_CAPABILITY_OUTPUT_INVALID"
    assert response.json()["error"]["details"] == {}


@pytest.mark.asyncio
async def test_concurrency_limit_rejects_immediately_and_recovers() -> None:
    gateway = BlockingGateway()
    app = create_dify_tool_app(
        settings=_settings(max_concurrency=1, rate_limit_requests=10), gateway=gateway
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        first = asyncio.create_task(
            client.post(
                "/api/v1/dify-tools/context_read",
                json=_payload(BusinessCapability.CONTEXT_READ, turn_ref="turn-concurrency-1"),
                headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
            )
        )
        await gateway.entered.wait()
        rejected = await client.post(
            "/api/v1/dify-tools/context_read",
            json=_payload(BusinessCapability.CONTEXT_READ, turn_ref="turn-concurrency-2"),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )
        gateway.release.set()
        accepted = await first
        recovered = await client.post(
            "/api/v1/dify-tools/context_read",
            json=_payload(BusinessCapability.CONTEXT_READ, turn_ref="turn-concurrency-3"),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )

    assert rejected.status_code == 503
    assert rejected.json()["error"]["code"] == "DIFY_TOOL_CONCURRENCY_LIMITED"
    assert accepted.status_code == recovered.status_code == 200


@pytest.mark.asyncio
async def test_rate_limit_uses_injected_clock_without_sleep() -> None:
    current = [100.0]
    app = create_dify_tool_app(
        settings=_settings(rate_limit_requests=1, rate_limit_window_seconds=10.0),
        clock=lambda: current[0],
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        first = await client.post(
            "/api/v1/dify-tools/context_read",
            json=_payload(BusinessCapability.CONTEXT_READ, turn_ref="turn-rate-1"),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )
        limited = await client.post(
            "/api/v1/dify-tools/context_read",
            json=_payload(BusinessCapability.CONTEXT_READ, turn_ref="turn-rate-2"),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )
        other_endpoint = await client.post(
            "/api/v1/dify-tools/run_analyze",
            json=_payload(BusinessCapability.RUN_ANALYZE, turn_ref="turn-rate-other"),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )
        current[0] = 111.0
        recovered = await client.post(
            "/api/v1/dify-tools/context_read",
            json=_payload(BusinessCapability.CONTEXT_READ, turn_ref="turn-rate-3"),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )

    assert first.status_code == other_endpoint.status_code == recovered.status_code == 200
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "DIFY_TOOL_RATE_LIMITED"


@pytest.mark.asyncio
async def test_timeout_is_deterministic_and_does_not_expose_gateway_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = CountingUnavailableGateway()

    async def forced_timeout(awaitable: Awaitable[object], *, timeout: float) -> object:
        del timeout
        if hasattr(awaitable, "close"):
            awaitable.close()
        raise TimeoutError

    monkeypatch.setattr("apps.api.dify_tool_routes.asyncio.wait_for", forced_timeout)
    app = create_dify_tool_app(settings=_settings(), gateway=gateway)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/dify-tools/context_read",
            json=_payload(BusinessCapability.CONTEXT_READ),
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "DIFY_TOOL_TIMEOUT"
    assert response.json()["error"]["retryable"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("partial_body", [False, True], ids=["no-body", "unterminated-body"])
async def test_hard_timeout_covers_raw_asgi_body_receive_and_releases_concurrency(
    partial_body: bool,
) -> None:
    gateway = CountingUnavailableGateway()
    app = create_dify_tool_app(
        settings=_settings(
            max_concurrency=1,
            rate_limit_requests=10,
            timeout_seconds=0.1,
        ),
        gateway=gateway,
    )
    body = json.dumps(_payload(BusinessCapability.CONTEXT_READ)).encode()
    cancelled = asyncio.Event()
    initial_chunk = body[: len(body) // 2] if partial_body else None

    timed_out, receive_calls = await asyncio.wait_for(
        _direct_request(
            app,
            path="/api/v1/dify-tools/context_read",
            headers=_headers(body),
            receive_factory=lambda: _hanging_receive(
                initial_chunk=initial_chunk,
                cancelled=cancelled,
            ),
        ),
        timeout=1.0,
    )

    response, calls = timed_out, receive_calls
    assert response["status"] == 504
    assert response["json"]["error"] == {
        "code": "DIFY_TOOL_REQUEST_TIMEOUT",
        "message": "业务工具调用超时。",
        "details": {},
        "retryable": True,
        "requestId": response["json"]["error"]["requestId"],
    }
    assert response["start_count"] == 1
    assert response["final_body_count"] == 1
    assert calls() == (2 if partial_body else 1)
    assert cancelled.is_set()
    assert gateway.calls == 0
    assert TOOL_TOKEN not in json.dumps(response, ensure_ascii=False)

    recovered, _ = await _direct_request(
        app,
        path="/api/v1/dify-tools/context_read",
        headers=_headers(body),
        receive_factory=lambda: _single_receive(body),
    )

    assert recovered["status"] == 200
    assert recovered["start_count"] == 1
    assert recovered["final_body_count"] == 1
    assert gateway.calls == 1


@pytest.mark.asyncio
async def test_logs_and_responses_use_only_public_metadata(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO", logger="imaging.dify_tool.ingress")
    app = create_dify_tool_app(settings=_settings())
    payload = _payload(BusinessCapability.CONTEXT_READ)
    payload["queryPlan"]["ambiguities"] = ["private-request-fact-marker"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/dify-tools/context_read",
            json=payload,
            headers={"Authorization": f"Bearer {TOOL_TOKEN}"},
        )

    assert response.status_code == 200
    log_entry = json.loads(caplog.records[-1].getMessage())
    assert set(log_entry) == {
        "requestId",
        "toolName",
        "statusCode",
        "durationMs",
        "errorCode",
    }
    combined = response.text + "\n" + "\n".join(record.getMessage() for record in caplog.records)
    assert TOOL_TOKEN not in combined
    assert "private-request-fact-marker" not in combined
    assert not any(name.casefold().startswith("access-control-") for name in response.headers)


async def _direct_request(
    app: ASGIApp,
    *,
    path: str,
    headers: dict[str, str] | None = None,
    raw_headers: list[tuple[bytes, bytes]] | None = None,
    receive_factory: Callable[[], tuple[Receive, Callable[[], int]]],
) -> tuple[dict[str, Any], Callable[[], int]]:
    receive, receive_calls = receive_factory()
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    encoded_headers = raw_headers or [
        (name.casefold().encode("latin-1"), value.encode("latin-1"))
        for name, value in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": encoded_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8040),
    }
    await app(scope, receive, send)
    start = next(item for item in sent if item["type"] == "http.response.start")
    body = b"".join(item.get("body", b"") for item in sent if item["type"] == "http.response.body")
    response_headers = {
        name.decode("latin-1"): value.decode("latin-1")
        for name, value in start.get("headers", [])
    }
    return (
        {
            "status": start["status"],
            "headers": response_headers,
            "json": json.loads(body),
            "start_count": sum(
                item["type"] == "http.response.start" for item in sent
            ),
            "final_body_count": sum(
                item["type"] == "http.response.body"
                and not item.get("more_body", False)
                for item in sent
            ),
        },
        receive_calls,
    )


def _forbidden_receive() -> tuple[
    Receive, Callable[[], int]
]:
    calls = [0]

    async def receive() -> dict[str, Any]:
        calls[0] += 1
        raise AssertionError("request body was consumed before header rejection")

    return receive, lambda: calls[0]


def _single_receive(body: bytes) -> tuple[
    Receive, Callable[[], int]
]:
    calls = [0]

    async def receive() -> dict[str, Any]:
        calls[0] += 1
        return {"type": "http.request", "body": body, "more_body": False}

    return receive, lambda: calls[0]


def _hanging_receive(
    *, initial_chunk: bytes | None, cancelled: asyncio.Event
) -> tuple[Receive, Callable[[], int]]:
    calls = [0]
    initial_sent = [False]

    async def receive() -> dict[str, Any]:
        calls[0] += 1
        if initial_chunk is not None and not initial_sent[0]:
            initial_sent[0] = True
            return {
                "type": "http.request",
                "body": initial_chunk,
                "more_body": True,
            }
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        raise AssertionError("unreachable")

    return receive, lambda: calls[0]

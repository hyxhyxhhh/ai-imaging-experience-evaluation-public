"""Offline formal API composition and configuration gates."""

import importlib
import json
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import ValidationError

from apps.api.formal_app import create_formal_app, create_formal_openapi_app
from apps.api.formal_config import (
    FORMAL_DIFY_API_BASE_URL,
    FORMAL_DIFY_DATASET_ID,
    FormalApiSettings,
)
from apps.api.formal_runtime import FormalRuntime
from contracts.domain_v1.conversation import UserTextContentV1
from contracts.formal_api import FormalCreateConversationRequest, FormalSendMessageRequest
from database.config import DatabaseSettings
from imaging_domain.formal_persistence import (
    DifyTurnRecord,
    PrincipalScopeRecord,
    TrustedPrincipalRecord,
)
from imaging_domain.formal_service import LocalMvpDispatcher
from imaging_domain.persistence import JobClaim
from scripts.run_local_mvp_workspace import _web_environment, _workspace_profile_allowed

_CONFIG_NAMES = (
    "APP_ENV",
    "DB_URL",
    "LOCAL_MVP_AUTH_TOKEN",
    "LOCAL_MVP_BIND_HOST",
    "DIFY_API_KEY",
    "TRANAI_API_KEY",
)


def test_unconfigured_profile_does_not_load_database_or_provider_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in _CONFIG_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DB_URL", "must-not-be-read")
    monkeypatch.setenv("DIFY_API_KEY", "must-not-be-read")
    monkeypatch.setenv("TRANAI_API_KEY", "must-not-be-read")

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "LOCAL_MVP_PROFILE_REQUIRED"
    assert settings.database is None
    assert "must-not-be-read" not in repr(settings)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "settings",
    [
        FormalApiSettings.for_openapi(),
        FormalApiSettings(
            profile="local_mvp",
            bind_host="127.0.0.1",
            auth_token="synthetic-offline-token-000000000000",
            dispatcher_enabled=True,
        ),
    ],
)
async def test_unconfigured_or_missing_engine_never_starts_dispatcher(
    settings: FormalApiSettings,
) -> None:
    runtime = FormalRuntime(settings=settings)
    await runtime.start()
    assert runtime.dispatcher is None
    ready, _ = await runtime.readiness()
    assert ready is False
    await runtime.stop()


def test_workspace_launcher_only_passes_the_proxy_token_to_node() -> None:
    source = {
        "PATH": "synthetic-path",
        "DB_URL": "postgresql+psycopg://credential@127.0.0.1/private",
        "TEST_DATABASE_URL": "postgresql+psycopg://test@127.0.0.1/private",
        "DIFY_API_KEY": "provider-secret",
        "SOME_PASSWORD": "password-secret",
        "LOCAL_MVP_AUTH_TOKEN": "server-only-token-with-at-least-32-characters",
    }

    filtered = _web_environment(source, api_port="8000")

    assert filtered == {
        "PATH": "synthetic-path",
        "LOCAL_MVP_AUTH_TOKEN": "server-only-token-with-at-least-32-characters",
        "FORMAL_API_PORT": "8000",
    }


def test_workspace_launcher_allows_only_local_and_formal_dify_profiles() -> None:
    assert _workspace_profile_allowed("local_mvp")
    assert _workspace_profile_allowed("local_mvp_dify")
    assert not _workspace_profile_allowed("local_mvp_scoring")
    assert not _workspace_profile_allowed("dify_test")
    assert not _workspace_profile_allowed(None)


def test_rich_dify_gateway_timeout_leaves_public_monitor_headroom() -> None:
    settings = FormalApiSettings.for_openapi()

    assert settings.gateway_timeout_seconds == 45.0
    assert settings.dispatcher_lease_seconds == 55.0
    assert settings.dispatcher_lease_seconds >= settings.gateway_timeout_seconds + 5
    assert settings.dispatcher_lease_seconds < 60.0


def test_dispatcher_rejects_a_lease_that_cannot_fence_the_gateway_wait() -> None:
    with pytest.raises(ValueError, match="lease must exceed"):
        LocalMvpDispatcher(
            service=Mock(),
            uow_factory=Mock(),
            gateway=Mock(),
            tenant_key="tenant",
            user_key="user",
            worker_id="worker",
            lease_duration=timedelta(seconds=30),
            gateway_timeout_seconds=45,
        )


@pytest.mark.asyncio
async def test_reclaimed_dispatching_turn_never_reposts_and_is_audited_unknown() -> None:
    tenant_id = UUID("4a000000-0000-4000-8000-000000000001")
    user_id = UUID("4a000000-0000-4000-8000-000000000002")
    scope_id = UUID("4a000000-0000-4000-8000-000000000003")
    conversation_id = UUID("4a000000-0000-4000-8000-000000000004")
    claim_id = UUID("4a000000-0000-4000-8000-000000000005")
    user_message_id = UUID("4a000000-0000-4000-8000-000000000006")
    assistant_message_id = UUID("4a000000-0000-4000-8000-000000000007")
    principal = TrustedPrincipalRecord(
        tenant_id=tenant_id,
        user_id=user_id,
        display_name="Synthetic principal",
        roles=("synthetic",),
        scopes=(PrincipalScopeRecord(scope_id, "Synthetic S1", "S1"),),
    )

    class Service:
        async def resolve_principal(self, **_: object) -> TrustedPrincipalRecord:
            return principal

    class Conversations:
        async def get_message_for_owner(self, **_: object) -> SimpleNamespace:
            return SimpleNamespace(content=UserTextContentV1(text="synthetic question"))

        async def get_for_owner(self, **_: object) -> SimpleNamespace:
            return SimpleNamespace(
                permission_scope_id=str(scope_id),
                classification=SimpleNamespace(value="S1"),
            )

    class Turns:
        fail_calls = 0

        async def latest_provider_conversation(self, **_: object) -> None:
            return None

        async def register(self, *, record: DifyTurnRecord) -> DifyTurnRecord:
            return replace(record, status="dispatching")

        async def begin_dispatch(self, **_: object) -> bool:
            raise AssertionError("a durable dispatching turn cannot be reopened")

        async def fail(self, **_: object) -> bool:
            self.fail_calls += 1
            return True

    class Jobs:
        unknown_calls = 0

        async def finish_dispatch_outcome_unknown(self, **_: object) -> None:
            self.unknown_calls += 1

    class UnitOfWork:
        def __init__(self) -> None:
            self.conversations = Conversations()
            self.dify_turns = Turns()
            self.jobs = Jobs()
            self.events: list[dict[str, object]] = []

        async def __aenter__(self) -> "UnitOfWork":
            return self

        async def __aexit__(self, *args: object) -> None:
            del args

        async def add_outbox_event(self, **kwargs: object) -> UUID:
            self.events.append(dict(kwargs))
            return uuid4()

        async def commit(self) -> None:
            return None

    class Gateway:
        formal_orchestration = True
        calls = 0

        async def generate(self, **_: object) -> None:
            self.calls += 1
            raise AssertionError("provider POST must not be repeated")

    uow = UnitOfWork()
    gateway = Gateway()
    dispatcher = LocalMvpDispatcher(
        service=Service(),  # type: ignore[arg-type]
        uow_factory=lambda: uow,  # type: ignore[arg-type]
        gateway=gateway,  # type: ignore[arg-type]
        tenant_key="synthetic-tenant",
        user_key="synthetic-user",
        worker_id="replacement-worker",
    )
    claim = JobClaim(
        id=claim_id,
        tenant_id=tenant_id,
        job_type="conversation.message.generate.v1",
        payload={
            "schemaVersion": "message-command.v1",
            "conversationId": str(conversation_id),
            "ownerUserId": str(user_id),
            "userMessageId": str(user_message_id),
            "assistantMessageId": str(assistant_message_id),
            "requestHash": "0" * 64,
            "pageContext": None,
        },
        attempt=2,
        max_attempts=3,
        lease_owner="replacement-worker",
        lease_until=datetime(2026, 8, 13, 12, 1, tzinfo=UTC),
        lease_token=uuid4(),
        row_version=2,
    )

    await dispatcher._process_claim(claim)

    assert gateway.calls == 0
    assert uow.dify_turns.fail_calls == 0
    assert uow.jobs.unknown_calls == 1
    terminal = [
        event for event in uow.events if event.get("event_type") == "conversation.answer.failed"
    ]
    assert len(terminal) == 1
    assert terminal[0]["payload"] == {
        "status": "dead",
        "correlationId": str(claim_id),
        "resourceRefs": [str(claim_id)],
    }


def test_schema_only_app_does_not_construct_database_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_if_called(_: object) -> None:
        raise AssertionError("default/schema-only target attempted a database connection")

    monkeypatch.setattr("apps.api.formal_runtime.create_database_engine", fail_if_called)
    app = create_formal_app(settings=FormalApiSettings.for_openapi())

    assert app.state.formal_runtime.engine is None


def test_configured_formal_main_import_does_not_construct_database_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "local_mvp")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", "synthetic-import-token-00000000000000")
    monkeypatch.setenv(
        "DB_URL",
        "postgresql+psycopg://synthetic@127.0.0.1:5432/synthetic",
    )

    def fail_if_called(_: object) -> None:
        raise AssertionError("configured formal import constructed a database engine")

    monkeypatch.setattr("apps.api.formal_runtime.create_database_engine", fail_if_called)
    sys.modules.pop("apps.api.formal_main", None)
    module = importlib.import_module("apps.api.formal_main")

    assert module.app.state.formal_runtime.engine is None
    sys.modules.pop("apps.api.formal_main", None)


@pytest.mark.parametrize(
    ("host", "token", "expected_error"),
    [
        ("0.0.0.0", "x" * 32, "LOCAL_MVP_LOOPBACK_REQUIRED"),
        ("127.0.0.1", "short", "LOCAL_MVP_AUTH_REQUIRED"),
    ],
)
def test_local_mvp_rejects_non_loopback_or_missing_auth(
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    token: str,
    expected_error: str,
) -> None:
    monkeypatch.setenv("APP_ENV", "local_mvp")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", host)
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", token)
    monkeypatch.setenv("DB_URL", "postgresql+psycopg://not-used.invalid/db")

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == expected_error


def test_enabled_tool_api_requires_distinct_server_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "synthetic-shared-token-00000000000000"
    monkeypatch.setenv("APP_ENV", "local_mvp")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", token)
    monkeypatch.setenv("DIFY_TOOL_API_ENABLED", "true")
    monkeypatch.setenv("DIFY_TOOL_API_TOKEN", token)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "DIFY_TOOL_AUTH_INVALID"


def test_formal_dify_profile_is_explicit_and_secret_values_are_redacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "local_mvp_dify")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", "synthetic-formal-token-00000000000000")
    monkeypatch.setenv("LOCAL_MVP_SCORING_SCOPE_NAME", "Local MVP Scope")
    monkeypatch.setenv("LOCAL_MVP_SCORING_CLASSIFICATION", "S1")
    monkeypatch.setenv("DB_URL", "postgresql+psycopg://synthetic@127.0.0.1/db")
    monkeypatch.setenv("DIFY_API_BASE_URL", FORMAL_DIFY_API_BASE_URL)
    monkeypatch.setenv("DIFY_EXPECTED_DATASET_ID", FORMAL_DIFY_DATASET_ID)
    monkeypatch.setenv("DIFY_API_KEY", "synthetic-formal-dify-key")
    monkeypatch.setenv("DIFY_PROVIDER_USER_SECRET", "synthetic-provider-user-secret")

    settings = FormalApiSettings.from_environment()

    assert settings.configured is True
    assert settings.dify_formal_enabled is True
    assert settings.scoring_enabled is True
    assert "synthetic-formal-dify-key" not in repr(settings)
    assert "synthetic-provider-user-secret" not in repr(settings)


def test_mysql_runtime_dify_profile_is_mysql_only_and_preserves_scoring_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "local_mvp_mysql_dify")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", "synthetic-formal-token-00000000000000")
    monkeypatch.setenv("LOCAL_MVP_SCORING_SCOPE_NAME", "Local MySQL Scope")
    monkeypatch.setenv("LOCAL_MVP_SCORING_CLASSIFICATION", "S1")
    monkeypatch.setenv("MYSQL_RUNTIME_URL", "mysql+aiomysql://synthetic@127.0.0.1:33307/runtime")
    monkeypatch.setenv("DB_URL", "postgresql+psycopg://must-not-be-used@127.0.0.1/legacy")
    monkeypatch.setenv("DIFY_API_BASE_URL", FORMAL_DIFY_API_BASE_URL)
    monkeypatch.setenv("DIFY_EXPECTED_DATASET_ID", FORMAL_DIFY_DATASET_ID)
    monkeypatch.setenv("DIFY_API_KEY", "synthetic-formal-dify-key")
    monkeypatch.setenv("DIFY_PROVIDER_USER_SECRET", "synthetic-provider-user-secret")

    settings = FormalApiSettings.from_environment()

    assert settings.configured is True
    assert settings.persistence_backend == "mysql_runtime"
    assert settings.database is None
    assert settings.dify_formal_enabled is True
    assert settings.scoring_enabled is True


def test_mysql_runtime_profile_never_falls_back_to_db_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "local_mvp_mysql")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", "synthetic-formal-token-00000000000000")
    monkeypatch.delenv("MYSQL_RUNTIME_URL", raising=False)
    monkeypatch.setenv("DB_URL", "postgresql+psycopg://must-not-be-used@127.0.0.1/legacy")

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.database is None
    assert settings.configuration_error == "MYSQL_RUNTIME_DATABASE_CONFIG_INVALID"


def test_mysql_runtime_company_test_target_requires_exact_explicit_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "local_mvp_mysql")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", "synthetic-formal-token-00000000000000")
    monkeypatch.setenv(
        "MYSQL_RUNTIME_URL",
        "mysql+aiomysql://synthetic@company-test.example:3306/company_runtime",
    )
    monkeypatch.setenv("MYSQL_COMPANY_TEST_HOST", "company-test.example")
    monkeypatch.setenv("MYSQL_COMPANY_TEST_PORT", "3306")
    monkeypatch.setenv("MYSQL_COMPANY_TEST_DATABASE", "company_runtime")

    rejected = FormalApiSettings.from_environment()
    assert rejected.configured is False
    assert rejected.configuration_error == "MYSQL_RUNTIME_DATABASE_CONFIG_INVALID"

    monkeypatch.setenv("MYSQL_COMPANY_TEST_APPROVED", "YES")
    accepted = FormalApiSettings.from_environment()
    assert accepted.configured is True
    assert accepted.persistence_backend == "mysql_runtime"
    assert accepted.mysql_company_test_approved is True

    monkeypatch.setenv("MYSQL_COMPANY_TEST_DATABASE", "wrong_database")
    mismatch = FormalApiSettings.from_environment()
    assert mismatch.configured is False
    assert mismatch.configuration_error == "MYSQL_RUNTIME_DATABASE_CONFIG_INVALID"


def test_formal_dify_profile_rejects_management_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "local_mvp_dify")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", "synthetic-formal-token-00000000000000")
    monkeypatch.setenv("LOCAL_MVP_SCORING_SCOPE_NAME", "Local MVP Scope")
    monkeypatch.setenv("LOCAL_MVP_SCORING_CLASSIFICATION", "S1")
    monkeypatch.setenv("DIFY_API_BASE_URL", "https://dify.example.com/v1")
    monkeypatch.setenv("DIFY_EXPECTED_DATASET_ID", FORMAL_DIFY_DATASET_ID)
    monkeypatch.setenv("DIFY_API_KEY", "synthetic-formal-dify-key")
    monkeypatch.setenv("DIFY_PROVIDER_USER_SECRET", "synthetic-provider-user-secret")

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "FORMAL_DIFY_CONFIG_INVALID"


@pytest.mark.parametrize(
    ("scope_name", "classification"),
    [(None, None), ("", "S1"), ("本地 MVP 范围", "S5")],
)
def test_scoring_profile_requires_explicit_valid_source_authority(
    monkeypatch: pytest.MonkeyPatch,
    scope_name: str | None,
    classification: str | None,
) -> None:
    monkeypatch.setenv("APP_ENV", "local_mvp_scoring")
    monkeypatch.setenv("LOCAL_MVP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("LOCAL_MVP_AUTH_TOKEN", "synthetic-scoring-token-0000000000000")
    if scope_name is None:
        monkeypatch.delenv("LOCAL_MVP_SCORING_SCOPE_NAME", raising=False)
    else:
        monkeypatch.setenv("LOCAL_MVP_SCORING_SCOPE_NAME", scope_name)
    if classification is None:
        monkeypatch.delenv("LOCAL_MVP_SCORING_CLASSIFICATION", raising=False)
    else:
        monkeypatch.setenv("LOCAL_MVP_SCORING_CLASSIFICATION", classification)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "LOCAL_MVP_SCORING_AUTHORITY_INVALID"


@pytest.mark.asyncio
async def test_live_is_dependency_free_and_unconfigured_ready_is_sanitized() -> None:
    app = create_formal_app(settings=FormalApiSettings.for_openapi())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        live = await client.get("/api/v1/health/live")
        ready = await client.get("/api/v1/health/ready")

    assert live.status_code == 200
    assert live.json()["status"] == "live"
    assert live.headers["x-request-id"] == live.json()["requestId"]
    assert ready.status_code == 503
    assert ready.json()["status"] == "not_ready"
    serialized = json.dumps(ready.json())
    assert "postgresql+psycopg" not in serialized
    assert "DIFY_API_KEY" not in serialized


@pytest.mark.asyncio
async def test_unreachable_database_is_503_without_connection_details() -> None:
    settings = FormalApiSettings(
        profile="local_mvp",
        bind_host="127.0.0.1",
        auth_token="synthetic-offline-token-000000000000",
        database=DatabaseSettings(
            url="postgresql+psycopg://synthetic@127.0.0.1:1/unreachable",
            pool_max=1,
            statement_timeout_ms=100,
            ssl_mode="disable",
        ),
        dispatcher_enabled=False,
    )
    app = create_formal_app(settings=settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["components"]["database"]["code"] == "database_unavailable"
    assert "postgresql+psycopg" not in response.text
    assert "127.0.0.1:1" not in response.text


def test_formal_openapi_declares_security_headers_202_sse_and_tool_boundary() -> None:
    schema = create_formal_openapi_app().openapi()
    paths = schema["paths"]
    submit = paths["/api/v1/conversations/{conversation_id}/messages"]["post"]
    message_list = paths["/api/v1/conversations/{conversation_id}/messages"]["get"]
    events = paths["/api/v1/conversations/{conversation_id}/events"]["get"]

    assert submit["security"] == [{"LocalMvpBearer": []}]
    assert "202" in submit["responses"]
    assert any(item["name"] == "Idempotency-Key" for item in submit["parameters"])
    assert any(item["name"] == "Last-Event-ID" for item in events["parameters"])
    message_cursor = next(item for item in message_list["parameters"] if item["name"] == "cursor")
    assert "next older message window" in message_cursor["description"]
    message_response = schema["components"]["schemas"]["FormalMessageListResponse"]
    assert "newest visible messages" in message_response["properties"]["items"]["description"]
    assert "older visible messages" in message_response["properties"]["hasMore"]["description"]
    assert "text/event-stream" in events["responses"]["200"]["content"]
    assert events["x-sse-event-schema"] == {"$ref": "#/components/schemas/FormalPublicEvent"}
    public_event = schema["components"]["schemas"]["FormalPublicEvent"]
    assert set(public_event["required"]) >= {
        "eventId",
        "eventType",
        "occurredAt",
        "correlationId",
        "status",
    }
    progress = schema["components"]["schemas"]["FormalProgressContext"]
    assert progress["properties"]["stage"]["enum"] == [
        "understanding",
        "retrieving",
        "validating",
        "composing",
    ]
    analysis = schema["components"]["schemas"]["PublicAnalysisSummaryV1"]
    assert "statements" not in analysis["properties"]
    assert "resultRef" in analysis["properties"]
    tool_paths = [path for path in paths if path.startswith("/api/v1/dify-tools/")]
    assert len(tool_paths) == 7
    assert all(paths[path]["post"]["security"] == [{"DifyToolBearer": []}] for path in tool_paths)
    assert "LocalMvpBearer" in schema["components"]["securitySchemes"]
    assert "DifyToolBearer" in schema["components"]["securitySchemes"]


@pytest.mark.asyncio
async def test_tool_routes_reject_browser_origin_on_formal_target() -> None:
    app = create_formal_app(settings=FormalApiSettings.for_openapi())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/dify-tools/context_read",
            headers={"Origin": "http://127.0.0.1:5173"},
            json={},
        )

    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


def test_formal_message_request_rejects_legacy_provider_fields() -> None:
    with pytest.raises(ValidationError):
        FormalSendMessageRequest.model_validate(
            {
                "content": "Synthetic question",
                "assistantPayload": {"resultRef": "legacy-result"},
                "providerRawOutput": {"answer": "not allowed"},
            }
        )


def test_browser_cannot_submit_trusted_principal_fields() -> None:
    with pytest.raises(ValidationError):
        FormalCreateConversationRequest.model_validate(
            {
                "title": "Attempted escalation",
                "tenantId": "other-tenant",
                "userId": "other-user",
                "roles": ["admin"],
                "scopeIds": ["all"],
            }
        )

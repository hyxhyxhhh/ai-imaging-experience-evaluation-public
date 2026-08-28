"""Health, error-shape, and zero-network checks."""

import json
import logging
import socket
from typing import NoReturn

import httpx
import pytest

from apps.api.config import Settings
from apps.api.main import create_app
from contracts.models import AssistantAnswer, ParsedQuery
from imaging_domain.repository import InMemoryConversationRepository


class ExplodingDifyGateway:
    provider_name = "ExplodingProvider"
    configured = True

    async def answer(
        self,
        *,
        parsed_query: ParsedQuery,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
    ) -> AssistantAnswer:
        del parsed_query, trace_id, provider_conversation_id, provider_user
        raise RuntimeError(
            "DIFY_API_KEY=<synthetic-secret> at X:\\synthetic\\provider-response.json"
        )

    async def check_ready(self) -> bool:
        return True


@pytest.mark.asyncio
async def test_live_and_ready_are_available_in_fake_mode(api_client: httpx.AsyncClient) -> None:
    live = await api_client.get("/api/v1/health/live")
    ready = await api_client.get("/api/v1/health/ready")

    assert live.status_code == 200
    assert live.json()["status"] == "live"
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert ready.json()["provider"] == "FakeProvider"
    assert live.json()["requestId"].startswith("req-")


@pytest.mark.asyncio
async def test_ready_returns_503_when_real_providers_are_unconfigured() -> None:
    app = create_app(
        settings=Settings(model_provider="real", dify_provider="real"),
        repository=InMemoryConversationRepository(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["requestId"].startswith("req-")


@pytest.mark.asyncio
async def test_me_is_explicit_demo_auth_context(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/api/v1/me")
    payload = response.json()
    assert response.status_code == 200
    assert payload["demoMode"] is True
    assert payload["user"]["id"] == "demo-user"
    assert any("占位" in item for item in payload["limitations"])


@pytest.mark.asyncio
async def test_validation_error_is_sanitized_and_traceable(api_client: httpx.AsyncClient) -> None:
    response = await api_client.post("/api/v1/conversations", json={"title": ""})
    text = response.text
    assert response.status_code == 422
    assert response.json()["error"]["requestId"].startswith("req-")
    assert "Traceback" not in text
    assert "C:\\" not in text


@pytest.mark.asyncio
async def test_unexpected_provider_error_is_traceable_without_leaking_secret_or_path(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="imaging_demo.api")
    app = create_app(
        settings=Settings(),
        repository=InMemoryConversationRepository(),
        dify_gateway=ExplodingDifyGateway(),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post("/api/v1/conversations", json={"title": "安全测试"})
        conversation_id = created.json()["conversation"]["id"]
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "首期覆盖什么"},
        )

    body = response.text
    assert response.status_code == 500
    assert "synthetic-secret" not in body
    assert "DIFY_API_KEY" not in body
    assert "X:\\synthetic" not in body
    request_id = response.json()["error"]["requestId"]
    assert request_id.startswith("req-")

    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert request_id in log_text
    assert '"errorCode": "ANSWER_GENERATION_FAILED"' in log_text
    assert '"provider": "FakeProvider|ExplodingProvider"' in log_text
    assert '"exceptionType": "RuntimeError"' in log_text
    assert "synthetic-secret" not in log_text
    assert "DIFY_API_KEY" not in log_text
    assert "X:\\synthetic" not in log_text


@pytest.mark.asyncio
async def test_fake_provider_never_resolves_dns_or_opens_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden_network(*args: object, **kwargs: object) -> NoReturn:
        del args, kwargs
        raise AssertionError("FakeProvider attempted external network access")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden_network)
    app = create_app(settings=Settings(), repository=InMemoryConversationRepository())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post("/api/v1/conversations", json={"title": "零网络测试"})
        conversation_id = created.json()["conversation"]["id"]
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "首期覆盖哪些影像体验阶段？"},
        )
    assert response.status_code == 200


def test_openapi_and_demo_fixture_do_not_expose_api_keys() -> None:
    app = create_app(settings=Settings())
    serialized = json.dumps(app.openapi(), ensure_ascii=False)
    assert "DIFY_API_KEY" not in serialized
    assert "TRANAI_API_KEY" not in serialized
    assert "super-secret" not in serialized.casefold()

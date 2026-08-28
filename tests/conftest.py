"""Shared ASGI fixtures."""

from collections.abc import AsyncIterator

import httpx
import pytest

from apps.api.config import Settings
from apps.api.main import create_app
from imaging_domain.repository import InMemoryConversationRepository


@pytest.fixture
def repository() -> InMemoryConversationRepository:
    return InMemoryConversationRepository()


@pytest.fixture
async def api_client(
    repository: InMemoryConversationRepository,
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings=Settings(), repository=repository)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.fixture
async def conversation_id(api_client: httpx.AsyncClient) -> str:
    response = await api_client.post("/api/v1/conversations", json={"title": "测试 Demo 会话"})
    assert response.status_code == 200
    return str(response.json()["conversation"]["id"])

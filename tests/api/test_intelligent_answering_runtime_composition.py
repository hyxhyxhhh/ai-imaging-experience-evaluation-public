"""Offline composition gates for the explicit TASK-011D Round-2 runtime."""

from collections.abc import Mapping
from typing import cast

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.sql.elements import TextClause

from apps.api.formal_config import FormalApiSettings
from apps.api.formal_runtime import FormalRuntime
from apps.api.intelligent_answering_resources import AdvisorApplicationResources
from database.config import DatabaseSettings
from imaging_domain.intelligent_advisor_formal import IntelligentAdvisorFormalGateway


class _FakeAdvisoryLockConnection:
    def __init__(self, acquire_result: bool | Exception) -> None:
        self.acquire_result = acquire_result
        self.scalar_calls: list[tuple[str, Mapping[str, object]]] = []
        self.closed = False

    async def scalar(
        self,
        statement: TextClause,
        parameters: Mapping[str, object],
    ) -> bool:
        sql = str(statement)
        self.scalar_calls.append((sql, dict(parameters)))
        if "pg_try_advisory_lock" in sql:
            if isinstance(self.acquire_result, Exception):
                raise self.acquire_result
            return self.acquire_result
        assert "pg_advisory_unlock" in sql
        return True

    async def close(self) -> None:
        self.closed = True


class _FakeAdvisoryLockEngine:
    def __init__(self, connection: _FakeAdvisoryLockConnection) -> None:
        self.connection = connection
        self.connect_calls = 0

    async def connect(self) -> AsyncConnection:
        self.connect_calls += 1
        return cast(AsyncConnection, self.connection)


def _settings() -> FormalApiSettings:
    return FormalApiSettings(
        profile="task011d_round2",
        bind_host="127.0.0.1",
        auth_token="synthetic-auth-token-000000000000000",
        database=DatabaseSettings(
            url="postgresql+psycopg://synthetic@127.0.0.1/synthetic",
            ssl_mode="disable",
        ),
        scoring_source_scope_name="Synthetic S1 Scope",
        scoring_source_classification="S1",
        confirmed_results_enabled=True,
        intelligent_advisor_enabled=True,
        advisor_dify_api_base_url="https://advisor.example.test/v1",
        advisor_dify_api_key="synthetic-dify-key-000000",
        advisor_dify_response_mode="streaming",
        advisor_dataset_id="synthetic-dataset-round2",
        advisor_knowledge_endpoint="https://knowledge.example.test/v1",
        advisor_knowledge_api_key="synthetic-knowledge-key-000000",
        advisor_public_search_endpoint="https://search.example.test/v1",
        advisor_public_search_api_key="synthetic-search-key-000000",
        advisor_cursor_signing_key="synthetic-cursor-signing-key-0000000000",
        advisor_model_version="synthetic-advisor-v1",
        provider_user_secret="synthetic-provider-user-secret",
        dispatcher_enabled=False,
    )


def test_round2_runtime_requires_application_owned_resources_before_database_use() -> None:
    with pytest.raises(RuntimeError, match="ADVISOR_APPLICATION_RESOURCES_REQUIRED"):
        FormalRuntime(settings=_settings())


def test_round2_runtime_composes_one_shared_store_and_no_task011a_gateway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = object()
    monkeypatch.setattr(
        "apps.api.formal_runtime.create_session_factory",
        lambda _engine: session_factory,
    )
    resources = AdvisorApplicationResources.memory_single_worker(environment={}, worker_count=1)
    engine = cast(AsyncEngine, object())

    first = FormalRuntime(
        settings=_settings(),
        engine=engine,
        advisor_resources=resources,
    )
    second = FormalRuntime(
        settings=_settings(),
        engine=engine,
        advisor_resources=resources,
    )

    assert isinstance(first.gateway, IntelligentAdvisorFormalGateway)
    assert isinstance(second.gateway, IntelligentAdvisorFormalGateway)
    assert first.gateway.reuse_provider_conversation is False
    assert first.advisor_resources is second.advisor_resources is resources
    assert first.advisor_resources.confirmed_result_collection_store is (
        second.advisor_resources.confirmed_result_collection_store
    )
    assert first.settings.scoring_enabled is False


@pytest.mark.asyncio
async def test_round2_runtime_acquires_one_postgres_worker_lock_and_releases_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _FakeAdvisoryLockConnection(True)
    engine = _FakeAdvisoryLockEngine(connection)
    resources = AdvisorApplicationResources.memory_single_worker(environment={})
    runtime = FormalRuntime(settings=_settings(), advisor_resources=resources)
    runtime.engine = cast(AsyncEngine, engine)

    async def readiness_without_database_probe() -> tuple[bool, dict[str, object]]:
        return False, {}

    monkeypatch.setattr(runtime, "readiness", readiness_without_database_probe)

    await runtime.start()
    await runtime.start()

    assert engine.connect_calls == 1
    assert len(connection.scalar_calls) == 1
    assert "pg_try_advisory_lock" in connection.scalar_calls[0][0]
    lock_key = connection.scalar_calls[0][1]["lock_key"]
    assert isinstance(lock_key, int)
    assert connection.closed is False

    await runtime.stop()

    assert len(connection.scalar_calls) == 2
    assert "pg_advisory_unlock" in connection.scalar_calls[1][0]
    assert connection.scalar_calls[1][1] == {"lock_key": lock_key}
    assert connection.closed is True


@pytest.mark.asyncio
@pytest.mark.parametrize("acquire_result", [False, RuntimeError("synthetic-db-error")])
async def test_round2_runtime_rejects_unavailable_postgres_worker_lock_with_fixed_code(
    acquire_result: bool | Exception,
) -> None:
    connection = _FakeAdvisoryLockConnection(acquire_result)
    engine = _FakeAdvisoryLockEngine(connection)
    resources = AdvisorApplicationResources.memory_single_worker(environment={})
    runtime = FormalRuntime(settings=_settings(), advisor_resources=resources)
    runtime.engine = cast(AsyncEngine, engine)

    with pytest.raises(
        RuntimeError,
        match=r"^ADVISOR_COLLECTION_STORE_SINGLE_WORKER_REQUIRED$",
    ):
        await runtime.start()

    assert engine.connect_calls == 1
    assert len(connection.scalar_calls) == 1
    assert connection.closed is True

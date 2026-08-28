from __future__ import annotations

import json
import os
import time
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from apps.api.actuator import install_actuator_routes
from apps.api.formal_config import PAAS_MYSQL_DIFY_PROFILE, FormalApiSettings
from apps.api.formal_runtime import FormalRuntime
from apps.api.paas_config import PaaSConfigurationError, PaaSSettings
from contracts.formal_api import ComponentStatus, ReadinessComponent


def _paas_environment() -> dict[str, str]:
    return {
        "PAAS_RUNTIME_ENABLED": "true",
        "PAAS_BIND_HOST": "0.0.0.0",
        "PORT": "8080",
        "PAAS_SHUTDOWN_GRACE_SECONDS": "20",
        "PAAS_SUPERVISOR_STATE_PATH": str((Path.cwd() / "tmp-runtime-state.json").resolve()),
        "MYSQL_COMPANY_TEST_APPROVED": "YES",
        "FEISHU_WORKER_ENABLED": "true",
        "FEISHU_OUTBOUND_ENABLED": "true",
    }


def test_paas_settings_require_company_mysql_and_both_workers() -> None:
    settings = PaaSSettings.from_environment(_paas_environment())
    assert settings.formal_profile == PAAS_MYSQL_DIFY_PROFILE
    assert settings.port == 8080

    for key in (
        "MYSQL_COMPANY_TEST_APPROVED",
        "FEISHU_WORKER_ENABLED",
        "FEISHU_OUTBOUND_ENABLED",
    ):
        invalid = _paas_environment()
        invalid.pop(key)
        with pytest.raises(PaaSConfigurationError):
            PaaSSettings.from_environment(invalid)


def test_formal_paas_profile_is_mysql_only(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {
        "APP_ENV": PAAS_MYSQL_DIFY_PROFILE,
        "LOCAL_MVP_BIND_HOST": "0.0.0.0",
        "LOCAL_MVP_PORT": "8080",
        "LOCAL_MVP_AUTH_TOKEN": "a" * 32,
        "LOCAL_MVP_SCORING_SCOPE_NAME": "public-s1",
        "LOCAL_MVP_SCORING_CLASSIFICATION": "S1",
        "MYSQL_RUNTIME_URL": "mysql+aiomysql://user:secret@company.example:3306/runtime",
        "MYSQL_COMPANY_TEST_APPROVED": "YES",
        "MYSQL_COMPANY_TEST_HOST": "company.example",
        "MYSQL_COMPANY_TEST_PORT": "3306",
        "MYSQL_COMPANY_TEST_DATABASE": "runtime",
        "DIFY_API_BASE_URL": "https://dify-service.example.com/v1",
        "DIFY_API_KEY": "secret",
        "DIFY_EXPECTED_DATASET_ID": "afdc4fa9-818c-44d2-a481-f0ec9ed05442",
        "DIFY_PROVIDER_USER_SECRET": "p" * 16,
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("DB_URL", raising=False)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is True
    assert settings.persistence_backend == "mysql_runtime"
    assert settings.profile == PAAS_MYSQL_DIFY_PROFILE
    assert settings.dify_formal_enabled is True
    assert settings.scoring_enabled is True
    assert settings.database is None

    monkeypatch.setenv("MYSQL_COMPANY_TEST_DATABASE", "other")
    rejected = FormalApiSettings.from_environment()
    assert rejected.configured is False
    assert rejected.mysql_runtime_url is None
    assert rejected.configuration_error == "MYSQL_RUNTIME_DATABASE_CONFIG_INVALID"


@pytest.mark.asyncio
async def test_actuator_readiness_requires_runtime_and_supervised_worker(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": "paas-runtime-state.v1",
                "launcherPid": os.getppid(),
                "api": "running",
                "worker": "running",
                "updatedAt": time.time(),
            }
        ),
        encoding="utf-8",
    )
    runtime = FormalRuntime(settings=FormalApiSettings.for_openapi())
    runtime.readiness = AsyncMock(  # type: ignore[method-assign]
        return_value=(
            True,
            {
                "database": ReadinessComponent(
                    status=ComponentStatus.READY,
                    code="mysql_runtime_available",
                ),
                "migration": ReadinessComponent(
                    status=ComponentStatus.READY,
                    code="migration_current",
                ),
            },
        )
    )
    api = FastAPI()
    api.state.formal_runtime = runtime
    install_actuator_routes(api, supervisor_state_path=state_path)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api),
        base_url="http://test",
    ) as client:
        assert (await client.get("/actuator/health/liveness")).json() == {"status": "UP"}
        ready = await client.get("/actuator/health/readiness")
        assert ready.status_code == 200
        assert ready.json()["status"] == "UP"

        state_path.write_text(
            json.dumps(
                {
                    "launcherPid": os.getppid(),
                    "api": "running",
                    "worker": "failed",
                    "updatedAt": time.time(),
                }
            ),
            encoding="utf-8",
        )
        not_ready = await client.get("/actuator/health")
        assert not_ready.status_code == 503
        assert not_ready.json()["components"]["supervisor"] == "worker_unavailable"

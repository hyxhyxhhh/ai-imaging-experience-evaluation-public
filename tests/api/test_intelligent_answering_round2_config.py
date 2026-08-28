"""Explicit, offline TASK-011D Round 2 configuration gates."""

from __future__ import annotations

import socket
from collections.abc import Iterator, Mapping
from types import SimpleNamespace

import pytest

import apps.api.formal_config as formal_config
import database.config as database_config
from apps.api.formal_config import FormalApiSettings

_SYNTHETIC_SECRETS = {
    "TASK011D_DIFY_API_KEY": "synthetic-dify-key-round2",
    "TASK011D_KNOWLEDGE_API_KEY": "synthetic-knowledge-key-round2",
    "TASK011D_PUBLIC_SEARCH_API_KEY": "synthetic-search-key-round2",
    "TASK011D_CURSOR_SIGNING_KEY": "synthetic-cursor-signing-key-round2-000000",
    "TASK011D_PROVIDER_USER_SECRET": "synthetic-provider-user-secret-round2",
}


def _configure_round2(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {
        "APP_ENV": "task011d_round2",
        "LOCAL_MVP_BIND_HOST": "127.0.0.1",
        "LOCAL_MVP_AUTH_TOKEN": "synthetic-local-token-round2-0000000000",
        "LOCAL_MVP_SCORING_SCOPE_NAME": "Synthetic S1 Scope",
        "LOCAL_MVP_SCORING_CLASSIFICATION": "S1",
        "DB_URL": "postgresql+psycopg://synthetic@127.0.0.1/synthetic",
        "DB_SSL_MODE": "disable",
        "TASK011D_DIFY_API_BASE_URL": "https://advisor.example.test/v1",
        "TASK011D_DIFY_RESPONSE_MODE": "streaming",
        "TASK011D_DATASET_ID": "synthetic-dataset-round2",
        "TASK011D_KNOWLEDGE_ENDPOINT": "https://knowledge.example.test/v1",
        "TASK011D_PUBLIC_SEARCH_ENDPOINT": "https://search.example.test/v1",
        "TASK011D_MODEL_VERSION": "synthetic-advisor-model-v1",
        "TASK011D_COLLECTION_STORE_MODE": "memory_single_worker",
        "TASK011D_WORKER_COUNT": "1",
        "TASK011D_CONFIRMED_TIMEOUT_SECONDS": "4",
        "TASK011D_KNOWLEDGE_TIMEOUT_SECONDS": "7",
        "TASK011D_PUBLIC_SEARCH_TIMEOUT_SECONDS": "9",
        "TASK011D_DIFY_TIMEOUT_SECONDS": "30",
        "TASK011D_TOTAL_TIMEOUT_SECONDS": "45",
        "TASK011D_DISPATCH_LEASE_SECONDS": "55",
        "TASK011D_CHATFLOW_MEMORY_DISABLED": "true",
        "TASK011D_CHATFLOW_RETRY_DISABLED": "true",
        **_SYNTHETIC_SECRETS,
    }
    for name in ("WEB_CONCURRENCY", "UVICORN_WORKERS", "GUNICORN_CMD_ARGS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_round2_profile_accepts_complete_synthetic_configuration_and_redacts_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_round2(monkeypatch)

    settings = FormalApiSettings.from_environment()
    rendered = repr(settings)

    assert settings.configured is True
    assert settings.profile == "task011d_round2"
    assert settings.intelligent_advisor_enabled is True
    assert settings.confirmed_results_enabled is True
    assert settings.dify_formal_enabled is False
    assert settings.scoring_enabled is False
    assert settings.advisor_dataset_id == "synthetic-dataset-round2"
    assert settings.advisor_dify_response_mode == "streaming"
    assert settings.advisor_store_mode == "memory_single_worker"
    assert settings.advisor_worker_count == 1
    assert (
        settings.advisor_confirmed_timeout_seconds,
        settings.advisor_knowledge_timeout_seconds,
        settings.advisor_public_search_timeout_seconds,
    ) == (4.0, 7.0, 9.0)
    assert settings.advisor_dify_timeout_seconds == 30.0
    assert settings.gateway_timeout_seconds == 45.0
    assert settings.dispatcher_lease_seconds == 55.0
    assert all(secret not in rendered for secret in _SYNTHETIC_SECRETS.values())
    assert settings.advisor_dataset_id not in rendered
    assert settings.advisor_dify_api_base_url not in rendered
    assert settings.advisor_knowledge_endpoint not in rendered
    assert settings.advisor_public_search_endpoint not in rendered
    assert settings.advisor_model_version not in rendered
    assert "postgresql+psycopg://synthetic" not in rendered


@pytest.mark.parametrize(
    "dataset_id",
    ["", "synthetic-dataset-a,synthetic-dataset-b", "合成-dataset"],
)
def test_round2_profile_rejects_zero_or_multiple_dataset_ids(
    monkeypatch: pytest.MonkeyPatch,
    dataset_id: str,
) -> None:
    _configure_round2(monkeypatch)
    monkeypatch.setenv("TASK011D_DATASET_ID", dataset_id)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "TASK011D_ROUND2_CONFIG_INVALID"
    assert settings.database is None


@pytest.mark.parametrize(
    ("name", "endpoint"),
    [
        ("TASK011D_DIFY_API_BASE_URL", "http://provider.example.test/v1"),
        ("TASK011D_KNOWLEDGE_ENDPOINT", "https://localhost/v1"),
        ("TASK011D_PUBLIC_SEARCH_ENDPOINT", "https://127.0.0.1/v1"),
        ("TASK011D_PUBLIC_SEARCH_ENDPOINT", "https://192.0.2.2/v1"),
    ],
)
def test_round2_profile_requires_https_provider_endpoints(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    endpoint: str,
) -> None:
    _configure_round2(monkeypatch)
    monkeypatch.setenv(name, endpoint)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "TASK011D_ROUND2_CONFIG_INVALID"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TASK011D_COLLECTION_STORE_MODE", "shared_unknown"),
        ("TASK011D_CHATFLOW_MEMORY_DISABLED", "false"),
        ("TASK011D_CHATFLOW_MEMORY_DISABLED", None),
        ("TASK011D_CHATFLOW_RETRY_DISABLED", "false"),
        ("TASK011D_CHATFLOW_RETRY_DISABLED", None),
    ],
)
def test_round2_profile_requires_memory_single_worker_and_no_implicit_retry(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str | None,
) -> None:
    _configure_round2(monkeypatch)
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "TASK011D_ROUND2_CONFIG_INVALID"


@pytest.mark.parametrize(
    "override",
    [
        {"TASK011D_PUBLIC_SEARCH_TIMEOUT_SECONDS": "60"},
        {"TASK011D_DIFY_TIMEOUT_SECONDS": "40"},
        {"TASK011D_TOTAL_TIMEOUT_SECONDS": "39"},
        {"TASK011D_DISPATCH_LEASE_SECONDS": "49"},
    ],
)
def test_round2_profile_rejects_total_deadline_that_can_cancel_source_or_model(
    monkeypatch: pytest.MonkeyPatch,
    override: Mapping[str, str],
) -> None:
    _configure_round2(monkeypatch)
    for name, value in override.items():
        monkeypatch.setenv(name, value)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "TASK011D_ROUND2_CONFIG_INVALID"
    assert settings.database is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TASK011D_CONFIRMED_TIMEOUT_SECONDS", "nan"),
        ("TASK011D_KNOWLEDGE_TIMEOUT_SECONDS", "inf"),
        ("TASK011D_PUBLIC_SEARCH_TIMEOUT_SECONDS", "-inf"),
        ("TASK011D_DIFY_TIMEOUT_SECONDS", "nan"),
        ("TASK011D_TOTAL_TIMEOUT_SECONDS", "inf"),
        ("TASK011D_DISPATCH_LEASE_SECONDS", "nan"),
    ],
)
def test_round2_profile_rejects_non_finite_deadlines_before_database_use(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    _configure_round2(monkeypatch)
    monkeypatch.setenv(name, value)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "TASK011D_ROUND2_CONFIG_INVALID"
    assert settings.database is None


@pytest.mark.parametrize(
    ("total_timeout", "lease_timeout", "configured"),
    [
        ("40", "45", True),
        ("39.999", "45", False),
        ("40", "44.999", False),
    ],
)
def test_round2_profile_enforces_exact_source_model_total_and_lease_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    total_timeout: str,
    lease_timeout: str,
    configured: bool,
) -> None:
    _configure_round2(monkeypatch)
    monkeypatch.setenv("TASK011D_TOTAL_TIMEOUT_SECONDS", total_timeout)
    monkeypatch.setenv("TASK011D_DISPATCH_LEASE_SECONDS", lease_timeout)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is configured
    assert settings.configuration_error == (
        None if configured else "TASK011D_ROUND2_CONFIG_INVALID"
    )


def test_blocking_mode_requires_explicit_controlled_contract_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_round2(monkeypatch)
    monkeypatch.setenv("TASK011D_DIFY_RESPONSE_MODE", "blocking")

    rejected = FormalApiSettings.from_environment()
    monkeypatch.setenv("TASK011D_BLOCKING_CONTRACT_CONFIRMED", "true")
    accepted = FormalApiSettings.from_environment()

    assert rejected.configuration_error == "TASK011D_ROUND2_CONFIG_INVALID"
    assert accepted.configured is True
    assert accepted.advisor_dify_response_mode == "blocking"


@pytest.mark.parametrize(
    "override",
    [
        {"TASK011D_WORKER_COUNT": "2"},
        {"WEB_CONCURRENCY": "2"},
        {"GUNICORN_CMD_ARGS": "--workers 2 --bind 127.0.0.1"},
    ],
)
def test_round2_profile_rejects_declared_multi_worker_configuration_with_fixed_error(
    monkeypatch: pytest.MonkeyPatch,
    override: Mapping[str, str],
) -> None:
    _configure_round2(monkeypatch)
    for name, value in override.items():
        monkeypatch.setenv(name, value)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "ADVISOR_COLLECTION_STORE_SINGLE_WORKER_REQUIRED"
    assert settings.database is None


class _Task011dGuardedEnvironment(Mapping[str, str]):
    def __init__(self, values: Mapping[str, str]) -> None:
        self._values = dict(values)

    def __getitem__(self, key: str) -> str:
        if key.startswith("TASK011D_"):
            raise AssertionError("non-TASK-011D profile accessed TASK011D configuration")
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def test_non_round2_profile_does_not_read_task011d_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    guarded = _Task011dGuardedEnvironment(
        {
            "APP_ENV": "local_mvp",
            "LOCAL_MVP_BIND_HOST": "127.0.0.1",
            "LOCAL_MVP_AUTH_TOKEN": "synthetic-local-token-00000000000000",
            "DB_URL": "postgresql+psycopg://synthetic@127.0.0.1/synthetic",
            "DB_SSL_MODE": "disable",
        }
    )
    environment_proxy = SimpleNamespace(environ=guarded)
    monkeypatch.setattr(formal_config, "os", environment_proxy)
    monkeypatch.setattr(database_config, "os", environment_proxy)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is True
    assert settings.intelligent_advisor_enabled is False
    assert settings.advisor_dify_api_key == ""
    assert settings.advisor_dataset_id == ""
    assert settings.advisor_public_search_api_key == ""


def test_default_profile_is_offline_and_does_not_enable_advisor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)

    def _network_forbidden(*_: object, **__: object) -> None:
        raise AssertionError("configuration loading attempted network access")

    monkeypatch.setattr(socket, "create_connection", _network_forbidden)

    settings = FormalApiSettings.from_environment()

    assert settings.configured is False
    assert settings.configuration_error == "LOCAL_MVP_PROFILE_REQUIRED"
    assert settings.intelligent_advisor_enabled is False
    assert settings.database is None

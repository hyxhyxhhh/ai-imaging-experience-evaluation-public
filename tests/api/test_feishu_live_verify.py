"""Offline regression for controlled TASK-011A provisioning/live evidence."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self, cast
from uuid import UUID

import pytest

from apps.feishu_worker.config import FeishuSecret
from apps.feishu_worker.live_launcher import (
    launch_live_verifier,
    run_inner_verifier,
    sanitize_live_subprocess_environment,
)
from apps.feishu_worker.live_verify import (
    FeishuLiveConfigurationError,
    FeishuLiveEvidenceError,
    FeishuLiveEvidenceWriter,
    FeishuLiveSettings,
    HttpxFeishuBotInfoClient,
    assert_json_is_redacted,
    run_live_operation,
    safe_status_line,
    supervise_connection_smoke,
)
from imaging_domain.feishu_live import (
    FeishuAudienceMode,
    FeishuBindingMutation,
    FeishuChallengeSnapshot,
    FeishuLiveMode,
    FeishuLiveOutcome,
    FeishuLiveStatusCode,
    FeishuMessageEvidenceSnapshot,
    FeishuPreflightSnapshot,
    FeishuProvisioningError,
    FeishuProvisioningService,
    FeishuProvisioningTarget,
    classify_feishu_job_terminal,
)

ROOT = Path(__file__).resolve().parents[2]
TENANT_ID = UUID("10000000-0000-4000-8000-000000000001")
USER_ID = UUID("10000000-0000-4000-8000-000000000002")
SCOPE_ID = UUID("10000000-0000-4000-8000-000000000003")


class _GuardedEnvironment(Mapping[str, str]):
    def __init__(self, values: dict[str, str], forbidden: set[str]) -> None:
        self._values = values
        self.forbidden = forbidden
        self.accessed: list[str] = []

    def __getitem__(self, key: str) -> str:
        self.accessed.append(key)
        if key in self.forbidden:
            raise AssertionError(f"unexpected sensitive read: {key}")
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def _environment(mode: FeishuLiveMode, **updates: str) -> dict[str, str]:
    values = {
        "APP_ENV": "feishu_worker",
        "FEISHU_LIVE_VERIFY_ENABLED": "true",
        "FEISHU_LIVE_PROFILE": ".env.task011a.local",
        "FEISHU_LIVE_MODE": mode.value,
        "FEISHU_WORKER_ENABLED": "false",
        "FEISHU_OUTBOUND_ENABLED": "false",
        "FEISHU_APP_ID": "cli_synthetic",
        "FEISHU_APP_SECRET": "synthetic-secret-never-real",
        "FEISHU_TENANT_KEY": "tenant_synthetic",
        "FEISHU_USER_OPEN_ID": "ou_synthetic_user",
        "FEISHU_BOT_OPEN_ID": "ou_synthetic_bot",
        "FEISHU_GROUP_CHAT_ID": "oc_synthetic_group",
        "FEISHU_INTERNAL_TENANT_ID": str(TENANT_ID),
        "FEISHU_INTERNAL_USER_ID": str(USER_ID),
        "FEISHU_INTERNAL_PERMISSION_SCOPE_ID": str(SCOPE_ID),
        "DB_MIGRATION_URL": (
            "postgresql+psycopg://synthetic_owner:synthetic_password@"
            "synthetic-db.invalid/synthetic?sslmode=require"
        ),
        "DB_URL": (
            "postgresql+psycopg://synthetic_runtime:synthetic_password@"
            "synthetic-db.invalid/synthetic?sslmode=require"
        ),
        "DB_RUNTIME_ROLE": "imaging_app_synthetic",
        "DB_SSL_MODE": "require",
        "FEISHU_DIRECT_CHALLENGE_NONCE": "a" * 32,
        "FEISHU_GROUP_CHALLENGE_NONCE": "b" * 32,
        "FEISHU_CHALLENGE_ISSUED_AT": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "FEISHU_CHALLENGE_WINDOW_SECONDS": "300",
    }
    if mode is FeishuLiveMode.MESSAGE_EVIDENCE:
        values["FEISHU_WORKER_ENABLED"] = "true"
        values["FEISHU_OUTBOUND_ENABLED"] = "true"
    values.update(updates)
    return values


def _settings(mode: FeishuLiveMode, **updates: str) -> FeishuLiveSettings:
    return FeishuLiveSettings.from_environment(mode, _environment(mode, **updates))


def _target() -> FeishuProvisioningTarget:
    settings = _settings(FeishuLiveMode.PROVISION)
    _, inputs = settings.require_enabled()
    return inputs.resolve()


def _passing_challenge() -> FeishuChallengeSnapshot:
    return FeishuChallengeSnapshot(
        ingress_count=1,
        command_count=1,
        job_count=1,
        job_terminal=True,
        job_succeeded=True,
        job_failed_safely=False,
        delivery_count=1,
        initial_card_count=1,
        final_delivery_count=1,
        attempt_count=3,
        attempts_append_only=True,
        message_id_sha256="c" * 64,
    )


@pytest.mark.parametrize(
    ("status", "error_code", "expected"),
    [
        ("running", None, (False, False, False)),
        ("succeeded", None, (True, True, False)),
        ("succeeded", "UNEXPECTED_ERROR", (True, False, False)),
        ("failed", "DIFY_STREAM_INVALID", (True, False, True)),
        (
            "failed",
            "DIFY_FORMAL_ENVELOPE_VALIDATION_FAILED",
            (True, False, True),
        ),
        (
            "failed",
            "DIFY_FORMAL_WORKFLOW_FINISHED_DUPLICATE",
            (True, False, True),
        ),
        ("failed", "DIFY_FORMAL_WORKFLOW_DATA_INVALID", (True, False, True)),
        ("failed", "DIFY_FORMAL_WORKFLOW_OUTPUTS_INVALID", (True, False, True)),
        ("failed", "PROVIDER_FAILURE", (True, False, True)),
        ("dead", "DIFY_DISPATCH_OUTCOME_UNKNOWN", (True, False, True)),
        ("failed", "unsafe-error", (True, False, False)),
        ("failed", "PROVIDER_APP_SECRET_ABC123", (True, False, False)),
        ("failed", "DIFY_TOKEN_ABC123", (True, False, False)),
        ("failed", "UNKNOWN_UPPERCASE_CODE", (True, False, False)),
        ("failed", None, (True, False, False)),
    ],
)
def test_job_terminal_classification_is_fixed_and_redacted(
    status: str,
    error_code: str | None,
    expected: tuple[bool, bool, bool],
) -> None:
    assert classify_feishu_job_terminal(status, error_code) == expected


def _passing_preflight(target: FeishuProvisioningTarget) -> FeishuPreflightSnapshot:
    return FeishuPreflightSnapshot(
        revision="0010_task011a_public_s1_audience",
        expected_mapping_count=target.expected_mapping_count,
        active_mapping_count=target.expected_mapping_count,
        grant_check_count=42,
        valid_grant_count=42,
        internal_target_valid=True,
        runtime_role_matches=True,
        outbound_disabled=True,
    )


def test_disabled_live_gate_does_not_read_credentials_or_database() -> None:
    guarded = _GuardedEnvironment(
        {
            "APP_ENV": "feishu_worker",
            "FEISHU_LIVE_VERIFY_ENABLED": "false",
        },
        {
            "FEISHU_APP_ID",
            "FEISHU_APP_SECRET",
            "DB_URL",
            "DB_MIGRATION_URL",
            "FEISHU_TENANT_KEY",
        },
    )
    settings = FeishuLiveSettings.from_environment(FeishuLiveMode.PROVISION, guarded)
    assert settings.enabled is False
    assert not set(guarded.accessed).intersection(guarded.forbidden)


def test_wrong_profile_or_mode_fails_before_sensitive_reads() -> None:
    guarded = _GuardedEnvironment(
        {
            "APP_ENV": "feishu_worker",
            "FEISHU_LIVE_VERIFY_ENABLED": "true",
            "FEISHU_LIVE_PROFILE": ".env.wrong.local",
        },
        {"FEISHU_APP_SECRET", "DB_URL", "DB_MIGRATION_URL"},
    )
    with pytest.raises(FeishuLiveConfigurationError, match="PROFILE_INVALID"):
        FeishuLiveSettings.from_environment(FeishuLiveMode.PREFLIGHT, guarded)
    assert not set(guarded.accessed).intersection(guarded.forbidden)

    environment = _environment(FeishuLiveMode.PREFLIGHT)
    environment["FEISHU_LIVE_MODE"] = "provision"
    with pytest.raises(FeishuLiveConfigurationError, match="MODE_MISMATCH"):
        FeishuLiveSettings.from_environment(FeishuLiveMode.PREFLIGHT, environment)


def test_provision_with_operator_bot_id_does_not_read_app_secret() -> None:
    values = _environment(FeishuLiveMode.PROVISION)
    guarded = _GuardedEnvironment(values, {"FEISHU_APP_SECRET", "DB_URL"})
    settings = FeishuLiveSettings.from_environment(FeishuLiveMode.PROVISION, guarded)
    assert settings.enabled
    assert settings.fetch_bot_info is False
    assert not set(guarded.accessed).intersection(guarded.forbidden)


def test_public_s1_audience_requires_an_explicit_profile_switch() -> None:
    mapped = _settings(FeishuLiveMode.PROVISION).require_enabled()[1].resolve()
    public = _settings(
        FeishuLiveMode.PROVISION,
        FEISHU_TENANT_S1_PUBLIC_ENABLED="true",
    ).require_enabled()[1].resolve()
    assert mapped.audience_mode is FeishuAudienceMode.MAPPED_ONLY
    assert mapped.public_user_id is None
    assert mapped.public_permission_scope_id is None
    assert public.audience_mode is FeishuAudienceMode.TENANT_S1_PUBLIC
    assert public.public_user_id == public.user_id
    assert public.public_permission_scope_id == public.permission_scope_id
    assert mapped.target_sha256 != public.target_sha256

    with pytest.raises(FeishuLiveConfigurationError, match="PUBLIC_ENABLED_INVALID"):
        _settings(
            FeishuLiveMode.PROVISION,
            FEISHU_TENANT_S1_PUBLIC_ENABLED="maybe",
        )


def test_provision_fetch_bot_info_is_explicit_and_secret_is_redacted() -> None:
    settings = _settings(
        FeishuLiveMode.PROVISION,
        FEISHU_BOT_OPEN_ID="",
        FEISHU_PROVISION_FETCH_BOT_INFO="true",
    )
    assert settings.fetch_bot_info
    rendered = repr(settings) + str(settings)
    assert "synthetic-secret-never-real" not in rendered
    assert "synthetic_owner" not in rendered
    assert "synthetic-db.invalid" not in rendered

    invalid = _environment(
        FeishuLiveMode.PROVISION,
        DB_MIGRATION_URL=(
            "postgresql+psycopg://synthetic_private_user:synthetic_private_password@"
            "synthetic-private-host.invalid/private?unsafe=query"
        ),
    )
    with pytest.raises(FeishuLiveConfigurationError) as caught:
        FeishuLiveSettings.from_environment(FeishuLiveMode.PROVISION, invalid)
    failure = repr(caught.value) + str(caught.value)
    for forbidden in (
        "synthetic_private_user",
        "synthetic_private_password",
        "synthetic-private-host.invalid",
        "unsafe=query",
    ):
        assert forbidden not in failure


@pytest.mark.parametrize(
    ("mode", "updates", "expected"),
    [
        (
            FeishuLiveMode.PROVISION,
            {"FEISHU_WORKER_ENABLED": "true"},
            "WORKER_MUST_BE_STOPPED",
        ),
        (
            FeishuLiveMode.DISABLE,
            {"FEISHU_OUTBOUND_ENABLED": "true"},
            "WORKER_MUST_BE_STOPPED",
        ),
        (
            FeishuLiveMode.CONNECTION_SMOKE,
            {"FEISHU_OUTBOUND_ENABLED": "true"},
            "OUTBOUND_MUST_BE_DISABLED",
        ),
    ],
)
def test_mutating_and_connection_modes_require_safe_kill_switches(
    mode: FeishuLiveMode, updates: dict[str, str], expected: str
) -> None:
    with pytest.raises(FeishuLiveConfigurationError, match=expected):
        _settings(mode, **updates)


def test_connection_mode_requires_valid_worker_and_fifty_connection_limit() -> None:
    accepted = _settings(
        FeishuLiveMode.CONNECTION_SMOKE,
        FEISHU_WORKER_ENABLED="true",
        FEISHU_WS_CONNECTION_COUNT="50",
    )
    assert accepted.worker_settings is not None
    with pytest.raises(FeishuLiveConfigurationError, match="WORKER_CONFIGURATION_INVALID"):
        _settings(
            FeishuLiveMode.CONNECTION_SMOKE,
            FEISHU_WORKER_ENABLED="true",
            FEISHU_WS_CONNECTION_COUNT="51",
        )


def test_message_challenges_are_distinct_and_hash_only() -> None:
    settings = _settings(FeishuLiveMode.MESSAGE_EVIDENCE)
    assert settings.direct_challenge_sha256 is not None
    assert settings.group_challenge_sha256 is not None
    assert settings.direct_challenge_sha256 != settings.group_challenge_sha256
    rendered = repr(settings)
    assert "a" * 32 not in rendered
    assert "b" * 32 not in rendered

    with pytest.raises(FeishuLiveConfigurationError, match="NONCE_REUSED"):
        _settings(
            FeishuLiveMode.MESSAGE_EVIDENCE,
            FEISHU_GROUP_CHALLENGE_NONCE="a" * 32,
        )
    with pytest.raises(FeishuLiveConfigurationError, match="TIME_INVALID"):
        _settings(
            FeishuLiveMode.MESSAGE_EVIDENCE,
            FEISHU_CHALLENGE_ISSUED_AT="2020-01-01T00:00:00Z",
        )


@dataclass
class _FakeState:
    app: FeishuProvisioningTarget | None = None
    identity: FeishuProvisioningTarget | None = None
    chat: FeishuProvisioningTarget | None = None
    disabled: bool = False


class _FakeRepository:
    def __init__(
        self,
        state: _FakeState,
        *,
        fail_identity: bool,
        preflight: FeishuPreflightSnapshot | None,
        messages: FeishuMessageEvidenceSnapshot | None,
    ) -> None:
        self.state = state
        self.fail_identity = fail_identity
        self.preflight = preflight
        self.messages = messages

    async def require_internal_target(self, target: FeishuProvisioningTarget) -> None:
        if target.tenant_id != TENANT_ID:
            raise FeishuProvisioningError("FEISHU_INTERNAL_TARGET_INVALID")

    async def ensure_app_binding(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation:
        if self.state.app is None:
            self.state.app = target
            return FeishuBindingMutation(created_count=1)
        if self.state.app != target or self.state.disabled:
            raise FeishuProvisioningError("FEISHU_APP_BINDING_MISMATCH")
        return FeishuBindingMutation(reused_count=1)

    async def ensure_identity_binding(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation:
        if self.fail_identity:
            raise FeishuProvisioningError("FEISHU_PROVISION_TRANSACTION_FAILED")
        if self.state.identity is None:
            self.state.identity = target
            return FeishuBindingMutation(created_count=1)
        if self.state.identity != target or self.state.disabled:
            raise FeishuProvisioningError("FEISHU_IDENTITY_BINDING_MISMATCH")
        return FeishuBindingMutation(reused_count=1)

    async def ensure_chat_binding(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation:
        if self.state.chat is None:
            self.state.chat = target
            return FeishuBindingMutation(created_count=1)
        if self.state.chat != target or self.state.disabled:
            raise FeishuProvisioningError("FEISHU_CHAT_BINDING_MISMATCH")
        return FeishuBindingMutation(reused_count=1)

    async def disable_exact_bindings(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation:
        if self.state.app != target or self.state.identity != target or self.state.chat != target:
            raise FeishuProvisioningError("FEISHU_DISABLE_TARGET_MISMATCH")
        if self.state.disabled:
            return FeishuBindingMutation(reused_count=target.expected_mapping_count)
        self.state.disabled = True
        return FeishuBindingMutation(disabled_count=target.expected_mapping_count)

    async def inspect_preflight(
        self,
        target: FeishuProvisioningTarget,
        *,
        runtime_role: str,
        outbound_disabled: bool,
    ) -> FeishuPreflightSnapshot:
        del target, runtime_role, outbound_disabled
        if self.preflight is None:
            raise FeishuProvisioningError("FEISHU_PREFLIGHT_FAILED")
        return self.preflight

    async def inspect_messages(
        self,
        target: FeishuProvisioningTarget,
        *,
        direct_challenge_sha256: str,
        group_challenge_sha256: str,
        challenge_not_before: datetime,
    ) -> FeishuMessageEvidenceSnapshot:
        del target, direct_challenge_sha256, group_challenge_sha256, challenge_not_before
        if self.messages is None:
            raise FeishuProvisioningError("FEISHU_MESSAGE_EVIDENCE_FAILED")
        return self.messages


class _FakeUnitOfWork:
    def __init__(
        self,
        durable: _FakeState,
        *,
        fail_identity: bool = False,
        preflight: FeishuPreflightSnapshot | None = None,
        messages: FeishuMessageEvidenceSnapshot | None = None,
    ) -> None:
        self._durable = durable
        self._working = deepcopy(durable)
        self.provisioning = _FakeRepository(
            self._working,
            fail_identity=fail_identity,
            preflight=preflight,
            messages=messages,
        )

    async def __aenter__(self) -> Self:
        return self

    async def commit(self) -> None:
        self._durable.app = self._working.app
        self._durable.identity = self._working.identity
        self._durable.chat = self._working.chat
        self._durable.disabled = self._working.disabled

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc, traceback


def _uow_factory(
    durable: _FakeState,
    *,
    fail_identity: bool = False,
    preflight: FeishuPreflightSnapshot | None = None,
    messages: FeishuMessageEvidenceSnapshot | None = None,
) -> Any:
    return lambda: _FakeUnitOfWork(
        durable,
        fail_identity=fail_identity,
        preflight=preflight,
        messages=messages,
    )


@pytest.mark.asyncio
async def test_provision_is_exact_idempotent_and_disable_never_deletes() -> None:
    durable = _FakeState()
    service = FeishuProvisioningService(_uow_factory(durable))
    target = _target()
    created = await service.provision(target)
    replayed = await service.provision(target)
    disabled = await service.disable(target)
    replayed_disable = await service.disable(target)
    assert created == FeishuBindingMutation(created_count=3)
    assert replayed == FeishuBindingMutation(reused_count=3)
    assert disabled == FeishuBindingMutation(disabled_count=3)
    assert replayed_disable == FeishuBindingMutation(reused_count=3)
    assert durable.app == target
    assert durable.identity == target
    assert durable.chat == target


@pytest.mark.asyncio
async def test_public_audience_is_exact_idempotent_and_disable_is_its_kill_switch() -> None:
    durable = _FakeState()
    service = FeishuProvisioningService(_uow_factory(durable))
    public = _settings(
        FeishuLiveMode.PROVISION,
        FEISHU_TENANT_S1_PUBLIC_ENABLED="true",
    ).require_enabled()[1].resolve()
    assert await service.provision(public) == FeishuBindingMutation(created_count=3)
    assert await service.provision(public) == FeishuBindingMutation(reused_count=3)
    with pytest.raises(FeishuProvisioningError, match="APP_BINDING_MISMATCH"):
        await service.provision(
            replace(public, audience_mode=FeishuAudienceMode.MAPPED_ONLY)
        )
    assert durable.app == public
    assert durable.disabled is False
    assert await service.disable(public) == FeishuBindingMutation(disabled_count=3)
    assert durable.disabled is True


@pytest.mark.asyncio
async def test_mismatch_fails_closed_and_partial_transaction_rolls_back() -> None:
    target = _target()
    mismatched = _FakeState(app=target)
    mismatched.app = FeishuProvisioningTarget(
        tenant_id=target.tenant_id,
        user_id=target.user_id,
        permission_scope_id=target.permission_scope_id,
        app_id=target.app_id,
        tenant_key="different_tenant",
        user_open_id=target.user_open_id,
        bot_open_id=target.bot_open_id,
        group_chat_id=target.group_chat_id,
    )
    with pytest.raises(FeishuProvisioningError, match="MISMATCH"):
        await FeishuProvisioningService(_uow_factory(mismatched)).provision(target)

    durable = _FakeState()
    with pytest.raises(FeishuProvisioningError, match="TRANSACTION_FAILED"):
        await FeishuProvisioningService(
            _uow_factory(durable, fail_identity=True)
        ).provision(target)
    assert durable == _FakeState()


class _FakeBotInfo:
    def __init__(self) -> None:
        self.calls = 0

    async def get_bot_open_id(self, *, app_id: str, app_secret: FeishuSecret) -> str:
        assert app_id == "cli_synthetic"
        assert app_secret.reveal() == "synthetic-secret-never-real"
        self.calls += 1
        return "ou_synthetic_bot_from_http"


@pytest.mark.asyncio
async def test_optional_bot_info_uses_injected_http_and_persists_only_hashes(
    tmp_path: Path,
) -> None:
    settings = _settings(
        FeishuLiveMode.PROVISION,
        FEISHU_BOT_OPEN_ID="",
        FEISHU_PROVISION_FETCH_BOT_INFO="true",
    )
    bot = _FakeBotInfo()
    durable = _FakeState()
    evidence = await run_live_operation(
        settings,
        uow_factory=_uow_factory(durable),
        evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
        bot_info_client=bot,
    )
    assert bot.calls == 1
    assert evidence.status_code is FeishuLiveStatusCode.PROVISIONED
    payload = (tmp_path / "provision.json").read_text(encoding="utf-8")
    assert_json_is_redacted(payload)
    for forbidden in (
        "synthetic-secret-never-real",
        "ou_synthetic_bot_from_http",
        "tenant_synthetic",
        "cli_synthetic",
    ):
        assert forbidden not in payload


@pytest.mark.asyncio
async def test_bot_info_network_is_not_called_before_internal_target_validation(
    tmp_path: Path,
) -> None:
    settings = _settings(
        FeishuLiveMode.PROVISION,
        FEISHU_BOT_OPEN_ID="",
        FEISHU_PROVISION_FETCH_BOT_INFO="true",
        FEISHU_INTERNAL_TENANT_ID="20000000-0000-4000-8000-000000000001",
    )
    bot = _FakeBotInfo()
    with pytest.raises(FeishuProvisioningError, match="INTERNAL_TARGET_INVALID"):
        await run_live_operation(
            settings,
            uow_factory=_uow_factory(_FakeState()),
            evidence_writer=FeishuLiveEvidenceWriter(
                tmp_path,
                allowed_root=tmp_path,
            ),
            bot_info_client=bot,
        )
    assert bot.calls == 0
    assert not list(tmp_path.iterdir())


class _Response:
    def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


class _HttpClient:
    def __init__(self) -> None:
        self.authorization: str | None = None

    async def post(self, url: str, *, json: dict[str, str]) -> _Response:
        assert url.endswith("tenant_access_token/internal")
        assert json["app_secret"] == "synthetic-secret-never-real"
        return _Response(
            200,
            {"code": 0, "tenant_access_token": "synthetic-token-never-persisted"},
        )

    async def get(self, url: str, *, headers: dict[str, str]) -> _Response:
        assert url.endswith("bot/v3/info")
        self.authorization = headers["Authorization"]
        return _Response(200, {"code": 0, "bot": {"open_id": "ou_synthetic_bot"}})


@pytest.mark.asyncio
async def test_http_bot_info_adapter_keeps_token_and_raw_response_in_memory() -> None:
    client = _HttpClient()
    adapter = HttpxFeishuBotInfoClient(cast(Any, client))
    result = await adapter.get_bot_open_id(
        app_id="cli_synthetic",
        app_secret=FeishuSecret("synthetic-secret-never-real"),
    )
    assert result == "ou_synthetic_bot"
    assert client.authorization == "Bearer synthetic-token-never-persisted"


@pytest.mark.asyncio
async def test_http_bot_info_failure_has_only_fixed_error_code() -> None:
    class FailedClient:
        async def post(self, url: str, *, json: dict[str, str]) -> _Response:
            del url, json
            return _Response(
                403,
                {"code": 999, "message": "raw-token-private-response"},
            )

    adapter = HttpxFeishuBotInfoClient(cast(Any, FailedClient()))
    with pytest.raises(FeishuProvisioningError) as caught:
        await adapter.get_bot_open_id(
            app_id="cli_synthetic",
            app_secret=FeishuSecret("synthetic-secret-never-real"),
        )
    rendered = repr(caught.value) + str(caught.value)
    assert "raw-token-private-response" not in rendered
    assert "synthetic-secret-never-real" not in rendered


class _FakeProcess:
    def __init__(self, *, exit_code: int | None = None, terminate_fails: bool = False) -> None:
        self.exit_code = exit_code
        self.terminate_fails = terminate_fails
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self.exit_code

    def terminate(self) -> None:
        self.terminated = True
        if self.terminate_fails:
            raise subprocess.TimeoutExpired("synthetic", 2)

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        if self.terminate_fails and not self.killed:
            raise subprocess.TimeoutExpired("synthetic", 2)
        self.exit_code = 0
        return 0


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def monotonic(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


def test_connection_timeout_is_terminated_and_remains_inconclusive() -> None:
    process = _FakeProcess()
    clock = _Clock()
    result = supervise_connection_smoke(
        lambda: process,
        duration_seconds=1,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert result.outcome is FeishuLiveOutcome.INCONCLUSIVE
    assert result.status_code is FeishuLiveStatusCode.CONNECTION_INCONCLUSIVE
    assert process.terminated


def test_connection_child_error_and_termination_failure_fail_closed() -> None:
    exited = supervise_connection_smoke(
        lambda: _FakeProcess(exit_code=9), duration_seconds=1
    )
    assert exited.outcome is FeishuLiveOutcome.FAILED

    process = _FakeProcess(terminate_fails=True)
    clock = _Clock()
    recovered = supervise_connection_smoke(
        lambda: process,
        duration_seconds=1,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert recovered.outcome is FeishuLiveOutcome.INCONCLUSIVE
    assert process.killed

    failed_start = supervise_connection_smoke(
        lambda: (_ for _ in ()).throw(OSError("synthetic path")),
        duration_seconds=1,
    )
    assert failed_start.outcome is FeishuLiveOutcome.FAILED


@pytest.mark.asyncio
async def test_connection_operation_requires_preflight_and_never_claims_success(
    tmp_path: Path,
) -> None:
    settings = _settings(
        FeishuLiveMode.CONNECTION_SMOKE,
        FEISHU_WORKER_ENABLED="true",
        FEISHU_CONNECTION_SMOKE_SECONDS="1",
    )
    target = _target()
    clock = _Clock()
    process = _FakeProcess()
    evidence = await run_live_operation(
        settings,
        uow_factory=_uow_factory(
            _FakeState(), preflight=_passing_preflight(target)
        ),
        evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
        process_factory=lambda: process,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert evidence.outcome is FeishuLiveOutcome.INCONCLUSIVE
    assert safe_status_line(evidence) == "FEISHU_CONNECTION_INCONCLUSIVE"


@pytest.mark.asyncio
async def test_failed_preflight_never_constructs_worker_process(tmp_path: Path) -> None:
    settings = _settings(
        FeishuLiveMode.CONNECTION_SMOKE,
        FEISHU_WORKER_ENABLED="true",
    )
    target = _target()
    snapshot = _passing_preflight(target)
    failed = FeishuPreflightSnapshot(
        revision=snapshot.revision,
        expected_mapping_count=snapshot.expected_mapping_count,
        active_mapping_count=snapshot.active_mapping_count - 1,
        grant_check_count=snapshot.grant_check_count,
        valid_grant_count=snapshot.valid_grant_count,
        internal_target_valid=True,
        runtime_role_matches=True,
        outbound_disabled=True,
    )
    calls = 0

    def process_factory() -> _FakeProcess:
        nonlocal calls
        calls += 1
        return _FakeProcess()

    evidence = await run_live_operation(
        settings,
        uow_factory=_uow_factory(_FakeState(), preflight=failed),
        evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
        process_factory=process_factory,
    )
    assert evidence.status_code is FeishuLiveStatusCode.PREFLIGHT_FAILED
    assert calls == 0


@pytest.mark.asyncio
async def test_message_evidence_accepts_only_unique_final_append_only_facts(
    tmp_path: Path,
) -> None:
    settings = _settings(FeishuLiveMode.MESSAGE_EVIDENCE)
    passing = _passing_challenge()
    snapshot = FeishuMessageEvidenceSnapshot(direct=passing, group=passing)
    evidence = await run_live_operation(
        settings,
        uow_factory=_uow_factory(_FakeState(), messages=snapshot),
        evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
    )
    assert evidence.status_code is FeishuLiveStatusCode.MESSAGE_EVIDENCE_PASSED
    payload = (tmp_path / "message-evidence.json").read_text(encoding="utf-8")
    assert_json_is_redacted(payload)
    parsed = json.loads(payload)
    assert parsed["counts"]["direct_ingress"] == 1
    assert parsed["counts"]["group_initial_cards"] == 1
    assert parsed["counts"]["direct_terminal_jobs"] == 1
    assert parsed["counts"]["direct_succeeded_jobs"] == 1
    assert parsed["counts"]["direct_failed_jobs"] == 0


@pytest.mark.asyncio
async def test_message_evidence_accepts_safe_terminal_failure_as_transport_only(
    tmp_path: Path,
) -> None:
    settings = _settings(FeishuLiveMode.MESSAGE_EVIDENCE)
    safe_failure = replace(
        _passing_challenge(),
        job_succeeded=False,
        job_failed_safely=True,
    )
    evidence = await run_live_operation(
        settings,
        uow_factory=_uow_factory(
            _FakeState(),
            messages=FeishuMessageEvidenceSnapshot(
                direct=safe_failure,
                group=safe_failure,
            ),
        ),
        evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
    )
    assert evidence.status_code is FeishuLiveStatusCode.MESSAGE_EVIDENCE_PASSED
    assert evidence.counts.direct_terminal_jobs == 1
    assert evidence.counts.direct_succeeded_jobs == 0
    assert evidence.counts.direct_failed_jobs == 1
    assert evidence.counts.group_terminal_jobs == 1
    assert evidence.counts.group_succeeded_jobs == 0
    assert evidence.counts.group_failed_jobs == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failed",
    [
        FeishuChallengeSnapshot(
            ingress_count=2,
            command_count=1,
            job_count=1,
            job_terminal=True,
            job_succeeded=True,
            job_failed_safely=False,
            delivery_count=1,
            initial_card_count=1,
            final_delivery_count=1,
            attempt_count=2,
            attempts_append_only=True,
            message_id_sha256=None,
        ),
        FeishuChallengeSnapshot(
            ingress_count=1,
            command_count=1,
            job_count=1,
            job_terminal=True,
            job_succeeded=True,
            job_failed_safely=False,
            delivery_count=1,
            initial_card_count=1,
            final_delivery_count=0,
            attempt_count=2,
            attempts_append_only=True,
            message_id_sha256="d" * 64,
        ),
        FeishuChallengeSnapshot(
            ingress_count=1,
            command_count=1,
            job_count=1,
            job_terminal=True,
            job_succeeded=True,
            job_failed_safely=False,
            delivery_count=1,
            initial_card_count=1,
            final_delivery_count=1,
            attempt_count=2,
            attempts_append_only=False,
            message_id_sha256="d" * 64,
        ),
        FeishuChallengeSnapshot(
            ingress_count=1,
            command_count=1,
            job_count=1,
            job_terminal=False,
            job_succeeded=False,
            job_failed_safely=False,
            delivery_count=1,
            initial_card_count=1,
            final_delivery_count=1,
            attempt_count=2,
            attempts_append_only=True,
            message_id_sha256="d" * 64,
        ),
    ],
)
async def test_message_evidence_fails_on_duplicate_nonfinal_unsuccessful_or_unordered(
    tmp_path: Path, failed: FeishuChallengeSnapshot
) -> None:
    settings = _settings(FeishuLiveMode.MESSAGE_EVIDENCE)
    snapshot = FeishuMessageEvidenceSnapshot(direct=failed, group=_passing_challenge())
    evidence = await run_live_operation(
        settings,
        uow_factory=_uow_factory(_FakeState(), messages=snapshot),
        evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
    )
    assert evidence.status_code is FeishuLiveStatusCode.MESSAGE_EVIDENCE_FAILED
    assert evidence.outcome is FeishuLiveOutcome.FAILED


def test_evidence_writer_is_strict_bounded_and_owner_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _target()
    evidence = asyncio.run(
        run_live_operation(
            _settings(FeishuLiveMode.PROVISION),
            uow_factory=_uow_factory(_FakeState()),
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
        )
    )
    destination = tmp_path / "provision.json"
    assert destination.exists()
    assert stat.S_IMODE(destination.stat().st_mode) & stat.S_IWUSR
    assert safe_status_line(evidence) == "FEISHU_PROVISIONED"
    assert "synthetic" not in destination.read_text(encoding="utf-8")

    monkeypatch.setattr("apps.feishu_worker.live_verify.MAX_EVIDENCE_BYTES", 1)
    with pytest.raises(FeishuLiveEvidenceError, match="CONTENT_UNSAFE"):
        FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path).write(evidence)
    assert target.target_sha256 in destination.read_text(encoding="utf-8")

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    with pytest.raises(FeishuLiveEvidenceError, match="DIRECTORY_UNSAFE"):
        FeishuLiveEvidenceWriter(
            tmp_path / "outside",
            allowed_root=allowed,
        ).write(evidence)
    escaped = allowed / ".." / "escaped"
    with pytest.raises(FeishuLiveEvidenceError, match="DIRECTORY_UNSAFE"):
        FeishuLiveEvidenceWriter(escaped, allowed_root=allowed).write(evidence)
    assert not (tmp_path / "escaped").exists()


def test_default_cli_is_disabled_without_database_sdk_http_or_evidence(tmp_path: Path) -> None:
    environment = os.environ.copy()
    environment.update(
        {
            "APP_ENV": "development",
            "FEISHU_LIVE_VERIFY_ENABLED": "true",
            "FEISHU_APP_SECRET": "must-not-be-read",
            "DB_URL": "must-not-be-read",
            "DB_MIGRATION_URL": "must-not-be-read",
        }
    )
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "verify_feishu_live.py"), "preflight"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert completed.returncode == 0
    assert completed.stdout.strip() == "FEISHU_LIVE_VERIFY_DISABLED"
    assert completed.stderr == ""
    assert "must-not-be-read" not in completed.stdout + completed.stderr


def test_exact_profile_launcher_fails_closed_without_reading_or_searching() -> None:
    ignored_calls = 0
    runner_calls = 0

    def ignored(path: Path) -> bool:
        del path
        nonlocal ignored_calls
        ignored_calls += 1
        return True

    def runner(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        del command
        nonlocal runner_calls
        runner_calls += 1
        return subprocess.CompletedProcess([], 0, "FEISHU_PREFLIGHT_PASSED\n", "")

    result = launch_live_verifier(
        "preflight",
        profile_exists=lambda path: False,
        profile_is_ignored=ignored,
        runner=runner,
    )
    assert result.status_code == "FEISHU_PROFILE_NOT_PROVISIONED"
    assert ignored_calls == 0
    assert runner_calls == 0


def test_inner_launcher_strips_ambient_profile_and_application_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ambient = {
        "Path": "synthetic-safe-path",
        "SystemRoot": "synthetic-system-root",
        "TEMP": "synthetic-temp",
        "APP_ENV": "ambient-sentinel",
        "Feishu_App_Secret": "ambient-sentinel",
        "FEISHU_LIVE_MODE": "ambient-sentinel",
        "DB_URL": "ambient-sentinel",
        "db_migration_url": "ambient-sentinel",
        "DATABASE_URL": "ambient-sentinel",
        "PGHOST": "ambient-sentinel",
        "TEST_DATABASE_URL": "ambient-sentinel",
        "PROFILE_PATH": "ambient-sentinel",
        "UV_ENV_FILE": "ambient-sentinel",
        "Uv_No_Env_File": "ambient-sentinel",
        "PYTHONPATH": "ambient-sentinel",
        "DIFY_API_KEY": "ambient-sentinel",
    }
    sanitized = sanitize_live_subprocess_environment(ambient)
    assert sanitized == {
        "Path": "synthetic-safe-path",
        "SystemRoot": "synthetic-system-root",
        "TEMP": "synthetic-temp",
    }

    captured: dict[str, str] = {}

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        del args
        environment = cast(Mapping[str, str], kwargs["env"])
        captured.update(environment)
        return subprocess.CompletedProcess([], 0, "FEISHU_PREFLIGHT_PASSED\n", "")

    monkeypatch.setattr("apps.feishu_worker.live_launcher.subprocess.run", fake_run)
    completed = run_inner_verifier(("synthetic-uv",), environ=ambient)
    assert completed.returncode == 0
    assert captured == sanitized
    assert "ambient-sentinel" not in captured.values()


def test_exact_profile_launcher_passes_only_fixed_uv_env_file_and_status() -> None:
    captured: list[str] = []

    def runner(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        captured.extend(command)
        return subprocess.CompletedProcess([], 3, "FEISHU_CONNECTION_INCONCLUSIVE\n", "")

    result = launch_live_verifier(
        "connection-smoke",
        profile_exists=lambda path: path.name == ".env.task011a.local",
        profile_is_ignored=lambda path: path.name == ".env.task011a.local",
        runner=runner,
    )
    assert result.exit_code == 3
    assert result.status_code == "FEISHU_CONNECTION_INCONCLUSIVE"
    assert captured == [
        "uv",
        "run",
        "--no-sync",
        "--env-file",
        ".env.task011a.local",
        "python",
        "scripts/verify_feishu_live.py",
        "connection-smoke",
    ]

    unsafe = launch_live_verifier(
        "preflight",
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: True,
        runner=lambda command: subprocess.CompletedProcess(
            command,
            1,
            "raw identifier ou_forbidden\n",
            "raw error",
        ),
    )
    assert unsafe.status_code == "FEISHU_LIVE_OPERATION_FAILED"

    wrong_mode_status = launch_live_verifier(
        "connection-smoke",
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: True,
        runner=lambda command: subprocess.CompletedProcess(
            command,
            0,
            "FEISHU_PROVISIONED\n",
            "",
        ),
    )
    assert wrong_mode_status.status_code == "FEISHU_LIVE_OPERATION_FAILED"

    process_error = launch_live_verifier(
        "preflight",
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: True,
        runner=lambda command: (_ for _ in ()).throw(
            OSError("synthetic personal path must not escape")
        ),
    )
    assert process_error.status_code == "FEISHU_LIVE_OPERATION_FAILED"

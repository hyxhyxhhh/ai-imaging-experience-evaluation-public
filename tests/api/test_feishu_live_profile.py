"""Offline regressions for TASK-011A local live profile transitions."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from apps.feishu_worker import live_profile
from apps.feishu_worker.live_e2e import (
    DEMO_LIVE_WINDOW_SECONDS,
    MESSAGE_E2E_DEMO_READY,
    MESSAGE_E2E_DEMO_REPLAYED,
    MESSAGE_E2E_READY,
    MESSAGE_E2E_REPLAYED,
    MESSAGE_E2E_ROLLBACK_READY,
    MESSAGE_E2E_ROLLBACK_REPLAYED,
    PREPARE_MESSAGE_E2E_DEMO_COMMAND,
    LiveE2EPrivateStore,
)
from apps.feishu_worker.live_launcher import run_inner_verifier
from apps.feishu_worker.live_profile import (
    PREPARE_CONNECTION_SMOKE_COMMAND,
    PREPARE_PREFLIGHT_COMMAND,
    PROFILE_CONNECTION_SMOKE_FAILED,
    PROFILE_CONNECTION_SMOKE_READY,
    PROFILE_CONNECTION_SMOKE_REPLAYED,
    PROFILE_PREFLIGHT_FAILED,
    PROFILE_PREFLIGHT_READY,
    PROFILE_PREFLIGHT_REPLAYED,
    FeishuLiveProfilePaths,
    FeishuLiveProfileTransitionError,
    LiveProfileLaunchResult,
    launch_live_profile_transition,
    prepare_connection_smoke_profile,
    prepare_message_e2e_demo_profile,
    prepare_message_e2e_profile,
    prepare_preflight_profile,
    rollback_message_e2e_profile,
)
from apps.feishu_worker.live_verify import FeishuLiveSettings
from apps.feishu_worker.onboarding_state import (
    AclAdapter,
    AclEntry,
    AclPrincipal,
    AclSnapshot,
    AtomicProfileUpdater,
    FeishuOnboardingLocalError,
    LockLease,
    OnboardingLocalPaths,
    OnboardingPrivateStore,
)
from imaging_domain.feishu_live import (
    FEISHU_MIGRATION_HEAD,
    FEISHU_PREFLIGHT_GRANT_CHECK_COUNT,
    FeishuLiveEvidence,
    FeishuLiveEvidenceCounts,
    FeishuLiveEvidenceHashes,
    FeishuLiveMode,
    FeishuLiveOutcome,
    FeishuLiveStatusCode,
    FeishuProvisioningTarget,
)
from imaging_domain.feishu_onboarding import (
    FeishuChallengeKind,
    FeishuDiscoveryObservation,
    FeishuOnboardingEvidence,
    FeishuOnboardingMode,
    FeishuOnboardingSession,
    FeishuOnboardingState,
    FeishuOnboardingStatusCode,
    FeishuOnboardingTransition,
    onboarding_evidence,
    prepare_onboarding_session,
)
from scripts import run_feishu_live_profile as cli

MIGRATION_URL = (
    "postgresql+psycopg://synthetic_owner:synthetic_password@127.0.0.1/"
    "imaging_business_test?sslmode=require"
)
RUNTIME_URL = (
    "postgresql+psycopg://synthetic_runtime:synthetic_password@127.0.0.1/"
    "imaging_business_test?sslmode=require"
)
NOW = datetime(2026, 8, 12, 8, 0, tzinfo=UTC)


class _Ignored:
    def is_ignored(self, path: Path) -> bool:
        del path
        return True


class _StaticStore:
    def __init__(
        self,
        session: FeishuOnboardingSession,
        evidence: FeishuOnboardingEvidence,
    ) -> None:
        self._session = session
        self._evidence = evidence

    def read_current(
        self,
    ) -> tuple[FeishuOnboardingSession, FeishuOnboardingEvidence]:
        return self._session, self._evidence


class _Lease(LockLease):
    def __init__(self, acl: _Acl, path: Path) -> None:
        self._acl = acl
        self._path = path

    def release(self) -> None:
        with self._acl.guard:
            self._acl.active_locks.discard(self._path)
            self._path.unlink(missing_ok=True)


class _Acl(AclAdapter):
    def __init__(self) -> None:
        self.snapshot = AclSnapshot(
            owner_is_current_user=True,
            entries=(
                AclEntry(AclPrincipal.CURRENT_USER, True, True, True),
                AclEntry(AclPrincipal.SYSTEM, True, True, True),
                AclEntry(AclPrincipal.ADMINISTRATORS, True, True, True),
            ),
        )
        self.active_locks: set[Path] = set()
        self.guard = threading.Lock()
        self.created: list[Path] = []

    def secure_create_directory(self, path: Path) -> None:
        os.mkdir(path, mode=0o700)

    def secure_create_exclusive(self, path: Path, payload: bytes) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self.created.append(path)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def secure_acquire_lock(self, path: Path, payload: bytes) -> LockLease:
        with self.guard:
            self.secure_create_exclusive(path, payload)
            self.active_locks.add(path)
        return _Lease(self, path)

    def reclaim_stale_lock(self, path: Path) -> bool:
        with self.guard:
            if path in self.active_locks:
                return False
            path.unlink(missing_ok=True)
            return True

    def harden_existing(self, path: Path) -> None:
        del path

    def inspect(self, path: Path) -> AclSnapshot:
        del path
        return self.snapshot


def _environment(
    *,
    mode: str = "provision",
    worker_enabled: bool = False,
) -> dict[str, str]:
    return {
        "APP_ENV": "feishu_worker",
        "DB_MIGRATION_URL": MIGRATION_URL,
        "DB_POOL_MAX": "5",
        "DB_RUNTIME_ROLE": "imaging_app_synthetic",
        "DB_SSL_MODE": "require",
        "DB_STATEMENT_TIMEOUT_MS": "5000",
        "DB_URL": RUNTIME_URL,
        "FEISHU_APP_ID": "cli_synthetic_app",
        "FEISHU_APP_SECRET": "synthetic-secret-preserve-bytewise",
        "FEISHU_BOT_OPEN_ID": "ou_synthetic_bot",
        "FEISHU_GROUP_CHAT_ID": "oc_synthetic_group",
        "FEISHU_INTERNAL_PERMISSION_SCOPE_ID": (
            "71000000-0000-4000-8000-000000000003"
        ),
        "FEISHU_INTERNAL_TENANT_ID": "71000000-0000-4000-8000-000000000001",
        "FEISHU_INTERNAL_USER_ID": "71000000-0000-4000-8000-000000000002",
        "FEISHU_LIVE_MODE": mode,
        "FEISHU_LIVE_PROFILE": ".env.task011a.local",
        "FEISHU_LIVE_VERIFY_ENABLED": "true",
        "FEISHU_ONBOARDING_ENABLED": "true",
        "FEISHU_OUTBOUND_ENABLED": "false",
        "FEISHU_PROVISION_FETCH_BOT_INFO": "false",
        "FEISHU_TENANT_KEY": "tenant_synthetic",
        "FEISHU_TENANT_S1_PUBLIC_ENABLED": "true",
        "FEISHU_USER_OPEN_ID": "ou_synthetic_user",
        "FEISHU_WORKER_ENABLED": "true" if worker_enabled else "false",
        "FEISHU_DIRECT_CHALLENGE_NONCE": "c" * 32,
        "FEISHU_GROUP_CHALLENGE_NONCE": "d" * 32,
        "FEISHU_CHALLENGE_ISSUED_AT": "2026-08-12T07:00:00Z",
        "FEISHU_CHALLENGE_WINDOW_SECONDS": "300",
    }


def _profile(environment: Mapping[str, str]) -> bytes:
    ordered = (
        "APP_ENV",
        "FEISHU_APP_ID",
        "FEISHU_LIVE_VERIFY_ENABLED",
        "FEISHU_LIVE_PROFILE",
        "FEISHU_LIVE_MODE",
        "FEISHU_ONBOARDING_ENABLED",
        "FEISHU_WORKER_ENABLED",
        "FEISHU_OUTBOUND_ENABLED",
        "FEISHU_DIRECT_CHALLENGE_NONCE",
        "FEISHU_GROUP_CHALLENGE_NONCE",
        "FEISHU_CHALLENGE_ISSUED_AT",
        "FEISHU_CHALLENGE_WINDOW_SECONDS",
        "FEISHU_PROVISION_FETCH_BOT_INFO",
        "FEISHU_TENANT_S1_PUBLIC_ENABLED",
        "FEISHU_TENANT_KEY",
        "FEISHU_USER_OPEN_ID",
        "FEISHU_BOT_OPEN_ID",
        "FEISHU_GROUP_CHAT_ID",
        "FEISHU_INTERNAL_TENANT_ID",
        "FEISHU_INTERNAL_USER_ID",
        "FEISHU_INTERNAL_PERMISSION_SCOPE_ID",
        "DB_MIGRATION_URL",
        "DB_URL",
        "DB_RUNTIME_ROLE",
        "DB_SSL_MODE",
        "DB_POOL_MAX",
        "DB_STATEMENT_TIMEOUT_MS",
    )
    lines = ["# synthetic profile comment\r\n"]
    for key in ordered:
        lines.append(f"{key}={environment[key]}\r\n")
        if key == "FEISHU_APP_ID":
            lines.append(f"FEISHU_APP_SECRET={environment['FEISHU_APP_SECRET']}\r\n")
    lines.append("UNMANAGED_SYNTHETIC=preserve-this-line\r\n")
    return "".join(lines).encode("utf-8")


def _target(environment: Mapping[str, str]) -> FeishuProvisioningTarget:
    source = dict(environment)
    source["FEISHU_LIVE_MODE"] = "provision"
    source["FEISHU_WORKER_ENABLED"] = "false"
    source["FEISHU_OUTBOUND_ENABLED"] = "false"
    settings = FeishuLiveSettings.from_environment(
        FeishuLiveMode.PROVISION,
        source,
    )
    _, inputs = settings.require_enabled()
    return inputs.resolve()


def _evidence(
    environment: Mapping[str, str],
    *,
    status: FeishuLiveStatusCode = FeishuLiveStatusCode.PROVISION_REPLAYED,
    created: int = 0,
    reused: int = 3,
) -> FeishuLiveEvidence:
    target = _target(environment)
    return FeishuLiveEvidence(
        mode=FeishuLiveMode.PROVISION,
        outcome=FeishuLiveOutcome.PASSED,
        status_code=status,
        counts=FeishuLiveEvidenceCounts(
            expected_mappings=target.expected_mapping_count,
            created_mappings=created,
            reused_mappings=reused,
        ),
        hashes=FeishuLiveEvidenceHashes(target_sha256=target.target_sha256),
    )


def _write_evidence(
    paths: FeishuLiveProfilePaths,
    evidence: FeishuLiveEvidence,
) -> None:
    paths.provision_evidence.parent.mkdir(parents=True, exist_ok=True)
    paths.provision_evidence.write_text(
        evidence.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )


def _preflight_evidence(
    environment: Mapping[str, str],
) -> FeishuLiveEvidence:
    target = _target(environment)
    return FeishuLiveEvidence(
        mode=FeishuLiveMode.PREFLIGHT,
        outcome=FeishuLiveOutcome.PASSED,
        status_code=FeishuLiveStatusCode.PREFLIGHT_PASSED,
        revision=FEISHU_MIGRATION_HEAD,
        counts=FeishuLiveEvidenceCounts(
            expected_mappings=target.expected_mapping_count,
            active_mappings=target.expected_mapping_count,
            grant_checks=FEISHU_PREFLIGHT_GRANT_CHECK_COUNT,
            valid_grants=FEISHU_PREFLIGHT_GRANT_CHECK_COUNT,
        ),
        hashes=FeishuLiveEvidenceHashes(target_sha256=target.target_sha256),
    )


def _write_preflight_evidence(
    paths: FeishuLiveProfilePaths,
    evidence: FeishuLiveEvidence,
) -> None:
    paths.preflight_evidence.parent.mkdir(parents=True, exist_ok=True)
    paths.preflight_evidence.write_text(
        evidence.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )


def _connection_evidence(environment: Mapping[str, str]) -> FeishuLiveEvidence:
    target = _target(environment)
    return FeishuLiveEvidence(
        mode=FeishuLiveMode.CONNECTION_SMOKE,
        outcome=FeishuLiveOutcome.INCONCLUSIVE,
        status_code=FeishuLiveStatusCode.CONNECTION_INCONCLUSIVE,
        revision=FEISHU_MIGRATION_HEAD,
        counts=FeishuLiveEvidenceCounts(
            expected_mappings=target.expected_mapping_count,
            active_mappings=target.expected_mapping_count,
            grant_checks=FEISHU_PREFLIGHT_GRANT_CHECK_COUNT,
            valid_grants=FEISHU_PREFLIGHT_GRANT_CHECK_COUNT,
        ),
        hashes=FeishuLiveEvidenceHashes(target_sha256=target.target_sha256),
    )


def _write_connection_evidence(
    paths: FeishuLiveProfilePaths,
    evidence: FeishuLiveEvidence,
) -> None:
    paths.connection_smoke_evidence.parent.mkdir(parents=True, exist_ok=True)
    paths.connection_smoke_evidence.write_text(
        evidence.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )


def _observation(kind: FeishuChallengeKind) -> FeishuDiscoveryObservation:
    direct = kind is FeishuChallengeKind.DIRECT
    return FeishuDiscoveryObservation(
        kind=kind,
        event_id_sha256=("2" if direct else "3") * 64,
        message_id_sha256=("4" if direct else "5") * 64,
        app_id="cli_synthetic_app",
        header_tenant_key="tenant_synthetic",
        sender_tenant_key="tenant_synthetic",
        sender_open_id="ou_synthetic_user",
        chat_type="p2p" if direct else "group",
        group_chat_id=None if direct else "oc_synthetic_group",
        bot_mention_open_ids=() if direct else ("ou_synthetic_bot",),
        challenge_text=(
            f"TASK011A-DISCOVERY-DIRECT:{'a' * 32}"
            if direct
            else f"TASK011A-DISCOVERY-GROUP:{'b' * 32}"
        ),
        observed_at=NOW + timedelta(seconds=5),
    )


def _finalized_store(
    paths: OnboardingLocalPaths,
    acl: _Acl,
) -> OnboardingPrivateStore:
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )
    prepared = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    store.write_prepared(
        prepared.session,
        onboarding_evidence(
            prepared,
            mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
        ),
    )
    store.capture_observation(
        _observation(FeishuChallengeKind.DIRECT),
        now=NOW + timedelta(seconds=5),
    )
    store.capture_observation(
        _observation(FeishuChallengeKind.GROUP),
        now=NOW + timedelta(seconds=10),
    )
    finalized = store.finalize_captured(
        profile_commit=lambda session: hashlib.sha256(paths.profile.read_bytes()).hexdigest(),
        now=NOW + timedelta(seconds=15),
    )
    assert finalized.status_code is FeishuOnboardingStatusCode.FINALIZED
    return store


def _state(
    tmp_path: Path,
    *,
    mode: str = "provision",
    environment_overrides: Mapping[str, str] | None = None,
    replace: Callable[[Path, Path], None] = os.replace,
) -> tuple[
    dict[str, str],
    OnboardingLocalPaths,
    FeishuLiveProfilePaths,
    _Acl,
    AtomicProfileUpdater,
    OnboardingPrivateStore,
]:
    environment = _environment(mode=mode)
    environment.update(environment_overrides or {})
    local_paths = OnboardingLocalPaths.for_test(tmp_path)
    local_paths.profile.write_bytes(_profile(environment))
    live_paths = FeishuLiveProfilePaths.for_test(tmp_path)
    _write_evidence(live_paths, _evidence(environment))
    acl = _Acl()
    updater = AtomicProfileUpdater(
        paths=local_paths,
        acl=acl,
        ignore_checker=_Ignored(),
        replace=replace,
    )
    store = _finalized_store(local_paths, acl)
    return environment, local_paths, live_paths, acl, updater, store


def _run_transition(
    environment: Mapping[str, str],
    updater: AtomicProfileUpdater,
    store: OnboardingPrivateStore | _StaticStore,
    paths: FeishuLiveProfilePaths,
) -> str:
    return prepare_preflight_profile(
        environ=environment,
        profile_updater=updater,
        onboarding_store=store,
        paths=paths,
        evidence_is_ignored=lambda path: path == paths.provision_evidence,
    )


def _connection_state(
    tmp_path: Path,
    *,
    replace: Callable[[Path, Path], None] = os.replace,
) -> tuple[
    dict[str, str],
    OnboardingLocalPaths,
    FeishuLiveProfilePaths,
    _Acl,
    AtomicProfileUpdater,
    OnboardingPrivateStore,
]:
    environment, local_paths, live_paths, acl, updater, store = _state(
        tmp_path,
        replace=replace,
    )
    assert _run_transition(environment, updater, store, live_paths) == (
        PROFILE_PREFLIGHT_READY
    )
    preflight_environment = _environment(mode="preflight")
    _write_preflight_evidence(
        live_paths,
        _preflight_evidence(preflight_environment),
    )
    return (
        preflight_environment,
        local_paths,
        live_paths,
        acl,
        updater,
        store,
    )


def _run_connection_transition(
    environment: Mapping[str, str],
    updater: AtomicProfileUpdater,
    store: OnboardingPrivateStore | _StaticStore,
    paths: FeishuLiveProfilePaths,
) -> str:
    return prepare_connection_smoke_profile(
        environ=environment,
        profile_updater=updater,
        onboarding_store=store,
        paths=paths,
        evidence_is_ignored=lambda path: path == paths.preflight_evidence,
    )


def _completed_runner(
    result: subprocess.CompletedProcess[str],
) -> Callable[[Sequence[str]], subprocess.CompletedProcess[str]]:
    def runner(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        del command
        return result

    return runner


def test_message_e2e_prepare_commits_private_generation_and_exact_replays(
    tmp_path: Path,
) -> None:
    environment, local_paths, live_paths, acl, updater, store = _connection_state(
        tmp_path
    )
    assert (
        _run_connection_transition(environment, updater, store, live_paths)
        == PROFILE_CONNECTION_SMOKE_READY
    )
    connection_environment = _environment(
        mode="connection-smoke",
        worker_enabled=True,
    )
    _write_connection_evidence(
        live_paths,
        _connection_evidence(connection_environment),
    )
    tokens = iter(("e" * 64, "f" * 64, "1" * 64))
    private_store = LiveE2EPrivateStore(
        paths=local_paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )

    status = prepare_message_e2e_profile(
        environ=connection_environment,
        profile_updater=updater,
        onboarding_store=store,
        live_store=private_store,
        paths=live_paths,
        evidence_is_ignored=lambda path: path == live_paths.connection_smoke_evidence,
        now_factory=lambda: NOW + timedelta(seconds=20),
        token_hex=lambda size: next(tokens),
    )
    assert status == MESSAGE_E2E_READY
    profile = local_paths.profile.read_bytes()
    assert b"FEISHU_LIVE_MODE=message-evidence\r\n" in profile
    assert b"FEISHU_WORKER_ENABLED=true\r\n" in profile
    assert b"FEISHU_OUTBOUND_ENABLED=true\r\n" in profile
    assert b"FEISHU_CHALLENGE_WINDOW_SECONDS=300\r\n" in profile
    assert b"FEISHU_APP_SECRET=synthetic-secret-preserve-bytewise\r\n" in profile
    challenge = local_paths.live_challenge.read_text(encoding="utf-8")
    assert "GROUP_REQUIRES_EXPLICIT_BOT_MENTION=true" in challenge
    assert "synthetic-secret" not in challenge

    replay_environment = dict(connection_environment)
    replay_environment.update(
        {
            "FEISHU_LIVE_MODE": "message-evidence",
            "FEISHU_OUTBOUND_ENABLED": "true",
            "FEISHU_DIRECT_CHALLENGE_NONCE": "e" * 64,
            "FEISHU_GROUP_CHALLENGE_NONCE": "f" * 64,
            "FEISHU_CHALLENGE_ISSUED_AT": "2026-08-12T08:00:20Z",
        }
    )
    before = local_paths.live_challenge.read_bytes()
    assert (
        prepare_message_e2e_profile(
            environ=replay_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=private_store,
            paths=live_paths,
            evidence_is_ignored=lambda path: (
                path == live_paths.connection_smoke_evidence
            ),
            now_factory=lambda: NOW + timedelta(seconds=30),
            token_hex=lambda size: (_ for _ in ()).throw(
                AssertionError("exact replay must not draw randomness")
            ),
        )
        == MESSAGE_E2E_REPLAYED
    )
    assert local_paths.live_challenge.read_bytes() == before


def test_demo_prepare_is_fixed_900_replays_and_rolls_back_exact_300_predecessor(
    tmp_path: Path,
) -> None:
    environment, local_paths, live_paths, acl, updater, store = _connection_state(
        tmp_path
    )
    assert (
        _run_connection_transition(environment, updater, store, live_paths)
        == PROFILE_CONNECTION_SMOKE_READY
    )
    connection_environment = _environment(
        mode="connection-smoke",
        worker_enabled=True,
    )
    _write_connection_evidence(
        live_paths,
        _connection_evidence(connection_environment),
    )
    predecessor = local_paths.profile.read_bytes()
    tokens = iter(("e" * 64, "f" * 64, "1" * 64))
    private_store = LiveE2EPrivateStore(
        paths=local_paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )

    assert (
        prepare_message_e2e_demo_profile(
            environ=connection_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=private_store,
            paths=live_paths,
            evidence_is_ignored=lambda path: (
                path == live_paths.connection_smoke_evidence
            ),
            now_factory=lambda: NOW + timedelta(seconds=20),
            token_hex=lambda size: next(tokens),
        )
        == MESSAGE_E2E_DEMO_READY
    )
    assert (
        f"FEISHU_CHALLENGE_WINDOW_SECONDS={DEMO_LIVE_WINDOW_SECONDS}\r\n".encode()
        in local_paths.profile.read_bytes()
    )
    session = private_store.read_committed(now=NOW + timedelta(seconds=21))
    assert int((session.expires_at - session.issued_at).total_seconds()) == 900
    assert session.previous_window_seconds == "300"
    assert session.predecessor_profile_sha256 == (
        store.read_current()[0].profile_sha256
    )

    message_environment = {
        **connection_environment,
        "FEISHU_LIVE_MODE": "message-evidence",
        "FEISHU_OUTBOUND_ENABLED": "true",
        "FEISHU_DIRECT_CHALLENGE_NONCE": "e" * 64,
        "FEISHU_GROUP_CHALLENGE_NONCE": "f" * 64,
        "FEISHU_CHALLENGE_ISSUED_AT": "2026-08-12T08:00:20Z",
        "FEISHU_CHALLENGE_WINDOW_SECONDS": "900",
    }
    challenge = local_paths.live_challenge.read_bytes()
    assert (
        prepare_message_e2e_demo_profile(
            environ=message_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=private_store,
            paths=live_paths,
            evidence_is_ignored=lambda path: (
                path == live_paths.connection_smoke_evidence
            ),
            now_factory=lambda: NOW + timedelta(seconds=30),
            token_hex=lambda size: (_ for _ in ()).throw(
                AssertionError("demo replay must not draw randomness")
            ),
        )
        == MESSAGE_E2E_DEMO_REPLAYED
    )
    assert local_paths.live_challenge.read_bytes() == challenge
    with pytest.raises(FeishuLiveProfileTransitionError):
        prepare_message_e2e_profile(
            environ=message_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=private_store,
            paths=live_paths,
            evidence_is_ignored=lambda path: (
                path == live_paths.connection_smoke_evidence
            ),
        )

    assert (
        rollback_message_e2e_profile(
            environ=message_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=private_store,
        )
        == MESSAGE_E2E_ROLLBACK_READY
    )
    assert local_paths.profile.read_bytes() == predecessor


def test_demo_prepare_outer_uses_only_the_fixed_command() -> None:
    calls: list[Sequence[str]] = []

    def runner(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(
            command,
            0,
            MESSAGE_E2E_DEMO_READY + "\n",
            "",
        )

    result = launch_live_profile_transition(
        PREPARE_MESSAGE_E2E_DEMO_COMMAND,
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: True,
        runner=runner,
    )
    assert result == LiveProfileLaunchResult(0, MESSAGE_E2E_DEMO_READY)
    assert calls[0][-2:] == (
        "--inner",
        PREPARE_MESSAGE_E2E_DEMO_COMMAND,
    )


def test_message_e2e_rollback_recovers_profile_first_and_allows_fresh_generation(
    tmp_path: Path,
) -> None:
    environment, local_paths, live_paths, acl, updater, store = _connection_state(
        tmp_path
    )
    assert (
        _run_connection_transition(environment, updater, store, live_paths)
        == PROFILE_CONNECTION_SMOKE_READY
    )
    connection_environment = _environment(
        mode="connection-smoke",
        worker_enabled=True,
    )
    _write_connection_evidence(
        live_paths,
        _connection_evidence(connection_environment),
    )
    first_tokens = iter(("e" * 64, "f" * 64, "1" * 64))
    initial_store = LiveE2EPrivateStore(
        paths=local_paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )
    assert (
        prepare_message_e2e_profile(
            environ=connection_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=initial_store,
            paths=live_paths,
            evidence_is_ignored=lambda path: (
                path == live_paths.connection_smoke_evidence
            ),
            now_factory=lambda: NOW + timedelta(seconds=20),
            token_hex=lambda size: next(first_tokens),
        )
        == MESSAGE_E2E_READY
    )
    message_environment = {
        **connection_environment,
        "FEISHU_LIVE_MODE": "message-evidence",
        "FEISHU_OUTBOUND_ENABLED": "true",
        "FEISHU_DIRECT_CHALLENGE_NONCE": "e" * 64,
        "FEISHU_GROUP_CHALLENGE_NONCE": "f" * 64,
        "FEISHU_CHALLENGE_ISSUED_AT": "2026-08-12T08:00:20Z",
    }
    failed = False

    def fail_after_profile(path: Path) -> None:
        nonlocal failed
        if path == local_paths.live_challenge and not failed:
            failed = True
            raise OSError("synthetic")
        path.unlink(missing_ok=True)

    interrupted_store = LiveE2EPrivateStore(
        paths=local_paths,
        acl=acl,
        ignore_checker=_Ignored(),
        remove=fail_after_profile,
    )
    with pytest.raises(FeishuLiveProfileTransitionError):
        rollback_message_e2e_profile(
            environ=message_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=interrupted_store,
        )
    assert b"FEISHU_OUTBOUND_ENABLED=false\r\n" in local_paths.profile.read_bytes()
    assert local_paths.live_recovery.exists()

    recovery_store = LiveE2EPrivateStore(
        paths=local_paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )
    assert (
        rollback_message_e2e_profile(
            environ=connection_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=recovery_store,
        )
        == MESSAGE_E2E_ROLLBACK_READY
    )
    assert not local_paths.live_session.exists()
    assert not local_paths.live_challenge.exists()
    assert (
        rollback_message_e2e_profile(
            environ=connection_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=recovery_store,
        )
        == MESSAGE_E2E_ROLLBACK_REPLAYED
    )

    fresh_tokens = iter(("7" * 64, "8" * 64, "9" * 64))
    assert (
        prepare_message_e2e_profile(
            environ=connection_environment,
            profile_updater=updater,
            onboarding_store=store,
            live_store=recovery_store,
            paths=live_paths,
            evidence_is_ignored=lambda path: (
                path == live_paths.connection_smoke_evidence
            ),
            now_factory=lambda: NOW + timedelta(seconds=40),
            token_hex=lambda size: next(fresh_tokens),
        )
        == MESSAGE_E2E_READY
    )
    assert b"7" * 64 in local_paths.live_challenge.read_bytes()


def test_transition_preserves_profile_bytewise_and_exact_replay_does_not_write(
    tmp_path: Path,
) -> None:
    environment, local_paths, live_paths, acl, updater, store = _state(tmp_path)
    original = local_paths.profile.read_bytes()

    assert (
        _run_transition(environment, updater, store, live_paths)
        == PROFILE_PREFLIGHT_READY
    )
    updated = local_paths.profile.read_bytes()
    assert updated == original.replace(
        b"FEISHU_LIVE_MODE=provision\r\n",
        b"FEISHU_LIVE_MODE=preflight\r\n",
    )
    for preserved in (
        b"# synthetic profile comment\r\n",
        b"FEISHU_APP_SECRET=synthetic-secret-preserve-bytewise\r\n",
        b"DB_URL=" + RUNTIME_URL.encode("ascii") + b"\r\n",
        b"UNMANAGED_SYNTHETIC=preserve-this-line\r\n",
    ):
        assert preserved in updated

    writes_before = acl.created.count(local_paths.profile_temporary)
    replay_environment = _environment(mode="preflight")
    assert (
        _run_transition(replay_environment, updater, store, live_paths)
        == PROFILE_PREFLIGHT_REPLAYED
    )
    assert local_paths.profile.read_bytes() == updated
    assert acl.created.count(local_paths.profile_temporary) == writes_before


@pytest.mark.parametrize(
    ("status", "created", "reused"),
    [
        (FeishuLiveStatusCode.PROVISIONED, 3, 0),
        (FeishuLiveStatusCode.PROVISION_REPLAYED, 0, 3),
    ],
)
def test_transition_accepts_both_exact_provision_success_statuses(
    tmp_path: Path,
    status: FeishuLiveStatusCode,
    created: int,
    reused: int,
) -> None:
    environment, _, live_paths, _, updater, store = _state(tmp_path)
    _write_evidence(
        live_paths,
        _evidence(
            environment,
            status=status,
            created=created,
            reused=reused,
        ),
    )
    assert (
        _run_transition(environment, updater, store, live_paths)
        == PROFILE_PREFLIGHT_READY
    )


def test_profile_first_crash_uses_existing_recovery_then_replays(
    tmp_path: Path,
) -> None:
    _, local_paths, live_paths, acl, _, store = _state(tmp_path)
    original = local_paths.profile.read_bytes()
    replacement = original.replace(
        b"FEISHU_LIVE_MODE=provision\r\n",
        b"FEISHU_LIVE_MODE=preflight\r\n",
    )
    local_paths.profile.write_bytes(replacement)
    local_paths.private_directory.mkdir(exist_ok=True)
    local_paths.profile_recovery.write_text(
        json.dumps(
            {
                "schema_version": "task011a.profile-recovery.v1",
                "old_sha256": hashlib.sha256(original).hexdigest(),
                "new_sha256": hashlib.sha256(replacement).hexdigest(),
            }
        ),
        encoding="ascii",
    )
    assert local_paths.profile_recovery.exists()

    recovering = AtomicProfileUpdater(
        paths=local_paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )
    assert (
        _run_transition(
            _environment(mode="preflight"),
            recovering,
            store,
            live_paths,
        )
        == PROFILE_PREFLIGHT_REPLAYED
    )
    assert not local_paths.profile_recovery.exists()
    assert not local_paths.profile_temporary.exists()


def test_transition_rejects_cas_race_and_active_profile_lock(tmp_path: Path) -> None:
    environment, local_paths, live_paths, acl, updater, store = _state(tmp_path)
    snapshot = updater.snapshot_fields(("FEISHU_APP_ID", "FEISHU_LIVE_MODE"))
    local_paths.profile.write_bytes(
        local_paths.profile.read_bytes().replace(
            b"# synthetic profile comment\r\n",
            b"# synthetic concurrent change\r\n",
        )
    )
    with pytest.raises(FeishuOnboardingLocalError, match="PROFILE_CHANGED"):
        updater.prepare_live_preflight(
            expected_sha256=snapshot.sha256,
            finalized_sha256=store.read_current()[0].profile_sha256 or "",
            expected_fields={"FEISHU_APP_ID": "cli_synthetic_app"},
        )

    local_paths.profile.write_bytes(_profile(environment))
    local_paths.private_directory.mkdir(exist_ok=True)
    lease = acl.secure_acquire_lock(local_paths.profile_lock, b"")
    try:
        with pytest.raises(
            FeishuLiveProfileTransitionError,
            match=f"^{PROFILE_PREFLIGHT_FAILED}$",
        ):
            _run_transition(environment, updater, store, live_paths)
    finally:
        lease.release()


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        (
            "DB_URL",
            RUNTIME_URL.replace("synthetic_runtime", "synthetic_runtime_drift"),
        ),
        ("DB_RUNTIME_ROLE", "imaging_app_synthetic_drift"),
    ],
)
def test_transition_rejects_database_drift_with_unchanged_feishu_target_hash(
    tmp_path: Path,
    key: str,
    replacement: str,
) -> None:
    environment, local_paths, live_paths, _, updater, store = _state(tmp_path)
    original = environment[key]
    local_paths.profile.write_bytes(
        local_paths.profile.read_bytes().replace(
            f"{key}={original}\r\n".encode(),
            f"{key}={replacement}\r\n".encode(),
        )
    )
    drifted = {**environment, key: replacement}
    with pytest.raises(
        FeishuLiveProfileTransitionError,
        match=f"^{PROFILE_PREFLIGHT_FAILED}$",
    ):
        _run_transition(drifted, updater, store, live_paths)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"# synthetic profile comment\r\n", b"# synthetic drifted comment\r\n"),
        (
            b"UNMANAGED_SYNTHETIC=preserve-this-line\r\n",
            b"UNMANAGED_SYNTHETIC=drifted-line\r\n",
        ),
    ],
)
def test_transition_rejects_non_managed_profile_byte_drift(
    tmp_path: Path,
    old: bytes,
    new: bytes,
) -> None:
    environment, local_paths, live_paths, _, updater, store = _state(tmp_path)
    local_paths.profile.write_bytes(local_paths.profile.read_bytes().replace(old, new))
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_transition(environment, updater, store, live_paths)


@pytest.mark.parametrize(
    "environment_overrides",
    [
        {
            "DB_URL": (
                "postgresql+psycopg://synthetic_runtime:synthetic_password@"
                "127.0.0.2/imaging_business_test?sslmode=require"
            )
        },
        {
            "DB_MIGRATION_URL": MIGRATION_URL.split("?", 1)[0],
            "DB_URL": RUNTIME_URL.split("?", 1)[0],
            "DB_SSL_MODE": "prefer",
        },
    ],
)
def test_transition_requires_controlled_database_target_and_matching_ssl_mode(
    tmp_path: Path,
    environment_overrides: Mapping[str, str],
) -> None:
    environment, _, live_paths, _, updater, store = _state(
        tmp_path,
        environment_overrides=environment_overrides,
    )
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_transition(environment, updater, store, live_paths)


def test_transition_rejects_wrong_finalized_hash_app_state_and_evidence(
    tmp_path: Path,
) -> None:
    environment, local_paths, live_paths, _, updater, store = _state(tmp_path)
    session, evidence = store.read_current()
    wrong_hash_session = session.model_copy(update={"profile_sha256": "0" * 64})
    wrong_hash_evidence = onboarding_evidence(
        FeishuOnboardingTransition(
            session=wrong_hash_session,
            status_code=FeishuOnboardingStatusCode.FINALIZED,
        ),
        mode=FeishuOnboardingMode.ONBOARDING_FINALIZE,
    )
    wrong_app_session = session.model_copy(update={"expected_app_id": "cli_other_app"})
    captured_session = session.model_copy(
        update={
            "state": FeishuOnboardingState.CAPTURED,
            "profile_sha256": None,
        }
    )
    captured_evidence = onboarding_evidence(
        FeishuOnboardingTransition(
            session=captured_session,
            status_code=FeishuOnboardingStatusCode.DISCOVERY_CAPTURED,
        ),
        mode=FeishuOnboardingMode.DISCOVERY_CAPTURE,
    )
    drifted_evidence = evidence.model_copy(
        update={
            "hashes": evidence.hashes.model_copy(
                update={"profile_sha256": "0" * 64}
            )
        }
    )
    original = local_paths.profile.read_bytes()
    for invalid_store in (
        _StaticStore(wrong_hash_session, wrong_hash_evidence),
        _StaticStore(wrong_app_session, evidence),
        _StaticStore(captured_session, captured_evidence),
        _StaticStore(session, drifted_evidence),
    ):
        with pytest.raises(FeishuLiveProfileTransitionError):
            _run_transition(environment, updater, invalid_store, live_paths)
        assert local_paths.profile.read_bytes() == original


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("APP_ENV", "development"),
        ("FEISHU_LIVE_VERIFY_ENABLED", "false"),
        ("FEISHU_ONBOARDING_ENABLED", "false"),
        ("FEISHU_WORKER_ENABLED", "true"),
        ("FEISHU_OUTBOUND_ENABLED", "true"),
        ("FEISHU_LIVE_MODE", "connection-smoke"),
        ("DB_URL", "invalid"),
        ("DB_RUNTIME_ROLE", "invalid-role"),
    ],
)
def test_transition_rejects_invalid_profile_configuration(
    tmp_path: Path,
    key: str,
    value: str,
) -> None:
    environment = _environment()
    environment[key] = value
    local_paths = OnboardingLocalPaths.for_test(tmp_path)
    local_paths.profile.write_bytes(_profile(environment))
    live_paths = FeishuLiveProfilePaths.for_test(tmp_path)
    _write_evidence(live_paths, _evidence(_environment()))
    acl = _Acl()
    updater = AtomicProfileUpdater(
        paths=local_paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )
    store = _finalized_store(local_paths, acl)
    with pytest.raises(
        FeishuLiveProfileTransitionError,
        match=f"^{PROFILE_PREFLIGHT_FAILED}$",
    ):
        _run_transition(environment, updater, store, live_paths)


def test_transition_rejects_profile_environment_drift_before_evidence(
    tmp_path: Path,
) -> None:
    environment, _, live_paths, _, updater, store = _state(tmp_path)
    poisoned = dict(environment)
    poisoned["FEISHU_APP_ID"] = "cli_ambient_drift"
    live_paths.provision_evidence.unlink()
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_transition(poisoned, updater, store, live_paths)


@pytest.mark.parametrize(
    "mutation",
    [
        "unknown-field",
        "failed-outcome",
        "wrong-status",
        "wrong-target",
        "wrong-expected-count",
        "wrong-total-count",
        "unexpected-count",
        "unexpected-hash",
    ],
)
def test_transition_rejects_evidence_semantic_drift(
    tmp_path: Path,
    mutation: str,
) -> None:
    environment, _, live_paths, _, updater, store = _state(tmp_path)
    payload = json.loads(live_paths.provision_evidence.read_text(encoding="utf-8"))
    if mutation == "unknown-field":
        payload["raw_response"] = "synthetic-forbidden"
    elif mutation == "failed-outcome":
        payload["outcome"] = "failed"
    elif mutation == "wrong-status":
        payload["status_code"] = "FEISHU_PROVISION_FAILED"
    elif mutation == "wrong-target":
        payload["hashes"]["target_sha256"] = "0" * 64
    elif mutation == "wrong-expected-count":
        payload["counts"]["expected_mappings"] = 2
    elif mutation == "wrong-total-count":
        payload["counts"]["reused_mappings"] = 2
    elif mutation == "unexpected-count":
        payload["counts"]["disabled_mappings"] = 1
    else:
        payload["hashes"]["direct_challenge_sha256"] = "1" * 64
    live_paths.provision_evidence.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_transition(environment, updater, store, live_paths)


@pytest.mark.parametrize("unsafe", ["missing", "encoding", "oversized", "hardlink"])
def test_transition_rejects_unsafe_evidence_file(
    tmp_path: Path,
    unsafe: str,
) -> None:
    environment, _, live_paths, _, updater, store = _state(tmp_path)
    evidence = live_paths.provision_evidence
    if unsafe == "missing":
        evidence.unlink()
    elif unsafe == "encoding":
        evidence.write_bytes(b"\xff")
    elif unsafe == "oversized":
        evidence.write_bytes(b" " * (8 * 1024 + 1))
    else:
        os.link(evidence, evidence.with_suffix(".hardlink"))
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_transition(environment, updater, store, live_paths)


def test_transition_rejects_non_ignored_or_reparse_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment, _, live_paths, _, updater, store = _state(tmp_path)
    with pytest.raises(FeishuLiveProfileTransitionError):
        prepare_preflight_profile(
            environ=environment,
            profile_updater=updater,
            onboarding_store=store,
            paths=live_paths,
            evidence_is_ignored=lambda path: False,
        )

    original = live_profile._is_reparse_point
    evidence_info = live_paths.provision_evidence.lstat()
    monkeypatch.setattr(
        live_profile,
        "_is_reparse_point",
        lambda info: info == evidence_info or original(info),
    )
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_transition(environment, updater, store, live_paths)


def test_outer_accepts_only_fixed_command_profile_and_child_status() -> None:
    calls: list[Sequence[str]] = []

    def runner(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(
            command,
            0,
            PROFILE_PREFLIGHT_READY + "\n",
            "",
        )

    invalid = launch_live_profile_transition(
        "preflight",
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: True,
        runner=runner,
    )
    assert invalid == LiveProfileLaunchResult(2, PROFILE_PREFLIGHT_FAILED)
    assert not calls

    missing = launch_live_profile_transition(
        PREPARE_PREFLIGHT_COMMAND,
        profile_exists=lambda path: False,
        profile_is_ignored=lambda path: True,
        runner=runner,
    )
    assert missing == LiveProfileLaunchResult(2, PROFILE_PREFLIGHT_FAILED)
    assert not calls

    ready = launch_live_profile_transition(
        PREPARE_PREFLIGHT_COMMAND,
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: True,
        runner=runner,
    )
    assert ready == LiveProfileLaunchResult(0, PROFILE_PREFLIGHT_READY)
    assert calls == [
        (
            "uv",
            "run",
            "--no-sync",
            "--env-file",
            ".env.task011a.local",
            "python",
            "scripts/run_feishu_live_profile.py",
            "--inner",
            PREPARE_PREFLIGHT_COMMAND,
        )
    ]

    for completed in (
        subprocess.CompletedProcess([], 0, "raw target detail\n", ""),
        subprocess.CompletedProcess([], 0, PROFILE_PREFLIGHT_READY + "\n\n", ""),
        subprocess.CompletedProcess([], 0, PROFILE_PREFLIGHT_FAILED + "\n", ""),
        subprocess.CompletedProcess([], 2, PROFILE_PREFLIGHT_READY + "\n", ""),
        subprocess.CompletedProcess([], 0, PROFILE_PREFLIGHT_READY + "\n", "raw"),
    ):
        failed = launch_live_profile_transition(
            PREPARE_PREFLIGHT_COMMAND,
            profile_exists=lambda path: True,
            profile_is_ignored=lambda path: True,
            runner=_completed_runner(completed),
        )
        assert failed == LiveProfileLaunchResult(2, PROFILE_PREFLIGHT_FAILED)


def test_outer_reuses_ambient_environment_scrub(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ambient = {
        "Path": "synthetic-safe-path",
        "SystemRoot": "synthetic-system-root",
        "APP_ENV": "ambient-forbidden",
        "FEISHU_APP_SECRET": "ambient-forbidden",
        "DB_URL": "ambient-forbidden",
        "UV_ENV_FILE": "ambient-forbidden",
        "PYTHONPATH": "ambient-forbidden",
    }
    captured: dict[str, str] = {}

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        del args
        captured.update(cast(Mapping[str, str], kwargs["env"]))
        return subprocess.CompletedProcess([], 0, PROFILE_PREFLIGHT_READY + "\n", "")

    monkeypatch.setattr("apps.feishu_worker.live_launcher.subprocess.run", fake_run)
    completed = run_inner_verifier(("synthetic-command",), environ=ambient)
    assert completed.returncode == 0
    assert captured == {
        "Path": "synthetic-safe-path",
        "SystemRoot": "synthetic-system-root",
    }
    assert "ambient-forbidden" not in captured.values()


def test_cli_is_fixed_default_off_and_redacts_inner_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "apps.feishu_worker.live_profile.launch_live_profile_transition",
        lambda command: LiveProfileLaunchResult(0, PROFILE_PREFLIGHT_REPLAYED),
    )
    assert cli.main([]) == 2
    invalid = capsys.readouterr()
    assert invalid.out == PROFILE_PREFLIGHT_FAILED + "\n"
    assert invalid.err == ""

    assert cli.main([PREPARE_PREFLIGHT_COMMAND]) == 0
    outer = capsys.readouterr()
    assert outer.out == PROFILE_PREFLIGHT_REPLAYED + "\n"
    assert outer.err == ""

    monkeypatch.setattr(
        "apps.feishu_worker.live_profile.launch_live_profile_transition",
        lambda command: (_ for _ in ()).throw(
            RuntimeError("synthetic outer secret, DSN, ID and path detail")
        ),
    )
    assert cli.main([PREPARE_PREFLIGHT_COMMAND]) == 2
    outer_failure = capsys.readouterr()
    assert outer_failure.out == PROFILE_PREFLIGHT_FAILED + "\n"
    assert outer_failure.err == ""

    monkeypatch.setattr(
        "apps.feishu_worker.live_profile.prepare_preflight_profile",
        lambda: "synthetic raw target detail",
    )
    assert cli.main(["--inner", PREPARE_PREFLIGHT_COMMAND]) == 2
    unexpected = capsys.readouterr()
    assert unexpected.out == PROFILE_PREFLIGHT_FAILED + "\n"
    assert unexpected.err == ""

    monkeypatch.setattr(
        "apps.feishu_worker.live_profile.prepare_preflight_profile",
        lambda: (_ for _ in ()).throw(
            RuntimeError("synthetic secret, DSN, ID and path detail")
        ),
    )
    assert cli.main(["--inner", PREPARE_PREFLIGHT_COMMAND]) == 2
    inner = capsys.readouterr()
    assert inner.out == PROFILE_PREFLIGHT_FAILED + "\n"
    assert inner.err == ""


def test_connection_transition_is_bytewise_and_exact_replay_does_not_write(
    tmp_path: Path,
) -> None:
    environment, local_paths, live_paths, acl, updater, store = _connection_state(
        tmp_path
    )
    preflight_profile = local_paths.profile.read_bytes()

    assert _run_connection_transition(environment, updater, store, live_paths) == (
        PROFILE_CONNECTION_SMOKE_READY
    )
    updated = local_paths.profile.read_bytes()
    assert updated == preflight_profile.replace(
        b"FEISHU_LIVE_MODE=preflight\r\n",
        b"FEISHU_LIVE_MODE=connection-smoke\r\n",
    ).replace(
        b"FEISHU_WORKER_ENABLED=false\r\n",
        b"FEISHU_WORKER_ENABLED=true\r\n",
    )
    for preserved in (
        b"# synthetic profile comment\r\n",
        b"FEISHU_APP_SECRET=synthetic-secret-preserve-bytewise\r\n",
        b"DB_URL=" + RUNTIME_URL.encode("ascii") + b"\r\n",
        b"FEISHU_OUTBOUND_ENABLED=false\r\n",
        b"UNMANAGED_SYNTHETIC=preserve-this-line\r\n",
    ):
        assert preserved in updated

    writes_before = acl.created.count(local_paths.profile_temporary)
    replay = _environment(mode="connection-smoke", worker_enabled=True)
    assert _run_connection_transition(replay, updater, store, live_paths) == (
        PROFILE_CONNECTION_SMOKE_REPLAYED
    )
    assert local_paths.profile.read_bytes() == updated
    assert acl.created.count(local_paths.profile_temporary) == writes_before


def test_connection_transition_recovers_profile_first_journal_then_replays(
    tmp_path: Path,
) -> None:
    _, local_paths, live_paths, acl, _, store = _connection_state(tmp_path)
    original = local_paths.profile.read_bytes()
    replacement = original.replace(
        b"FEISHU_LIVE_MODE=preflight\r\n",
        b"FEISHU_LIVE_MODE=connection-smoke\r\n",
    ).replace(
        b"FEISHU_WORKER_ENABLED=false\r\n",
        b"FEISHU_WORKER_ENABLED=true\r\n",
    )
    local_paths.profile.write_bytes(replacement)
    local_paths.profile_recovery.write_text(
        json.dumps(
            {
                "schema_version": "task011a.profile-recovery.v1",
                "old_sha256": hashlib.sha256(original).hexdigest(),
                "new_sha256": hashlib.sha256(replacement).hexdigest(),
            }
        ),
        encoding="ascii",
    )

    recovering = AtomicProfileUpdater(
        paths=local_paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )
    replay = _environment(mode="connection-smoke", worker_enabled=True)
    assert _run_connection_transition(replay, recovering, store, live_paths) == (
        PROFILE_CONNECTION_SMOKE_REPLAYED
    )
    assert local_paths.profile.read_bytes() == replacement
    assert not local_paths.profile_recovery.exists()
    assert not local_paths.profile_temporary.exists()


@pytest.mark.parametrize(
    "mutation",
    [
        "unknown-field",
        "wrong-mode",
        "failed-outcome",
        "wrong-status",
        "wrong-revision",
        "wrong-expected",
        "wrong-active",
        "wrong-grant-checks",
        "wrong-valid-grants",
        "unexpected-count",
        "wrong-target",
        "unexpected-hash",
    ],
)
def test_connection_transition_rejects_preflight_evidence_drift(
    tmp_path: Path,
    mutation: str,
) -> None:
    environment, _, live_paths, _, updater, store = _connection_state(tmp_path)
    payload = json.loads(live_paths.preflight_evidence.read_text(encoding="utf-8"))
    if mutation == "unknown-field":
        payload["raw_response"] = "synthetic-forbidden"
    elif mutation == "wrong-mode":
        payload["mode"] = "provision"
    elif mutation == "failed-outcome":
        payload["outcome"] = "failed"
    elif mutation == "wrong-status":
        payload["status_code"] = "FEISHU_PREFLIGHT_FAILED"
    elif mutation == "wrong-revision":
        payload["revision"] = "0009_task011a_delivery_app_idx"
    elif mutation == "wrong-expected":
        payload["counts"]["expected_mappings"] = 2
    elif mutation == "wrong-active":
        payload["counts"]["active_mappings"] = 2
    elif mutation == "wrong-grant-checks":
        payload["counts"]["grant_checks"] = 41
    elif mutation == "wrong-valid-grants":
        payload["counts"]["valid_grants"] = 41
    elif mutation == "unexpected-count":
        payload["counts"]["created_mappings"] = 1
    elif mutation == "wrong-target":
        payload["hashes"]["target_sha256"] = "0" * 64
    else:
        payload["hashes"]["direct_challenge_sha256"] = "1" * 64
    live_paths.preflight_evidence.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(
        FeishuLiveProfileTransitionError,
        match=f"^{PROFILE_CONNECTION_SMOKE_FAILED}$",
    ):
        _run_connection_transition(environment, updater, store, live_paths)


@pytest.mark.parametrize("unsafe", ["missing", "encoding", "oversized", "hardlink"])
def test_connection_transition_rejects_unsafe_preflight_evidence(
    tmp_path: Path,
    unsafe: str,
) -> None:
    environment, _, live_paths, _, updater, store = _connection_state(tmp_path)
    evidence = live_paths.preflight_evidence
    if unsafe == "missing":
        evidence.unlink()
    elif unsafe == "encoding":
        evidence.write_bytes(b"\xff")
    elif unsafe == "oversized":
        evidence.write_bytes(b" " * (8 * 1024 + 1))
    else:
        os.link(evidence, evidence.with_suffix(".hardlink"))
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_connection_transition(environment, updater, store, live_paths)


def test_connection_transition_rejects_non_ignored_preflight_evidence(
    tmp_path: Path,
) -> None:
    environment, _, live_paths, _, updater, store = _connection_state(tmp_path)
    with pytest.raises(FeishuLiveProfileTransitionError):
        prepare_connection_smoke_profile(
            environ=environment,
            profile_updater=updater,
            onboarding_store=store,
            paths=live_paths,
            evidence_is_ignored=lambda path: False,
        )


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("FEISHU_LIVE_MODE", "provision"),
        ("FEISHU_WORKER_ENABLED", "true"),
        ("FEISHU_OUTBOUND_ENABLED", "true"),
        ("FEISHU_LIVE_MODE", "message-evidence"),
    ],
)
def test_connection_transition_rejects_phase_gate_drift(
    tmp_path: Path,
    key: str,
    value: str,
) -> None:
    environment, local_paths, live_paths, _, updater, store = _connection_state(
        tmp_path
    )
    drifted = {**environment, key: value}
    local_paths.profile.write_bytes(_profile(drifted))
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_connection_transition(drifted, updater, store, live_paths)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        (
            "DB_URL",
            RUNTIME_URL.replace("127.0.0.1", "127.0.0.2"),
        ),
        ("DB_RUNTIME_ROLE", "imaging_app_synthetic_drift"),
        ("DB_SSL_MODE", "prefer"),
    ],
)
def test_connection_transition_rejects_database_drift(
    tmp_path: Path,
    key: str,
    value: str,
) -> None:
    environment, local_paths, live_paths, _, updater, store = _connection_state(
        tmp_path
    )
    drifted = {**environment, key: value}
    local_paths.profile.write_bytes(_profile(drifted))
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_connection_transition(drifted, updater, store, live_paths)


def test_connection_transition_rejects_profile_and_finalized_generation_drift(
    tmp_path: Path,
) -> None:
    environment, local_paths, live_paths, _, updater, store = _connection_state(
        tmp_path
    )
    local_paths.profile.write_bytes(
        local_paths.profile.read_bytes().replace(
            b"# synthetic profile comment\r\n",
            b"# synthetic drifted comment\r\n",
        )
    )
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_connection_transition(environment, updater, store, live_paths)

    local_paths.profile.write_bytes(_profile(environment))
    session, _ = store.read_current()
    wrong_session = session.model_copy(update={"profile_sha256": "0" * 64})
    wrong_evidence = onboarding_evidence(
        FeishuOnboardingTransition(
            session=wrong_session,
            status_code=FeishuOnboardingStatusCode.FINALIZED,
        ),
        mode=FeishuOnboardingMode.ONBOARDING_FINALIZE,
    )
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_connection_transition(
            environment,
            updater,
            _StaticStore(wrong_session, wrong_evidence),
            live_paths,
        )


def test_connection_transition_rejects_optional_worker_profile_byte_drift(
    tmp_path: Path,
) -> None:
    environment, local_paths, live_paths, _, updater, store = _connection_state(
        tmp_path
    )
    local_paths.profile.write_bytes(
        local_paths.profile.read_bytes().replace(
            b"FEISHU_WORKER_ENABLED=false\r\n",
            b"FEISHU_WORKER_ENABLED=false\r\nFEISHU_POLL_INTERVAL_SECONDS=0.75\r\n",
        )
    )
    drifted = {**environment, "FEISHU_POLL_INTERVAL_SECONDS": "0.75"}
    with pytest.raises(FeishuLiveProfileTransitionError):
        _run_connection_transition(drifted, updater, store, live_paths)


def test_connection_transition_rejects_cas_race_and_active_lock(
    tmp_path: Path,
) -> None:
    environment, local_paths, live_paths, acl, updater, store = _connection_state(
        tmp_path
    )
    snapshot = updater.snapshot_fields(("FEISHU_APP_ID", "FEISHU_LIVE_MODE"))
    local_paths.profile.write_bytes(
        local_paths.profile.read_bytes().replace(
            b"# synthetic profile comment\r\n",
            b"# synthetic concurrent change\r\n",
        )
    )
    with pytest.raises(FeishuOnboardingLocalError, match="PROFILE_CHANGED"):
        updater.prepare_live_connection_smoke(
            expected_sha256=snapshot.sha256,
            finalized_sha256=store.read_current()[0].profile_sha256 or "",
            expected_fields={
                "FEISHU_APP_ID": "cli_synthetic_app",
                "FEISHU_OUTBOUND_ENABLED": "false",
            },
        )

    local_paths.profile.write_bytes(_profile(environment))
    lease = acl.secure_acquire_lock(local_paths.profile_lock, b"")
    try:
        with pytest.raises(FeishuLiveProfileTransitionError):
            _run_connection_transition(environment, updater, store, live_paths)
    finally:
        lease.release()


def test_connection_outer_accepts_only_fixed_command_and_status() -> None:
    calls: list[Sequence[str]] = []

    def runner(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(
            command,
            0,
            PROFILE_CONNECTION_SMOKE_READY + "\n",
            "",
        )

    result = launch_live_profile_transition(
        PREPARE_CONNECTION_SMOKE_COMMAND,
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: True,
        runner=runner,
    )
    assert result == LiveProfileLaunchResult(0, PROFILE_CONNECTION_SMOKE_READY)
    assert calls == [
        (
            "uv",
            "run",
            "--no-sync",
            "--env-file",
            ".env.task011a.local",
            "python",
            "scripts/run_feishu_live_profile.py",
            "--inner",
            PREPARE_CONNECTION_SMOKE_COMMAND,
        )
    ]

    missing = launch_live_profile_transition(
        PREPARE_CONNECTION_SMOKE_COMMAND,
        profile_exists=lambda path: False,
        profile_is_ignored=lambda path: True,
        runner=runner,
    )
    not_ignored = launch_live_profile_transition(
        PREPARE_CONNECTION_SMOKE_COMMAND,
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: False,
        runner=runner,
    )
    assert missing == LiveProfileLaunchResult(2, PROFILE_CONNECTION_SMOKE_FAILED)
    assert not_ignored == LiveProfileLaunchResult(
        2,
        PROFILE_CONNECTION_SMOKE_FAILED,
    )
    assert len(calls) == 1

    for completed in (
        subprocess.CompletedProcess([], 0, PROFILE_PREFLIGHT_READY + "\n", ""),
        subprocess.CompletedProcess([], 0, PROFILE_CONNECTION_SMOKE_READY + "\n", "raw"),
        subprocess.CompletedProcess([], 2, PROFILE_CONNECTION_SMOKE_READY + "\n", ""),
        subprocess.CompletedProcess([], 0, "synthetic raw detail\n", ""),
    ):
        failed = launch_live_profile_transition(
            PREPARE_CONNECTION_SMOKE_COMMAND,
            profile_exists=lambda path: True,
            profile_is_ignored=lambda path: True,
            runner=_completed_runner(completed),
        )
        assert failed == LiveProfileLaunchResult(2, PROFILE_CONNECTION_SMOKE_FAILED)


def test_connection_cli_is_default_off_and_redacts_failures(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "apps.feishu_worker.live_profile.launch_live_profile_transition",
        lambda command: LiveProfileLaunchResult(
            0,
            PROFILE_CONNECTION_SMOKE_REPLAYED,
        ),
    )
    assert cli.main([PREPARE_CONNECTION_SMOKE_COMMAND]) == 0
    outer = capsys.readouterr()
    assert outer.out == PROFILE_CONNECTION_SMOKE_REPLAYED + "\n"
    assert outer.err == ""

    monkeypatch.setattr(
        "apps.feishu_worker.live_profile.prepare_connection_smoke_profile",
        lambda: (_ for _ in ()).throw(
            RuntimeError("synthetic secret, DSN, ID and path detail")
        ),
    )
    assert cli.main(["--inner", PREPARE_CONNECTION_SMOKE_COMMAND]) == 2
    inner = capsys.readouterr()
    assert inner.out == PROFILE_CONNECTION_SMOKE_FAILED + "\n"
    assert inner.err == ""

"""Offline finalize, allowlist import, and crash-replay regressions."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from asyncio import Event, gather
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from apps.feishu_worker import onboarding_finalize as finalize_module
from apps.feishu_worker.onboarding import (
    launch_onboarding,
    onboarding_status,
    recover_onboarding,
)
from apps.feishu_worker.onboarding_finalize import (
    MAX_TASK003_PROFILE_BYTES,
    FeishuOnboardingDbSslReconcileSettings,
    FeishuOnboardingFinalizeError,
    FeishuOnboardingFinalizeSettings,
    Task003AllowedEnvironment,
    Task003ProfileResolver,
    _commit_profile_generation,
    assert_db_ssl_reconcile_import_ready,
    finalize_onboarding,
    load_task003_allowed_environment,
    reconcile_onboarding_db_ssl,
)
from apps.feishu_worker.onboarding_state import (
    AclAdapter,
    AclEntry,
    AclPrincipal,
    AclSnapshot,
    AtomicProfileUpdater,
    FeishuOnboardingLocalError,
    FeishuOnboardingRecoveryStatus,
    LockLease,
    OnboardingLocalPaths,
    OnboardingPrivateStore,
)
from imaging_domain.feishu_onboarding import (
    FeishuChallengeKind,
    FeishuDiscoveryObservation,
    FeishuOnboardingInternalTarget,
    FeishuOnboardingMode,
    FeishuOnboardingSession,
    FeishuOnboardingState,
    FeishuOnboardingStatusCode,
    FeishuOnboardingTransition,
    capture_onboarding_observation,
    onboarding_evidence,
    prepare_onboarding_session,
)

NOW = datetime(2026, 8, 12, 8, 0, tzinfo=UTC)
MIGRATION_URL = (
    "postgresql+psycopg://synthetic_migration:synthetic_password@"
    "127.0.0.1:5432/imaging_business_test?sslmode=require"
)
RUNTIME_URL = (
    "postgresql+psycopg://synthetic_runtime:synthetic_password@"
    "127.0.0.1:5432/imaging_business_test?sslmode=require"
)
RUNTIME_ROLE = "task011a_runtime"


class _Ignored:
    def is_ignored(self, path: Path) -> bool:
        del path
        return True


class _Lease(LockLease):
    def __init__(self, acl: _Acl, path: Path) -> None:
        self._acl = acl
        self._path = path

    def release(self) -> None:
        with self._acl.guard:
            self._acl.active.discard(self._path)
            self._path.unlink(missing_ok=True)


class _Acl(AclAdapter):
    def __init__(self) -> None:
        self.guard = threading.Lock()
        self.active: set[Path] = set()
        self.snapshot = AclSnapshot(
            owner_is_current_user=True,
            entries=(
                AclEntry(AclPrincipal.CURRENT_USER, True, True, True),
                AclEntry(AclPrincipal.SYSTEM, True, True, True),
                AclEntry(AclPrincipal.ADMINISTRATORS, True, True, True),
            ),
        )

    def secure_create_directory(self, path: Path) -> None:
        os.mkdir(path, mode=0o700)

    def secure_create_exclusive(self, path: Path, payload: bytes) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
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
            self.active.add(path)
        return _Lease(self, path)

    def reclaim_stale_lock(self, path: Path) -> bool:
        with self.guard:
            if path in self.active:
                return False
            path.unlink(missing_ok=True)
            return True

    def harden_existing(self, path: Path) -> None:
        del path

    def inspect(self, path: Path) -> AclSnapshot:
        del path
        return self.snapshot


class _TargetResolver:
    def __init__(self, target: FeishuOnboardingInternalTarget) -> None:
        self.target = target
        self.calls = 0

    async def resolve_unique_current_s1(self) -> FeishuOnboardingInternalTarget:
        self.calls += 1
        return self.target


class _ConcurrentTargetResolver(_TargetResolver):
    def __init__(self, target: FeishuOnboardingInternalTarget) -> None:
        super().__init__(target)
        self.ready = Event()

    async def resolve_unique_current_s1(self) -> FeishuOnboardingInternalTarget:
        self.calls += 1
        if self.calls == 2:
            self.ready.set()
        await self.ready.wait()
        return self.target


def _target() -> FeishuOnboardingInternalTarget:
    return FeishuOnboardingInternalTarget(
        tenant_id=UUID("61000000-0000-4000-8000-000000000001"),
        user_id=UUID("61000000-0000-4000-8000-000000000002"),
        permission_scope_id=UUID("61000000-0000-4000-8000-000000000003"),
        roles=("viewer",),
    )


def _profile() -> bytes:
    return (
        b"# synthetic comment preserved bytewise\r\n"
        b"APP_ENV=feishu_worker\r\n"
        b"FEISHU_APP_ID=cli_synthetic_app\r\n"
        b"FEISHU_APP_SECRET=synthetic-secret-preserve-bytewise\r\n"
        b"FEISHU_LIVE_VERIFY_ENABLED=true\r\n"
        b"FEISHU_LIVE_PROFILE=.env.task011a.local\r\n"
        b"FEISHU_LIVE_MODE=discovery-capture\r\n"
        b"FEISHU_ONBOARDING_ENABLED=true\r\n"
        b"FEISHU_WORKER_ENABLED=false\r\n"
        b"FEISHU_OUTBOUND_ENABLED=false\r\n"
        b"FEISHU_PROVISION_FETCH_BOT_INFO=true\r\n"
        b"FEISHU_INTERNAL_TENANT_ID=\r\n"
        b"FEISHU_INTERNAL_USER_ID=\r\n"
        b"FEISHU_INTERNAL_PERMISSION_SCOPE_ID=\r\n"
        b"FEISHU_TENANT_KEY=\r\n"
        b"FEISHU_USER_OPEN_ID=\r\n"
        b"FEISHU_BOT_OPEN_ID=\r\n"
        b"FEISHU_GROUP_CHAT_ID=\r\n"
        b"DB_SSL_MODE=prefer\r\n"
        b"DB_MIGRATION_URL=\r\n"
        b"DB_URL=\r\n"
        b"DB_RUNTIME_ROLE=\r\n"
        b"UNMANAGED_SYNTHETIC=preserve-this-line\r\n"
    )


def _environment() -> dict[str, str]:
    return {
        "APP_ENV": "feishu_worker",
        "FEISHU_LIVE_VERIFY_ENABLED": "true",
        "FEISHU_LIVE_PROFILE": ".env.task011a.local",
        "FEISHU_ONBOARDING_ENABLED": "true",
        "FEISHU_LIVE_MODE": "discovery-capture",
        "FEISHU_WORKER_ENABLED": "false",
        "FEISHU_OUTBOUND_ENABLED": "false",
        "FEISHU_APP_ID": "cli_synthetic_app",
        "DB_MIGRATION_URL": MIGRATION_URL,
        "DB_URL": RUNTIME_URL,
        "DB_RUNTIME_ROLE": RUNTIME_ROLE,
        "DB_SSL_MODE": "require",
    }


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


def _state(
    tmp_path: Path,
    *,
    profile_replace: object = os.replace,
    store_replace: object = os.replace,
) -> tuple[OnboardingLocalPaths, OnboardingPrivateStore, AtomicProfileUpdater]:
    paths = OnboardingLocalPaths.for_test(tmp_path)
    paths.profile.write_bytes(_profile())
    acl = _Acl()
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
        replace=store_replace,  # type: ignore[arg-type]
    )
    updater = AtomicProfileUpdater(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
        replace=profile_replace,  # type: ignore[arg-type]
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
    direct = capture_onboarding_observation(
        prepared.session,
        _observation(FeishuChallengeKind.DIRECT),
        now=NOW + timedelta(seconds=5),
    )
    store.capture_observation(
        _observation(FeishuChallengeKind.DIRECT),
        now=NOW + timedelta(seconds=5),
    )
    assert direct.session.state is FeishuOnboardingState.CAPTURING
    store.capture_observation(
        _observation(FeishuChallengeKind.GROUP),
        now=NOW + timedelta(seconds=10),
    )
    return paths, store, updater


def _settings() -> FeishuOnboardingFinalizeSettings:
    settings = FeishuOnboardingFinalizeSettings.from_environment(_environment())
    assert settings.enabled
    return settings


def _reconcile_settings(
    **overrides: str,
) -> FeishuOnboardingDbSslReconcileSettings:
    source = {**_environment(), "FEISHU_LIVE_MODE": "provision", **overrides}
    settings = FeishuOnboardingDbSslReconcileSettings.from_environment(source)
    assert settings.enabled
    return settings


async def _legacy_finalized_state(
    tmp_path: Path,
    *,
    store_replace: object = os.replace,
) -> tuple[OnboardingLocalPaths, OnboardingPrivateStore, AtomicProfileUpdater]:
    paths, store, updater = _state(tmp_path, store_replace=store_replace)
    assert await finalize_onboarding(
        _settings(),
        store=store,
        profile_updater=updater,
        target_resolver=_TargetResolver(_target()),
        now_factory=lambda: NOW + timedelta(seconds=15),
    ) == "FEISHU_ONBOARDING_FINALIZED"
    current = updater.snapshot_sha256()
    legacy_hash = updater.update(
        {"DB_SSL_MODE": "prefer"},
        expected_sha256=current,
    )
    session, _ = store.read_current()
    legacy_session = session.model_copy(update={"profile_sha256": legacy_hash})
    legacy_evidence = onboarding_evidence(
        FeishuOnboardingTransition(
            session=legacy_session,
            status_code=FeishuOnboardingStatusCode.FINALIZED,
        ),
        mode=FeishuOnboardingMode.ONBOARDING_FINALIZE,
    )
    paths.session.write_text(
        legacy_session.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )
    paths.evidence.write_text(
        legacy_evidence.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )
    return paths, store, updater


def test_finalize_import_probe_rejects_prepared_generation(tmp_path: Path) -> None:
    paths = OnboardingLocalPaths.for_test(tmp_path)
    paths.profile.write_bytes(_profile())
    store = OnboardingPrivateStore(
        paths=paths,
        acl=_Acl(),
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
    with pytest.raises(
        FeishuOnboardingLocalError,
        match="FEISHU_ONBOARDING_STATE_INVALID",
    ):
        store.assert_finalize_import_ready(
            expected_app_id="cli_synthetic_app",
            now=NOW + timedelta(seconds=20),
        )


def test_finalize_import_probe_rejects_expired_capture_before_profile_proof(
    tmp_path: Path,
) -> None:
    _, store, updater = _state(tmp_path)
    original = updater.snapshot_sha256()
    updater.update({"FEISHU_LIVE_MODE": "provision"}, expected_sha256=original)
    profile_reads = 0

    def forbidden_profile_proof() -> object:
        nonlocal profile_reads
        profile_reads += 1
        raise AssertionError("ordinary expired capture inspected provision profile")

    with pytest.raises(
        FeishuOnboardingLocalError,
        match="FEISHU_ONBOARDING_STATE_INVALID",
    ):
        store.assert_finalize_import_ready(
            expected_app_id="cli_synthetic_app",
            now=NOW + timedelta(seconds=301),
            profile_snapshot=forbidden_profile_proof,  # type: ignore[arg-type]
        )
    assert profile_reads == 0


def test_expired_capture_probe_blocks_task003_loader(tmp_path: Path) -> None:
    _, store, _ = _state(tmp_path)
    task003_reads = 0

    def runner(
        command: Sequence[str],
        environ: Mapping[str, str],
    ) -> subprocess.CompletedProcess[str]:
        assert environ == {"TASK011A_FINALIZE_IMPORT_PROBE": "true"}
        try:
            store.assert_finalize_import_ready(
                expected_app_id="cli_synthetic_app",
                now=NOW + timedelta(seconds=301),
            )
        except FeishuOnboardingLocalError:
            return subprocess.CompletedProcess(
                list(command),
                2,
                stdout="FEISHU_ONBOARDING_FINALIZE_FAILED",
                stderr="",
            )
        raise AssertionError("expired capture passed finalize import probe")

    def forbidden_task003_loader() -> Mapping[str, str]:
        nonlocal task003_reads
        task003_reads += 1
        raise AssertionError("expired capture read TASK-003")

    result = launch_onboarding(
        "onboarding-finalize",
        profile_exists=lambda _: True,
        profile_is_ignored=lambda _: True,
        runner=runner,
        task003_environment_loader=forbidden_task003_loader,
        environ={},
    )
    assert result.status_code == "FEISHU_ONBOARDING_FINALIZE_FAILED"
    assert task003_reads == 0


def _task003_content(*, extra: bytes = b"") -> bytes:
    return (
        b"UNRELATED_SECRET=synthetic-not-exported\n"
        + f"TEST_DATABASE_MIGRATION_URL={MIGRATION_URL}\n".encode()
        + f"TEST_DATABASE_URL={RUNTIME_URL}\n".encode()
        + f"TEST_DATABASE_RUNTIME_ROLE={RUNTIME_ROLE}\n".encode()
        + extra
    )


@pytest.mark.parametrize("checkout_name", ["original", "中文检出"])
def test_git_common_dir_uses_strict_utf8_bytes_for_ascii_and_non_ascii_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    checkout_name: str,
) -> None:
    original = tmp_path / checkout_name
    common = original / ".git"
    common.mkdir(parents=True)
    profile = original / ".env.task003.local"
    profile.write_bytes(_task003_content())
    workspace = tmp_path / "worktree"
    workspace.mkdir()

    def fake_run(
        _arguments: object,
        **kwargs: object,
    ) -> subprocess.CompletedProcess[bytes]:
        assert kwargs.get("text") is False
        assert kwargs.get("capture_output") is True
        return subprocess.CompletedProcess(
            args=["git"],
            returncode=0,
            stdout=f"{common}\n".encode(),
            stderr=b"",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    resolver = Task003ProfileResolver(
        workspace_root=workspace,
        is_ignored=lambda _root, _profile: True,
    )
    assert resolver.resolve() == profile


def test_git_common_dir_rejects_ambiguous_or_non_utf8_process_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    common = tmp_path / "synthetic" / ".git"
    common.mkdir(parents=True)
    encoded = str(common).encode("utf-8")
    cases: tuple[tuple[object, object, int], ...] = (
        (b"", b"", 0),
        (b"\n", b"", 0),
        (b"\xff\n", b"", 0),
        (b"\xef\xbb\xbf" + encoded + b"\n", b"", 0),
        (encoded + b"\x00\n", b"", 0),
        (encoded + b"\r\n", b"", 0),
        (encoded + b"\nother\n", b"", 0),
        (encoded + b"\n\n", b"", 0),
        (encoded + b"\n", b"synthetic stderr", 0),
        (encoded + b"\n", b"", 1),
        (str(common), b"", 0),
        (encoded + b"\n", "", 0),
    )

    for stdout, stderr, returncode in cases:
        def fake_run(
            _arguments: object,
            stdout_result: object = stdout,
            stderr_result: object = stderr,
            returncode_result: int = returncode,
            **_kwargs: object,
        ) -> subprocess.CompletedProcess[object]:
            return subprocess.CompletedProcess(
                args=["git"],
                returncode=returncode_result,
                stdout=stdout_result,
                stderr=stderr_result,
            )

        monkeypatch.setattr(subprocess, "run", fake_run)
        with pytest.raises(RuntimeError, match="FEISHU_TASK003_PROFILE_INVALID"):
            finalize_module._resolved_git_common_dir(tmp_path)


@pytest.mark.parametrize(("common_name", "create_directory"), [("metadata", True), (".git", False)])
def test_task003_resolver_still_requires_existing_dot_git_directory(
    tmp_path: Path,
    common_name: str,
    create_directory: bool,
) -> None:
    common = tmp_path / "original" / common_name
    if create_directory:
        common.mkdir(parents=True)
    resolver = Task003ProfileResolver(
        workspace_root=tmp_path / "worktree",
        git_common_dir=lambda _root: common,
        is_ignored=lambda _root, _profile: True,
    )
    with pytest.raises(FeishuOnboardingFinalizeError, match="PROFILE_INVALID"):
        resolver.resolve()


def _task003_resolver(
    tmp_path: Path,
    *,
    ignored: bool = True,
) -> tuple[Path, Task003ProfileResolver]:
    original = tmp_path / "original"
    common = original / ".git"
    common.mkdir(parents=True)
    profile = original / ".env.task003.local"
    profile.write_bytes(_task003_content())
    resolver = Task003ProfileResolver(
        workspace_root=tmp_path / "worktree",
        git_common_dir=lambda _: common,
        is_ignored=lambda _root, _profile: ignored,
    )
    return profile, resolver


def test_task003_exact_profile_exports_only_three_allowlisted_values(
    tmp_path: Path,
) -> None:
    _, resolver = _task003_resolver(tmp_path)
    allowed = load_task003_allowed_environment(resolver)
    exported = allowed.as_environment()
    assert set(exported) == {
        "DB_MIGRATION_URL",
        "DB_URL",
        "DB_RUNTIME_ROLE",
        "DB_SSL_MODE",
    }
    assert "UNRELATED_SECRET" not in exported
    assert "synthetic-not-exported" not in repr(allowed)
    assert "synthetic_password" not in repr(allowed.target)
    assert "require" not in repr(allowed)


@pytest.mark.parametrize(
    "ssl_mode",
    ["disable", "prefer", "require", "verify-ca", "verify-full"],
)
def test_task003_effective_ssl_mode_is_derived_from_two_validated_urls(
    tmp_path: Path,
    ssl_mode: str,
) -> None:
    profile, resolver = _task003_resolver(tmp_path)
    payload = _task003_content().replace(
        b"sslmode=require",
        f"sslmode={ssl_mode}".encode(),
    )
    profile.write_bytes(payload)
    allowed = load_task003_allowed_environment(resolver)
    assert allowed.as_environment()["DB_SSL_MODE"] == ssl_mode


def test_task003_sslmode_allow_is_rejected_before_finalize_import(
    tmp_path: Path,
) -> None:
    profile, resolver = _task003_resolver(tmp_path)
    profile.write_bytes(_task003_content().replace(b"sslmode=require", b"sslmode=allow"))
    with pytest.raises(
        FeishuOnboardingFinalizeError,
        match=r"^FEISHU_TASK003_DATABASE_INVALID$",
    ):
        load_task003_allowed_environment(resolver)


def test_task003_missing_sslmode_defaults_to_require_and_mixed_modes_fail_closed(
    tmp_path: Path,
) -> None:
    profile, resolver = _task003_resolver(tmp_path)
    profile.write_bytes(_task003_content().replace(b"?sslmode=require", b""))
    assert load_task003_allowed_environment(resolver).as_environment()[
        "DB_SSL_MODE"
    ] == "require"
    profile.write_bytes(
        _task003_content().replace(
            f"TEST_DATABASE_URL={RUNTIME_URL}".encode(),
            (
                "TEST_DATABASE_URL="
                f"{RUNTIME_URL.replace('sslmode=require', 'sslmode=prefer')}"
            ).encode(),
        )
    )
    with pytest.raises(
        FeishuOnboardingFinalizeError,
        match=r"^FEISHU_TASK003_DATABASE_INVALID$",
    ):
        load_task003_allowed_environment(resolver)


def test_task003_allowed_environment_cannot_carry_an_unproven_ssl_mode() -> None:
    with pytest.raises(
        FeishuOnboardingFinalizeError,
        match=r"^FEISHU_TASK003_DATABASE_INVALID$",
    ):
        Task003AllowedEnvironment(
            target=_settings().require_enabled()[1],
            ssl_mode="prefer",
        )


@pytest.mark.parametrize(
    "payload",
    [
        b"TEST_DATABASE_URL=only-one\n",
        _task003_content(extra=b"TEST_DATABASE_URL=duplicate\n"),
        _task003_content(extra=b"OTHER=${AMBIENT_SENTINEL}\n"),
        _task003_content(extra=b"BROKEN LINE\n"),
        _task003_content(extra=b'UNRELATED="unterminated\n'),
        b"\xff\xfe",
        b"A=x\n" * (MAX_TASK003_PROFILE_BYTES // 4 + 2),
    ],
    ids=(
        "missing",
        "duplicate",
        "interpolation",
        "multiline",
        "unterminated-quote",
        "non-utf8",
        "oversize",
    ),
)
def test_task003_reader_rejects_unsafe_or_ambiguous_content(
    tmp_path: Path,
    payload: bytes,
) -> None:
    profile, resolver = _task003_resolver(tmp_path)
    profile.write_bytes(payload)
    with pytest.raises(FeishuOnboardingFinalizeError):
        load_task003_allowed_environment(resolver)


def test_task003_reader_rejects_nonignored_profile(tmp_path: Path) -> None:
    _, resolver = _task003_resolver(tmp_path, ignored=False)
    with pytest.raises(FeishuOnboardingFinalizeError, match="NOT_IGNORED"):
        load_task003_allowed_environment(resolver)


def test_task003_reader_rejects_symlink(tmp_path: Path) -> None:
    profile, _ = _task003_resolver(tmp_path)
    original = profile.parent
    link_target = original / "linked-profile"
    profile.replace(link_target)
    try:
        profile.symlink_to(link_target)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(FeishuOnboardingFinalizeError, match="PROFILE_INVALID"):
        load_task003_allowed_environment(
            Task003ProfileResolver(
                workspace_root=tmp_path / "worktree",
                git_common_dir=lambda _: original / ".git",
                is_ignored=lambda _root, _profile: True,
            )
        )


def test_task003_reader_rejects_hardlink(tmp_path: Path) -> None:
    profile, _ = _task003_resolver(tmp_path)
    original = profile.parent
    link_target = original / "linked-profile"
    profile.replace(link_target)
    os.link(link_target, profile)
    with pytest.raises(FeishuOnboardingFinalizeError, match="PROFILE_INVALID"):
        load_task003_allowed_environment(
            Task003ProfileResolver(
                workspace_root=tmp_path / "worktree",
                git_common_dir=lambda _: original / ".git",
                is_ignored=lambda _root, _profile: True,
            )
        )


def test_task003_reader_rejects_reparse_attribute(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resolver = _task003_resolver(tmp_path)
    monkeypatch.setattr(finalize_module, "_is_reparse_point", lambda _info: True)
    with pytest.raises(FeishuOnboardingFinalizeError, match="PROFILE_INVALID"):
        load_task003_allowed_environment(resolver)


def test_finalize_settings_are_default_off_and_reject_gate_or_mode_drift() -> None:
    assert FeishuOnboardingFinalizeSettings.from_environment({}).enabled is False
    for key, value in (
        ("FEISHU_WORKER_ENABLED", "true"),
        ("FEISHU_OUTBOUND_ENABLED", "true"),
        ("FEISHU_LIVE_MODE", "discovery-prepare"),
        ("FEISHU_LIVE_VERIFY_ENABLED", "invalid"),
    ):
        with pytest.raises(FeishuOnboardingFinalizeError):
            FeishuOnboardingFinalizeSettings.from_environment(
                {**_environment(), key: value}
            )
    with pytest.raises(FeishuOnboardingFinalizeError):
        FeishuOnboardingFinalizeSettings.from_environment(
            {**_environment(), "DB_SSL_MODE": "prefer"}
        )
    assert "synthetic_password" not in repr(_settings())


def test_reconcile_settings_are_default_off_and_require_stopped_provision_mode() -> None:
    assert FeishuOnboardingDbSslReconcileSettings.from_environment({}).enabled is False
    for key, value in (
        ("FEISHU_LIVE_MODE", "discovery-capture"),
        ("FEISHU_WORKER_ENABLED", "true"),
        ("FEISHU_OUTBOUND_ENABLED", "true"),
        ("DB_SSL_MODE", "prefer"),
    ):
        with pytest.raises(FeishuOnboardingFinalizeError):
            _reconcile_settings(**{key: value})
    assert "synthetic_password" not in repr(_reconcile_settings())


def test_finalize_import_probe_validates_gates_without_reading_database_values() -> None:
    class _NoDatabaseReads(Mapping[str, str]):
        def __init__(self, values: dict[str, str]) -> None:
            self._values = values

        def __getitem__(self, key: str) -> str:
            if key.startswith("DB_"):
                raise AssertionError("import probe read database configuration")
            return self._values[key]

        def __iter__(self) -> Iterator[str]:
            return iter(self._values)

        def __len__(self) -> int:
            return len(self._values)

    source = _NoDatabaseReads(
        {key: value for key, value in _environment().items() if not key.startswith("DB_")}
    )
    settings = FeishuOnboardingFinalizeSettings.from_environment(
        source,
        load_database=False,
    )
    assert settings.enabled is True
    assert settings.database is None


@pytest.mark.asyncio
async def test_finalize_writes_exact_fields_and_preserves_user_bytes(tmp_path: Path) -> None:
    paths, store, updater = _state(tmp_path)
    before = paths.profile.read_bytes()
    status = await finalize_onboarding(
        _settings(),
        store=store,
        profile_updater=updater,
        target_resolver=_TargetResolver(_target()),
        now_factory=lambda: NOW + timedelta(seconds=15),
    )
    assert status == "FEISHU_ONBOARDING_FINALIZED"
    after = paths.profile.read_bytes()
    for preserved in (
        b"# synthetic comment preserved bytewise\r\n",
        b"FEISHU_APP_SECRET=synthetic-secret-preserve-bytewise\r\n",
        b"UNMANAGED_SYNTHETIC=preserve-this-line\r\n",
    ):
        assert preserved in before and preserved in after
    for expected in (
        b"FEISHU_LIVE_MODE=provision\r\n",
        b"FEISHU_PROVISION_FETCH_BOT_INFO=false\r\n",
        b"DB_SSL_MODE=require\r\n",
        b"FEISHU_TENANT_S1_PUBLIC_ENABLED=true\r\n",
        b"FEISHU_TENANT_KEY=tenant_synthetic\r\n",
        b"FEISHU_USER_OPEN_ID=ou_synthetic_user\r\n",
        b"FEISHU_GROUP_CHAT_ID=oc_synthetic_group\r\n",
        b"FEISHU_BOT_OPEN_ID=ou_synthetic_bot\r\n",
    ):
        assert expected in after
    session, evidence = store.read_current()
    assert session.state is FeishuOnboardingState.FINALIZED
    assert evidence.status_code.value == "FEISHU_ONBOARDING_FINALIZED"
    public = paths.evidence.read_text(encoding="utf-8")
    for forbidden in (
        "synthetic-secret",
        "postgresql",
        "tenant_synthetic",
        "ou_synthetic",
        "oc_synthetic",
        "61000000",
        RUNTIME_ROLE,
    ):
        assert forbidden not in public


@pytest.mark.asyncio
async def test_finalize_exact_replay_skips_database_resolution(tmp_path: Path) -> None:
    _, store, updater = _state(tmp_path)
    resolver = _TargetResolver(_target())
    assert await finalize_onboarding(
        _settings(),
        store=store,
        profile_updater=updater,
        target_resolver=resolver,
        now_factory=lambda: NOW + timedelta(seconds=15),
    ) == "FEISHU_ONBOARDING_FINALIZED"
    assert resolver.calls == 1
    assert store.assert_finalize_import_ready(
        expected_app_id="cli_synthetic_app",
        now=NOW + timedelta(seconds=20),
        profile_snapshot=lambda: updater.snapshot_fields({"FEISHU_LIVE_MODE"}),
    ) == "FEISHU_ONBOARDING_FINALIZE_REPLAY_READY"
    assert await finalize_onboarding(
        _settings(),
        store=store,
        profile_updater=updater,
        target_resolver=resolver,
        now_factory=lambda: NOW + timedelta(seconds=20),
    ) == "FEISHU_ONBOARDING_FINALIZE_REPLAYED"
    assert resolver.calls == 1


@pytest.mark.asyncio
async def test_reconcile_updates_only_ssl_mode_and_exact_replay_preserves_user_bytes(
    tmp_path: Path,
) -> None:
    paths, store, updater = await _legacy_finalized_state(tmp_path)
    before = paths.profile.read_bytes()
    settings = _reconcile_settings()
    assert assert_db_ssl_reconcile_import_ready(
        FeishuOnboardingDbSslReconcileSettings.from_environment(
            {
                key: value
                for key, value in _environment().items()
                if not key.startswith("DB_")
            }
            | {"FEISHU_LIVE_MODE": "provision"},
            load_database=False,
        ),
        store=store,
        profile_updater=updater,
    ) == "FEISHU_ONBOARDING_DB_SSL_RECONCILE_IMPORT_READY"
    assert reconcile_onboarding_db_ssl(
        settings,
        store=store,
        profile_updater=updater,
    ) == "FEISHU_ONBOARDING_DB_SSL_RECONCILED"
    after = paths.profile.read_bytes()
    assert after == before.replace(b"DB_SSL_MODE=prefer", b"DB_SSL_MODE=require")
    session, evidence = store.read_current()
    assert session.state is FeishuOnboardingState.FINALIZED
    assert session.profile_sha256 == updater.snapshot_sha256()
    assert evidence.hashes.profile_sha256 == session.profile_sha256
    assert reconcile_onboarding_db_ssl(
        settings,
        store=store,
        profile_updater=updater,
    ) == "FEISHU_ONBOARDING_DB_SSL_RECONCILE_REPLAYED"
    assert paths.profile.read_bytes() == after
    for forbidden in (
        "synthetic-secret",
        "postgresql",
        "tenant_synthetic",
        "ou_synthetic",
        "oc_synthetic",
        RUNTIME_ROLE,
    ):
        assert forbidden not in paths.evidence.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_reconcile_profile_first_crash_without_journal_is_exactly_resumable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths, store, updater = await _legacy_finalized_state(tmp_path)
    original_method = AtomicProfileUpdater.reconcile_db_ssl_mode

    def crash_after_profile_replace(
        self: AtomicProfileUpdater,
        **kwargs: object,
    ) -> str:
        original_method(self, **kwargs)  # type: ignore[arg-type]
        raise SystemExit("synthetic crash after profile replace")

    with monkeypatch.context() as patcher:
        patcher.setattr(
            AtomicProfileUpdater,
            "reconcile_db_ssl_mode",
            crash_after_profile_replace,
        )
        with pytest.raises(SystemExit):
            reconcile_onboarding_db_ssl(
                _reconcile_settings(),
                store=store,
                profile_updater=updater,
            )
    assert b"DB_SSL_MODE=require\r\n" in paths.profile.read_bytes()
    assert not paths.onboarding_recovery.exists()
    assert store.read_current()[0].profile_sha256 != updater.snapshot_sha256()
    assert reconcile_onboarding_db_ssl(
        _reconcile_settings(),
        store=store,
        profile_updater=updater,
    ) == "FEISHU_ONBOARDING_DB_SSL_RECONCILED"
    assert store.read_current()[0].profile_sha256 == updater.snapshot_sha256()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fail_destination", "after_replace", "replay_status"),
    [
        ("onboarding-evidence.json", False, "FEISHU_ONBOARDING_DB_SSL_RECONCILED"),
        ("onboarding-evidence.json", True, "FEISHU_ONBOARDING_DB_SSL_RECONCILED"),
        (
            "onboarding-session.private.json",
            False,
            "FEISHU_ONBOARDING_DB_SSL_RECONCILED",
        ),
        (
            "onboarding-session.private.json",
            True,
            "FEISHU_ONBOARDING_DB_SSL_RECONCILE_REPLAYED",
        ),
    ],
)
async def test_reconcile_generation_replace_failure_resumes_same_journal(
    tmp_path: Path,
    fail_destination: str,
    after_replace: bool,
    replay_status: str,
) -> None:
    enabled = False
    failed = False

    def replace_once(source: Path, destination: Path) -> None:
        nonlocal enabled, failed
        if enabled and destination.name == fail_destination and not failed:
            failed = True
            if after_replace:
                os.replace(source, destination)
            raise OSError("synthetic generation replacement failure")
        os.replace(source, destination)

    paths, store, updater = await _legacy_finalized_state(
        tmp_path,
        store_replace=replace_once,
    )
    enabled = True
    with pytest.raises(FeishuOnboardingFinalizeError):
        reconcile_onboarding_db_ssl(
            _reconcile_settings(),
            store=store,
            profile_updater=updater,
        )
    assert paths.onboarding_recovery.exists()
    assert onboarding_status(store) == "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
    assert reconcile_onboarding_db_ssl(
        _reconcile_settings(),
        store=store,
        profile_updater=updater,
    ) == replay_status
    session, evidence = store.read_current()
    assert session.profile_sha256 == updater.snapshot_sha256()
    assert evidence.hashes.profile_sha256 == session.profile_sha256
    assert not paths.onboarding_recovery.exists()


@pytest.mark.asyncio
async def test_reconcile_rejects_profile_or_database_drift_without_changes(
    tmp_path: Path,
) -> None:
    paths, store, updater = await _legacy_finalized_state(tmp_path)
    updater.update(
        {"FEISHU_PROVISION_FETCH_BOT_INFO": "true"},
        expected_sha256=updater.snapshot_sha256(),
    )
    drifted = paths.profile.read_bytes()
    with pytest.raises(FeishuOnboardingFinalizeError):
        assert_db_ssl_reconcile_import_ready(
            FeishuOnboardingDbSslReconcileSettings.from_environment(
                {
                    key: value
                    for key, value in _environment().items()
                    if not key.startswith("DB_")
                }
                | {"FEISHU_LIVE_MODE": "provision"},
                load_database=False,
            ),
            store=store,
            profile_updater=updater,
        )
    assert paths.profile.read_bytes() == drifted

    database_drift_root = tmp_path / "database-drift"
    database_drift_root.mkdir()
    clean_paths, clean_store, clean_updater = await _legacy_finalized_state(
        database_drift_root
    )
    alternate_runtime = RUNTIME_URL.replace("synthetic_runtime", "other_runtime")
    settings = _reconcile_settings(DB_URL=alternate_runtime)
    before = clean_paths.profile.read_bytes()
    with pytest.raises(FeishuOnboardingFinalizeError):
        reconcile_onboarding_db_ssl(
            settings,
            store=clean_store,
            profile_updater=clean_updater,
        )
    assert clean_paths.profile.read_bytes() == before
    assert clean_store.read_current()[0].profile_sha256 == clean_updater.snapshot_sha256()


@pytest.mark.asyncio
async def test_reconcile_profile_replace_failure_keeps_finalized_generation(
    tmp_path: Path,
) -> None:
    paths, store, _ = await _legacy_finalized_state(tmp_path)
    before = paths.profile.read_bytes()

    def fail_replace(source: Path, destination: Path) -> None:
        del source, destination
        raise OSError("synthetic profile replacement failure")

    failing_updater = AtomicProfileUpdater(
        paths=paths,
        acl=_Acl(),
        ignore_checker=_Ignored(),
        replace=fail_replace,
    )
    with pytest.raises(FeishuOnboardingFinalizeError):
        reconcile_onboarding_db_ssl(
            _reconcile_settings(),
            store=store,
            profile_updater=failing_updater,
        )
    assert paths.profile.read_bytes() == before
    assert store.read_current()[0].state is FeishuOnboardingState.FINALIZED


@pytest.mark.asyncio
async def test_reconcile_profile_replace_crash_recovers_then_replays(
    tmp_path: Path,
) -> None:
    paths, store, _ = await _legacy_finalized_state(tmp_path)

    def replace_then_crash(source: Path, destination: Path) -> None:
        os.replace(source, destination)
        raise SystemExit("synthetic process crash after profile replacement")

    crashing_updater = AtomicProfileUpdater(
        paths=paths,
        acl=_Acl(),
        ignore_checker=_Ignored(),
        replace=replace_then_crash,
    )
    with pytest.raises(SystemExit):
        reconcile_onboarding_db_ssl(
            _reconcile_settings(),
            store=store,
            profile_updater=crashing_updater,
        )
    assert paths.profile_recovery.exists()
    recovered_updater = AtomicProfileUpdater(
        paths=paths,
        acl=_Acl(),
        ignore_checker=_Ignored(),
    )
    assert recover_onboarding(store, recovered_updater) == (
        "FEISHU_ONBOARDING_RECOVERED"
    )
    assert reconcile_onboarding_db_ssl(
        _reconcile_settings(),
        store=store,
        profile_updater=recovered_updater,
    ) == "FEISHU_ONBOARDING_DB_SSL_RECONCILED"


def test_commit_profile_generation_rejects_unproven_ssl_mode(tmp_path: Path) -> None:
    _, store, updater = _state(tmp_path)
    session, _ = store.read_current()
    with pytest.raises(
        FeishuOnboardingFinalizeError,
        match=r"^FEISHU_TASK003_DATABASE_INVALID$",
    ):
        _commit_profile_generation(
            session=session,
            app_id="cli_synthetic_app",
            database=_settings().require_enabled()[1],
            database_ssl_mode="prefer",
            target=_target(),
            updater=updater,
        )


@pytest.mark.asyncio
async def test_profile_replace_failure_leaves_captured_generation_and_original_profile(
    tmp_path: Path,
) -> None:
    def fail_replace(source: Path, destination: Path) -> None:
        del source, destination
        raise OSError("synthetic replacement failure")

    paths, store, updater = _state(tmp_path, profile_replace=fail_replace)
    before = paths.profile.read_bytes()
    with pytest.raises(FeishuOnboardingFinalizeError):
        await finalize_onboarding(
            _settings(),
            store=store,
            profile_updater=updater,
            target_resolver=_TargetResolver(_target()),
            now_factory=lambda: NOW + timedelta(seconds=15),
        )
    assert paths.profile.read_bytes() == before
    assert store.read_current()[0].state is FeishuOnboardingState.CAPTURED


@pytest.mark.asyncio
async def test_expired_capture_never_resolves_database_or_changes_profile(
    tmp_path: Path,
) -> None:
    paths, store, updater = _state(tmp_path)
    before = paths.profile.read_bytes()
    resolver = _TargetResolver(_target())
    status = await finalize_onboarding(
        _settings(),
        store=store,
        profile_updater=updater,
        target_resolver=resolver,
        now_factory=lambda: NOW + timedelta(seconds=300),
    )
    assert status == "FEISHU_DISCOVERY_EXPIRED"
    assert resolver.calls == 0
    assert paths.profile.read_bytes() == before


@pytest.mark.asyncio
async def test_active_session_lock_and_profile_app_mismatch_fail_without_changes(
    tmp_path: Path,
) -> None:
    paths, store, updater = _state(tmp_path)
    before = paths.profile.read_bytes()
    paths.onboarding_lock.write_bytes(b"synthetic-active-lock")
    with pytest.raises(FeishuOnboardingFinalizeError):
        await finalize_onboarding(
            _settings(),
            store=store,
            profile_updater=updater,
            target_resolver=_TargetResolver(_target()),
            now_factory=lambda: NOW + timedelta(seconds=15),
        )
    assert paths.profile.read_bytes() == before
    paths.onboarding_lock.unlink()
    paths.profile.write_bytes(
        before.replace(
            b"FEISHU_APP_ID=cli_synthetic_app",
            b"FEISHU_APP_ID=cli_different_app",
        )
    )
    with pytest.raises(FeishuOnboardingFinalizeError):
        await finalize_onboarding(
            _settings(),
            store=store,
            profile_updater=updater,
            target_resolver=_TargetResolver(_target()),
            now_factory=lambda: NOW + timedelta(seconds=15),
        )
    assert b"FEISHU_TENANT_KEY=\r\n" in paths.profile.read_bytes()


@pytest.mark.asyncio
async def test_two_finalize_calls_produce_one_commit_and_one_exact_replay(
    tmp_path: Path,
) -> None:
    _, store, updater = _state(tmp_path)
    resolver = _ConcurrentTargetResolver(_target())

    async def run() -> str:
        return await finalize_onboarding(
            _settings(),
            store=store,
            profile_updater=updater,
            target_resolver=resolver,
            now_factory=lambda: NOW + timedelta(seconds=15),
        )

    statuses = await gather(run(), run())
    assert sorted(statuses) == [
        "FEISHU_ONBOARDING_FINALIZED",
        "FEISHU_ONBOARDING_FINALIZE_REPLAYED",
    ]
    assert store.read_current()[0].state is FeishuOnboardingState.FINALIZED


@pytest.mark.asyncio
@pytest.mark.parametrize("replay_seconds", [20, 360], ids=("within-ttl", "after-ttl"))
async def test_crash_after_profile_replace_replays_same_captured_generation(
    tmp_path: Path,
    replay_seconds: int,
) -> None:
    _, store, updater = _state(tmp_path)
    settings = _settings()
    app_id, database, database_ssl_mode = settings.require_enabled()

    def crash_after_profile(session: FeishuOnboardingSession) -> str:
        _commit_profile_generation(
            session=session,
            app_id=app_id,
            database=database,
            database_ssl_mode=database_ssl_mode,
            target=_target(),
            updater=updater,
        )
        raise SystemExit("synthetic process crash")

    with pytest.raises(SystemExit):
        store.finalize_captured(
            profile_commit=crash_after_profile,
            now=NOW + timedelta(seconds=15),
        )
    assert store.read_current()[0].state is FeishuOnboardingState.CAPTURED
    assert await finalize_onboarding(
        settings,
        store=store,
        profile_updater=updater,
        target_resolver=_TargetResolver(_target()),
        now_factory=lambda: NOW + timedelta(seconds=replay_seconds),
    ) == "FEISHU_ONBOARDING_FINALIZED"


@pytest.mark.asyncio
async def test_expired_profile_first_journal_is_the_only_capture_probe_exception(
    tmp_path: Path,
) -> None:
    failed = False
    enabled = False

    def fail_session_once(source: Path, destination: Path) -> None:
        nonlocal failed, enabled
        if (
            enabled
            and destination.name == "onboarding-session.private.json"
            and not failed
        ):
            failed = True
            raise OSError("synthetic session replacement failure")
        os.replace(source, destination)

    paths, store, updater = _state(tmp_path, store_replace=fail_session_once)
    enabled = True
    with pytest.raises(FeishuOnboardingFinalizeError):
        await finalize_onboarding(
            _settings(),
            store=store,
            profile_updater=updater,
            target_resolver=_TargetResolver(_target()),
            now_factory=lambda: NOW + timedelta(seconds=15),
        )
    assert paths.onboarding_recovery.exists()
    assert store.assert_finalize_import_ready(
        expected_app_id="cli_synthetic_app",
        now=NOW + timedelta(seconds=301),
        profile_snapshot=lambda: updater.snapshot_fields({"FEISHU_LIVE_MODE"}),
    ) == "FEISHU_ONBOARDING_FINALIZE_IMPORT_READY"
    assert recover_onboarding(store, updater) == "FEISHU_ONBOARDING_NO_RECOVERY"
    assert paths.onboarding_recovery.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["missing", "tampered", "profile-drift"])
async def test_expired_capture_probe_rejects_invalid_finalize_recovery_proof(
    tmp_path: Path,
    damage: str,
) -> None:
    failed = False
    enabled = False

    def fail_session_once(source: Path, destination: Path) -> None:
        nonlocal failed, enabled
        if (
            enabled
            and destination.name == "onboarding-session.private.json"
            and not failed
        ):
            failed = True
            raise OSError("synthetic session replacement failure")
        os.replace(source, destination)

    paths, store, updater = _state(tmp_path, store_replace=fail_session_once)
    enabled = True
    with pytest.raises(FeishuOnboardingFinalizeError):
        await finalize_onboarding(
            _settings(),
            store=store,
            profile_updater=updater,
            target_resolver=_TargetResolver(_target()),
            now_factory=lambda: NOW + timedelta(seconds=15),
        )
    if damage == "missing":
        paths.onboarding_recovery.unlink()
    elif damage == "tampered":
        paths.onboarding_recovery.write_bytes(b"{}\n")
    else:
        updater.update(
            {"FEISHU_PROVISION_FETCH_BOT_INFO": "true"},
            expected_sha256=updater.snapshot_sha256(),
        )
    with pytest.raises(FeishuOnboardingLocalError):
        store.assert_finalize_import_ready(
            expected_app_id="cli_synthetic_app",
            now=NOW + timedelta(seconds=301),
            profile_snapshot=lambda: updater.snapshot_fields({"FEISHU_LIVE_MODE"}),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fail_destination", "after_replace", "replay_status"),
    [
        ("onboarding-evidence.json", False, "FEISHU_ONBOARDING_FINALIZED"),
        ("onboarding-session.private.json", False, "FEISHU_ONBOARDING_FINALIZED"),
        (
            "onboarding-session.private.json",
            True,
            "FEISHU_ONBOARDING_FINALIZE_REPLAYED",
        ),
    ],
)
async def test_interrupted_evidence_or_session_replace_resumes_without_false_success(
    tmp_path: Path,
    fail_destination: str,
    after_replace: bool,
    replay_status: str,
) -> None:
    failed = False
    enabled = False

    def replace_once(source: Path, destination: Path) -> None:
        nonlocal failed, enabled
        if enabled and destination.name == fail_destination and not failed:
            failed = True
            if after_replace:
                os.replace(source, destination)
            raise OSError("synthetic generation replacement failure")
        os.replace(source, destination)

    _, store, updater = _state(tmp_path, store_replace=replace_once)
    enabled = True
    with pytest.raises(FeishuOnboardingFinalizeError):
        await finalize_onboarding(
            _settings(),
            store=store,
            profile_updater=updater,
            target_resolver=_TargetResolver(_target()),
            now_factory=lambda: NOW + timedelta(seconds=15),
        )
    if fail_destination == "onboarding-session.private.json":
        with pytest.raises(FeishuOnboardingLocalError) as recovery:
            store.read_current()
        assert str(recovery.value) == "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
    assert await finalize_onboarding(
        _settings(),
        store=store,
        profile_updater=updater,
        target_resolver=_TargetResolver(_target()),
        now_factory=lambda: NOW + timedelta(seconds=20),
    ) == replay_status
    assert store.read_current()[0].state is FeishuOnboardingState.FINALIZED


@pytest.mark.asyncio
async def test_resume_keeps_one_journal_across_two_session_replace_failures(
    tmp_path: Path,
) -> None:
    session_failures = 0
    enabled = False

    def fail_twice(source: Path, destination: Path) -> None:
        nonlocal session_failures, enabled
        if (
            enabled
            and destination.name == "onboarding-session.private.json"
            and session_failures < 2
        ):
            session_failures += 1
            raise OSError("synthetic session replacement failure")
        os.replace(source, destination)

    paths, store, updater = _state(tmp_path, store_replace=fail_twice)
    enabled = True
    for _attempt in range(2):
        with pytest.raises(FeishuOnboardingFinalizeError):
            await finalize_onboarding(
                _settings(),
                store=store,
                profile_updater=updater,
                target_resolver=_TargetResolver(_target()),
                now_factory=lambda: NOW + timedelta(seconds=20),
            )
        assert onboarding_status(store) == "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
        store.assert_finalize_import_ready(
            expected_app_id="cli_synthetic_app",
            now=NOW + timedelta(seconds=20),
            profile_snapshot=lambda: updater.snapshot_fields({"FEISHU_LIVE_MODE"}),
        )
        assert store.recover() is FeishuOnboardingRecoveryStatus.NO_RECOVERY
        assert paths.onboarding_recovery.exists()
        assert paths.session.exists()
    assert await finalize_onboarding(
        _settings(),
        store=store,
        profile_updater=updater,
        target_resolver=_TargetResolver(_target()),
        now_factory=lambda: NOW + timedelta(seconds=25),
    ) == "FEISHU_ONBOARDING_FINALIZED"
    session, evidence = store.read_current()
    assert session.state is FeishuOnboardingState.FINALIZED
    assert evidence.status_code.value == "FEISHU_ONBOARDING_FINALIZED"
    assert not paths.onboarding_recovery.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field",
    ["candidate_sha256", "session_sha256", "direct_captures", "profile_sha256"],
)
async def test_resume_rejects_any_tampered_public_evidence_field(
    tmp_path: Path,
    field: str,
) -> None:
    failed = False
    enabled = False

    def fail_session_once(source: Path, destination: Path) -> None:
        nonlocal failed, enabled
        if (
            enabled
            and destination.name == "onboarding-session.private.json"
            and not failed
        ):
            failed = True
            raise OSError("synthetic session replacement failure")
        os.replace(source, destination)

    paths, store, updater = _state(tmp_path, store_replace=fail_session_once)
    enabled = True
    with pytest.raises(FeishuOnboardingFinalizeError):
        await finalize_onboarding(
            _settings(),
            store=store,
            profile_updater=updater,
            target_resolver=_TargetResolver(_target()),
            now_factory=lambda: NOW + timedelta(seconds=15),
        )
    payload = json.loads(paths.evidence.read_text(encoding="utf-8"))
    if field == "direct_captures":
        payload["counts"][field] = 0
    else:
        payload["hashes"][field] = "b" * 64
    paths.evidence.write_text(
        json.dumps(payload, ensure_ascii=True),
        encoding="utf-8",
    )
    if field != "profile_sha256":
        with pytest.raises(FeishuOnboardingLocalError):
            store.assert_finalize_import_ready(
                expected_app_id="cli_synthetic_app",
                now=NOW + timedelta(seconds=20),
                profile_snapshot=lambda: updater.snapshot_fields(
                    {"FEISHU_LIVE_MODE"}
                ),
            )
    with pytest.raises(FeishuOnboardingFinalizeError):
        await finalize_onboarding(
            _settings(),
            store=store,
            profile_updater=updater,
            target_resolver=_TargetResolver(_target()),
            now_factory=lambda: NOW + timedelta(seconds=20),
        )
    assert onboarding_status(store) == "FEISHU_ONBOARDING_RECOVERY_REQUIRED"

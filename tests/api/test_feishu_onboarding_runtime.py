"""Offline runtime regressions for isolated TASK-011A Feishu discovery."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from apps.feishu_worker.config import FeishuSecret
from apps.feishu_worker.onboarding import (
    FeishuDiscoveryCallback,
    FeishuOnboardingRuntimeError,
    FeishuOnboardingSettings,
    launch_onboarding,
    onboarding_status,
    prepare_discovery,
    profile_harden,
    recover_onboarding,
    supervise_discovery_capture,
)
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
from imaging_domain.feishu_onboarding import (
    FeishuOnboardingMode,
    FeishuOnboardingRejectionReason,
    FeishuOnboardingState,
    FeishuOnboardingStatusCode,
    finalize_onboarding_session,
    onboarding_evidence,
    prepare_onboarding_session,
)
from provider_adapters.feishu_fake import FeishuSdkMarshaller
from provider_adapters.feishu_sdk import LarkSdkBindings

NOW = datetime(2026, 8, 12, 8, 0, tzinfo=UTC)


def _clock_reader(clock: list[datetime]) -> Callable[[], datetime]:
    return lambda: clock[0]


class _Ignored:
    def is_ignored(self, path: Path) -> bool:
        del path
        return True


class _AclLease(LockLease):
    def __init__(self, acl: _Acl, path: Path) -> None:
        self._acl = acl
        self._path = path

    def release(self) -> None:
        self._acl.active_locks.discard(self._path)
        self._path.unlink(missing_ok=True)


class _Acl(AclAdapter):
    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []
        self.snapshot = AclSnapshot(
            owner_is_current_user=True,
            entries=(
                AclEntry(AclPrincipal.CURRENT_USER, True, True, True),
                AclEntry(AclPrincipal.SYSTEM, True, True, True),
                AclEntry(AclPrincipal.ADMINISTRATORS, True, True, True),
            ),
        )
        self.active_locks: set[Path] = set()

    def secure_create_directory(self, path: Path) -> None:
        self.events.append(("directory", path.name))
        os.mkdir(path, mode=0o700)

    def secure_create_exclusive(self, path: Path, payload: bytes) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self.events.append(("create", path.name))
        try:
            with os.fdopen(descriptor, "wb") as stream:
                self.events.append(("write", path.name))
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def harden_existing(self, path: Path) -> None:
        self.events.append(("harden", path.name))

    def secure_acquire_lock(self, path: Path, payload: bytes) -> LockLease:
        self.secure_create_exclusive(path, payload)
        self.active_locks.add(path)
        return _AclLease(self, path)

    def reclaim_stale_lock(self, path: Path) -> bool:
        if path in self.active_locks:
            return False
        path.unlink(missing_ok=True)
        return True

    def inspect(self, path: Path) -> AclSnapshot:
        del path
        return self.snapshot


def _profile() -> bytes:
    return (
        b"# synthetic only\n"
        b"APP_ENV=feishu_worker\n"
        b"FEISHU_LIVE_VERIFY_ENABLED=true\n"
        b"FEISHU_LIVE_PROFILE=.env.task011a.local\n"
        b"FEISHU_LIVE_MODE=discovery-prepare\n"
        b"FEISHU_WORKER_ENABLED=false\n"
        b"FEISHU_OUTBOUND_ENABLED=false\n"
        b"FEISHU_PROVISION_FETCH_BOT_INFO=false\n"
        b"FEISHU_CHALLENGE_WINDOW_SECONDS=300\n"
        b"FEISHU_APP_ID=cli_synthetic_app\n"
        b"FEISHU_APP_SECRET=synthetic-secret-never-real\n"
        b"FEISHU_INTERNAL_TENANT_ID=\n"
        b"FEISHU_INTERNAL_USER_ID=\n"
        b"FEISHU_INTERNAL_PERMISSION_SCOPE_ID=\n"
        b"FEISHU_TENANT_KEY=\n"
        b"FEISHU_USER_OPEN_ID=\n"
        b"FEISHU_BOT_OPEN_ID=\n"
        b"FEISHU_GROUP_CHAT_ID=\n"
        b"DB_MIGRATION_URL=\n"
        b"DB_URL=\n"
        b"DB_RUNTIME_ROLE=\n"
    )


def _state(tmp_path: Path) -> tuple[
    OnboardingLocalPaths,
    _Acl,
    OnboardingPrivateStore,
    AtomicProfileUpdater,
]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    paths = OnboardingLocalPaths.for_test(tmp_path)
    paths.profile.write_bytes(_profile())
    acl = _Acl()
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
        now_factory=lambda: NOW,
    )
    updater = AtomicProfileUpdater(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )
    return paths, acl, store, updater


def _settings(mode: FeishuOnboardingMode) -> FeishuOnboardingSettings:
    return FeishuOnboardingSettings(
        enabled=True,
        mode=mode,
        app_id="cli_synthetic_app",
        app_secret=FeishuSecret("synthetic-secret-never-real"),
        ttl_seconds=300,
    )


class _BotInfo:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def get_bot_open_id(
        self,
        *,
        app_id: str,
        app_secret: FeishuSecret,
    ) -> str:
        assert app_id == "cli_synthetic_app"
        assert str(app_secret) == "[REDACTED]"
        self.calls += 1
        if self.fail:
            raise RuntimeError("synthetic raw response must be hidden")
        return "ou_synthetic_bot"


@pytest.mark.asyncio
async def test_prepare_fetches_bot_info_and_commits_one_private_generation(
    tmp_path: Path,
) -> None:
    paths, _, store, updater = _state(tmp_path)
    values = iter(("1" * 32, "a" * 32, "b" * 32))
    status = await prepare_discovery(
        _settings(FeishuOnboardingMode.DISCOVERY_PREPARE),
        bot_info_client=_BotInfo(),
        store=store,
        profile_updater=updater,
        now_factory=lambda: NOW,
        token_hex=lambda _: next(values),
    )
    session, evidence = store.read_current()
    assert status == "FEISHU_DISCOVERY_READY"
    assert session.state is FeishuOnboardingState.PREPARED
    assert evidence.hashes.candidate_sha256 is None
    assert b"FEISHU_LIVE_MODE=discovery-capture\n" in paths.profile.read_bytes()
    public = paths.evidence.read_text(encoding="utf-8").lower()
    assert not any(
        marker in public
        for marker in ("cli_", "ou_", "tenant", "open_id", "app_secret")
    )


@pytest.mark.asyncio
async def test_prepare_failure_is_fixed_and_leaves_no_generation(tmp_path: Path) -> None:
    paths, _, store, updater = _state(tmp_path)
    with pytest.raises(
        FeishuOnboardingRuntimeError,
        match="FEISHU_DISCOVERY_PREPARE_FAILED",
    ):
        await prepare_discovery(
            _settings(FeishuOnboardingMode.DISCOVERY_PREPARE),
            bot_info_client=_BotInfo(fail=True),
            store=store,
            profile_updater=updater,
            now_factory=lambda: NOW,
        )
    assert not paths.private_directory.exists() or not paths.session.exists()


@pytest.mark.asyncio
async def test_prepare_rejects_reused_csprng_values_before_persistence(
    tmp_path: Path,
) -> None:
    paths, _, store, updater = _state(tmp_path)
    with pytest.raises(FeishuOnboardingRuntimeError, match="RANDOM_INVALID"):
        await prepare_discovery(
            _settings(FeishuOnboardingMode.DISCOVERY_PREPARE),
            bot_info_client=_BotInfo(),
            store=store,
            profile_updater=updater,
            now_factory=lambda: NOW,
            token_hex=lambda _: "a" * 32,
        )
    assert not paths.session.exists()


def test_default_disabled_settings_do_not_request_credentials() -> None:
    class _NoCredentialReads(Mapping[str, str]):
        def __getitem__(self, key: str) -> str:
            if key in {"FEISHU_APP_ID", "FEISHU_APP_SECRET", "DB_URL"}:
                raise AssertionError("disabled configuration read a credential")
            raise KeyError(key)

        def __iter__(self) -> Iterator[str]:
            return iter(())

        def __len__(self) -> int:
            return 0

    settings = FeishuOnboardingSettings.from_environment(
        FeishuOnboardingMode.DISCOVERY_PREPARE,
        _NoCredentialReads(),
    )
    assert settings.enabled is False
    assert "synthetic" not in repr(settings)


def test_settings_require_both_gates_exact_mode_and_stopped_worker() -> None:
    base = {
        "APP_ENV": "feishu_worker",
        "FEISHU_LIVE_VERIFY_ENABLED": "true",
        "FEISHU_LIVE_PROFILE": ".env.task011a.local",
        "FEISHU_ONBOARDING_ENABLED": "true",
        "FEISHU_LIVE_MODE": "discovery-prepare",
        "FEISHU_WORKER_ENABLED": "false",
        "FEISHU_OUTBOUND_ENABLED": "false",
        "FEISHU_PROVISION_FETCH_BOT_INFO": "true",
        "FEISHU_APP_ID": "cli_synthetic_app",
        "FEISHU_APP_SECRET": "synthetic-secret-never-real",
    }
    assert FeishuOnboardingSettings.from_environment(
        FeishuOnboardingMode.DISCOVERY_PREPARE, base
    ).enabled
    for key, value in (
        ("FEISHU_ONBOARDING_ENABLED", "false"),
        ("FEISHU_LIVE_MODE", "discovery-capture"),
        ("FEISHU_WORKER_ENABLED", "true"),
        ("FEISHU_OUTBOUND_ENABLED", "true"),
    ):
        candidate = {**base, key: value}
        with pytest.raises(FeishuOnboardingRuntimeError):
            FeishuOnboardingSettings.from_environment(
                FeishuOnboardingMode.DISCOVERY_PREPARE,
                candidate,
            )


def _prepared_store(tmp_path: Path) -> tuple[OnboardingPrivateStore, OnboardingLocalPaths]:
    paths, _, store, _ = _state(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    store.write_prepared(
        transition.session,
        onboarding_evidence(
            transition,
            mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
        ),
    )
    return store, paths


def _captured_recovery_state(
    tmp_path: Path,
    *,
    recovery_now: datetime,
    profile_mode: str | None,
) -> tuple[
    OnboardingLocalPaths,
    _Acl,
    OnboardingPrivateStore,
    AtomicProfileUpdater,
]:
    paths, acl, _, _ = _state(tmp_path)
    profile = paths.profile.read_bytes()
    mode_line = b"FEISHU_LIVE_MODE=discovery-prepare\n"
    replacement = (
        b""
        if profile_mode is None
        else f"FEISHU_LIVE_MODE={profile_mode}\n".encode()
    )
    paths.profile.write_bytes(profile.replace(mode_line, replacement))
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
        now_factory=lambda: recovery_now,
    )
    updater = AtomicProfileUpdater(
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
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    callback(
        _event(
            prepared.session.direct_challenge,
            event_id="evt_synthetic_rearm_direct",
            message_id="om_synthetic_rearm_direct",
            chat_type="p2p",
        )
    )
    callback(
        _event(
            prepared.session.group_challenge,
            event_id="evt_synthetic_rearm_group",
            message_id="om_synthetic_rearm_group",
            chat_type="group",
            mention="ou_synthetic_bot",
        )
    )
    assert store.read_current()[0].state is FeishuOnboardingState.CAPTURED
    return paths, acl, store, updater


def _event(
    text: str,
    *,
    event_id: str,
    message_id: str,
    chat_type: str,
    sender: str = "ou_synthetic_user",
    tenant: str = "tenant_synthetic",
    sender_tenant: str | None = None,
    app_id: str = "cli_synthetic_app",
    sender_type: str = "user",
    mention: str | None = None,
) -> dict[str, object]:
    timestamp = str(int(NOW.timestamp() * 1000))
    mentions: list[dict[str, object]] = []
    wire_text = text
    if mention is not None:
        wire_text = f"@_user_1 {text}"
        mentions.append(
            {
                "key": "@_user_1",
                "id": {"open_id": mention},
                "name": "synthetic bot",
                "tenant_key": tenant,
            }
        )
    return {
        "schema": "2.0",
        "header": {
            "event_id": event_id,
            "event_type": "im.message.receive_v1",
            "create_time": timestamp,
            "app_id": app_id,
            "tenant_key": tenant,
        },
        "event": {
            "sender": {
                "sender_id": {"open_id": sender},
                "sender_type": sender_type,
                "tenant_key": sender_tenant or tenant,
            },
            "message": {
                "message_id": message_id,
                "create_time": int(timestamp),
                "chat_id": "oc_synthetic_group" if chat_type == "group" else "oc_synthetic_p2p",
                "chat_type": chat_type,
                "message_type": "text",
                "content": json.dumps({"text": wire_text}),
                "mentions": mentions,
            },
        },
    }


def test_callback_captures_direct_and_explicit_group_mention_without_raw_payload(
    tmp_path: Path,
) -> None:
    store, paths = _prepared_store(tmp_path)
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    session, _ = store.read_current()
    callback(
        _event(
            session.direct_challenge,
            event_id="evt_synthetic_direct",
            message_id="om_synthetic_direct",
            chat_type="p2p",
        )
    )
    callback(
        _event(
            session.group_challenge,
            event_id="evt_synthetic_group",
            message_id="om_synthetic_group",
            chat_type="group",
            mention="ou_synthetic_bot",
        )
    )
    captured, evidence = store.read_current()
    assert captured.state is FeishuOnboardingState.CAPTURED
    assert evidence.status_code.value == "FEISHU_DISCOVERY_CAPTURED"
    assert evidence.counts.direct_captures == evidence.counts.group_captures == 1
    all_local = b"".join(
        path.read_bytes()
        for path in (paths.session, paths.challenge, paths.evidence)
    )
    assert b"synthetic bot" not in all_local
    assert b"@_user_1" not in all_local


def test_callback_accepts_fixed_bounded_server_clock_lead(tmp_path: Path) -> None:
    store, _ = _prepared_store(tmp_path)
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    session, _ = store.read_current()
    event = _event(
        session.direct_challenge,
        event_id="evt_synthetic_clock_lead",
        message_id="om_synthetic_clock_lead",
        chat_type="p2p",
    )
    timestamp = int((NOW + timedelta(seconds=1, milliseconds=200)).timestamp() * 1000)
    header = cast(dict[str, object], event["header"])
    event_body = cast(dict[str, object], event["event"])
    message = cast(dict[str, object], event_body["message"])
    header["create_time"] = str(timestamp)
    message["create_time"] = timestamp
    callback(event)
    captured, evidence = store.read_current()
    assert captured.state is FeishuOnboardingState.CAPTURING
    assert evidence.status_code is FeishuOnboardingStatusCode.DISCOVERY_PARTIAL
    assert evidence.rejection_reason is None


def test_callback_ignores_ordinary_message_and_exact_replay_is_idempotent(
    tmp_path: Path,
) -> None:
    store, _ = _prepared_store(tmp_path)
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    callback(
        _event(
            "ordinary message",
            event_id="evt_synthetic_ordinary",
            message_id="om_synthetic_ordinary",
            chat_type="p2p",
        )
    )
    session, _ = store.read_current()
    assert session.state is FeishuOnboardingState.PREPARED
    direct = _event(
        session.direct_challenge,
        event_id="evt_synthetic_direct",
        message_id="om_synthetic_direct",
        chat_type="p2p",
    )
    callback(direct)
    callback(direct)
    replayed, evidence = store.read_current()
    assert replayed.state is FeishuOnboardingState.CAPTURING
    assert evidence.counts.replays == 1


def test_capture_generation_failure_invalidates_session_and_requires_recovery(
    tmp_path: Path,
) -> None:
    paths, acl, prepared_store, _ = _state(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    prepared_store.write_prepared(
        transition.session,
        onboarding_evidence(
            transition,
            mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
        ),
    )
    replacements = 0

    def fail_session_replace(source: Path, destination: Path) -> None:
        nonlocal replacements
        replacements += 1
        if replacements == 2:
            raise OSError("synthetic interrupted capture commit")
        os.replace(source, destination)

    failing_store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
        replace=fail_session_replace,
    )
    callback = FeishuDiscoveryCallback(
        store=failing_store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    with pytest.raises(FeishuOnboardingRuntimeError, match="CALLBACK_RETRY"):
        callback(
            _event(
                transition.session.direct_challenge,
                event_id="evt_synthetic_interrupted",
                message_id="om_synthetic_interrupted",
                chat_type="p2p",
            )
        )
    assert not paths.session.exists()
    assert paths.onboarding_recovery.exists()
    assert failing_store.recover().value == "FEISHU_ONBOARDING_RECOVERED"
    assert not any(
        path.exists() for path in (paths.session, paths.challenge, paths.evidence)
    )


def test_conflict_reason_commit_failure_cannot_surface_as_complete_generation(
    tmp_path: Path,
) -> None:
    paths, acl, prepared_store, _ = _state(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    prepared_store.write_prepared(
        transition.session,
        onboarding_evidence(
            transition,
            mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
        ),
    )
    replacements = 0

    def fail_session_replace(source: Path, destination: Path) -> None:
        nonlocal replacements
        replacements += 1
        if replacements == 2:
            raise OSError("synthetic interrupted conflict commit")
        os.replace(source, destination)

    failing_store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
        replace=fail_session_replace,
    )
    callback = FeishuDiscoveryCallback(
        store=failing_store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    with pytest.raises(FeishuOnboardingRuntimeError, match="CALLBACK_RETRY"):
        callback(
            _event(
                transition.session.direct_challenge,
                event_id="evt_synthetic_conflict_interrupted",
                message_id="om_synthetic_conflict_interrupted",
                chat_type="p2p",
                app_id="cli_synthetic_other",
            )
        )
    with pytest.raises(FeishuOnboardingLocalError, match="RECOVERY_REQUIRED"):
        failing_store.read_current()
    assert failing_store.recover().value == "FEISHU_ONBOARDING_RECOVERED"
    assert not any(
        path.exists() for path in (paths.session, paths.challenge, paths.evidence)
    )


def test_second_challenge_requires_same_sender_and_event_window(tmp_path: Path) -> None:
    store, _ = _prepared_store(tmp_path)
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    session, _ = store.read_current()
    callback(
        _event(
            session.direct_challenge,
            event_id="evt_synthetic_direct",
            message_id="om_synthetic_direct",
            chat_type="p2p",
        )
    )
    callback(
        _event(
            session.group_challenge,
            event_id="evt_synthetic_group",
            message_id="om_synthetic_group",
            chat_type="group",
            sender="ou_synthetic_other",
            mention="ou_synthetic_bot",
        )
    )
    conflicted, _ = store.read_current()
    assert conflicted.state is FeishuOnboardingState.CONFLICT

    expired_store, _ = _prepared_store(tmp_path / "expired")
    expired_callback = FeishuDiscoveryCallback(
        store=expired_store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: datetime(2026, 8, 12, 8, 6, tzinfo=UTC),
    )
    expired_session, _ = expired_store.read_current()
    expired_callback(
        _event(
            expired_session.direct_challenge,
            event_id="evt_synthetic_expired",
            message_id="om_synthetic_expired",
            chat_type="p2p",
        )
    )
    expired, _ = expired_store.read_current()
    assert expired.state is FeishuOnboardingState.EXPIRED


@pytest.mark.parametrize(
    ("overrides", "chat_type", "mention", "reason"),
    [
        (
            {"app_id": "cli_synthetic_other"},
            "p2p",
            None,
            FeishuOnboardingRejectionReason.APP_MISMATCH,
        ),
        (
            {"sender_tenant": "tenant_synthetic_other"},
            "p2p",
            None,
            FeishuOnboardingRejectionReason.HEADER_SENDER_TENANT_MISMATCH,
        ),
        (
            {"sender_type": "bot"},
            "p2p",
            None,
            FeishuOnboardingRejectionReason.SENDER_TYPE,
        ),
        (
            {},
            "group",
            "ou_synthetic_wrong",
            FeishuOnboardingRejectionReason.GROUP_BOT_MENTION_SET_MISMATCH,
        ),
    ],
)
def test_matched_but_invalid_challenge_commits_terminal_conflict(
    tmp_path: Path,
    overrides: dict[str, str],
    chat_type: str,
    mention: str | None,
    reason: FeishuOnboardingRejectionReason,
) -> None:
    store, _ = _prepared_store(tmp_path)
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    session, _ = store.read_current()
    callback(
        _event(
            session.direct_challenge if chat_type == "p2p" else session.group_challenge,
            event_id="evt_synthetic_invalid",
            message_id="om_synthetic_invalid",
            chat_type=chat_type,
            mention=mention,
            **overrides,
        )
    )
    conflicted, evidence = store.read_current()
    assert conflicted.state is FeishuOnboardingState.CONFLICT
    assert evidence.status_code.value == "FEISHU_DISCOVERY_CONFLICT"
    assert evidence.rejection_reason is reason


def test_unknown_normalization_is_fixed_conflict_but_ordinary_text_is_ignored(
    tmp_path: Path,
) -> None:
    store, _ = _prepared_store(tmp_path)
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    callback(
        _event(
            "ordinary message",
            event_id="evt_synthetic_ordinary",
            message_id="om_synthetic_ordinary",
            chat_type="p2p",
        )
    )
    assert store.read_current()[1].rejection_reason is None
    callback({"synthetic": "invalid normalized shape"})
    session, evidence = store.read_current()
    assert session.state is FeishuOnboardingState.CONFLICT
    assert evidence.rejection_reason is (
        FeishuOnboardingRejectionReason.UNKNOWN_OR_NORMALIZATION
    )


def test_terminal_conflict_reason_survives_concurrent_late_callbacks_and_reload(
    tmp_path: Path,
) -> None:
    store, _ = _prepared_store(tmp_path)
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    session, _ = store.read_current()
    rejected = _event(
        session.direct_challenge,
        event_id="evt_synthetic_rejected",
        message_id="om_synthetic_rejected",
        chat_type="p2p",
        app_id="cli_synthetic_other",
    )
    callback(rejected)
    late = _event(
        session.direct_challenge,
        event_id="evt_synthetic_late",
        message_id="om_synthetic_late",
        chat_type="p2p",
    )

    def invoke_late(event: dict[str, object]) -> None:
        try:
            callback(event)
        except FeishuOnboardingRuntimeError as error:
            assert str(error) == "FEISHU_DISCOVERY_CALLBACK_RETRY"

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(invoke_late, (late, late)))
    persisted, evidence = store.read_current()
    assert persisted.state is FeishuOnboardingState.CONFLICT
    assert evidence.counts.conflicts == 1
    assert evidence.rejection_reason is FeishuOnboardingRejectionReason.APP_MISMATCH


def test_store_reads_legacy_conflict_evidence_without_optional_reason(
    tmp_path: Path,
) -> None:
    store, paths = _prepared_store(tmp_path)
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    session, _ = store.read_current()
    callback(
        _event(
            session.direct_challenge,
            event_id="evt_synthetic_legacy",
            message_id="om_synthetic_legacy",
            chat_type="p2p",
            app_id="cli_synthetic_other",
        )
    )
    payload = json.loads(paths.evidence.read_text(encoding="utf-8"))
    payload.pop("rejection_reason")
    paths.evidence.write_text(
        json.dumps(payload, ensure_ascii=True),
        encoding="utf-8",
    )
    persisted, evidence = store.read_current()
    assert persisted.state is FeishuOnboardingState.CONFLICT
    assert evidence.rejection_reason is None


class _Process:
    def __init__(self, *, return_code: int | None = None) -> None:
        self.return_code = return_code
        self.terminated = False
        self.killed = False
        self.poll_calls = 0

    def poll(self) -> int | None:
        self.poll_calls += 1
        return self.return_code

    def terminate(self) -> None:
        self.terminated = True
        self.return_code = 0

    def kill(self) -> None:
        self.killed = True
        self.return_code = -9

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        assert self.return_code is not None
        return self.return_code


def test_supervisor_reports_child_exit_and_timeout_without_private_sdk_stop(
    tmp_path: Path,
) -> None:
    store, _ = _prepared_store(tmp_path)
    exited = _Process(return_code=2)
    with pytest.raises(FeishuOnboardingRuntimeError, match="CHILD_FAILED"):
        supervise_discovery_capture(
            store=store,
            process_factory=lambda: exited,
            timeout_seconds=5,
            now_factory=lambda: NOW,
        )

    running = _Process()
    clock = [0.0]

    def advance(seconds: float) -> None:
        clock[0] += max(seconds, 0.1)

    assert (
        supervise_discovery_capture(
            store=store,
            process_factory=lambda: running,
            timeout_seconds=1,
            monotonic=lambda: clock[0],
            sleep=advance,
            now_factory=lambda: NOW,
        )
        == "FEISHU_DISCOVERY_TIMEOUT"
    )
    assert running.terminated is True


def test_supervisor_observes_committed_capture_and_terminates_child(
    tmp_path: Path,
) -> None:
    store, _ = _prepared_store(tmp_path)
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    session, _ = store.read_current()

    class _CapturingProcess(_Process):
        emitted = False

        def poll(self) -> int | None:
            if not self.emitted:
                self.emitted = True
                callback(
                    _event(
                        session.direct_challenge,
                        event_id="evt_synthetic_direct",
                        message_id="om_synthetic_direct",
                        chat_type="p2p",
                    )
                )
                callback(
                    _event(
                        session.group_challenge,
                        event_id="evt_synthetic_group",
                        message_id="om_synthetic_group",
                        chat_type="group",
                        mention="ou_synthetic_bot",
                    )
                )
            return super().poll()

    process = _CapturingProcess()
    clock = [0.0]

    def advance(seconds: float) -> None:
        clock[0] += max(seconds, 0.1)

    assert (
        supervise_discovery_capture(
            store=store,
            process_factory=lambda: process,
            timeout_seconds=5,
            monotonic=lambda: clock[0],
            sleep=advance,
            now_factory=lambda: NOW,
        )
        == "FEISHU_DISCOVERY_CAPTURED"
    )
    assert process.terminated is True


class _SequencedStore:
    def __init__(self, responses: list[object]) -> None:
        self.responses = responses
        self.last = responses[-1]

    def read_current(self) -> object:
        response = self.responses.pop(0) if self.responses else self.last
        if isinstance(response, Exception):
            raise response
        return response

    def expire_if_due(
        self,
        *,
        now: datetime,
        reclaim_stale_lock: bool = False,
    ) -> object:
        del now, reclaim_stale_lock
        return self.read_current()


def test_supervisor_retries_only_transient_onboarding_lock_until_commit(
    tmp_path: Path,
) -> None:
    store, _ = _prepared_store(tmp_path)
    prepared = store.read_current()
    callback = FeishuDiscoveryCallback(
        store=store,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    session, _ = prepared
    callback(
        _event(
            session.direct_challenge,
            event_id="evt_synthetic_direct",
            message_id="om_synthetic_direct",
            chat_type="p2p",
        )
    )
    callback(
        _event(
            session.group_challenge,
            event_id="evt_synthetic_group",
            message_id="om_synthetic_group",
            chat_type="group",
            mention="ou_synthetic_bot",
        )
    )
    captured = store.read_current()
    sequence = _SequencedStore(
        [
            prepared,
            FeishuOnboardingLocalError("FEISHU_ONBOARDING_LOCKED"),
            captured,
        ]
    )
    process = _Process()
    clock = [0.0]

    def advance(seconds: float) -> None:
        clock[0] += max(seconds, 0.1)

    assert (
        supervise_discovery_capture(
            store=cast(OnboardingPrivateStore, sequence),
            process_factory=lambda: process,
            timeout_seconds=5,
            monotonic=lambda: clock[0],
            sleep=advance,
            now_factory=lambda: NOW,
        )
        == "FEISHU_DISCOVERY_CAPTURED"
    )
    assert process.poll_calls >= 1
    assert process.terminated is True


def test_supervisor_persistent_lock_times_out_and_nonlock_error_is_not_retried(
    tmp_path: Path,
) -> None:
    store, _ = _prepared_store(tmp_path)
    prepared = store.read_current()
    locked = _SequencedStore(
        [prepared, FeishuOnboardingLocalError("FEISHU_ONBOARDING_LOCKED")]
    )
    process = _Process()
    clock = [0.0]

    def advance(seconds: float) -> None:
        clock[0] += max(seconds, 0.25)

    assert (
        supervise_discovery_capture(
            store=cast(OnboardingPrivateStore, locked),
            process_factory=lambda: process,
            timeout_seconds=1,
            monotonic=lambda: clock[0],
            sleep=advance,
            now_factory=lambda: NOW,
        )
        == "FEISHU_DISCOVERY_TIMEOUT"
    )
    assert process.poll_calls >= 4
    assert process.terminated is True

    unsafe = _SequencedStore(
        [prepared, FeishuOnboardingLocalError("FEISHU_ONBOARDING_RECOVERY_REQUIRED")]
    )
    failing_process = _Process()
    with pytest.raises(FeishuOnboardingLocalError, match="RECOVERY_REQUIRED"):
        supervise_discovery_capture(
            store=cast(OnboardingPrivateStore, unsafe),
            process_factory=lambda: failing_process,
            timeout_seconds=5,
            now_factory=lambda: NOW,
        )
    assert failing_process.terminated is True


def test_supervisor_commits_expiry_then_operator_recovers_and_reprepares(
    tmp_path: Path,
) -> None:
    paths, acl, store, _ = _state(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    store.write_prepared(transition.session, evidence)
    process = _Process()
    monotonic_clock = [0.0]
    utc_clock = [NOW]

    def advance(seconds: float) -> None:
        increment = max(seconds, 100.0)
        monotonic_clock[0] += increment
        utc_clock[0] = datetime.fromtimestamp(
            utc_clock[0].timestamp() + increment,
            tz=UTC,
        )

    assert (
        supervise_discovery_capture(
            store=store,
            process_factory=lambda: process,
            timeout_seconds=600,
            monotonic=lambda: monotonic_clock[0],
            sleep=advance,
            now_factory=lambda: utc_clock[0],
        )
        == "FEISHU_DISCOVERY_EXPIRED"
    )
    expired, expired_evidence = store.read_current()
    assert expired.state is FeishuOnboardingState.EXPIRED
    assert expired_evidence.status_code.value == "FEISHU_DISCOVERY_EXPIRED"
    recovering = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
        now_factory=lambda: utc_clock[0],
    )
    assert recover_onboarding(recovering) == "FEISHU_ONBOARDING_RECOVERED"
    recovering.write_prepared(transition.session, evidence)
    assert recovering.read_prepared()[0].state is FeishuOnboardingState.PREPARED


def test_supervisor_reclaims_child_crash_lock_before_committing_expiry(
    tmp_path: Path,
) -> None:
    paths, acl, store, _ = _state(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    store.write_prepared(
        transition.session,
        onboarding_evidence(
            transition,
            mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
        ),
    )

    class _CommitCrashProcess(_Process):
        acquired = False

        def poll(self) -> int | None:
            result = super().poll()
            if not self.acquired and result is None:
                self.acquired = True
                acl.secure_acquire_lock(paths.onboarding_lock, b"partial")
            return result

        def terminate(self) -> None:
            self.terminated = True
            self.return_code = 0
            acl.active_locks.discard(paths.onboarding_lock)

    process = _CommitCrashProcess()
    monotonic_clock = [0.0]
    utc_clock = [NOW]

    def advance(seconds: float) -> None:
        increment = max(seconds, 300.0)
        monotonic_clock[0] += increment
        utc_clock[0] = datetime.fromtimestamp(
            utc_clock[0].timestamp() + increment,
            tz=UTC,
        )

    assert (
        supervise_discovery_capture(
            store=store,
            process_factory=lambda: process,
            timeout_seconds=300,
            monotonic=lambda: monotonic_clock[0],
            sleep=advance,
            now_factory=lambda: utc_clock[0],
        )
        == "FEISHU_DISCOVERY_EXPIRED"
    )
    session, evidence = store.read_current()
    assert session.state is FeishuOnboardingState.EXPIRED
    assert evidence.status_code.value == "FEISHU_DISCOVERY_EXPIRED"
    assert not paths.onboarding_lock.exists()


def test_supervisor_kills_a_child_that_ignores_public_terminate(tmp_path: Path) -> None:
    store, _ = _prepared_store(tmp_path)

    class _HungProcess(_Process):
        def terminate(self) -> None:
            self.terminated = True

        def wait(self, timeout: float | None = None) -> int:
            del timeout
            if not self.killed:
                raise TimeoutError
            return -9

    process = _HungProcess()
    clock = [0.0]

    def advance(seconds: float) -> None:
        clock[0] += max(seconds, 0.1)

    assert (
        supervise_discovery_capture(
            store=store,
            process_factory=lambda: process,
            timeout_seconds=1,
            monotonic=lambda: clock[0],
            sleep=advance,
            now_factory=lambda: NOW,
        )
        == "FEISHU_DISCOVERY_TIMEOUT"
    )
    assert process.terminated is process.killed is True


def test_sdk_child_constructs_one_error_log_client_and_only_p2_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import apps.feishu_worker.onboarding as onboarding_module

    registrations: list[tuple[str, object]] = []
    clients: list[object] = []

    class _Builder:
        def register_p2_im_message_receive_v1(self, callback: object) -> _Builder:
            registrations.append(("p2.im.message.receive_v1", callback))
            return self

        def build(self) -> _Builder:
            return self

    class _Dispatcher:
        @staticmethod
        def builder(first: str, second: str) -> _Builder:
            assert (first, second) == ("", "")
            return _Builder()

    class _Client:
        def __init__(self, app_id: str, app_secret: str, **kwargs: object) -> None:
            assert app_id == "cli_synthetic_app"
            assert app_secret == "synthetic-secret-never-real"
            assert kwargs["log_level"] == "ERROR"
            clients.append(self)

        def start(self) -> None:
            return None

    lark = SimpleNamespace(
        EventDispatcherHandler=_Dispatcher,
        ws=SimpleNamespace(Client=_Client),
        LogLevel=SimpleNamespace(ERROR="ERROR", INFO="RAW_INFO", DEBUG="RAW_DEBUG"),
        JSON=SimpleNamespace(marshal=lambda value: json.dumps(value)),
    )
    bindings = LarkSdkBindings(lark, object(), object(), object(), object())
    monkeypatch.setattr(onboarding_module, "load_lark_sdk_bindings", lambda: bindings)
    onboarding_module.run_discovery_sdk_child(
        _settings(FeishuOnboardingMode.DISCOVERY_CAPTURE)
    )
    assert len(clients) == 1
    assert [name for name, _ in registrations] == ["p2.im.message.receive_v1"]


def test_launcher_uses_exact_profile_and_scrubs_ambient_overrides() -> None:
    calls: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def runner(
        command: object,
        environ: object,
    ) -> subprocess.CompletedProcess[str]:
        args = tuple(cast(list[str], command))
        clean = dict(cast(dict[str, str], environ))
        calls.append((args, clean))
        if "onboarding-reconcile-db-ssl" in args:
            status = (
                "FEISHU_ONBOARDING_DB_SSL_RECONCILE_IMPORT_READY"
                if clean.get("TASK011A_DB_SSL_RECONCILE_IMPORT_PROBE") == "true"
                else "FEISHU_ONBOARDING_DB_SSL_RECONCILED"
            )
            return subprocess.CompletedProcess(args, 0, stdout=status, stderr="")
        if "onboarding-finalize" in args:
            status = (
                "FEISHU_ONBOARDING_FINALIZE_IMPORT_READY"
                if clean.get("TASK011A_FINALIZE_IMPORT_PROBE") == "true"
                else "FEISHU_ONBOARDING_FINALIZED"
            )
            return subprocess.CompletedProcess(args, 0, stdout=status, stderr="")
        status = next(
            status
            for mode, status in {
                "profile-harden": "FEISHU_PROFILE_HARDENED",
                "discovery-prepare": "FEISHU_DISCOVERY_READY",
                "onboarding-status": "FEISHU_ONBOARDING_NOT_PREPARED",
                "recover": "FEISHU_ONBOARDING_NO_RECOVERY",
            }.items()
            if mode in args
        )
        return subprocess.CompletedProcess(args, 0, stdout=status, stderr="")

    ambient = {
        "PATH": "synthetic-os-path",
        "APP_ENV": "ambient-sentinel",
        "FEISHU_APP_SECRET": "ambient-secret",
        "DB_URL": "ambient-db",
        "TASK011A_FINALIZE_IMPORT_PROBE": "ambient-probe",
        "TASK011A_DB_SSL_RECONCILE_IMPORT_PROBE": "ambient-reconcile-probe",
        "UV_ENV_FILE": "other-profile",
    }
    for command in (
        "profile-harden",
        "discovery-prepare",
        "onboarding-finalize",
        "onboarding-reconcile-db-ssl",
        "onboarding-status",
        "recover",
    ):
        result = launch_onboarding(
            command,
            profile_exists=lambda _: True,
            profile_is_ignored=lambda _: True,
            runner=runner,
            task003_environment_loader=lambda: {
                "DB_MIGRATION_URL": "synthetic-allowed-migration",
                "DB_URL": "synthetic-allowed-runtime",
                "DB_RUNTIME_ROLE": "synthetic_allowed_role",
                "DB_SSL_MODE": "require",
            },
            environ=ambient,
        )
        assert result.exit_code == 0
    harden_command, harden_env = calls[0]
    prepare_command, prepare_env = calls[1]
    finalize_probe_command, finalize_probe_env = calls[2]
    finalize_command, finalize_env = calls[3]
    reconcile_probe_command, reconcile_probe_env = calls[4]
    reconcile_command, reconcile_env = calls[5]
    status_command, status_env = calls[6]
    recover_command, recover_env = calls[7]
    assert "--env-file" not in harden_command
    assert "--env-file" not in status_command
    assert "--env-file" not in recover_command
    assert prepare_command[prepare_command.index("--env-file") + 1] == (
        ".env.task011a.local"
    )
    assert finalize_command[finalize_command.index("--env-file") + 1] == (
        ".env.task011a.local"
    )
    assert finalize_probe_command == finalize_command
    assert reconcile_command[reconcile_command.index("--env-file") + 1] == (
        ".env.task011a.local"
    )
    assert reconcile_probe_command == reconcile_command
    assert harden_env == prepare_env == status_env == recover_env == {
        "PATH": "synthetic-os-path"
    }
    assert finalize_env == {
        "PATH": "synthetic-os-path",
        "DB_MIGRATION_URL": "synthetic-allowed-migration",
        "DB_URL": "synthetic-allowed-runtime",
        "DB_RUNTIME_ROLE": "synthetic_allowed_role",
        "DB_SSL_MODE": "require",
    }
    assert reconcile_env == finalize_env
    assert finalize_probe_env == {
        "PATH": "synthetic-os-path",
        "TASK011A_FINALIZE_IMPORT_PROBE": "true",
    }
    assert reconcile_probe_env == {
        "PATH": "synthetic-os-path",
        "TASK011A_DB_SSL_RECONCILE_IMPORT_PROBE": "true",
    }


def test_launcher_missing_profile_and_unrecognized_child_output_fail_closed() -> None:
    missing = launch_onboarding(
        "discovery-prepare",
        profile_exists=lambda _: False,
        profile_is_ignored=lambda _: True,
    )
    assert (missing.exit_code, missing.status_code) == (
        2,
        "FEISHU_PROFILE_NOT_PROVISIONED",
    )

    def unsafe_runner(
        command: object,
        environ: object,
    ) -> subprocess.CompletedProcess[str]:
        del environ
        return subprocess.CompletedProcess(
            cast(list[str], command),
            2,
            stdout="FEISHU_UNKNOWN_CHILD_STATUS",
            stderr="",
        )

    rejected = launch_onboarding(
        "discovery-prepare",
        profile_exists=lambda _: True,
        profile_is_ignored=lambda _: True,
        runner=unsafe_runner,
        environ={},
    )
    assert rejected.status_code == "FEISHU_ONBOARDING_OPERATION_FAILED"


def test_finalize_launcher_reports_only_fixed_task003_failures() -> None:
    def ready_runner(
        command: object,
        environ: object,
    ) -> subprocess.CompletedProcess[str]:
        del environ
        return subprocess.CompletedProcess(
            cast(list[str], command),
            0,
            stdout="FEISHU_ONBOARDING_FINALIZE_IMPORT_READY",
            stderr="",
        )

    def fail_allowlist() -> Mapping[str, str]:
        raise RuntimeError("FEISHU_TASK003_PROFILE_INVALID")

    failed = launch_onboarding(
        "onboarding-finalize",
        profile_exists=lambda _: True,
        profile_is_ignored=lambda _: True,
        runner=ready_runner,
        task003_environment_loader=fail_allowlist,
        environ={"DB_URL": "ambient-database-must-be-removed"},
    )
    assert (failed.exit_code, failed.status_code) == (
        2,
        "FEISHU_TASK003_PROFILE_INVALID",
    )

    invalid_shape = launch_onboarding(
        "onboarding-finalize",
        profile_exists=lambda _: True,
        profile_is_ignored=lambda _: True,
        runner=ready_runner,
        task003_environment_loader=lambda: {"DB_URL": "synthetic-incomplete"},
        environ={},
    )
    assert invalid_shape.status_code == "FEISHU_ONBOARDING_OPERATION_FAILED"


def test_finalize_disabled_probe_never_reads_task003_allowlist() -> None:
    calls = 0

    def forbidden_allowlist() -> Mapping[str, str]:
        nonlocal calls
        calls += 1
        raise AssertionError("disabled finalize read TASK-003")

    def disabled_runner(
        command: object,
        environ: object,
    ) -> subprocess.CompletedProcess[str]:
        clean = cast(Mapping[str, str], environ)
        assert clean == {"TASK011A_FINALIZE_IMPORT_PROBE": "true"}
        return subprocess.CompletedProcess(
            cast(list[str], command),
            2,
            stdout="FEISHU_ONBOARDING_DISABLED",
            stderr="",
        )

    result = launch_onboarding(
        "onboarding-finalize",
        profile_exists=lambda _: True,
        profile_is_ignored=lambda _: True,
        runner=disabled_runner,
        task003_environment_loader=forbidden_allowlist,
        environ={"DB_URL": "ambient-database-must-be-removed"},
    )
    assert result.status_code == "FEISHU_ONBOARDING_DISABLED"
    assert calls == 0


def test_reconcile_failed_probe_never_reads_task003_allowlist() -> None:
    reads = 0

    def forbidden_allowlist() -> Mapping[str, str]:
        nonlocal reads
        reads += 1
        raise AssertionError("blocked reconcile read TASK-003")

    def blocked_runner(
        command: object,
        environ: object,
    ) -> subprocess.CompletedProcess[str]:
        clean = cast(Mapping[str, str], environ)
        assert clean == {"TASK011A_DB_SSL_RECONCILE_IMPORT_PROBE": "true"}
        return subprocess.CompletedProcess(
            cast(list[str], command),
            2,
            stdout="FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED",
            stderr="",
        )

    result = launch_onboarding(
        "onboarding-reconcile-db-ssl",
        profile_exists=lambda _: True,
        profile_is_ignored=lambda _: True,
        runner=blocked_runner,
        task003_environment_loader=forbidden_allowlist,
        environ={"DB_URL": "ambient-database-must-be-removed"},
    )
    assert result.status_code == "FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED"
    assert reads == 0


def test_finalize_non_captured_or_recovery_probe_never_reads_task003() -> None:
    for fixed_status in (
        "FEISHU_ONBOARDING_FINALIZE_FAILED",
        "FEISHU_ONBOARDING_DISABLED",
    ):
        reads = 0

        def forbidden_allowlist() -> Mapping[str, str]:
            nonlocal reads
            reads += 1
            raise AssertionError("blocked generation read TASK-003")

        def blocked_runner(
            command: object,
            environ: object,
            status: str = fixed_status,
        ) -> subprocess.CompletedProcess[str]:
            assert cast(Mapping[str, str], environ) == {
                "TASK011A_FINALIZE_IMPORT_PROBE": "true"
            }
            return subprocess.CompletedProcess(
                cast(list[str], command),
                2,
                stdout=status,
                stderr="",
            )

        result = launch_onboarding(
            "onboarding-finalize",
            profile_exists=lambda _: True,
            profile_is_ignored=lambda _: True,
            runner=blocked_runner,
            task003_environment_loader=forbidden_allowlist,
            environ={},
        )
        assert result.status_code == fixed_status
        assert reads == 0


def test_finalize_replay_probe_never_reads_task003_or_runs_second_child() -> None:
    reads = 0
    child_calls = 0

    def forbidden_allowlist() -> Mapping[str, str]:
        nonlocal reads
        reads += 1
        raise AssertionError("finalized replay read TASK-003")

    def replay_runner(
        command: object,
        environ: object,
    ) -> subprocess.CompletedProcess[str]:
        nonlocal child_calls
        child_calls += 1
        assert cast(Mapping[str, str], environ) == {
            "TASK011A_FINALIZE_IMPORT_PROBE": "true"
        }
        return subprocess.CompletedProcess(
            cast(list[str], command),
            0,
            stdout="FEISHU_ONBOARDING_FINALIZE_REPLAY_READY",
            stderr="",
        )

    result = launch_onboarding(
        "onboarding-finalize",
        profile_exists=lambda _: True,
        profile_is_ignored=lambda _: True,
        runner=replay_runner,
        task003_environment_loader=forbidden_allowlist,
        environ={},
    )
    assert (result.exit_code, result.status_code) == (
        0,
        "FEISHU_ONBOARDING_FINALIZE_REPLAYED",
    )
    assert child_calls == 1
    assert reads == 0


def test_profile_harden_sets_only_managed_gates_after_acl_harden(
    tmp_path: Path,
) -> None:
    paths, acl, _, _ = _state(tmp_path)
    before = paths.profile.read_bytes()
    assert profile_harden(paths=paths, acl=acl, ignored=_Ignored()) == (
        "FEISHU_PROFILE_HARDENED"
    )
    after = paths.profile.read_bytes()
    assert acl.events.index(("harden", paths.profile.name)) < next(
        index
        for index, event in enumerate(acl.events)
        if event == ("create", paths.profile_temporary.name)
    )
    assert b"FEISHU_APP_SECRET=synthetic-secret-never-real\n" in before
    assert b"FEISHU_APP_SECRET=synthetic-secret-never-real\n" in after
    assert b"FEISHU_ONBOARDING_ENABLED=true\n" in after
    assert b"FEISHU_LIVE_MODE=discovery-prepare\n" in after
    assert b"FEISHU_PROVISION_FETCH_BOT_INFO=true\n" in after


def test_status_and_explicit_recover_never_overwrite_a_valid_generation(
    tmp_path: Path,
) -> None:
    paths, _, store, _ = _state(tmp_path)
    assert onboarding_status(store) == "FEISHU_ONBOARDING_NOT_PREPARED"
    assert recover_onboarding(store) == "FEISHU_ONBOARDING_NO_RECOVERY"

    prepared, _ = _prepared_store(tmp_path / "prepared")
    assert onboarding_status(prepared) == "FEISHU_DISCOVERY_READY"
    assert recover_onboarding(prepared) == "FEISHU_ONBOARDING_NO_RECOVERY"

    paths.private_directory.mkdir(exist_ok=True)
    paths.challenge.write_bytes(b"synthetic-incomplete")
    assert recover_onboarding(store) == "FEISHU_ONBOARDING_RECOVERED"
    assert not paths.challenge.exists()


def test_status_atomically_expires_prepared_and_partial_without_supervisor(
    tmp_path: Path,
) -> None:
    for name, make_partial in (("prepared", False), ("partial", True)):
        paths, acl, _, _ = _state(tmp_path / name)
        clock = [NOW]
        store = OnboardingPrivateStore(
            paths=paths,
            acl=acl,
            ignore_checker=_Ignored(),
            now_factory=_clock_reader(clock),
        )
        transition = prepare_onboarding_session(
            session_id="1" * 32,
            expected_app_id="cli_synthetic_app",
            expected_bot_open_id="ou_synthetic_bot",
            direct_nonce="a" * 32,
            group_nonce="b" * 32,
            issued_at=NOW,
            ttl_seconds=300,
        )
        store.write_prepared(
            transition.session,
            onboarding_evidence(
                transition,
                mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
            ),
        )
        assert onboarding_status(store) == "FEISHU_DISCOVERY_READY"
        if make_partial:
            callback = FeishuDiscoveryCallback(
                store=store,
                sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
                now_factory=lambda: NOW,
            )
            callback(
                _event(
                    transition.session.direct_challenge,
                    event_id="evt_synthetic_status_partial",
                    message_id="om_synthetic_status_partial",
                    chat_type="p2p",
                )
            )
            assert onboarding_status(store) == "FEISHU_DISCOVERY_PARTIAL"
        clock[0] = datetime(2026, 8, 12, 8, 5, tzinfo=UTC)
        assert onboarding_status(store) == "FEISHU_DISCOVERY_EXPIRED"
        expired, evidence = store.read_current()
        assert expired.state is FeishuOnboardingState.EXPIRED
        assert evidence.status_code.value == "FEISHU_DISCOVERY_EXPIRED"


def test_status_does_not_reclaim_an_active_writer_lock(tmp_path: Path) -> None:
    paths, acl, store, _ = _state(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    store.write_prepared(
        transition.session,
        onboarding_evidence(
            transition,
            mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
        ),
    )
    lease = acl.secure_acquire_lock(paths.onboarding_lock, b"active")
    try:
        with pytest.raises(FeishuOnboardingRuntimeError, match="STATUS_FAILED"):
            onboarding_status(store)
        assert paths.onboarding_lock.exists()
    finally:
        lease.release()


def test_public_recover_includes_profile_update_journal_without_loading_env(
    tmp_path: Path,
) -> None:
    paths, _, store, updater = _state(tmp_path)
    original = paths.profile.read_bytes()
    replacement = original.replace(
        b"FEISHU_TENANT_KEY=\n",
        b"FEISHU_TENANT_KEY=tenant_synthetic\n",
    )
    paths.private_directory.mkdir(exist_ok=True)
    paths.profile_temporary.write_bytes(replacement)
    paths.profile_recovery.write_text(
        json.dumps(
            {
                "schema_version": "task011a.profile-recovery.v1",
                "old_sha256": hashlib.sha256(original).hexdigest(),
                "new_sha256": hashlib.sha256(replacement).hexdigest(),
            }
        ),
        encoding="ascii",
    )
    assert recover_onboarding(store, updater) == "FEISHU_ONBOARDING_RECOVERED"
    assert paths.profile.read_bytes() == original
    assert not paths.profile_temporary.exists()
    assert not paths.profile_recovery.exists()


def test_conflict_is_recoverable_but_captured_generation_is_protected(
    tmp_path: Path,
) -> None:
    conflicted, _ = _prepared_store(tmp_path / "conflicted")
    conflict_callback = FeishuDiscoveryCallback(
        store=conflicted,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    session, _ = conflicted.read_current()
    conflict_callback(
        _event(
            session.direct_challenge,
            event_id="evt_synthetic_conflict",
            message_id="om_synthetic_conflict",
            chat_type="p2p",
            app_id="cli_synthetic_other",
        )
    )
    assert conflicted.read_current()[0].state is FeishuOnboardingState.CONFLICT
    assert recover_onboarding(conflicted) == "FEISHU_ONBOARDING_RECOVERED"
    conflicted.write_prepared(
        session,
        onboarding_evidence(
            prepare_onboarding_session(
                session_id=session.session_id,
                expected_app_id=session.expected_app_id,
                expected_bot_open_id=session.expected_bot_open_id,
                direct_nonce=session.direct_nonce,
                group_nonce=session.group_nonce,
                issued_at=session.issued_at,
                ttl_seconds=300,
            ),
            mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
        ),
    )

    captured, _ = _prepared_store(tmp_path / "captured")
    capture_callback = FeishuDiscoveryCallback(
        store=captured,
        sdk_marshaller=cast(FeishuSdkMarshaller, lambda value: value),
        now_factory=lambda: NOW,
    )
    capture_session, _ = captured.read_current()
    capture_callback(
        _event(
            capture_session.direct_challenge,
            event_id="evt_synthetic_direct_protected",
            message_id="om_synthetic_direct_protected",
            chat_type="p2p",
        )
    )
    capture_callback(
        _event(
            capture_session.group_challenge,
            event_id="evt_synthetic_group_protected",
            message_id="om_synthetic_group_protected",
            chat_type="group",
            mention="ou_synthetic_bot",
        )
    )
    assert captured.read_current()[0].state is FeishuOnboardingState.CAPTURED
    assert recover_onboarding(captured) == "FEISHU_ONBOARDING_NO_RECOVERY"
    assert captured.read_current()[0].state is FeishuOnboardingState.CAPTURED

    captured_paths = OnboardingLocalPaths.for_test(tmp_path / "captured")
    finalized_transition = finalize_onboarding_session(
        captured.read_current()[0],
        profile_sha256="f" * 64,
        now=NOW,
    )
    finalized_evidence = onboarding_evidence(
        finalized_transition,
        mode=FeishuOnboardingMode.ONBOARDING_FINALIZE,
    )
    captured_paths.session.write_text(
        finalized_transition.session.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )
    captured_paths.evidence.write_text(
        finalized_evidence.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )
    assert captured.read_current()[0].state is FeishuOnboardingState.FINALIZED
    assert recover_onboarding(captured) == "FEISHU_ONBOARDING_NO_RECOVERY"


@pytest.mark.asyncio
async def test_expired_captured_discovery_mode_rearms_and_allows_new_prepare(
    tmp_path: Path,
) -> None:
    paths, _, store, updater = _captured_recovery_state(
        tmp_path,
        recovery_now=NOW + timedelta(seconds=300),
        profile_mode="discovery-capture",
    )
    previous_session = store.read_current()[0].session_id
    assert store.recover().value == "FEISHU_ONBOARDING_NO_RECOVERY"
    assert recover_onboarding(store, updater) == "FEISHU_ONBOARDING_RECOVERED"
    assert onboarding_status(store) == "FEISHU_ONBOARDING_NOT_PREPARED"
    values = iter(("9" * 32, "c" * 32, "d" * 32))
    assert await prepare_discovery(
        _settings(FeishuOnboardingMode.DISCOVERY_PREPARE),
        bot_info_client=_BotInfo(),
        store=store,
        profile_updater=updater,
        now_factory=lambda: NOW + timedelta(seconds=301),
        token_hex=lambda _: next(values),
    ) == "FEISHU_DISCOVERY_READY"
    assert store.read_current()[0].session_id != previous_session
    assert paths.session.exists()


def test_profile_first_recovery_completes_before_provision_mode_blocks_discard(
    tmp_path: Path,
) -> None:
    paths, _, store, updater = _captured_recovery_state(
        tmp_path,
        recovery_now=NOW + timedelta(seconds=300),
        profile_mode="discovery-capture",
    )
    original = paths.profile.read_bytes()
    replacement = original.replace(
        b"FEISHU_LIVE_MODE=discovery-capture\n",
        b"FEISHU_LIVE_MODE=provision\n",
    )
    paths.profile.write_bytes(replacement)
    paths.profile_recovery.write_text(
        json.dumps(
            {
                "schema_version": "task011a.profile-recovery.v1",
                "old_sha256": hashlib.sha256(original).hexdigest(),
                "new_sha256": hashlib.sha256(replacement).hexdigest(),
            }
        ),
        encoding="ascii",
    )
    assert recover_onboarding(store, updater) == "FEISHU_ONBOARDING_RECOVERED"
    assert not paths.profile_recovery.exists()
    assert store.read_current()[0].state is FeishuOnboardingState.CAPTURED


@pytest.mark.parametrize("profile_mode", ["provision", "unknown", None])
def test_expired_captured_requires_exact_discovery_capture_profile_mode(
    tmp_path: Path,
    profile_mode: str | None,
) -> None:
    paths, _, store, updater = _captured_recovery_state(
        tmp_path,
        recovery_now=NOW + timedelta(seconds=300),
        profile_mode=profile_mode,
    )
    assert recover_onboarding(store, updater) == "FEISHU_ONBOARDING_NO_RECOVERY"
    assert store.read_current()[0].state is FeishuOnboardingState.CAPTURED
    assert paths.session.exists()


def test_unexpired_captured_and_finalized_generations_remain_protected(
    tmp_path: Path,
) -> None:
    _, _, unexpired, unexpired_updater = _captured_recovery_state(
        tmp_path / "unexpired",
        recovery_now=NOW + timedelta(seconds=299, microseconds=999999),
        profile_mode="discovery-capture",
    )
    assert (
        recover_onboarding(unexpired, unexpired_updater)
        == "FEISHU_ONBOARDING_NO_RECOVERY"
    )
    assert unexpired.read_current()[0].state is FeishuOnboardingState.CAPTURED

    paths, _, finalized, finalized_updater = _captured_recovery_state(
        tmp_path / "finalized",
        recovery_now=NOW + timedelta(seconds=300),
        profile_mode="discovery-capture",
    )
    transition = finalize_onboarding_session(
        finalized.read_current()[0],
        profile_sha256="f" * 64,
        now=NOW + timedelta(seconds=10),
    )
    paths.session.write_text(
        transition.session.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )
    paths.evidence.write_text(
        onboarding_evidence(
            transition,
            mode=FeishuOnboardingMode.ONBOARDING_FINALIZE,
        ).model_dump_json(indent=2)
        + "\n",
        encoding="utf-8",
    )
    assert (
        recover_onboarding(finalized, finalized_updater)
        == "FEISHU_ONBOARDING_NO_RECOVERY"
    )
    assert finalized.read_current()[0].state is FeishuOnboardingState.FINALIZED


def test_expired_captured_profile_snapshot_failure_is_fixed_and_non_destructive(
    tmp_path: Path,
) -> None:
    paths, _, store, updater = _captured_recovery_state(
        tmp_path,
        recovery_now=NOW + timedelta(seconds=300),
        profile_mode="discovery-capture",
    )
    paths.profile.write_bytes(b"\xff")
    with pytest.raises(FeishuOnboardingLocalError):
        recover_onboarding(store, updater)
    assert paths.session.exists()
    assert store.read_current()[0].state is FeishuOnboardingState.CAPTURED


def test_expired_captured_recovery_requires_profile_lock_and_consistent_generation(
    tmp_path: Path,
) -> None:
    paths, acl, locked_store, locked_updater = _captured_recovery_state(
        tmp_path / "locked",
        recovery_now=NOW + timedelta(seconds=300),
        profile_mode="discovery-capture",
    )
    lease = acl.secure_acquire_lock(paths.profile_lock, b"active")
    try:
        with pytest.raises(FeishuOnboardingLocalError, match="PROFILE_LOCKED"):
            recover_onboarding(locked_store, locked_updater)
        assert locked_store.read_current()[0].state is FeishuOnboardingState.CAPTURED
    finally:
        lease.release()

    inconsistent_paths, _, inconsistent_store, inconsistent_updater = (
        _captured_recovery_state(
            tmp_path / "inconsistent",
            recovery_now=NOW + timedelta(seconds=300),
            profile_mode="discovery-capture",
        )
    )
    evidence = json.loads(inconsistent_paths.evidence.read_text(encoding="utf-8"))
    evidence["hashes"]["session_sha256"] = "f" * 64
    inconsistent_paths.evidence.write_text(
        json.dumps(evidence),
        encoding="utf-8",
    )
    with pytest.raises(FeishuOnboardingLocalError, match="EVIDENCE_CONTENT_UNSAFE"):
        recover_onboarding(inconsistent_store, inconsistent_updater)
    assert inconsistent_paths.session.exists()
    assert inconsistent_paths.evidence.exists()

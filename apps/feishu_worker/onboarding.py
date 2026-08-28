"""Default-off, isolated Feishu onboarding discovery runtime."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from apps.feishu_worker.config import FEISHU_WORKER_PROFILE, FeishuSecret
from apps.feishu_worker.live_launcher import sanitize_live_subprocess_environment
from apps.feishu_worker.onboarding_state import (
    AclAdapter,
    AtomicProfileUpdater,
    FeishuOnboardingLocalError,
    GitIgnoreChecker,
    IgnoreChecker,
    OnboardingFileSecurity,
    OnboardingLocalPaths,
    OnboardingPrivateStore,
    PlatformAclAdapter,
)
from contracts.feishu import FeishuTextMessage
from imaging_domain.feishu_onboarding import (
    FeishuChallengeKind,
    FeishuDiscoveryCandidate,
    FeishuOnboardingEvidence,
    FeishuOnboardingMode,
    FeishuOnboardingRejectionReason,
    FeishuOnboardingSession,
    FeishuOnboardingState,
    FeishuOnboardingStatusCode,
    onboarding_evidence,
    prepare_onboarding_session,
)
from provider_adapters.feishu_fake import (
    FeishuSdkMarshaller,
    normalize_sdk_message_receive,
)
from provider_adapters.feishu_sdk import (
    build_lark_event_handler,
    build_lark_ws_client,
    load_lark_sdk_bindings,
    official_lark_marshaller,
)

ROOT = Path(__file__).resolve().parents[2]
PROFILE_NAME = ".env.task011a.local"
PROFILE_PATH = ROOT / PROFILE_NAME
_APP_ID = re.compile(r"^cli_[A-Za-z0-9_-]{3,120}$")
_STATUS = re.compile(r"^FEISHU_[A-Z0-9_]+$")
_TRUE = frozenset({"true"})


class FeishuOnboardingCommand(StrEnum):
    PROFILE_HARDEN = "profile-harden"
    DISCOVERY_PREPARE = "discovery-prepare"
    DISCOVERY_CAPTURE = "discovery-capture"
    ONBOARDING_FINALIZE = "onboarding-finalize"
    ONBOARDING_RECONCILE_DB_SSL = "onboarding-reconcile-db-ssl"
    ONBOARDING_STATUS = "onboarding-status"
    RECOVER = "recover"


class FeishuOnboardingRuntimeError(RuntimeError):
    """A fixed-code discovery failure safe for SDK and CLI boundaries."""


@dataclass(frozen=True, slots=True)
class FeishuOnboardingSettings:
    enabled: bool = False
    mode: FeishuOnboardingMode | None = None
    app_id: str | None = None
    app_secret: FeishuSecret | None = field(default=None, repr=False)
    ttl_seconds: int = 300

    def __repr__(self) -> str:
        return (
            "FeishuOnboardingSettings("
            f"enabled={self.enabled!r}, mode={self.mode!r}, "
            "app_id='[REDACTED]', app_secret='[REDACTED]', "
            f"ttl_seconds={self.ttl_seconds!r})"
        )

    @classmethod
    def from_environment(
        cls,
        mode: FeishuOnboardingMode,
        environ: Mapping[str, str] | None = None,
    ) -> FeishuOnboardingSettings:
        source = os.environ if environ is None else environ
        if source.get("APP_ENV", "") != FEISHU_WORKER_PROFILE:
            return cls()
        if not _strict_true(source, "FEISHU_LIVE_VERIFY_ENABLED"):
            return cls()
        if source.get("FEISHU_LIVE_PROFILE", "") != PROFILE_NAME:
            raise FeishuOnboardingRuntimeError("FEISHU_LIVE_PROFILE_INVALID")
        if not _strict_true(source, "FEISHU_ONBOARDING_ENABLED"):
            raise FeishuOnboardingRuntimeError("FEISHU_ONBOARDING_DISABLED")
        if source.get("FEISHU_LIVE_MODE", "") != mode.value:
            raise FeishuOnboardingRuntimeError("FEISHU_LIVE_MODE_MISMATCH")
        if _strict_true(source, "FEISHU_WORKER_ENABLED") or _strict_true(
            source, "FEISHU_OUTBOUND_ENABLED"
        ):
            raise FeishuOnboardingRuntimeError("FEISHU_WORKER_MUST_BE_STOPPED")
        if mode is FeishuOnboardingMode.DISCOVERY_PREPARE and not _strict_true(
            source, "FEISHU_PROVISION_FETCH_BOT_INFO"
        ):
            raise FeishuOnboardingRuntimeError("FEISHU_BOT_INFO_GATE_DISABLED")
        app_id = source.get("FEISHU_APP_ID", "")
        app_secret = source.get("FEISHU_APP_SECRET", "")
        if not _APP_ID.fullmatch(app_id):
            raise FeishuOnboardingRuntimeError("FEISHU_APP_ID_INVALID")
        if len(app_secret) < 16:
            raise FeishuOnboardingRuntimeError("FEISHU_APP_SECRET_INVALID")
        ttl_seconds = _bounded_int(
            source,
            "FEISHU_CHALLENGE_WINDOW_SECONDS",
            default=300,
            minimum=30,
            maximum=900,
        )
        return cls(
            enabled=True,
            mode=mode,
            app_id=app_id,
            app_secret=FeishuSecret(app_secret),
            ttl_seconds=ttl_seconds,
        )

    def require_enabled(self) -> tuple[str, FeishuSecret]:
        if not self.enabled or self.app_id is None or self.app_secret is None:
            raise FeishuOnboardingRuntimeError("FEISHU_ONBOARDING_DISABLED")
        return self.app_id, self.app_secret


@dataclass(frozen=True, slots=True)
class OnboardingLaunchResult:
    exit_code: int
    status_code: str


class CaptureProcess(Protocol):
    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


class FeishuOnboardingBotInfoClient(Protocol):
    async def get_bot_open_id(
        self,
        *,
        app_id: str,
        app_secret: FeishuSecret,
    ) -> str: ...


def profile_harden(
    *,
    paths: OnboardingLocalPaths | None = None,
    acl: AclAdapter | None = None,
    ignored: IgnoreChecker | None = None,
) -> str:
    """Harden the fixed profile before the first content read, then set gates."""

    selected_paths = paths or OnboardingLocalPaths.production()
    selected_acl = acl or PlatformAclAdapter()
    checker = ignored or GitIgnoreChecker(selected_paths.workspace_root)
    if not checker.is_ignored(selected_paths.profile) or not checker.is_ignored(
        selected_paths.private_directory
    ):
        raise FeishuOnboardingRuntimeError("FEISHU_PROFILE_NOT_IGNORED")
    security = OnboardingFileSecurity(selected_paths, selected_acl)
    security.ensure_private_directory()
    security.harden_existing_profile()
    updater = AtomicProfileUpdater(
        paths=selected_paths,
        acl=selected_acl,
        ignore_checker=checker,
    )
    expected = updater.snapshot_sha256()
    updater.update(
        {
            "FEISHU_ONBOARDING_ENABLED": "true",
            "FEISHU_LIVE_MODE": FeishuOnboardingMode.DISCOVERY_PREPARE.value,
            "FEISHU_PROVISION_FETCH_BOT_INFO": "true",
        },
        expected_sha256=expected,
    )
    return "FEISHU_PROFILE_HARDENED"


async def prepare_discovery(
    settings: FeishuOnboardingSettings,
    *,
    bot_info_client: FeishuOnboardingBotInfoClient,
    store: OnboardingPrivateStore,
    profile_updater: AtomicProfileUpdater,
    now_factory: Callable[[], datetime] = lambda: datetime.now(UTC),
    token_hex: Callable[[int], str] = secrets.token_hex,
) -> str:
    app_id, app_secret = settings.require_enabled()
    if settings.mode is not FeishuOnboardingMode.DISCOVERY_PREPARE:
        raise FeishuOnboardingRuntimeError("FEISHU_LIVE_MODE_MISMATCH")
    try:
        bot_open_id = await bot_info_client.get_bot_open_id(
            app_id=app_id,
            app_secret=app_secret,
        )
        session_id = token_hex(16)
        direct_nonce = token_hex(16)
        group_nonce = token_hex(16)
        if len({session_id, direct_nonce, group_nonce}) != 3:
            raise FeishuOnboardingRuntimeError("FEISHU_DISCOVERY_RANDOM_INVALID")
        transition = prepare_onboarding_session(
            session_id=session_id,
            expected_app_id=app_id,
            expected_bot_open_id=bot_open_id,
            direct_nonce=direct_nonce,
            group_nonce=group_nonce,
            issued_at=now_factory(),
            ttl_seconds=settings.ttl_seconds,
        )
        store.write_prepared(
            transition.session,
            onboarding_evidence(
                transition,
                mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
            ),
        )
        profile_sha256 = profile_updater.snapshot_sha256()
        profile_updater.update(
            {"FEISHU_LIVE_MODE": FeishuOnboardingMode.DISCOVERY_CAPTURE.value},
            expected_sha256=profile_sha256,
        )
        return FeishuOnboardingStatusCode.DISCOVERY_READY.value
    except FeishuOnboardingRuntimeError:
        raise
    except Exception:
        raise FeishuOnboardingRuntimeError("FEISHU_DISCOVERY_PREPARE_FAILED") from None


class FeishuDiscoveryCallback:
    """SDK callback that stores only strict normalized discovery observations."""

    def __init__(
        self,
        *,
        store: OnboardingPrivateStore,
        sdk_marshaller: FeishuSdkMarshaller,
        now_factory: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._sdk_marshaller = sdk_marshaller
        self._now_factory = now_factory

    def __call__(self, sdk_event: object) -> None:
        try:
            event = normalize_sdk_message_receive(
                sdk_event,
                sdk_marshaller=self._sdk_marshaller,
            )
        except Exception:
            self._reject_unknown()
            return
        try:
            session, _ = self._store.read_current()
        except FeishuOnboardingLocalError:
            raise FeishuOnboardingRuntimeError("FEISHU_DISCOVERY_CALLBACK_RETRY") from None
        try:
            challenge_text = _text_without_mentions(event.event.message)
        except ValueError:
            self._reject_unknown()
            return
        kind = _matched_kind(
            session.direct_challenge,
            session.group_challenge,
            challenge_text,
        )
        if kind is None:
            return
        try:
            now = self._now_factory()
            message = event.event.message
            candidate = FeishuDiscoveryCandidate(
                kind=kind,
                event_id_sha256=_sha256(event.header.event_id),
                message_id_sha256=_sha256(message.message_id),
                app_id=event.header.app_id,
                header_tenant_key=event.header.tenant_key,
                sender_tenant_key=event.event.sender.tenant_key,
                sender_open_id=event.event.sender.sender_id.open_id,
                sender_type=event.event.sender.sender_type.value,
                chat_type=message.chat_type.value,
                header_created_at=_feishu_timestamp(event.header.create_time),
                message_created_at=_feishu_timestamp(message.create_time),
                group_chat_id=(
                    message.chat_id
                    if message.chat_type.value == "group"
                    else None
                ),
                bot_mention_open_ids=tuple(
                    mention.id.open_id for mention in message.mentions
                ),
                mention_tenant_keys=tuple(
                    mention.tenant_key for mention in message.mentions
                ),
                challenge_text=challenge_text,
            )
            self._store.capture_candidate(candidate, now=now)
        except FeishuOnboardingLocalError:
            raise FeishuOnboardingRuntimeError("FEISHU_DISCOVERY_CALLBACK_RETRY") from None
        except (ValueError, OverflowError):
            self._reject_unknown()
        except Exception:
            self._reject_unknown()

    def _reject_unknown(self) -> None:
        try:
            self._store.reject_challenge(
                FeishuOnboardingRejectionReason.UNKNOWN_OR_NORMALIZATION
            )
        except Exception:
            raise FeishuOnboardingRuntimeError(
                "FEISHU_DISCOVERY_CALLBACK_RETRY"
            ) from None


def run_discovery_sdk_child(settings: FeishuOnboardingSettings) -> None:
    """Run one isolated official SDK client; the parent owns termination."""

    app_id, app_secret = settings.require_enabled()
    if settings.mode is not FeishuOnboardingMode.DISCOVERY_CAPTURE:
        raise FeishuOnboardingRuntimeError("FEISHU_LIVE_MODE_MISMATCH")
    bindings = load_lark_sdk_bindings()
    callback = FeishuDiscoveryCallback(
        store=OnboardingPrivateStore(),
        sdk_marshaller=official_lark_marshaller(bindings.lark),
    )
    handler = build_lark_event_handler(bindings, callback)
    client = build_lark_ws_client(
        bindings,
        app_id=app_id,
        app_secret=app_secret.reveal(),
        event_handler=handler,
    )
    client.start()


def supervise_discovery_capture(
    *,
    store: OnboardingPrivateStore,
    process_factory: Callable[[], CaptureProcess],
    timeout_seconds: float,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    now_factory: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:
    if not 1 <= timeout_seconds <= 900:
        raise FeishuOnboardingRuntimeError("FEISHU_DISCOVERY_TIMEOUT_INVALID")
    deadline = monotonic() + timeout_seconds
    initial_session = _read_supervised_session(
        store,
        deadline=deadline,
        monotonic=monotonic,
        sleep=sleep,
        now_factory=now_factory,
    )
    if initial_session is None:
        return "FEISHU_DISCOVERY_TIMEOUT"
    if initial_session.state is FeishuOnboardingState.CAPTURED:
        return FeishuOnboardingStatusCode.DISCOVERY_CAPTURED.value
    if initial_session.state in {
        FeishuOnboardingState.CONFLICT,
        FeishuOnboardingState.EXPIRED,
    }:
        return _terminal_status(initial_session.state)
    if initial_session.state not in {
        FeishuOnboardingState.PREPARED,
        FeishuOnboardingState.CAPTURING,
    }:
        raise FeishuOnboardingRuntimeError("FEISHU_ONBOARDING_STATE_INVALID")
    process = process_factory()
    try:
        while monotonic() < deadline:
            try:
                session, _ = _read_session_and_expire_if_due(
                    store,
                    now=now_factory(),
                )
            except FeishuOnboardingLocalError as error:
                if str(error) != "FEISHU_ONBOARDING_LOCKED":
                    raise
                return_code = process.poll()
                if return_code is not None:
                    raise FeishuOnboardingRuntimeError(
                        "FEISHU_DISCOVERY_CHILD_FAILED"
                    ) from None
                sleep(min(0.1, max(0.0, deadline - monotonic())))
                continue
            if session.state is FeishuOnboardingState.CAPTURED:
                return _finish_process(
                    process,
                    FeishuOnboardingStatusCode.DISCOVERY_CAPTURED.value,
                )
            if session.state in {
                FeishuOnboardingState.CONFLICT,
                FeishuOnboardingState.EXPIRED,
            }:
                return _finish_process(process, _terminal_status(session.state))
            return_code = process.poll()
            if return_code is not None:
                raise FeishuOnboardingRuntimeError("FEISHU_DISCOVERY_CHILD_FAILED")
            sleep(min(0.1, max(0.0, deadline - monotonic())))
        _stop_process(process)
        try:
            session, _ = _read_session_and_expire_if_due(
                store,
                now=now_factory(),
                reclaim_stale_lock=True,
            )
        except FeishuOnboardingLocalError as error:
            if str(error) != "FEISHU_ONBOARDING_LOCKED":
                raise
        else:
            if session.state is FeishuOnboardingState.EXPIRED:
                return FeishuOnboardingStatusCode.DISCOVERY_EXPIRED.value
        return "FEISHU_DISCOVERY_TIMEOUT"
    except (FeishuOnboardingRuntimeError, FeishuOnboardingLocalError):
        _stop_process(process)
        raise
    except Exception:
        _stop_process(process)
        raise FeishuOnboardingRuntimeError("FEISHU_DISCOVERY_CAPTURE_FAILED") from None


def onboarding_status(store: OnboardingPrivateStore) -> str:
    try:
        session, evidence = store.read_status()
    except FeishuOnboardingLocalError as error:
        code = str(error)
        if code == "FEISHU_ONBOARDING_STATE_INCOMPLETE":
            return "FEISHU_ONBOARDING_NOT_PREPARED"
        if code == "FEISHU_ONBOARDING_RECOVERY_REQUIRED":
            return code
        raise FeishuOnboardingRuntimeError("FEISHU_ONBOARDING_STATUS_FAILED") from None
    del session
    return evidence.status_code.value


def recover_onboarding(
    store: OnboardingPrivateStore,
    profile_updater: AtomicProfileUpdater | None = None,
) -> str:
    profile_status = profile_updater.recover() if profile_updater is not None else None
    onboarding_status_code = store.recover(
        expired_captured_profile_updater=profile_updater
    )
    if (
        onboarding_status_code.value == "FEISHU_ONBOARDING_RECOVERED"
        or (
            profile_status is not None
            and profile_status.value != "FEISHU_PROFILE_NO_RECOVERY"
        )
    ):
        return "FEISHU_ONBOARDING_RECOVERED"
    return "FEISHU_ONBOARDING_NO_RECOVERY"


def launch_onboarding(
    command_value: str,
    *,
    profile_exists: Callable[[Path], bool] | None = None,
    profile_is_ignored: Callable[[Path], bool] | None = None,
    runner: Callable[
        [Sequence[str], Mapping[str, str]], subprocess.CompletedProcess[str]
    ]
    | None = None,
    task003_environment_loader: Callable[[], Mapping[str, str]] | None = None,
    environ: Mapping[str, str] | None = None,
) -> OnboardingLaunchResult:
    try:
        command = FeishuOnboardingCommand(command_value)
    except ValueError:
        return OnboardingLaunchResult(2, "FEISHU_ONBOARDING_MODE_INVALID")
    exists = profile_exists or _profile_is_safe_regular_file
    ignored = profile_is_ignored or _profile_is_git_ignored
    if not exists(PROFILE_PATH):
        return OnboardingLaunchResult(2, "FEISHU_PROFILE_NOT_PROVISIONED")
    if not ignored(PROFILE_PATH):
        return OnboardingLaunchResult(2, "FEISHU_PROFILE_NOT_IGNORED")
    execute = runner or _run_inner
    environment = sanitize_live_subprocess_environment(
        os.environ if environ is None else environ
    )
    try:
        if command in {
            FeishuOnboardingCommand.ONBOARDING_FINALIZE,
            FeishuOnboardingCommand.ONBOARDING_RECONCILE_DB_SSL,
        }:
            from apps.feishu_worker.onboarding_finalize import (
                DB_SSL_RECONCILE_IMPORT_PROBE_VARIABLE,
                FINALIZE_IMPORT_PROBE_VARIABLE,
            )

            probe_environment = dict(environment)
            probe_variable = (
                FINALIZE_IMPORT_PROBE_VARIABLE
                if command is FeishuOnboardingCommand.ONBOARDING_FINALIZE
                else DB_SSL_RECONCILE_IMPORT_PROBE_VARIABLE
            )
            probe_environment[probe_variable] = "true"
            probe_statuses = (
                {
                    "FEISHU_ONBOARDING_FINALIZE_IMPORT_READY": 0,
                    "FEISHU_ONBOARDING_FINALIZE_REPLAY_READY": 0,
                    "FEISHU_ONBOARDING_DISABLED": 2,
                    "FEISHU_ONBOARDING_FINALIZE_FAILED": 2,
                }
                if command is FeishuOnboardingCommand.ONBOARDING_FINALIZE
                else {
                    "FEISHU_ONBOARDING_DB_SSL_RECONCILE_IMPORT_READY": 0,
                    "FEISHU_ONBOARDING_DISABLED": 2,
                    "FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED": 2,
                }
            )
            probe = _checked_child_result(
                execute(_inner_command(command), probe_environment),
                probe_statuses,
            )
            if (
                command is FeishuOnboardingCommand.ONBOARDING_FINALIZE
                and probe.status_code == "FEISHU_ONBOARDING_FINALIZE_REPLAY_READY"
            ):
                return OnboardingLaunchResult(
                    0, "FEISHU_ONBOARDING_FINALIZE_REPLAYED"
                )
            expected_probe_status = (
                "FEISHU_ONBOARDING_FINALIZE_IMPORT_READY"
                if command is FeishuOnboardingCommand.ONBOARDING_FINALIZE
                else "FEISHU_ONBOARDING_DB_SSL_RECONCILE_IMPORT_READY"
            )
            if probe.status_code != expected_probe_status:
                return probe
            if task003_environment_loader is None:
                from apps.feishu_worker.onboarding_finalize import (
                    load_task003_allowed_environment,
                )

                allowed = load_task003_allowed_environment().as_environment()
            else:
                allowed = dict(task003_environment_loader())
            if set(allowed) != {
                "DB_MIGRATION_URL",
                "DB_URL",
                "DB_RUNTIME_ROLE",
                "DB_SSL_MODE",
            }:
                return OnboardingLaunchResult(
                    2, "FEISHU_ONBOARDING_OPERATION_FAILED"
                )
            environment.update(allowed)
        completed = execute(_inner_command(command), environment)
    except Exception as error:
        if str(error) in {
            "FEISHU_TASK003_PROFILE_INVALID",
            "FEISHU_TASK003_PROFILE_NOT_IGNORED",
            "FEISHU_TASK003_DATABASE_INVALID",
        }:
            return OnboardingLaunchResult(2, str(error))
        return OnboardingLaunchResult(2, "FEISHU_ONBOARDING_OPERATION_FAILED")
    return _checked_child_result(completed, _COMMAND_STATUSES[command])


def _checked_child_result(
    completed: subprocess.CompletedProcess[str],
    statuses: Mapping[str, int],
) -> OnboardingLaunchResult:
    output = completed.stdout.strip()
    expected_exit = statuses.get(output)
    if (
        completed.stderr
        or "\n" in output
        or not _STATUS.fullmatch(output)
        or expected_exit is None
    ):
        return OnboardingLaunchResult(2, "FEISHU_ONBOARDING_OPERATION_FAILED")
    if completed.returncode != expected_exit:
        return OnboardingLaunchResult(2, "FEISHU_ONBOARDING_OPERATION_FAILED")
    return OnboardingLaunchResult(completed.returncode, output)


_COMMAND_STATUSES: dict[FeishuOnboardingCommand, dict[str, int]] = {
    FeishuOnboardingCommand.PROFILE_HARDEN: {
        "FEISHU_PROFILE_HARDENED": 0,
        "FEISHU_PROFILE_HARDEN_FAILED": 2,
    },
    FeishuOnboardingCommand.DISCOVERY_PREPARE: {
        "FEISHU_DISCOVERY_READY": 0,
        "FEISHU_ONBOARDING_DISABLED": 2,
        "FEISHU_DISCOVERY_PREPARE_FAILED": 2,
    },
    FeishuOnboardingCommand.DISCOVERY_CAPTURE: {
        "FEISHU_DISCOVERY_CAPTURED": 0,
        "FEISHU_DISCOVERY_CONFLICT": 2,
        "FEISHU_DISCOVERY_EXPIRED": 2,
        "FEISHU_DISCOVERY_TIMEOUT": 2,
        "FEISHU_ONBOARDING_DISABLED": 2,
        "FEISHU_DISCOVERY_CAPTURE_FAILED": 2,
    },
    FeishuOnboardingCommand.ONBOARDING_FINALIZE: {
        "FEISHU_ONBOARDING_FINALIZED": 0,
        "FEISHU_ONBOARDING_FINALIZE_REPLAYED": 0,
        "FEISHU_ONBOARDING_DISABLED": 2,
        "FEISHU_ONBOARDING_TARGET_MISSING": 2,
        "FEISHU_ONBOARDING_TARGET_AMBIGUOUS": 2,
        "FEISHU_DISCOVERY_EXPIRED": 2,
        "FEISHU_ONBOARDING_FINALIZE_FAILED": 2,
    },
    FeishuOnboardingCommand.ONBOARDING_RECONCILE_DB_SSL: {
        "FEISHU_ONBOARDING_DB_SSL_RECONCILED": 0,
        "FEISHU_ONBOARDING_DB_SSL_RECONCILE_REPLAYED": 0,
        "FEISHU_ONBOARDING_DISABLED": 2,
        "FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED": 2,
    },
    FeishuOnboardingCommand.ONBOARDING_STATUS: {
        "FEISHU_DISCOVERY_READY": 0,
        "FEISHU_DISCOVERY_PARTIAL": 0,
        "FEISHU_DISCOVERY_REPLAYED": 0,
        "FEISHU_DISCOVERY_CAPTURED": 0,
        "FEISHU_ONBOARDING_FINALIZED": 0,
        "FEISHU_DISCOVERY_CONFLICT": 0,
        "FEISHU_DISCOVERY_EXPIRED": 0,
        "FEISHU_ONBOARDING_NOT_PREPARED": 0,
        "FEISHU_ONBOARDING_RECOVERY_REQUIRED": 2,
        "FEISHU_ONBOARDING_STATUS_FAILED": 2,
    },
    FeishuOnboardingCommand.RECOVER: {
        "FEISHU_ONBOARDING_NO_RECOVERY": 0,
        "FEISHU_ONBOARDING_RECOVERED": 0,
        "FEISHU_ONBOARDING_RECOVERY_FAILED": 2,
    },
}


def _inner_command(command: FeishuOnboardingCommand) -> tuple[str, ...]:
    prefix: tuple[str, ...] = ("uv", "run", "--no-sync")
    if command in {
        FeishuOnboardingCommand.DISCOVERY_PREPARE,
        FeishuOnboardingCommand.DISCOVERY_CAPTURE,
        FeishuOnboardingCommand.ONBOARDING_FINALIZE,
        FeishuOnboardingCommand.ONBOARDING_RECONCILE_DB_SSL,
    }:
        prefix += ("--env-file", PROFILE_NAME)
    return (
        *prefix,
        "python",
        "scripts/run_feishu_onboarding.py",
        "--inner",
        command.value,
    )


def _run_inner(
    command: Sequence[str],
    environ: Mapping[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=930,
        check=False,
        env=dict(environ),
    )


def build_capture_process() -> CaptureProcess:
    environment = dict(os.environ)
    return subprocess.Popen(
        [
            sys.executable,
            "scripts/run_feishu_onboarding.py",
            "--capture-child",
        ],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=environment,
    )


def _finish_process(process: CaptureProcess, status: str) -> str:
    _stop_process(process)
    return status


def _read_session_and_expire_if_due(
    store: OnboardingPrivateStore,
    *,
    now: datetime,
    reclaim_stale_lock: bool = False,
) -> tuple[FeishuOnboardingSession, FeishuOnboardingEvidence]:
    if reclaim_stale_lock:
        return store.expire_if_due(now=now, reclaim_stale_lock=True)
    session, evidence = store.read_current()
    if (
        session.state
        in {FeishuOnboardingState.PREPARED, FeishuOnboardingState.CAPTURING}
        and now >= session.expires_at
    ):
        return store.expire_if_due(now=now)
    return session, evidence


def _read_supervised_session(
    store: OnboardingPrivateStore,
    *,
    deadline: float,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
    now_factory: Callable[[], datetime],
) -> FeishuOnboardingSession | None:
    while monotonic() < deadline:
        try:
            session, _ = _read_session_and_expire_if_due(
                store,
                now=now_factory(),
            )
            return session
        except FeishuOnboardingLocalError as error:
            if str(error) != "FEISHU_ONBOARDING_LOCKED":
                raise
            sleep(min(0.1, max(0.0, deadline - monotonic())))
    return None


def _terminal_status(state: FeishuOnboardingState) -> str:
    if state is FeishuOnboardingState.CONFLICT:
        return FeishuOnboardingStatusCode.DISCOVERY_CONFLICT.value
    if state is FeishuOnboardingState.EXPIRED:
        return FeishuOnboardingStatusCode.DISCOVERY_EXPIRED.value
    raise FeishuOnboardingRuntimeError("FEISHU_ONBOARDING_STATE_INVALID")


def _stop_process(process: CaptureProcess) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=2.0)
    except Exception:
        if process.poll() is None:
            process.kill()
            with suppress(Exception):
                process.wait(timeout=2.0)


def _text_without_mentions(message: FeishuTextMessage) -> str:
    text = message.public_text()
    for mention in message.mentions:
        text = text.replace(mention.key, " ")
    return " ".join(text.split())


def _matched_kind(
    direct_challenge: str,
    group_challenge: str,
    text: str,
) -> FeishuChallengeKind | None:
    if text == direct_challenge:
        return FeishuChallengeKind.DIRECT
    if text == group_challenge:
        return FeishuChallengeKind.GROUP
    return None


def _feishu_timestamp(value: str) -> datetime:
    raw = int(value)
    divisor = 1 if len(value) <= 10 else 1_000 if len(value) <= 13 else 1_000_000
    return datetime.fromtimestamp(raw / divisor, tz=UTC)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _strict_true(source: Mapping[str, str], name: str) -> bool:
    value = source.get(name, "false")
    if value not in {"true", "false"}:
        raise FeishuOnboardingRuntimeError("FEISHU_ONBOARDING_CONFIGURATION_INVALID")
    return value in _TRUE


def _bounded_int(
    source: Mapping[str, str],
    name: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    try:
        value = int(source.get(name, str(default)))
    except ValueError:
        raise FeishuOnboardingRuntimeError(
            "FEISHU_ONBOARDING_CONFIGURATION_INVALID"
        ) from None
    if not minimum <= value <= maximum:
        raise FeishuOnboardingRuntimeError("FEISHU_ONBOARDING_CONFIGURATION_INVALID")
    return value


def _profile_is_safe_regular_file(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    reparse = getattr(info, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
    )
    return stat.S_ISREG(info.st_mode) and not reparse and info.st_nlink == 1


def _profile_is_git_ignored(path: Path) -> bool:
    del path
    completed = subprocess.run(
        ["git", "check-ignore", "--quiet", "--", PROFILE_NAME],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )
    return completed.returncode == 0

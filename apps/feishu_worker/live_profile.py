"""Fixed-path, local-only live phase transition for TASK-011A."""

from __future__ import annotations

import os
import secrets
import stat
import subprocess
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from apps.feishu_worker.live_e2e import (
    DEFAULT_LIVE_WINDOW_SECONDS,
    DEMO_LIVE_WINDOW_SECONDS,
    MAX_LIVE_WINDOW_SECONDS,
    MESSAGE_E2E_DEMO_PREPARE_FAILED,
    MESSAGE_E2E_DEMO_READY,
    MESSAGE_E2E_DEMO_REPLAYED,
    MESSAGE_E2E_PREPARE_FAILED,
    MESSAGE_E2E_READY,
    MESSAGE_E2E_REPLAYED,
    MESSAGE_E2E_ROLLBACK_FAILED,
    MESSAGE_E2E_ROLLBACK_READY,
    MESSAGE_E2E_ROLLBACK_REPLAYED,
    MIN_LIVE_WINDOW_SECONDS,
    PREPARE_MESSAGE_E2E_COMMAND,
    PREPARE_MESSAGE_E2E_DEMO_COMMAND,
    ROLLBACK_MESSAGE_E2E_COMMAND,
    LiveE2EPrivateStore,
    LiveE2ESession,
    build_live_session,
)
from apps.feishu_worker.live_launcher import (
    PROFILE_NAME,
    PROFILE_PATH,
    ROOT,
    run_inner_verifier,
)
from apps.feishu_worker.live_verify import (
    DEFAULT_EVIDENCE_DIRECTORY,
    MAX_EVIDENCE_BYTES,
    FeishuLiveConfigurationError,
    FeishuLiveSettings,
)
from apps.feishu_worker.onboarding_state import (
    AtomicProfileUpdater,
    FeishuOnboardingLocalError,
    FeishuProfileRecoveryStatus,
    GitIgnoreChecker,
    OnboardingPrivateStore,
    OnboardingProfileSnapshot,
)
from database.task011a_target import (
    resolve_task011a_database_ssl_mode,
    validate_task011a_database_target,
)
from imaging_domain.feishu_live import (
    FEISHU_MIGRATION_HEAD,
    FEISHU_PREFLIGHT_GRANT_CHECK_COUNT,
    FeishuLiveEvidence,
    FeishuLiveMode,
    FeishuLiveOutcome,
    FeishuLiveStatusCode,
    FeishuProvisioningTarget,
)
from imaging_domain.feishu_onboarding import (
    FeishuOnboardingEvidence,
    FeishuOnboardingMode,
    FeishuOnboardingOutcome,
    FeishuOnboardingSession,
    FeishuOnboardingState,
    FeishuOnboardingStatusCode,
    FeishuOnboardingTransition,
    onboarding_evidence,
)

PREPARE_PREFLIGHT_COMMAND = "prepare-preflight"
PREPARE_CONNECTION_SMOKE_COMMAND = "prepare-connection-smoke"
PROFILE_PREFLIGHT_READY = "FEISHU_LIVE_PROFILE_PREFLIGHT_READY"
PROFILE_PREFLIGHT_REPLAYED = "FEISHU_LIVE_PROFILE_PREFLIGHT_REPLAYED"
PROFILE_PREFLIGHT_FAILED = "FEISHU_LIVE_PROFILE_PREFLIGHT_FAILED"
PROFILE_CONNECTION_SMOKE_READY = "FEISHU_LIVE_PROFILE_CONNECTION_SMOKE_READY"
PROFILE_CONNECTION_SMOKE_REPLAYED = "FEISHU_LIVE_PROFILE_CONNECTION_SMOKE_REPLAYED"
PROFILE_CONNECTION_SMOKE_FAILED = "FEISHU_LIVE_PROFILE_CONNECTION_SMOKE_FAILED"
DEFAULT_PROVISION_EVIDENCE = DEFAULT_EVIDENCE_DIRECTORY / "provision.json"
DEFAULT_PREFLIGHT_EVIDENCE = DEFAULT_EVIDENCE_DIRECTORY / "preflight.json"
DEFAULT_CONNECTION_SMOKE_EVIDENCE = (
    DEFAULT_EVIDENCE_DIRECTORY / "connection-smoke.json"
)

_PROFILE_FIELDS = frozenset(
    {
        "APP_ENV",
        "DB_MIGRATION_URL",
        "DB_POOL_MAX",
        "DB_RUNTIME_ROLE",
        "DB_SSL_MODE",
        "DB_STATEMENT_TIMEOUT_MS",
        "DB_URL",
        "FEISHU_APP_ID",
        "FEISHU_BOT_OPEN_ID",
        "FEISHU_GROUP_CHAT_ID",
        "FEISHU_INTERNAL_PERMISSION_SCOPE_ID",
        "FEISHU_INTERNAL_TENANT_ID",
        "FEISHU_INTERNAL_USER_ID",
        "FEISHU_LIVE_MODE",
        "FEISHU_LIVE_PROFILE",
        "FEISHU_LIVE_VERIFY_ENABLED",
        "FEISHU_ONBOARDING_ENABLED",
        "FEISHU_OUTBOUND_ENABLED",
        "FEISHU_PROVISION_FETCH_BOT_INFO",
        "FEISHU_TENANT_KEY",
        "FEISHU_TENANT_S1_PUBLIC_ENABLED",
        "FEISHU_USER_OPEN_ID",
        "FEISHU_WORKER_ENABLED",
    }
)
_MESSAGE_PROFILE_FIELDS = _PROFILE_FIELDS | frozenset(
    {
        "FEISHU_CHALLENGE_ISSUED_AT",
        "FEISHU_CHALLENGE_WINDOW_SECONDS",
        "FEISHU_DIRECT_CHALLENGE_NONCE",
        "FEISHU_GROUP_CHALLENGE_NONCE",
    }
)
_ZERO_PROVISION_COUNT_FIELDS = frozenset(
    {
        "active_mappings",
        "disabled_mappings",
        "grant_checks",
        "valid_grants",
        "direct_ingress",
        "direct_commands",
        "direct_jobs",
        "direct_deliveries",
        "direct_initial_cards",
        "direct_final_deliveries",
        "direct_attempts",
        "group_ingress",
        "group_commands",
        "group_jobs",
        "group_deliveries",
        "group_initial_cards",
        "group_final_deliveries",
        "group_attempts",
    }
)
_PREFLIGHT_NONZERO_COUNT_FIELDS = frozenset(
    {"expected_mappings", "active_mappings", "grant_checks", "valid_grants"}
)


class FeishuLiveProfileTransitionError(RuntimeError):
    """A fixed-code local transition failure without profile or evidence values."""


class _ProfileUpdater(Protocol):
    def recover(self) -> FeishuProfileRecoveryStatus: ...

    def snapshot_fields(self, fields: Sequence[str]) -> OnboardingProfileSnapshot: ...

    def prepare_live_preflight(
        self,
        *,
        expected_sha256: str,
        finalized_sha256: str,
        expected_fields: Mapping[str, str],
    ) -> bool: ...

    def prepare_live_connection_smoke(
        self,
        *,
        expected_sha256: str,
        finalized_sha256: str,
        expected_fields: Mapping[str, str],
    ) -> bool: ...

    def prepare_live_message_e2e(
        self,
        *,
        expected_sha256: str,
        finalized_sha256: str,
        expected_fields: Mapping[str, str],
        predecessor_challenge_fields: Mapping[str, str],
        target_fields: Mapping[str, str],
        before_replace: Callable[[str], None] | None = None,
    ) -> tuple[bool, str]: ...

    def rollback_live_message_e2e(
        self,
        *,
        expected_sha256: str,
        finalized_sha256: str,
        expected_fields: Mapping[str, str],
        predecessor_challenge_fields: Mapping[str, str],
        target_fields: Mapping[str, str] | None,
    ) -> tuple[bool, str]: ...


class _OnboardingStore(Protocol):
    def read_current(
        self,
    ) -> tuple[FeishuOnboardingSession, FeishuOnboardingEvidence]: ...


@dataclass(frozen=True, slots=True)
class FeishuLiveProfilePaths:
    workspace_root: Path
    provision_evidence: Path
    preflight_evidence: Path
    connection_smoke_evidence: Path

    @classmethod
    def production(cls) -> FeishuLiveProfilePaths:
        return cls(
            ROOT,
            DEFAULT_PROVISION_EVIDENCE,
            DEFAULT_PREFLIGHT_EVIDENCE,
            DEFAULT_CONNECTION_SMOKE_EVIDENCE,
        )

    @classmethod
    def for_test(cls, workspace_root: Path) -> FeishuLiveProfilePaths:
        return cls(
            workspace_root,
            workspace_root / "tests" / "artifacts" / "task011a-live" / "provision.json",
            workspace_root / "tests" / "artifacts" / "task011a-live" / "preflight.json",
            workspace_root
            / "tests"
            / "artifacts"
            / "task011a-live"
            / "connection-smoke.json",
        )


@dataclass(frozen=True, slots=True)
class LiveProfileLaunchResult:
    exit_code: int
    status_code: str


class _OverrideEnvironment(Mapping[str, str]):
    def __init__(self, source: Mapping[str, str], overrides: Mapping[str, str]) -> None:
        self._source = source
        self._overrides = overrides

    def __getitem__(self, key: str) -> str:
        if key in self._overrides:
            return self._overrides[key]
        return self._source[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._source.keys() | self._overrides.keys())

    def __len__(self) -> int:
        return len(self._source.keys() | self._overrides.keys())


def launch_live_profile_transition(
    command_value: str,
    *,
    profile_exists: Callable[[Path], bool] | None = None,
    profile_is_ignored: Callable[[Path], bool] | None = None,
    runner: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] | None = None,
) -> LiveProfileLaunchResult:
    """Launch one fixed local phase command with the exact ignored profile."""

    statuses = _command_statuses(command_value)
    if statuses is None:
        return LiveProfileLaunchResult(2, PROFILE_PREFLIGHT_FAILED)
    ready_status, replayed_status, failed_status = statuses
    exists = profile_exists or _is_safe_regular_single_link
    ignored = profile_is_ignored or _profile_is_git_ignored
    execute = runner or run_inner_verifier
    try:
        if not exists(PROFILE_PATH) or not ignored(PROFILE_PATH):
            return LiveProfileLaunchResult(2, failed_status)
        completed = execute(_inner_command(command_value))
    except Exception:
        return LiveProfileLaunchResult(2, failed_status)
    if not isinstance(completed.stdout, str) or not isinstance(completed.stderr, str):
        return LiveProfileLaunchResult(2, failed_status)
    stdout = completed.stdout.removesuffix("\n")
    allowed = {
        ready_status: 0,
        replayed_status: 0,
        failed_status: 2,
    }
    if (
        completed.stderr
        or completed.stdout != stdout + "\n"
        or "\n" in stdout
        or "\r" in stdout
        or allowed.get(stdout) != completed.returncode
    ):
        return LiveProfileLaunchResult(2, failed_status)
    return LiveProfileLaunchResult(completed.returncode, stdout)


def _command_statuses(command_value: str) -> tuple[str, str, str] | None:
    return {
        PREPARE_PREFLIGHT_COMMAND: (
            PROFILE_PREFLIGHT_READY,
            PROFILE_PREFLIGHT_REPLAYED,
            PROFILE_PREFLIGHT_FAILED,
        ),
        PREPARE_CONNECTION_SMOKE_COMMAND: (
            PROFILE_CONNECTION_SMOKE_READY,
            PROFILE_CONNECTION_SMOKE_REPLAYED,
            PROFILE_CONNECTION_SMOKE_FAILED,
        ),
        PREPARE_MESSAGE_E2E_COMMAND: (
            MESSAGE_E2E_READY,
            MESSAGE_E2E_REPLAYED,
            MESSAGE_E2E_PREPARE_FAILED,
        ),
        PREPARE_MESSAGE_E2E_DEMO_COMMAND: (
            MESSAGE_E2E_DEMO_READY,
            MESSAGE_E2E_DEMO_REPLAYED,
            MESSAGE_E2E_DEMO_PREPARE_FAILED,
        ),
        ROLLBACK_MESSAGE_E2E_COMMAND: (
            MESSAGE_E2E_ROLLBACK_READY,
            MESSAGE_E2E_ROLLBACK_REPLAYED,
            MESSAGE_E2E_ROLLBACK_FAILED,
        ),
    }.get(command_value)


def prepare_preflight_profile(
    *,
    environ: Mapping[str, str] | None = None,
    profile_updater: _ProfileUpdater | None = None,
    onboarding_store: _OnboardingStore | None = None,
    paths: FeishuLiveProfilePaths | None = None,
    evidence_is_ignored: Callable[[Path], bool] | None = None,
) -> str:
    """Validate one provision generation, then update only the live mode."""

    source = os.environ if environ is None else environ
    updater = profile_updater or AtomicProfileUpdater()
    store = onboarding_store or OnboardingPrivateStore()
    selected_paths = paths or FeishuLiveProfilePaths.production()
    ignored = evidence_is_ignored or GitIgnoreChecker(
        selected_paths.workspace_root
    ).is_ignored
    try:
        updater.recover()
        snapshot = updater.snapshot_fields(tuple(sorted(_PROFILE_FIELDS)))
        values = _validated_profile_values(
            snapshot,
            source,
            allowed_phases={
                ("provision", "false", "false"),
                ("preflight", "false", "false"),
            },
        )
        finalized_sha256 = _validated_finalized_generation(
            store,
            expected_app_id=values["FEISHU_APP_ID"],
        )
        target = _validated_target(source, values)
        evidence = _read_live_evidence(
            selected_paths.provision_evidence,
            selected_paths.workspace_root,
            ignored,
        )
        _validate_provision_evidence(evidence, target)
        changed = updater.prepare_live_preflight(
            expected_sha256=snapshot.sha256,
            finalized_sha256=finalized_sha256,
            expected_fields={
                key: value
                for key, value in values.items()
                if key != "FEISHU_LIVE_MODE"
            },
        )
    except FeishuLiveProfileTransitionError:
        raise
    except (
        FeishuLiveConfigurationError,
        FeishuOnboardingLocalError,
        OSError,
        ValidationError,
        ValueError,
    ):
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED) from None
    except Exception:
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED) from None
    return PROFILE_PREFLIGHT_READY if changed else PROFILE_PREFLIGHT_REPLAYED


def prepare_connection_smoke_profile(
    *,
    environ: Mapping[str, str] | None = None,
    profile_updater: _ProfileUpdater | None = None,
    onboarding_store: _OnboardingStore | None = None,
    paths: FeishuLiveProfilePaths | None = None,
    evidence_is_ignored: Callable[[Path], bool] | None = None,
) -> str:
    """Validate one preflight generation, then enable only connection smoke."""

    source = os.environ if environ is None else environ
    updater = profile_updater or AtomicProfileUpdater()
    store = onboarding_store or OnboardingPrivateStore()
    selected_paths = paths or FeishuLiveProfilePaths.production()
    ignored = evidence_is_ignored or GitIgnoreChecker(
        selected_paths.workspace_root
    ).is_ignored
    try:
        updater.recover()
        snapshot = updater.snapshot_fields(tuple(sorted(_PROFILE_FIELDS)))
        values = _validated_profile_values(
            snapshot,
            source,
            allowed_phases={
                ("preflight", "false", "false"),
                ("connection-smoke", "true", "false"),
            },
        )
        finalized_sha256 = _validated_finalized_generation(
            store,
            expected_app_id=values["FEISHU_APP_ID"],
        )
        target = _validated_connection_target(source, values)
        evidence = _read_live_evidence(
            selected_paths.preflight_evidence,
            selected_paths.workspace_root,
            ignored,
        )
        _validate_preflight_evidence(evidence, target)
        changed = updater.prepare_live_connection_smoke(
            expected_sha256=snapshot.sha256,
            finalized_sha256=finalized_sha256,
            expected_fields={
                key: value
                for key, value in values.items()
                if key not in {"FEISHU_LIVE_MODE", "FEISHU_WORKER_ENABLED"}
            },
        )
    except FeishuLiveProfileTransitionError:
        raise FeishuLiveProfileTransitionError(
            PROFILE_CONNECTION_SMOKE_FAILED
        ) from None
    except (
        FeishuLiveConfigurationError,
        FeishuOnboardingLocalError,
        OSError,
        ValidationError,
        ValueError,
    ):
        raise FeishuLiveProfileTransitionError(
            PROFILE_CONNECTION_SMOKE_FAILED
        ) from None
    except Exception:
        raise FeishuLiveProfileTransitionError(
            PROFILE_CONNECTION_SMOKE_FAILED
        ) from None
    return PROFILE_CONNECTION_SMOKE_READY if changed else PROFILE_CONNECTION_SMOKE_REPLAYED


def prepare_message_e2e_profile(
    *,
    environ: Mapping[str, str] | None = None,
    profile_updater: _ProfileUpdater | None = None,
    onboarding_store: _OnboardingStore | None = None,
    live_store: LiveE2EPrivateStore | None = None,
    paths: FeishuLiveProfilePaths | None = None,
    evidence_is_ignored: Callable[[Path], bool] | None = None,
    now_factory: Callable[[], datetime] | None = None,
    token_hex: Callable[[int], str] = secrets.token_hex,
) -> str:
    """Prepare one non-renewable direct/group E2E generation without I/O beyond local files."""

    return _prepare_message_e2e_profile(
        environ=environ,
        profile_updater=profile_updater,
        onboarding_store=onboarding_store,
        live_store=live_store,
        paths=paths,
        evidence_is_ignored=evidence_is_ignored,
        now_factory=now_factory,
        token_hex=token_hex,
        fixed_window_seconds=DEFAULT_LIVE_WINDOW_SECONDS,
        required_predecessor_window_seconds=DEFAULT_LIVE_WINDOW_SECONDS,
    )


def prepare_message_e2e_demo_profile(
    *,
    environ: Mapping[str, str] | None = None,
    profile_updater: _ProfileUpdater | None = None,
    onboarding_store: _OnboardingStore | None = None,
    live_store: LiveE2EPrivateStore | None = None,
    paths: FeishuLiveProfilePaths | None = None,
    evidence_is_ignored: Callable[[Path], bool] | None = None,
    now_factory: Callable[[], datetime] | None = None,
    token_hex: Callable[[int], str] = secrets.token_hex,
) -> str:
    """Prepare the one fixed 900-second leadership-demo generation."""

    status = _prepare_message_e2e_profile(
        environ=environ,
        profile_updater=profile_updater,
        onboarding_store=onboarding_store,
        live_store=live_store,
        paths=paths,
        evidence_is_ignored=evidence_is_ignored,
        now_factory=now_factory,
        token_hex=token_hex,
        fixed_window_seconds=DEMO_LIVE_WINDOW_SECONDS,
        required_predecessor_window_seconds=DEFAULT_LIVE_WINDOW_SECONDS,
    )
    return {
        MESSAGE_E2E_READY: MESSAGE_E2E_DEMO_READY,
        MESSAGE_E2E_REPLAYED: MESSAGE_E2E_DEMO_REPLAYED,
    }.get(status, MESSAGE_E2E_DEMO_PREPARE_FAILED)


def _prepare_message_e2e_profile(
    *,
    environ: Mapping[str, str] | None,
    profile_updater: _ProfileUpdater | None,
    onboarding_store: _OnboardingStore | None,
    live_store: LiveE2EPrivateStore | None,
    paths: FeishuLiveProfilePaths | None,
    evidence_is_ignored: Callable[[Path], bool] | None,
    now_factory: Callable[[], datetime] | None,
    token_hex: Callable[[int], str],
    fixed_window_seconds: int | None,
    required_predecessor_window_seconds: int | None,
) -> str:
    """Shared local implementation behind the two fixed prepare commands."""

    source = os.environ if environ is None else environ
    updater = profile_updater or AtomicProfileUpdater()
    onboarding = onboarding_store or OnboardingPrivateStore()
    private_store = live_store or LiveE2EPrivateStore()
    selected_paths = paths or FeishuLiveProfilePaths.production()
    ignored = evidence_is_ignored or GitIgnoreChecker(
        selected_paths.workspace_root
    ).is_ignored
    try:
        updater.recover()
        snapshot = updater.snapshot_fields(tuple(sorted(_MESSAGE_PROFILE_FIELDS)))
        values = _validated_profile_values(
            snapshot,
            source,
            allowed_phases={
                ("connection-smoke", "true", "false"),
                ("message-evidence", "true", "true"),
            },
            expected_fields=_MESSAGE_PROFILE_FIELDS,
        )
        onboarding_session = _validated_finalized_session(
            onboarding,
            expected_app_id=values["FEISHU_APP_ID"],
        )
        if onboarding_session.profile_sha256 is None:
            raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED)
        target = _validated_connection_target(source, values)
        connection_evidence = _read_live_evidence(
            selected_paths.connection_smoke_evidence,
            selected_paths.workspace_root,
            ignored,
        )
        _validate_connection_smoke_evidence(connection_evidence, target)
        now = (now_factory or (lambda: datetime.now(UTC)))()
        if now.tzinfo is None:
            raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED)
        issued_at = now.astimezone(UTC).replace(microsecond=0)
        profile_window_seconds = _bounded_message_window(
            values["FEISHU_CHALLENGE_WINDOW_SECONDS"]
        )
        window_seconds = (
            profile_window_seconds
            if fixed_window_seconds is None
            else fixed_window_seconds
        )
        if not MIN_LIVE_WINDOW_SECONDS <= window_seconds <= MAX_LIVE_WINDOW_SECONDS:
            raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED)
        discovery_nonces = {
            onboarding_session.direct_nonce,
            onboarding_session.group_nonce,
        }
        predecessor_fields = {
            key: values[key]
            for key in (
                "FEISHU_DIRECT_CHALLENGE_NONCE",
                "FEISHU_GROUP_CHALLENGE_NONCE",
                "FEISHU_CHALLENGE_ISSUED_AT",
                "FEISHU_CHALLENGE_WINDOW_SECONDS",
            )
        }
        generated: tuple[str, str, str] | None = None

        def new_material() -> tuple[str, str, str]:
            nonlocal generated
            if generated is None:
                generated = _new_live_tokens(token_hex, forbidden=discovery_nonces)
            return generated
        expected_fields = {
            key: value
            for key, value in values.items()
            if key
            not in {
                "FEISHU_LIVE_MODE",
                "FEISHU_WORKER_ENABLED",
                "FEISHU_OUTBOUND_ENABLED",
                *predecessor_fields,
            }
        }

        def build_session(final_profile_sha256: str) -> LiveE2ESession:
            direct_nonce, group_nonce, session_id = new_material()
            return build_live_session(
                final_profile_sha256=final_profile_sha256,
                onboarding_session_sha256=onboarding_session.session_sha256,
                predecessor_profile_sha256=onboarding_session.profile_sha256 or "",
                target_sha256=target.target_sha256,
                direct_nonce=direct_nonce,
                group_nonce=group_nonce,
                previous_fields=predecessor_fields,
                issued_at=issued_at,
                window_seconds=window_seconds,
                session_id=session_id,
            )

        def commit_profile(
            existing: LiveE2ESession | None,
            before_replace: Callable[[str], None] | None,
        ) -> tuple[bool, str]:
            session = existing
            session_window = (
                None
                if session is None
                else session.expires_at - session.issued_at
            )
            predecessor_window_seconds = (
                predecessor_fields["FEISHU_CHALLENGE_WINDOW_SECONDS"]
                if session is None
                else session.previous_window_seconds
            )
            if session is not None and (
                session.onboarding_session_sha256
                != onboarding_session.session_sha256
                or session.predecessor_profile_sha256
                != onboarding_session.profile_sha256
                or session.target_sha256 != target.target_sha256
                or session.direct_nonce in discovery_nonces
                or session.group_nonce in discovery_nonces
                or session_window != timedelta(seconds=window_seconds)
            ):
                raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED)
            if (
                required_predecessor_window_seconds is not None
                and predecessor_window_seconds
                != str(required_predecessor_window_seconds)
            ):
                raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED)
            if session is None:
                direct_nonce, group_nonce, _ = new_material()
            target_fields = (
                session.target_fields
                if session is not None
                else {
                    "FEISHU_LIVE_MODE": "message-evidence",
                    "FEISHU_WORKER_ENABLED": "true",
                    "FEISHU_OUTBOUND_ENABLED": "true",
                    "FEISHU_DIRECT_CHALLENGE_NONCE": direct_nonce,
                    "FEISHU_GROUP_CHALLENGE_NONCE": group_nonce,
                    "FEISHU_CHALLENGE_ISSUED_AT": issued_at.strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    ),
                    "FEISHU_CHALLENGE_WINDOW_SECONDS": str(window_seconds),
                }
            )
            previous = (
                session.predecessor_challenge_fields
                if session is not None
                else predecessor_fields
            )
            expected_hash = (
                updater.snapshot_fields(tuple(sorted(_MESSAGE_PROFILE_FIELDS))).sha256
                if session is not None
                else snapshot.sha256
            )
            return updater.prepare_live_message_e2e(
                expected_sha256=expected_hash,
                finalized_sha256=onboarding_session.profile_sha256 or "",
                expected_fields=expected_fields,
                predecessor_challenge_fields=previous,
                target_fields=target_fields,
                before_replace=before_replace,
            )

        changed, _ = private_store.commit(
            session_factory=build_session,
            profile_commit=commit_profile,
        )
    except Exception:
        raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED) from None
    return MESSAGE_E2E_READY if changed else MESSAGE_E2E_REPLAYED


def rollback_message_e2e_profile(
    *,
    environ: Mapping[str, str] | None = None,
    profile_updater: _ProfileUpdater | None = None,
    onboarding_store: _OnboardingStore | None = None,
    live_store: LiveE2EPrivateStore | None = None,
) -> str:
    """Explicitly disable outbound and remove one proven live generation."""

    source = os.environ if environ is None else environ
    updater = profile_updater or AtomicProfileUpdater()
    onboarding = onboarding_store or OnboardingPrivateStore()
    private_store = live_store or LiveE2EPrivateStore()
    try:
        updater.recover()
        snapshot = updater.snapshot_fields(tuple(sorted(_MESSAGE_PROFILE_FIELDS)))
        values = _validated_profile_values(
            snapshot,
            source,
            allowed_phases={
                ("message-evidence", "true", "true"),
                ("connection-smoke", "true", "false"),
            },
            expected_fields=_MESSAGE_PROFILE_FIELDS,
        )
        onboarding_session = _validated_finalized_session(
            onboarding,
            expected_app_id=values["FEISHU_APP_ID"],
        )
        if onboarding_session.profile_sha256 is None:
            raise FeishuLiveProfileTransitionError(MESSAGE_E2E_ROLLBACK_FAILED)
        target = _validated_connection_target(source, values)
        expected_fields = {
            key: value
            for key, value in values.items()
            if key
            not in {
                "FEISHU_LIVE_MODE",
                "FEISHU_WORKER_ENABLED",
                "FEISHU_OUTBOUND_ENABLED",
                "FEISHU_DIRECT_CHALLENGE_NONCE",
                "FEISHU_GROUP_CHALLENGE_NONCE",
                "FEISHU_CHALLENGE_ISSUED_AT",
                "FEISHU_CHALLENGE_WINDOW_SECONDS",
            }
        }

        def rollback_profile(session: LiveE2ESession | None) -> tuple[bool, str]:
            current = updater.snapshot_fields(tuple(sorted(_MESSAGE_PROFILE_FIELDS)))
            if session is not None and (
                session.onboarding_session_sha256
                != onboarding_session.session_sha256
                or session.predecessor_profile_sha256
                != onboarding_session.profile_sha256
                or session.target_sha256 != target.target_sha256
            ):
                raise FeishuLiveProfileTransitionError(MESSAGE_E2E_ROLLBACK_FAILED)
            predecessor = (
                session.predecessor_challenge_fields
                if session is not None
                else {
                    key: values[key]
                    for key in (
                        "FEISHU_DIRECT_CHALLENGE_NONCE",
                        "FEISHU_GROUP_CHALLENGE_NONCE",
                        "FEISHU_CHALLENGE_ISSUED_AT",
                        "FEISHU_CHALLENGE_WINDOW_SECONDS",
                    )
                }
            )
            return updater.rollback_live_message_e2e(
                expected_sha256=current.sha256,
                finalized_sha256=onboarding_session.profile_sha256 or "",
                expected_fields=expected_fields,
                predecessor_challenge_fields=predecessor,
                target_fields=session.target_fields if session is not None else None,
            )

        changed = private_store.rollback(profile_rollback=rollback_profile)
    except Exception:
        raise FeishuLiveProfileTransitionError(MESSAGE_E2E_ROLLBACK_FAILED) from None
    return MESSAGE_E2E_ROLLBACK_READY if changed else MESSAGE_E2E_ROLLBACK_REPLAYED


def validate_message_e2e_runtime(
    *,
    environ: Mapping[str, str] | None = None,
    profile_updater: _ProfileUpdater | None = None,
    onboarding_store: _OnboardingStore | None = None,
    live_store: LiveE2EPrivateStore | None = None,
    now: datetime | None = None,
) -> tuple[FeishuLiveSettings, LiveE2ESession]:
    """Prove the exact committed generation before starting any DB or worker I/O."""

    source = os.environ if environ is None else environ
    updater = profile_updater or AtomicProfileUpdater()
    onboarding = onboarding_store or OnboardingPrivateStore()
    private_store = live_store or LiveE2EPrivateStore()
    checked_now = datetime.now(UTC) if now is None else now
    try:
        snapshot = updater.snapshot_fields(tuple(sorted(_MESSAGE_PROFILE_FIELDS)))
        values = _validated_profile_values(
            snapshot,
            source,
            allowed_phases={("message-evidence", "true", "true")},
            expected_fields=_MESSAGE_PROFILE_FIELDS,
        )
        onboarding_session = _validated_finalized_session(
            onboarding,
            expected_app_id=values["FEISHU_APP_ID"],
        )
        live_session = private_store.read_committed(now=checked_now)
        target = _validated_connection_target(source, values)
        settings = FeishuLiveSettings.from_environment(
            FeishuLiveMode.MESSAGE_EVIDENCE,
            source,
            now_factory=lambda: checked_now,
        )
        _, inputs = settings.require_enabled()
        if (
            onboarding_session.profile_sha256 is None
            or snapshot.sha256 != live_session.final_profile_sha256
            or onboarding_session.session_sha256
            != live_session.onboarding_session_sha256
            or onboarding_session.profile_sha256
            != live_session.predecessor_profile_sha256
            or target != inputs.resolve()
            or target.target_sha256 != live_session.target_sha256
        ):
            raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED)
        return settings, live_session
    except Exception:
        raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED) from None


def _validated_profile_values(
    snapshot: OnboardingProfileSnapshot,
    source: Mapping[str, str],
    *,
    allowed_phases: set[tuple[str, str, str]],
    expected_fields: frozenset[str] = _PROFILE_FIELDS,
) -> dict[str, str]:
    values = dict(snapshot.values)
    if set(values) != expected_fields or any(
        source.get(key) != value for key, value in values.items()
    ):
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
    if (
        values["APP_ENV"] != "feishu_worker"
        or values["FEISHU_LIVE_PROFILE"] != PROFILE_NAME
        or values["FEISHU_LIVE_VERIFY_ENABLED"] != "true"
        or values["FEISHU_ONBOARDING_ENABLED"] != "true"
        or (
            values["FEISHU_LIVE_MODE"],
            values["FEISHU_WORKER_ENABLED"],
            values["FEISHU_OUTBOUND_ENABLED"],
        )
        not in allowed_phases
    ):
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
    return values


def _validated_target(
    source: Mapping[str, str],
    values: Mapping[str, str],
) -> FeishuProvisioningTarget:
    controlled_database = validate_task011a_database_target(
        migration_url=values["DB_MIGRATION_URL"],
        runtime_url=values["DB_URL"],
        runtime_role=values["DB_RUNTIME_ROLE"],
    )
    if (
        resolve_task011a_database_ssl_mode(controlled_database)
        != values["DB_SSL_MODE"]
    ):
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
    provision = FeishuLiveSettings.from_environment(
        FeishuLiveMode.PROVISION,
        _OverrideEnvironment(
            source,
            {"FEISHU_LIVE_MODE": FeishuLiveMode.PROVISION.value},
        ),
    )
    preflight = FeishuLiveSettings.from_environment(
        FeishuLiveMode.PREFLIGHT,
        _OverrideEnvironment(
            source,
            {"FEISHU_LIVE_MODE": FeishuLiveMode.PREFLIGHT.value},
        ),
    )
    provision_database, provision_inputs = provision.require_enabled()
    preflight_database, preflight_inputs = preflight.require_enabled()
    del provision_database, preflight_database
    provision_target = provision_inputs.resolve()
    preflight_target = preflight_inputs.resolve()
    if provision_target != preflight_target or preflight.runtime_role is None:
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
    return provision_target


def _validated_connection_target(
    source: Mapping[str, str],
    values: Mapping[str, str],
) -> FeishuProvisioningTarget:
    controlled_database = validate_task011a_database_target(
        migration_url=values["DB_MIGRATION_URL"],
        runtime_url=values["DB_URL"],
        runtime_role=values["DB_RUNTIME_ROLE"],
    )
    if (
        resolve_task011a_database_ssl_mode(controlled_database)
        != values["DB_SSL_MODE"]
    ):
        raise FeishuLiveProfileTransitionError(PROFILE_CONNECTION_SMOKE_FAILED)
    preflight = FeishuLiveSettings.from_environment(
        FeishuLiveMode.PREFLIGHT,
        _OverrideEnvironment(
            source,
            {
                "FEISHU_LIVE_MODE": FeishuLiveMode.PREFLIGHT.value,
                "FEISHU_WORKER_ENABLED": "false",
                "FEISHU_OUTBOUND_ENABLED": "false",
            },
        ),
    )
    connection = FeishuLiveSettings.from_environment(
        FeishuLiveMode.CONNECTION_SMOKE,
        _OverrideEnvironment(
            source,
            {
                "FEISHU_LIVE_MODE": FeishuLiveMode.CONNECTION_SMOKE.value,
                "FEISHU_WORKER_ENABLED": "true",
                "FEISHU_OUTBOUND_ENABLED": "false",
            },
        ),
    )
    _, preflight_inputs = preflight.require_enabled()
    _, connection_inputs = connection.require_enabled()
    preflight_target = preflight_inputs.resolve()
    connection_target = connection_inputs.resolve()
    if (
        preflight_target != connection_target
        or preflight.runtime_role is None
        or preflight.runtime_role != connection.runtime_role
        or connection.worker_settings is None
    ):
        raise FeishuLiveProfileTransitionError(PROFILE_CONNECTION_SMOKE_FAILED)
    return connection_target


def _validated_finalized_generation(
    store: _OnboardingStore,
    *,
    expected_app_id: str,
) -> str:
    session = _validated_finalized_session(store, expected_app_id=expected_app_id)
    if session.profile_sha256 is None:
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
    return session.profile_sha256


def _validated_finalized_session(
    store: _OnboardingStore,
    *,
    expected_app_id: str,
) -> FeishuOnboardingSession:
    session, evidence = store.read_current()
    if (
        session.state is not FeishuOnboardingState.FINALIZED
        or session.profile_sha256 is None
        or session.expected_app_id != expected_app_id
        or evidence.mode is not FeishuOnboardingMode.ONBOARDING_FINALIZE
        or evidence.outcome is not FeishuOnboardingOutcome.PASSED
        or evidence.status_code
        not in {
            FeishuOnboardingStatusCode.FINALIZED,
            FeishuOnboardingStatusCode.FINALIZE_REPLAYED,
        }
    ):
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
    expected_evidence = onboarding_evidence(
        FeishuOnboardingTransition(
            session=session,
            status_code=evidence.status_code,
            rejection_reason=evidence.rejection_reason,
        ),
        mode=evidence.mode,
    )
    if evidence != expected_evidence:
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
    return session


def _read_live_evidence(
    path: Path,
    root: Path,
    ignored: Callable[[Path], bool],
) -> FeishuLiveEvidence:
    try:
        path.absolute().relative_to(root.absolute())
        if not ignored(path):
            raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
        _assert_safe_path_components(path.parent, root)
        before = path.lstat()
        if not _is_safe_regular_info(before) or before.st_size > MAX_EVIDENCE_BYTES:
            raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        try:
            opened_before = os.fstat(descriptor)
            if not _same_file(before, opened_before) or not _is_safe_regular_info(
                opened_before
            ):
                raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
            chunks: list[bytes] = []
            size = 0
            while True:
                chunk = os.read(descriptor, min(4096, MAX_EVIDENCE_BYTES + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_EVIDENCE_BYTES:
                    raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
            opened_after = os.fstat(descriptor)
            if not _same_snapshot(opened_before, opened_after):
                raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
        finally:
            os.close(descriptor)
        after = path.lstat()
        if not _same_file(opened_after, after) or not _is_safe_regular_info(after):
            raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
        payload = b"".join(chunks)
        if payload.startswith(b"\xef\xbb\xbf") or b"\x00" in payload:
            raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
        text = payload.decode("utf-8", errors="strict")
        return FeishuLiveEvidence.model_validate_json(text, strict=True)
    except FeishuLiveProfileTransitionError:
        raise
    except (OSError, UnicodeDecodeError, ValidationError, ValueError):
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED) from None


def _validate_provision_evidence(
    evidence: FeishuLiveEvidence,
    target: FeishuProvisioningTarget,
) -> None:
    counts = evidence.counts.model_dump()
    hashes = evidence.hashes.model_dump()
    expected = target.expected_mapping_count
    created = evidence.counts.created_mappings
    reused = evidence.counts.reused_mappings
    valid_status = evidence.status_code in {
        FeishuLiveStatusCode.PROVISIONED,
        FeishuLiveStatusCode.PROVISION_REPLAYED,
    }
    status_counts_match = (
        evidence.status_code is FeishuLiveStatusCode.PROVISIONED and created > 0
    ) or (
        evidence.status_code is FeishuLiveStatusCode.PROVISION_REPLAYED
        and created == 0
        and reused == expected
    )
    if (
        evidence.mode is not FeishuLiveMode.PROVISION
        or evidence.outcome is not FeishuLiveOutcome.PASSED
        or not valid_status
        or not status_counts_match
        or evidence.revision is not None
        or evidence.counts.expected_mappings != expected
        or created + reused != expected
        or any(counts[field] != 0 for field in _ZERO_PROVISION_COUNT_FIELDS)
        or hashes["target_sha256"] != target.target_sha256
        or any(value is not None for key, value in hashes.items() if key != "target_sha256")
    ):
        raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)


def _validate_preflight_evidence(
    evidence: FeishuLiveEvidence,
    target: FeishuProvisioningTarget,
) -> None:
    counts = evidence.counts.model_dump()
    hashes = evidence.hashes.model_dump()
    expected = target.expected_mapping_count
    if (
        evidence.mode is not FeishuLiveMode.PREFLIGHT
        or evidence.outcome is not FeishuLiveOutcome.PASSED
        or evidence.status_code is not FeishuLiveStatusCode.PREFLIGHT_PASSED
        or evidence.revision != FEISHU_MIGRATION_HEAD
        or evidence.counts.expected_mappings != expected
        or evidence.counts.active_mappings != expected
        or evidence.counts.grant_checks != FEISHU_PREFLIGHT_GRANT_CHECK_COUNT
        or evidence.counts.valid_grants != FEISHU_PREFLIGHT_GRANT_CHECK_COUNT
        or any(
            value != 0
            for key, value in counts.items()
            if key not in _PREFLIGHT_NONZERO_COUNT_FIELDS
        )
        or hashes["target_sha256"] != target.target_sha256
        or any(value is not None for key, value in hashes.items() if key != "target_sha256")
    ):
        raise FeishuLiveProfileTransitionError(PROFILE_CONNECTION_SMOKE_FAILED)


def _validate_connection_smoke_evidence(
    evidence: FeishuLiveEvidence,
    target: FeishuProvisioningTarget,
) -> None:
    counts = evidence.counts.model_dump()
    hashes = evidence.hashes.model_dump()
    expected = target.expected_mapping_count
    if (
        evidence.mode is not FeishuLiveMode.CONNECTION_SMOKE
        or evidence.outcome is not FeishuLiveOutcome.INCONCLUSIVE
        or evidence.status_code is not FeishuLiveStatusCode.CONNECTION_INCONCLUSIVE
        or evidence.revision != FEISHU_MIGRATION_HEAD
        or evidence.counts.expected_mappings != expected
        or evidence.counts.active_mappings != expected
        or evidence.counts.grant_checks != FEISHU_PREFLIGHT_GRANT_CHECK_COUNT
        or evidence.counts.valid_grants != FEISHU_PREFLIGHT_GRANT_CHECK_COUNT
        or any(
            value != 0
            for key, value in counts.items()
            if key not in _PREFLIGHT_NONZERO_COUNT_FIELDS
        )
        or hashes["target_sha256"] != target.target_sha256
        or any(value is not None for key, value in hashes.items() if key != "target_sha256")
    ):
        raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED)


def _bounded_message_window(value: str) -> int:
    try:
        parsed = int(value or str(DEFAULT_LIVE_WINDOW_SECONDS))
    except ValueError:
        raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED) from None
    if not MIN_LIVE_WINDOW_SECONDS <= parsed <= MAX_LIVE_WINDOW_SECONDS:
        raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED)
    return parsed


def _new_live_tokens(
    token_hex: Callable[[int], str],
    *,
    forbidden: set[str],
) -> tuple[str, str, str]:
    generated: list[str] = []
    for _ in range(12):
        value = token_hex(32)
        if (
            len(value) == 64
            and all(character in "0123456789abcdef" for character in value)
            and value not in forbidden
            and value not in generated
        ):
            generated.append(value)
        if len(generated) == 3:
            return generated[0], generated[1], generated[2]
    raise FeishuLiveProfileTransitionError(MESSAGE_E2E_PREPARE_FAILED)


def _assert_safe_path_components(path: Path, root: Path) -> None:
    current = path.absolute()
    boundary = root.absolute()
    while True:
        info = current.lstat()
        if current.is_symlink() or _is_reparse_point(info) or not stat.S_ISDIR(info.st_mode):
            raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
        if current == boundary:
            return
        if current.parent == current:
            raise FeishuLiveProfileTransitionError(PROFILE_PREFLIGHT_FAILED)
        current = current.parent


def _is_safe_regular_single_link(path: Path) -> bool:
    try:
        return _is_safe_regular_info(path.lstat()) and not path.is_symlink()
    except OSError:
        return False


def _is_safe_regular_info(info: os.stat_result) -> bool:
    return (
        stat.S_ISREG(info.st_mode)
        and not _is_reparse_point(info)
        and info.st_nlink == 1
    )


def _is_reparse_point(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _same_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (left.st_dev, left.st_ino) == (right.st_dev, right.st_ino)


def _same_snapshot(left: os.stat_result, right: os.stat_result) -> bool:
    return _same_file(left, right) and (
        left.st_size,
        left.st_mtime_ns,
    ) == (
        right.st_size,
        right.st_mtime_ns,
    )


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


def _inner_command(command_value: str) -> tuple[str, ...]:
    return (
        "uv",
        "run",
        "--no-sync",
        "--env-file",
        PROFILE_NAME,
        "python",
        "scripts/run_feishu_live_profile.py",
        "--inner",
        command_value,
    )

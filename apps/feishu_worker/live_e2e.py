"""Private live-message generation and foreground worker supervision for TASK-011A."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import signal
import stat
import subprocess
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from apps.feishu_worker.live_launcher import (
    PROFILE_NAME,
    ROOT,
    sanitize_live_subprocess_environment,
)
from apps.feishu_worker.live_verify import (
    FeishuLiveEvidenceWriter,
    SupervisedProcess,
)
from apps.feishu_worker.onboarding_finalize import _resolved_git_common_dir
from apps.feishu_worker.onboarding_state import (
    AclAdapter,
    AclPrincipal,
    GitIgnoreChecker,
    IgnoreChecker,
    OnboardingFileSecurity,
    OnboardingLocalPaths,
    PlatformAclAdapter,
)
from apps.feishu_worker.process_tree import (
    WindowsOwnedProcess,
    start_owned_process,
)
from apps.feishu_worker.runtime import (
    FEISHU_WORKER_EXIT_OUTBOUND_FAILED,
    FEISHU_WORKER_EXIT_OUTBOUND_STOPPED,
    FEISHU_WORKER_EXIT_WS_FAILED,
    FEISHU_WORKER_EXIT_WS_STOPPED,
)
from database.task011a_target import (
    task011a_effective_ssl_mode,
    validate_task011a_database_url,
    validate_task011a_runtime_role,
)
from imaging_domain.feishu_live import (
    FeishuLiveEvidence,
    FeishuLiveMode,
    FeishuLiveOutcome,
)

LIVE_SESSION_SCHEMA = "task011a.feishu-live-session.v1"
LIVE_RECOVERY_SCHEMA = "task011a.feishu-live-session-recovery.v1"
PREPARE_MESSAGE_E2E_COMMAND = "prepare-message-e2e"
PREPARE_MESSAGE_E2E_DEMO_COMMAND = "prepare-message-e2e-demo"
ROLLBACK_MESSAGE_E2E_COMMAND = "rollback-message-e2e"
RUN_MESSAGE_E2E_COMMAND = "run-message-e2e"
RUN_MESSAGE_E2E_DEMO_COMMAND = "run-demo-15m"
HARDEN_FORMAL_PROFILE_COMMAND = "harden-formal-profile"
FORMAL_PROFILE_ACL_HARDENED = "FEISHU_FORMAL_PROFILE_ACL_HARDENED"
FORMAL_PROFILE_ACL_REPLAYED = "FEISHU_FORMAL_PROFILE_ACL_REPLAYED"
FORMAL_PROFILE_ACL_FAILED = "FEISHU_FORMAL_PROFILE_ACL_FAILED"
MESSAGE_E2E_READY = "FEISHU_LIVE_MESSAGE_E2E_READY"
MESSAGE_E2E_REPLAYED = "FEISHU_LIVE_MESSAGE_E2E_REPLAYED"
MESSAGE_E2E_PREPARE_FAILED = "FEISHU_LIVE_MESSAGE_E2E_PREPARE_FAILED"
MESSAGE_E2E_DEMO_READY = "FEISHU_LIVE_MESSAGE_E2E_DEMO_READY"
MESSAGE_E2E_DEMO_REPLAYED = "FEISHU_LIVE_MESSAGE_E2E_DEMO_REPLAYED"
MESSAGE_E2E_DEMO_PREPARE_FAILED = "FEISHU_LIVE_MESSAGE_E2E_DEMO_PREPARE_FAILED"
MESSAGE_E2E_DEMO_STOPPED = "FEISHU_LIVE_MESSAGE_E2E_DEMO_STOPPED"
MESSAGE_E2E_DEMO_FAILED = "FEISHU_LIVE_MESSAGE_E2E_DEMO_FAILED"
MESSAGE_E2E_ROLLBACK_READY = "FEISHU_LIVE_MESSAGE_E2E_ROLLBACK_READY"
MESSAGE_E2E_ROLLBACK_REPLAYED = "FEISHU_LIVE_MESSAGE_E2E_ROLLBACK_REPLAYED"
MESSAGE_E2E_ROLLBACK_FAILED = "FEISHU_LIVE_MESSAGE_E2E_ROLLBACK_FAILED"
MESSAGE_E2E_PASSED = "FEISHU_LIVE_MESSAGE_E2E_PASSED"
MESSAGE_E2E_INCONCLUSIVE = "FEISHU_LIVE_MESSAGE_E2E_INCONCLUSIVE"
MESSAGE_E2E_FAILED = "FEISHU_LIVE_MESSAGE_E2E_FAILED"
MESSAGE_E2E_WORKER_STOPPED = "FEISHU_LIVE_MESSAGE_E2E_WORKER_STOPPED"
MESSAGE_E2E_WORKER_FAILED = "FEISHU_LIVE_MESSAGE_E2E_WORKER_FAILED"
MESSAGE_E2E_WS_STOPPED = "FEISHU_LIVE_MESSAGE_E2E_WS_STOPPED"
MESSAGE_E2E_WS_FAILED = "FEISHU_LIVE_MESSAGE_E2E_WS_FAILED"
MESSAGE_E2E_OUTBOUND_STOPPED = "FEISHU_LIVE_MESSAGE_E2E_OUTBOUND_STOPPED"
MESSAGE_E2E_OUTBOUND_FAILED = "FEISHU_LIVE_MESSAGE_E2E_OUTBOUND_FAILED"
MESSAGE_E2E_DISPATCHER_STOPPED = "FEISHU_LIVE_MESSAGE_E2E_DISPATCHER_STOPPED"
MESSAGE_E2E_DISPATCHER_FAILED = "FEISHU_LIVE_MESSAGE_E2E_DISPATCHER_FAILED"
MIN_LIVE_WINDOW_SECONDS = 30
MAX_LIVE_WINDOW_SECONDS = 900
DEFAULT_LIVE_WINDOW_SECONDS = 300
DEMO_LIVE_WINDOW_SECONDS = MAX_LIVE_WINDOW_SECONDS
MAX_LIVE_SESSION_BYTES = 8 * 1024
MAX_LIVE_CHALLENGE_BYTES = 1024
FORMAL_PROFILE_NAME = ".env.task005c.local"
MAX_FORMAL_PROFILE_BYTES = 64 * 1024
# The fixed no-HTTP dispatcher has one worker. Two live challenges may each
# consume the 45-second gateway timeout serially; keep another 30 seconds for
# the committed terminal facts and final card delivery to become observable.
FORMAL_COMPLETION_DRAIN_SECONDS = 120.0
MAX_WORKER_PROCESS_RESTARTS = 1
OUTER_SUPERVISOR_SECONDS = MAX_LIVE_WINDOW_SECONDS + int(
    FORMAL_COMPLETION_DRAIN_SECONDS
) + 30
_HEX_32_64 = re.compile(r"^[0-9a-f]{32,64}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class FeishuLiveE2EError(RuntimeError):
    """Fixed-code failure that never carries private generation values."""


class LiveE2ESession(BaseModel):
    """Private commit marker for one non-renewable live-message generation."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["task011a.feishu-live-session.v1"] = (
        "task011a.feishu-live-session.v1"
    )
    session_id: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)
    onboarding_session_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    final_profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    target_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    direct_nonce: str = Field(pattern=r"^[0-9a-f]{32,64}$", repr=False)
    group_nonce: str = Field(pattern=r"^[0-9a-f]{32,64}$", repr=False)
    previous_direct_nonce: str = Field(repr=False)
    previous_group_nonce: str = Field(repr=False)
    previous_issued_at: str = Field(repr=False)
    previous_window_seconds: str = Field(repr=False)
    issued_at: datetime
    expires_at: datetime
    challenge_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("issued_at", "expires_at")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("FEISHU_LIVE_SESSION_INVALID")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _valid_generation(self) -> LiveE2ESession:
        ttl = (self.expires_at - self.issued_at).total_seconds()
        if (
            self.direct_nonce == self.group_nonce
            or not MIN_LIVE_WINDOW_SECONDS <= ttl <= MAX_LIVE_WINDOW_SECONDS
        ):
            raise ValueError("FEISHU_LIVE_SESSION_INVALID")
        return self

    def __repr__(self) -> str:
        return "LiveE2ESession(values='[REDACTED]')"

    @property
    def session_sha256(self) -> str:
        return hashlib.sha256(_session_payload(self)).hexdigest()

    @property
    def predecessor_challenge_fields(self) -> dict[str, str]:
        return {
            "FEISHU_DIRECT_CHALLENGE_NONCE": self.previous_direct_nonce,
            "FEISHU_GROUP_CHALLENGE_NONCE": self.previous_group_nonce,
            "FEISHU_CHALLENGE_ISSUED_AT": self.previous_issued_at,
            "FEISHU_CHALLENGE_WINDOW_SECONDS": self.previous_window_seconds,
        }

    @property
    def target_fields(self) -> dict[str, str]:
        return {
            "FEISHU_LIVE_MODE": FeishuLiveMode.MESSAGE_EVIDENCE.value,
            "FEISHU_WORKER_ENABLED": "true",
            "FEISHU_OUTBOUND_ENABLED": "true",
            "FEISHU_DIRECT_CHALLENGE_NONCE": self.direct_nonce,
            "FEISHU_GROUP_CHALLENGE_NONCE": self.group_nonce,
            "FEISHU_CHALLENGE_ISSUED_AT": _format_utc(self.issued_at),
            "FEISHU_CHALLENGE_WINDOW_SECONDS": str(
                int((self.expires_at - self.issued_at).total_seconds())
            ),
        }


class _LiveRecovery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["task011a.feishu-live-session-recovery.v1"] = (
        "task011a.feishu-live-session-recovery.v1"
    )
    session_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    challenge_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    final_profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class _LiveRollbackRecovery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["task011a.feishu-live-rollback-recovery.v1"] = (
        "task011a.feishu-live-rollback-recovery.v1"
    )
    session_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    challenge_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    final_profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


_ProfileCommit = Callable[
    [LiveE2ESession | None, Callable[[str], None] | None],
    tuple[bool, str],
]
_ProfileRollback = Callable[[LiveE2ESession | None], tuple[bool, str]]


class LiveE2EPrivateStore:
    """Crash-consistent private generation store; session is committed last."""

    def __init__(
        self,
        *,
        paths: OnboardingLocalPaths | None = None,
        acl: AclAdapter | None = None,
        ignore_checker: IgnoreChecker | None = None,
        replace: Callable[[Path, Path], None] = os.replace,
        remove: Callable[[Path], None] | None = None,
    ) -> None:
        self._paths = paths or OnboardingLocalPaths.production()
        self._acl = acl or PlatformAclAdapter()
        self._ignore = ignore_checker or GitIgnoreChecker(self._paths.workspace_root)
        self._security = OnboardingFileSecurity(self._paths, self._acl)
        self._replace = replace
        self._remove = remove or (lambda path: path.unlink(missing_ok=True))

    def commit(
        self,
        *,
        session_factory: Callable[[str], LiveE2ESession],
        profile_commit: _ProfileCommit,
    ) -> tuple[bool, LiveE2ESession]:
        self._prepare()
        self._reclaim_stale_lock()
        with self._lock():
            official = self._paths.live_session.exists()
            recovery = self._paths.live_recovery.exists()
            transient = (
                self._paths.live_session_temporary.exists()
                or self._paths.live_challenge_temporary.exists()
            )
            if (
                transient
                and not recovery
                and not official
                and not self._paths.live_challenge.exists()
            ):
                # Profile replacement cannot begin until the recovery marker exists.
                # Orphan staging files are therefore an uncommitted generation.
                self._cleanup_temporary()
                transient = False
            if official and not recovery and not transient:
                session = self._read_committed_locked()
                changed, profile_sha256 = profile_commit(session, None)
                if changed or profile_sha256 != session.final_profile_sha256:
                    raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
                return False, session
            if recovery:
                session = self._read_recovery_locked()
                changed, profile_sha256 = profile_commit(session, None)
                del changed
                if profile_sha256 != session.final_profile_sha256:
                    raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
                self._commit_staged_locked(session)
                return True, session
            if official or transient or self._paths.live_challenge.exists():
                raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)

            staged_session: LiveE2ESession | None = None

            def stage(final_profile_sha256: str) -> None:
                nonlocal staged_session
                staged_session = session_factory(final_profile_sha256)
                self._stage_locked(staged_session)

            changed, profile_sha256 = profile_commit(None, stage)
            if (
                not changed
                or staged_session is None
                or profile_sha256 != staged_session.final_profile_sha256
            ):
                raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
            self._commit_staged_locked(staged_session)
            return True, staged_session

    def read_committed(self, *, now: datetime) -> LiveE2ESession:
        self._prepare()
        self._reclaim_stale_lock()
        with self._lock():
            session = self._read_committed_locked()
            if not session.issued_at <= _aware_utc(now) < session.expires_at:
                raise FeishuLiveE2EError(MESSAGE_E2E_FAILED)
            return session

    def rollback(self, *, profile_rollback: _ProfileRollback) -> bool:
        """Restore the proven connection-smoke predecessor, then discard one live generation."""

        self._prepare()
        self._reclaim_stale_lock()
        with self._lock():
            if (
                self._paths.live_session_temporary.exists()
                or self._paths.live_challenge_temporary.exists()
            ):
                raise FeishuLiveE2EError(MESSAGE_E2E_ROLLBACK_FAILED)
            if self._paths.live_recovery.exists():
                session = self._read_rollback_recovery_locked()
                profile_rollback(session)
                self._discard_generation_locked(session)
                return True
            session_exists = self._paths.live_session.exists()
            challenge_exists = self._paths.live_challenge.exists()
            if session_exists != challenge_exists:
                raise FeishuLiveE2EError(MESSAGE_E2E_ROLLBACK_FAILED)
            if not session_exists:
                changed, _ = profile_rollback(None)
                if changed:
                    raise FeishuLiveE2EError(MESSAGE_E2E_ROLLBACK_FAILED)
                return False
            session = self._read_committed_locked()
            marker = _LiveRollbackRecovery(
                session_sha256=session.session_sha256,
                challenge_sha256=session.challenge_sha256,
                predecessor_profile_sha256=session.predecessor_profile_sha256,
                final_profile_sha256=session.final_profile_sha256,
            )
            self._secure_create(
                self._paths.live_recovery,
                marker.model_dump_json(indent=2).encode("utf-8") + b"\n",
            )
            profile_rollback(session)
            self._discard_generation_locked(session)
            return True

    def _stage_locked(self, session: LiveE2ESession) -> None:
        session_payload = _session_payload(session)
        challenge_payload = _challenge_payload(session)
        marker_payload = (
            _LiveRecovery(
                session_sha256=hashlib.sha256(session_payload).hexdigest(),
                challenge_sha256=hashlib.sha256(challenge_payload).hexdigest(),
                predecessor_profile_sha256=session.predecessor_profile_sha256,
                final_profile_sha256=session.final_profile_sha256,
            ).model_dump_json(indent=2).encode("utf-8")
            + b"\n"
        )
        if (
            len(session_payload) > MAX_LIVE_SESSION_BYTES
            or len(challenge_payload) > MAX_LIVE_CHALLENGE_BYTES
        ):
            raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
        try:
            self._secure_create(self._paths.live_session_temporary, session_payload)
            self._secure_create(self._paths.live_challenge_temporary, challenge_payload)
            self._secure_create(self._paths.live_recovery, marker_payload)
        except Exception:
            self._cleanup_temporary()
            raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED) from None

    def _commit_staged_locked(self, session: LiveE2ESession) -> None:
        challenge_payload = _challenge_payload(session)
        session_payload = _session_payload(session)
        try:
            if self._paths.live_challenge.exists():
                committed_challenge = self._read_file(
                    self._paths.live_challenge,
                    MAX_LIVE_CHALLENGE_BYTES,
                )
                if committed_challenge != challenge_payload:
                    raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
                self._paths.live_challenge_temporary.unlink(missing_ok=True)
            else:
                self._replace(
                    self._paths.live_challenge_temporary,
                    self._paths.live_challenge,
                )
            if self._paths.live_session.exists():
                committed_session = self._read_file(
                    self._paths.live_session,
                    MAX_LIVE_SESSION_BYTES,
                )
                if committed_session != session_payload:
                    raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
                self._paths.live_session_temporary.unlink(missing_ok=True)
            else:
                self._replace(
                    self._paths.live_session_temporary,
                    self._paths.live_session,
                )
            self._security.assert_safe_file(self._paths.live_challenge)
            self._security.assert_private_acl(self._paths.live_challenge)
            self._security.assert_safe_file(self._paths.live_session)
            self._security.assert_private_acl(self._paths.live_session)
            self._paths.live_recovery.unlink()
        except FeishuLiveE2EError:
            raise
        except OSError:
            raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED) from None

    def _read_recovery_locked(self) -> LiveE2ESession:
        marker = _LiveRecovery.model_validate_json(
            self._read_file(self._paths.live_recovery, MAX_LIVE_SESSION_BYTES),
            strict=True,
        )
        session_path = (
            self._paths.live_session
            if self._paths.live_session.exists()
            else self._paths.live_session_temporary
        )
        session_payload = self._read_file(session_path, MAX_LIVE_SESSION_BYTES)
        session = LiveE2ESession.model_validate_json(session_payload, strict=True)
        challenge_path = (
            self._paths.live_challenge
            if self._paths.live_challenge.exists()
            else self._paths.live_challenge_temporary
        )
        challenge_payload = self._read_file(
            challenge_path,
            MAX_LIVE_CHALLENGE_BYTES,
        )
        if (
            hashlib.sha256(session_payload).hexdigest() != marker.session_sha256
            or hashlib.sha256(challenge_payload).hexdigest() != marker.challenge_sha256
            or marker.predecessor_profile_sha256
            != session.predecessor_profile_sha256
            or marker.final_profile_sha256 != session.final_profile_sha256
            or session.challenge_sha256
            != hashlib.sha256(challenge_payload).hexdigest()
            or challenge_payload != _challenge_payload(session)
        ):
            raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
        return session

    def _read_committed_locked(self) -> LiveE2ESession:
        if (
            self._paths.live_recovery.exists()
            or self._paths.live_session_temporary.exists()
            or self._paths.live_challenge_temporary.exists()
        ):
            raise FeishuLiveE2EError(MESSAGE_E2E_FAILED)
        session = LiveE2ESession.model_validate_json(
            self._read_file(self._paths.live_session, MAX_LIVE_SESSION_BYTES),
            strict=True,
        )
        challenge_payload = self._read_file(
            self._paths.live_challenge,
            MAX_LIVE_CHALLENGE_BYTES,
        )
        if (
            challenge_payload != _challenge_payload(session)
            or session.challenge_sha256
            != hashlib.sha256(challenge_payload).hexdigest()
        ):
            raise FeishuLiveE2EError(MESSAGE_E2E_FAILED)
        return session

    def _read_rollback_recovery_locked(self) -> LiveE2ESession | None:
        try:
            marker = _LiveRollbackRecovery.model_validate_json(
                self._read_file(self._paths.live_recovery, MAX_LIVE_SESSION_BYTES),
                strict=True,
            )
        except Exception:
            raise FeishuLiveE2EError(MESSAGE_E2E_ROLLBACK_FAILED) from None
        if not self._paths.live_session.exists():
            if self._paths.live_challenge.exists():
                raise FeishuLiveE2EError(MESSAGE_E2E_ROLLBACK_FAILED)
            return None
        session_payload = self._read_file(self._paths.live_session, MAX_LIVE_SESSION_BYTES)
        session = LiveE2ESession.model_validate_json(session_payload, strict=True)
        if (
            hashlib.sha256(session_payload).hexdigest() != marker.session_sha256
            or session.challenge_sha256 != marker.challenge_sha256
            or session.predecessor_profile_sha256 != marker.predecessor_profile_sha256
            or session.final_profile_sha256 != marker.final_profile_sha256
        ):
            raise FeishuLiveE2EError(MESSAGE_E2E_ROLLBACK_FAILED)
        if self._paths.live_challenge.exists():
            challenge = self._read_file(
                self._paths.live_challenge,
                MAX_LIVE_CHALLENGE_BYTES,
            )
            if (
                hashlib.sha256(challenge).hexdigest() != marker.challenge_sha256
                or challenge != _challenge_payload(session)
            ):
                raise FeishuLiveE2EError(MESSAGE_E2E_ROLLBACK_FAILED)
        return session

    def _discard_generation_locked(self, session: LiveE2ESession | None) -> None:
        try:
            if session is not None and self._paths.live_challenge.exists():
                self._remove(self._paths.live_challenge)
            if session is not None and self._paths.live_session.exists():
                self._remove(self._paths.live_session)
            self._remove(self._paths.live_recovery)
        except OSError:
            raise FeishuLiveE2EError(MESSAGE_E2E_ROLLBACK_FAILED) from None

    def _prepare(self) -> None:
        try:
            self._security.ensure_private_directory()
            if not self._ignore.is_ignored(self._paths.private_directory):
                raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
        except FeishuLiveE2EError:
            raise
        except Exception:
            raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED) from None

    def _reclaim_stale_lock(self) -> None:
        if not self._paths.live_lock.exists():
            return
        try:
            self._security.assert_safe_file(self._paths.live_lock)
            self._security.assert_private_acl(self._paths.live_lock)
            self._acl.reclaim_stale_lock(self._paths.live_lock)
        except Exception:
            raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED) from None

    @contextmanager
    def _lock(self) -> Iterator[None]:
        try:
            lease = self._acl.secure_acquire_lock(self._paths.live_lock, b"")
        except Exception:
            raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED) from None
        try:
            self._security.assert_safe_file(self._paths.live_lock)
            self._security.assert_private_acl(self._paths.live_lock)
            yield
        finally:
            with suppress(OSError):
                lease.release()

    def _secure_create(self, path: Path, payload: bytes) -> None:
        self._security.assert_safe_file(path, allow_missing=True)
        self._acl.secure_create_exclusive(path, payload)
        self._security.assert_safe_file(path)
        self._security.assert_private_acl(path)

    def _read_file(self, path: Path, limit: int) -> bytes:
        self._security.assert_safe_file(path)
        self._security.assert_private_acl(path)
        return _read_private(path, limit)

    def _cleanup_temporary(self) -> None:
        for path in (
            self._paths.live_session_temporary,
            self._paths.live_challenge_temporary,
            self._paths.live_recovery,
        ):
            with suppress(OSError):
                path.unlink(missing_ok=True)


class _EvidenceProbe(Protocol):
    async def __call__(self) -> FeishuLiveEvidence: ...


async def supervise_message_e2e(
    *,
    worker_process_factory: Callable[[], SupervisedProcess],
    dispatcher_process_factory: Callable[[], SupervisedProcess],
    evidence_probe: _EvidenceProbe,
    evidence_writer: FeishuLiveEvidenceWriter,
    deadline_seconds: float,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]],
    process_tree_stopper: Callable[[_ForegroundProcess], bool] | None = None,
) -> str:
    """Supervise both required runtimes and reap both before returning."""

    processes: list[SupervisedProcess] = []
    result = MESSAGE_E2E_FAILED
    passing_evidence: FeishuLiveEvidence | None = None
    drain_deadline_applied = False
    worker_restarts = 0
    pending_worker_failure: str | None = None
    try:
        initial_worker = worker_process_factory()
        worker: SupervisedProcess | None = initial_worker
        processes.append(initial_worker)
        dispatcher = dispatcher_process_factory()
        processes.append(dispatcher)
        deadline = monotonic() + deadline_seconds
        while monotonic() < deadline:
            dispatcher_exit = _process_exit_status(dispatcher, role="dispatcher")
            if dispatcher_exit is not None:
                result = dispatcher_exit
                break
            if worker is not None:
                worker_exit = _process_exit_status(worker, role="worker")
                if worker_exit is not None:
                    worker = None
                    if worker_restarts < MAX_WORKER_PROCESS_RESTARTS:
                        worker_restarts += 1
                        try:
                            worker = worker_process_factory()
                            processes.append(worker)
                            pending_worker_failure = None
                        except Exception:
                            pending_worker_failure = MESSAGE_E2E_WORKER_FAILED
                    else:
                        pending_worker_failure = worker_exit
            remaining = deadline - monotonic()
            if remaining <= 0:
                result = pending_worker_failure or MESSAGE_E2E_INCONCLUSIVE
                break
            try:
                evidence = await asyncio.wait_for(evidence_probe(), timeout=remaining)
            except TimeoutError:
                result = MESSAGE_E2E_FAILED
                break
            if evidence.mode is not FeishuLiveMode.MESSAGE_EVIDENCE:
                result = MESSAGE_E2E_FAILED
                break
            if evidence.outcome is FeishuLiveOutcome.PASSED:
                passing_evidence = evidence
                result = MESSAGE_E2E_PASSED
                break
            if not drain_deadline_applied and _has_in_flight_formal_job(evidence):
                deadline = max(
                    deadline,
                    monotonic() + FORMAL_COMPLETION_DRAIN_SECONDS,
                )
                drain_deadline_applied = True
            if (
                pending_worker_failure is not None
                and not _has_in_flight_formal_job(evidence)
            ):
                result = pending_worker_failure
                break
            await sleep(min(0.5, max(0.0, deadline - monotonic())))
        else:
            result = pending_worker_failure or MESSAGE_E2E_INCONCLUSIVE
    except BaseException:
        result = MESSAGE_E2E_FAILED
    finally:
        if not _stop_processes(
            processes,
            process_tree_stopper=process_tree_stopper,
        ):
            result = MESSAGE_E2E_FAILED
    if result == MESSAGE_E2E_PASSED:
        if passing_evidence is None:
            return MESSAGE_E2E_FAILED
        try:
            evidence_writer.write(passing_evidence)
        except Exception:
            return MESSAGE_E2E_FAILED
    return result


def _has_in_flight_formal_job(evidence: FeishuLiveEvidence) -> bool:
    counts = evidence.counts
    return (
        counts.direct_jobs == 1 and counts.direct_final_deliveries == 0
    ) or (
        counts.group_jobs == 1 and counts.group_final_deliveries == 0
    )


def _process_exit_status(
    process: SupervisedProcess,
    *,
    role: Literal["worker", "dispatcher"],
) -> str | None:
    try:
        returncode = process.poll()
    except Exception:
        returncode = 1
    if returncode is None:
        return None
    if role == "worker":
        fixed_worker_statuses = {
            FEISHU_WORKER_EXIT_WS_STOPPED: MESSAGE_E2E_WS_STOPPED,
            FEISHU_WORKER_EXIT_WS_FAILED: MESSAGE_E2E_WS_FAILED,
            FEISHU_WORKER_EXIT_OUTBOUND_STOPPED: MESSAGE_E2E_OUTBOUND_STOPPED,
            FEISHU_WORKER_EXIT_OUTBOUND_FAILED: MESSAGE_E2E_OUTBOUND_FAILED,
        }
        fixed_status = fixed_worker_statuses.get(returncode)
        if fixed_status is not None:
            return fixed_status
    statuses = {
        ("worker", True): MESSAGE_E2E_WORKER_STOPPED,
        ("worker", False): MESSAGE_E2E_WORKER_FAILED,
        ("dispatcher", True): MESSAGE_E2E_DISPATCHER_STOPPED,
        ("dispatcher", False): MESSAGE_E2E_DISPATCHER_FAILED,
    }
    return statuses[(role, returncode == 0)]


def build_exact_profile_worker_process(
    *,
    environ: Mapping[str, str] | None = None,
) -> SupervisedProcess:
    """Start exactly one silent worker child under the approved ignored profile."""

    return cast(
        SupervisedProcess,
        start_owned_process(
            [
                "uv",
                "run",
                "--no-sync",
                "--env-file",
                PROFILE_NAME,
                "python",
                "scripts/run_feishu_worker.py",
            ],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=sanitize_live_subprocess_environment(
                os.environ if environ is None else environ
            ),
        ),
    )


class FixedFormalProfileResolver:
    """Resolve the one original-checkout formal profile without opening it."""

    def __init__(
        self,
        *,
        workspace_root: Path = ROOT,
        git_common_dir: Callable[[Path], Path] = _resolved_git_common_dir,
        is_ignored: Callable[[Path, Path], bool] | None = None,
        acl: AclAdapter | None = None,
    ) -> None:
        self._workspace_root = workspace_root
        self._git_common_dir = git_common_dir
        self._is_ignored = is_ignored or _formal_profile_is_ignored
        self._acl = acl or PlatformAclAdapter()

    def resolve(self) -> Path:
        try:
            profile = self._candidate()
            if not _acl_is_private(self._acl, profile):
                raise OSError
            return profile
        except Exception:
            raise FeishuLiveE2EError(MESSAGE_E2E_FAILED) from None

    def harden(self) -> bool:
        """Harden the fixed profile DACL without opening or reading the file."""

        try:
            profile = self._candidate()
            if _acl_is_private(self._acl, profile):
                return False
            if not self._acl.inspect(profile).owner_is_current_user:
                raise OSError
            self._acl.harden_existing(profile)
            if self._candidate() != profile or not _acl_is_private(self._acl, profile):
                raise OSError
            return True
        except Exception:
            raise FeishuLiveE2EError(FORMAL_PROFILE_ACL_FAILED) from None

    def _candidate(self) -> Path:
        common = self._git_common_dir(self._workspace_root).resolve(strict=True)
        if common.name != ".git" or not common.is_dir():
            raise OSError
        original_root = common.parent
        profile = original_root / FORMAL_PROFILE_NAME
        info = profile.lstat()
        attributes = getattr(info, "st_file_attributes", 0)
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or profile.is_symlink()
            or attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            or info.st_nlink != 1
            or info.st_size > MAX_FORMAL_PROFILE_BYTES
            or not self._is_ignored(original_root, profile)
        ):
            raise OSError
        return profile


def build_exact_profile_formal_dispatcher_process(
    *,
    environ: Mapping[str, str] | None = None,
    resolver: FixedFormalProfileResolver | None = None,
) -> SupervisedProcess:
    """Start the no-HTTP formal dispatcher under its fixed original profile."""

    profile = (resolver or FixedFormalProfileResolver()).resolve()
    source = os.environ if environ is None else environ
    return cast(
        SupervisedProcess,
        start_owned_process(
            [
                "uv",
                "run",
                "--no-sync",
                "--env-file",
                profile.as_posix(),
                "python",
                "scripts/run_feishu_formal_dispatcher.py",
            ],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_formal_dispatcher_environment(source),
        ),
    )


def _formal_dispatcher_environment(source: Mapping[str, str]) -> dict[str, str]:
    """Overlay only the already-validated TASK-011A runtime database target."""

    try:
        database_url = validate_task011a_database_url(source["DB_URL"])
        runtime_role = validate_task011a_runtime_role(source["DB_RUNTIME_ROLE"])
        ssl_mode = source["DB_SSL_MODE"]
        if task011a_effective_ssl_mode(database_url) != ssl_mode:
            raise ValueError
        environment = sanitize_live_subprocess_environment(source)
        environment.update(
            {
                "DB_URL": database_url,
                "DB_RUNTIME_ROLE": runtime_role,
                "DB_SSL_MODE": ssl_mode,
            }
        )
        for name in ("DB_POOL_MAX", "DB_STATEMENT_TIMEOUT_MS"):
            if value := source.get(name):
                environment[name] = value
        return environment
    except Exception:
        raise FeishuLiveE2EError(MESSAGE_E2E_FAILED) from None


class _ForegroundProcess(SupervisedProcess, Protocol):
    pid: int
    returncode: int | None

    def communicate(self, timeout: float | None = None) -> tuple[str, str]: ...


def launch_message_e2e_supervisor(
    *,
    profile_exists: Callable[[Path], bool] | None = None,
    profile_is_ignored: Callable[[Path], bool] | None = None,
    process_factory: Callable[[Sequence[str]], _ForegroundProcess] | None = None,
    process_tree_stopper: Callable[[_ForegroundProcess], bool] | None = None,
) -> tuple[int, str]:
    """Outer fixed-profile launcher; it never opens the profile itself."""

    profile = ROOT / PROFILE_NAME
    exists = profile_exists or _safe_profile
    ignored = profile_is_ignored or _ignored_profile
    start = process_factory or build_outer_message_e2e_process
    stop_tree = process_tree_stopper or _stop_process_tree
    process: _ForegroundProcess | None = None
    try:
        if not exists(profile) or not ignored(profile):
            return 2, MESSAGE_E2E_FAILED
        process = start(
            (
                "uv",
                "run",
                "--no-sync",
                "--env-file",
                PROFILE_NAME,
                "python",
                "scripts/run_feishu_message_e2e.py",
                "--inner",
                RUN_MESSAGE_E2E_COMMAND,
            )
        )
        stdout_value, stderr_value = process.communicate(
            timeout=OUTER_SUPERVISOR_SECONDS
        )
        returncode = process.returncode
    except BaseException:
        if process is not None:
            stop_tree(process)
        return 2, MESSAGE_E2E_FAILED
    if process is None or not stop_tree(process):
        return 2, MESSAGE_E2E_FAILED
    allowed = {
        MESSAGE_E2E_PASSED: 0,
        MESSAGE_E2E_INCONCLUSIVE: 3,
        MESSAGE_E2E_FAILED: 2,
        MESSAGE_E2E_WORKER_STOPPED: 2,
        MESSAGE_E2E_WORKER_FAILED: 2,
        MESSAGE_E2E_WS_STOPPED: 2,
        MESSAGE_E2E_WS_FAILED: 2,
        MESSAGE_E2E_OUTBOUND_STOPPED: 2,
        MESSAGE_E2E_OUTBOUND_FAILED: 2,
        MESSAGE_E2E_DISPATCHER_STOPPED: 2,
        MESSAGE_E2E_DISPATCHER_FAILED: 2,
    }
    stdout = stdout_value.removesuffix("\n") if isinstance(stdout_value, str) else ""
    if (
        not isinstance(stderr_value, str)
        or stderr_value
        or stdout_value != stdout + "\n"
        or "\n" in stdout
        or "\r" in stdout
        or allowed.get(stdout) != returncode
    ):
        return 2, MESSAGE_E2E_FAILED
    if not isinstance(returncode, int):
        return 2, MESSAGE_E2E_FAILED
    return returncode, stdout


def build_outer_message_e2e_process(
    command: Sequence[str],
    *,
    environ: Mapping[str, str] | None = None,
) -> _ForegroundProcess:
    """Start the fixed inner in an OS-owned process tree held by this outer."""

    return cast(
        _ForegroundProcess,
        start_owned_process(
            command,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=sanitize_live_subprocess_environment(
                os.environ if environ is None else environ
            ),
        ),
    )


def run_message_e2e_inner(
    command: Sequence[str],
    *,
    environ: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Compatibility wrapper that preserves the same owned process-tree cleanup."""

    process = build_outer_message_e2e_process(command, environ=environ)
    try:
        stdout, stderr = process.communicate(timeout=OUTER_SUPERVISOR_SECONDS)
        returncode = process.returncode
        completed = subprocess.CompletedProcess(
            command,
            returncode if isinstance(returncode, int) else 2,
            stdout,
            stderr,
        )
        if not _stop_process_tree(process):
            return subprocess.CompletedProcess(
                command,
                2,
                f"{MESSAGE_E2E_FAILED}\n",
                "",
            )
        return completed
    except BaseException:
        _stop_process_tree(process)
        return subprocess.CompletedProcess(command, 2, f"{MESSAGE_E2E_FAILED}\n", "")


def _safe_profile(path: Path) -> bool:
    try:
        info = path.lstat()
        attributes = getattr(info, "st_file_attributes", 0)
        return (
            stat.S_ISREG(info.st_mode)
            and not path.is_symlink()
            and not attributes
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            and info.st_nlink == 1
        )
    except OSError:
        return False


def _ignored_profile(path: Path) -> bool:
    del path
    try:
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
    except Exception:
        return False


def _formal_profile_is_ignored(original_root: Path, profile: Path) -> bool:
    if profile.parent != original_root or profile.name != FORMAL_PROFILE_NAME:
        return False
    try:
        completed = subprocess.run(
            ["git", "check-ignore", "--quiet", "--", FORMAL_PROFILE_NAME],
            cwd=original_root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return completed.returncode == 0
    except Exception:
        return False


def _acl_is_private(acl: AclAdapter, path: Path) -> bool:
    try:
        snapshot = acl.inspect(path)
    except Exception:
        return False
    allowed = {
        AclPrincipal.CURRENT_USER,
        AclPrincipal.SYSTEM,
        AclPrincipal.ADMINISTRATORS,
    }
    granted: set[AclPrincipal] = set()
    if not snapshot.owner_is_current_user or not snapshot.dacl_protected:
        return False
    for entry in snapshot.entries:
        if (
            entry.inherited
            or entry.ace_flags != 0
            or not entry.allow
            or not entry.full_control
            or entry.principal not in allowed
        ):
            return False
        granted.add(entry.principal)
    return snapshot.required_principals.issubset(granted)


def _stop_processes(
    processes: Sequence[SupervisedProcess],
    *,
    process_tree_stopper: Callable[[_ForegroundProcess], bool] | None = None,
) -> bool:
    """Reap every owned runtime tree, with a direct-process fallback for fakes."""

    stopper = process_tree_stopper
    if stopper is None and all(
        isinstance(process, (subprocess.Popen, WindowsOwnedProcess))
        for process in processes
    ):
        stopper = _stop_process_tree
    if stopper is not None:
        success = True
        for process in processes:
            try:
                if not stopper(cast(_ForegroundProcess, process)):
                    success = False
            except BaseException:
                success = False
        return success

    success = True
    running: list[SupervisedProcess] = []
    for process in processes:
        try:
            if process.poll() is None:
                running.append(process)
            else:
                process.wait(timeout=0.0)
        except Exception:
            success = False
            running.append(process)
    survivors: list[SupervisedProcess] = []
    for process in running:
        try:
            process.terminate()
        except Exception:
            survivors.append(process)
    for process in running:
        if process in survivors:
            continue
        try:
            process.wait(timeout=2.0)
        except Exception:
            survivors.append(process)
    for process in survivors:
        try:
            process.kill()
        except Exception:
            success = False
    for process in survivors:
        try:
            process.wait(timeout=2.0)
        except Exception:
            success = False
    return success


def _stop_process_tree(process: _ForegroundProcess) -> bool:
    """Stop one exact owned process group/tree without process-name matching."""

    try:
        if not isinstance(process.pid, int) or process.pid <= 0:
            return False
    except Exception:
        return False
    if isinstance(process, WindowsOwnedProcess):
        return process.terminate_tree()
    if not isinstance(process, subprocess.Popen):
        return _stop_processes((process,))
    if os.name == "nt":
        try:
            if process.poll() is not None:
                process.wait(timeout=0.0)
                return False
        except Exception:
            return False
        try:
            completed = subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            process.wait(timeout=2.0)
            return completed.returncode == 0
        except Exception:
            try:
                process.kill()
                process.wait(timeout=2.0)
            except Exception:
                pass
            # Killing only the root cannot prove that its descendants were reaped.
            return False
    kill_group = getattr(os, "killpg", None)
    if not callable(kill_group):
        return _stop_processes((process,))
    try:
        kill_group(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        with suppress(Exception):
            process.wait(timeout=0.0)
        return True
    except Exception:
        pass
    else:
        if _wait_for_process_group_exit(process.pid, timeout_seconds=2.0):
            with suppress(Exception):
                process.wait(timeout=0.0)
            return True
    try:
        kill_group(process.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    except ProcessLookupError:
        with suppress(Exception):
            process.wait(timeout=0.0)
        return True
    except Exception:
        return False
    stopped = _wait_for_process_group_exit(process.pid, timeout_seconds=2.0)
    with suppress(Exception):
        process.wait(timeout=0.0)
    return stopped


def _wait_for_process_group_exit(pid: int, *, timeout_seconds: float) -> bool:
    kill_group = getattr(os, "killpg", None)
    if not callable(kill_group):
        return False
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            kill_group(pid, 0)
        except ProcessLookupError:
            return True
        except Exception:
            return False
        time.sleep(0.01)
    return False


def _session_payload(session: LiveE2ESession) -> bytes:
    return session.model_dump_json(indent=2).encode("utf-8") + b"\n"


def _challenge_payload(session: LiveE2ESession) -> bytes:
    return (
        f"TASK011A-LIVE-DIRECT:{session.direct_nonce}\n"
        "GROUP_REQUIRES_EXPLICIT_BOT_MENTION=true\n"
        f"TASK011A-LIVE-GROUP:{session.group_nonce}\n"
        f"EXPIRES_AT={_format_utc(session.expires_at)}\n"
    ).encode()


def _read_private(path: Path, limit: int) -> bytes:
    try:
        payload = path.read_bytes()
    except OSError:
        raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED) from None
    if len(payload) > limit or payload.startswith(b"\xef\xbb\xbf") or b"\x00" in payload:
        raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
    try:
        payload.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED) from None
    return payload


def _format_utc(value: datetime) -> str:
    return _aware_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise FeishuLiveE2EError(MESSAGE_E2E_FAILED)
    return value.astimezone(UTC)


def build_live_session(
    *,
    final_profile_sha256: str,
    onboarding_session_sha256: str,
    predecessor_profile_sha256: str,
    target_sha256: str,
    direct_nonce: str,
    group_nonce: str,
    previous_fields: Mapping[str, str],
    issued_at: datetime,
    window_seconds: int,
    session_id: str,
) -> LiveE2ESession:
    if (
        not _SHA256.fullmatch(final_profile_sha256)
        or not _HEX_32_64.fullmatch(direct_nonce)
        or not _HEX_32_64.fullmatch(group_nonce)
        or direct_nonce == group_nonce
        or not MIN_LIVE_WINDOW_SECONDS <= window_seconds <= MAX_LIVE_WINDOW_SECONDS
    ):
        raise FeishuLiveE2EError(MESSAGE_E2E_PREPARE_FAILED)
    expires_at = _aware_utc(issued_at) + timedelta(seconds=window_seconds)
    provisional = LiveE2ESession(
        session_id=session_id,
        onboarding_session_sha256=onboarding_session_sha256,
        predecessor_profile_sha256=predecessor_profile_sha256,
        final_profile_sha256=final_profile_sha256,
        target_sha256=target_sha256,
        direct_nonce=direct_nonce,
        group_nonce=group_nonce,
        previous_direct_nonce=previous_fields["FEISHU_DIRECT_CHALLENGE_NONCE"],
        previous_group_nonce=previous_fields["FEISHU_GROUP_CHALLENGE_NONCE"],
        previous_issued_at=previous_fields["FEISHU_CHALLENGE_ISSUED_AT"],
        previous_window_seconds=previous_fields["FEISHU_CHALLENGE_WINDOW_SECONDS"],
        issued_at=issued_at,
        expires_at=expires_at,
        challenge_sha256="0" * 64,
    )
    return provisional.model_copy(
        update={"challenge_sha256": hashlib.sha256(_challenge_payload(provisional)).hexdigest()}
    )

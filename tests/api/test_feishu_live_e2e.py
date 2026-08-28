"""Focused synthetic regressions for the TASK-011A live E2E supervisor."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Callable, Coroutine, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from apps.api.formal_config import FormalApiSettings
from apps.feishu_worker.live_e2e import (
    FORMAL_COMPLETION_DRAIN_SECONDS,
    FORMAL_PROFILE_ACL_HARDENED,
    FORMAL_PROFILE_ACL_REPLAYED,
    HARDEN_FORMAL_PROFILE_COMMAND,
    MESSAGE_E2E_DEMO_FAILED,
    MESSAGE_E2E_DEMO_READY,
    MESSAGE_E2E_DEMO_REPLAYED,
    MESSAGE_E2E_DEMO_STOPPED,
    MESSAGE_E2E_DISPATCHER_FAILED,
    MESSAGE_E2E_DISPATCHER_STOPPED,
    MESSAGE_E2E_FAILED,
    MESSAGE_E2E_INCONCLUSIVE,
    MESSAGE_E2E_OUTBOUND_FAILED,
    MESSAGE_E2E_OUTBOUND_STOPPED,
    MESSAGE_E2E_PASSED,
    MESSAGE_E2E_ROLLBACK_READY,
    MESSAGE_E2E_ROLLBACK_REPLAYED,
    MESSAGE_E2E_WORKER_FAILED,
    MESSAGE_E2E_WORKER_STOPPED,
    MESSAGE_E2E_WS_FAILED,
    MESSAGE_E2E_WS_STOPPED,
    RUN_MESSAGE_E2E_DEMO_COMMAND,
    FeishuLiveE2EError,
    FixedFormalProfileResolver,
    LiveE2EPrivateStore,
    LiveE2ESession,
    _process_exit_status,
    _stop_process_tree,
    build_exact_profile_formal_dispatcher_process,
    build_exact_profile_worker_process,
    build_live_session,
    launch_message_e2e_supervisor,
    run_message_e2e_inner,
    supervise_message_e2e,
)
from apps.feishu_worker.live_verify import FeishuLiveEvidenceWriter
from apps.feishu_worker.onboarding_state import (
    AclAdapter,
    AclEntry,
    AclPrincipal,
    AclSnapshot,
    LockLease,
    OnboardingLocalPaths,
)
from apps.feishu_worker.process_tree import start_owned_process
from apps.feishu_worker.runtime import (
    FEISHU_WORKER_EXIT_OUTBOUND_FAILED,
    FEISHU_WORKER_EXIT_OUTBOUND_STOPPED,
    FEISHU_WORKER_EXIT_WS_FAILED,
    FEISHU_WORKER_EXIT_WS_STOPPED,
)
from imaging_domain.feishu_live import (
    FeishuLiveEvidence,
    FeishuLiveEvidenceCounts,
    FeishuLiveEvidenceHashes,
    FeishuLiveMode,
    FeishuLiveOutcome,
    FeishuLiveStatusCode,
)
from scripts import run_feishu_message_e2e as e2e_cli
from scripts.verify_ephemeral_dify_tunnel import LIVE_VERIFICATION_PASSED


class _Ignored:
    def is_ignored(self, path: Path) -> bool:
        del path
        return True


class _Lease:
    def __init__(self, acl: _Acl, path: Path) -> None:
        self.acl = acl
        self.path = path

    def release(self) -> None:
        self.acl.active_locks.discard(self.path)
        self.path.unlink(missing_ok=True)


class _Acl(AclAdapter):
    def __init__(self) -> None:
        self.active_locks: set[Path] = set()

    def secure_create_directory(self, path: Path) -> None:
        os.mkdir(path, mode=0o700)

    def secure_create_exclusive(self, path: Path, payload: bytes) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

    def secure_acquire_lock(self, path: Path, payload: bytes) -> LockLease:
        self.secure_create_exclusive(path, payload)
        self.active_locks.add(path)
        return _Lease(self, path)

    def reclaim_stale_lock(self, path: Path) -> bool:
        if path in self.active_locks:
            return False
        path.unlink(missing_ok=True)
        return True

    def harden_existing(self, path: Path) -> None:
        del path

    def inspect(self, path: Path) -> AclSnapshot:
        del path
        return AclSnapshot(
            owner_is_current_user=True,
            entries=(
                AclEntry(AclPrincipal.CURRENT_USER, True, True, True),
                AclEntry(AclPrincipal.SYSTEM, True, True, True),
                AclEntry(AclPrincipal.ADMINISTRATORS, True, True, True),
            ),
        )


class _HardenableAcl(_Acl):
    def __init__(self, *, owner_is_current_user: bool = True) -> None:
        super().__init__()
        self.private = False
        self.owner_is_current_user = owner_is_current_user
        self.hardened: list[Path] = []

    def harden_existing(self, path: Path) -> None:
        self.hardened.append(path)
        self.private = True

    def inspect(self, path: Path) -> AclSnapshot:
        del path
        entries = (
            (
                AclEntry(AclPrincipal.CURRENT_USER, True, True, True),
                AclEntry(AclPrincipal.SYSTEM, True, True, True),
                AclEntry(AclPrincipal.ADMINISTRATORS, True, True, True),
            )
            if self.private
            else (AclEntry(AclPrincipal.OTHER, True, True, True),)
        )
        return AclSnapshot(
            owner_is_current_user=self.owner_is_current_user,
            entries=entries,
        )


class _Process:
    def __init__(
        self,
        *,
        exited: bool = False,
        terminate_fails: bool = False,
        stdout: str = "",
        stderr: str = "",
        returncode: int | None = None,
    ) -> None:
        self.exited = exited
        self.terminate_fails = terminate_fails
        self.terminated = False
        self.killed = False
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode if returncode is not None else (1 if exited else None)
        self.exited = exited or returncode is not None
        self.pid = 4242

    def poll(self) -> int | None:
        return self.returncode if self.exited else None

    def terminate(self) -> None:
        self.terminated = True
        if self.terminate_fails:
            raise OSError("synthetic")

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        if self.terminate_fails and not self.killed:
            raise TimeoutError
        self.exited = True
        if self.returncode is None:
            self.returncode = 0
        return 0

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        del timeout
        self.exited = True
        if self.returncode is None:
            self.returncode = 0
        return self.stdout, self.stderr


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def monotonic(self) -> float:
        return self.value

    async def sleep(self, seconds: float) -> None:
        self.value += seconds


def _evidence(
    *,
    passed: bool,
    in_flight: bool = False,
    group_in_flight: bool = False,
) -> FeishuLiveEvidence:
    return FeishuLiveEvidence(
        mode=FeishuLiveMode.MESSAGE_EVIDENCE,
        outcome=FeishuLiveOutcome.PASSED if passed else FeishuLiveOutcome.FAILED,
        status_code=(
            FeishuLiveStatusCode.MESSAGE_EVIDENCE_PASSED
            if passed
            else FeishuLiveStatusCode.MESSAGE_EVIDENCE_FAILED
        ),
        counts=FeishuLiveEvidenceCounts(
            direct_jobs=1 if in_flight or passed else 0,
            direct_final_deliveries=1 if passed else 0,
            group_jobs=1 if group_in_flight or passed else 0,
            group_final_deliveries=1 if passed else 0,
        ),
        hashes=FeishuLiveEvidenceHashes(target_sha256="8" * 64),
    )


def _session(final_hash: str) -> LiveE2ESession:
    return build_live_session(
        final_profile_sha256=final_hash,
        onboarding_session_sha256="1" * 64,
        predecessor_profile_sha256="2" * 64,
        target_sha256="3" * 64,
        direct_nonce="4" * 64,
        group_nonce="5" * 64,
        previous_fields={
            "FEISHU_DIRECT_CHALLENGE_NONCE": "a" * 32,
            "FEISHU_GROUP_CHALLENGE_NONCE": "b" * 32,
            "FEISHU_CHALLENGE_ISSUED_AT": "2026-08-12T07:00:00Z",
            "FEISHU_CHALLENGE_WINDOW_SECONDS": "300",
        },
        issued_at=datetime(2026, 8, 12, 8, 0, tzinfo=UTC),
        window_seconds=300,
        session_id="6" * 64,
    )


def test_private_generation_resumes_after_session_last_replace_failure(
    tmp_path: Path,
) -> None:
    paths = OnboardingLocalPaths.for_test(tmp_path)
    acl = _Acl()
    failed_once = False

    def replace(source: Path, destination: Path) -> None:
        nonlocal failed_once
        if destination == paths.live_session and not failed_once:
            failed_once = True
            raise OSError("synthetic")
        os.replace(source, destination)

    store = LiveE2EPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
        replace=replace,
    )

    def first_commit(
        existing: LiveE2ESession | None,
        before: Callable[[str], None] | None,
    ) -> tuple[bool, str]:
        assert existing is None
        assert callable(before)
        before("7" * 64)
        return True, "7" * 64

    with pytest.raises(FeishuLiveE2EError):
        store.commit(
            session_factory=_session,
            profile_commit=first_commit,
        )
    assert paths.live_recovery.exists()
    assert paths.live_challenge.exists()
    assert not paths.live_session.exists()

    changed, session = store.commit(
        session_factory=lambda value: (_ for _ in ()).throw(AssertionError(value)),
        profile_commit=lambda existing, before: (
            False,
            existing.final_profile_sha256 if existing is not None else "",
        ),
    )
    assert changed
    assert session.final_profile_sha256 == "7" * 64
    assert paths.live_session.exists()
    assert not paths.live_recovery.exists()


def test_live_store_reclaims_only_stale_lock(tmp_path: Path) -> None:
    paths = OnboardingLocalPaths.for_test(tmp_path)
    acl = _Acl()
    store = LiveE2EPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_Ignored(),
    )
    paths.private_directory.mkdir(mode=0o700)
    acl.secure_create_exclusive(paths.live_lock, b"")
    def profile_commit(
        existing: LiveE2ESession | None,
        before: Callable[[str], None] | None,
    ) -> tuple[bool, str]:
        assert existing is None and before is not None
        before("7" * 64)
        return True, "7" * 64

    changed, _ = store.commit(
        session_factory=_session,
        profile_commit=profile_commit,
    )
    assert changed

    lease = acl.secure_acquire_lock(paths.live_lock, b"")
    try:
        with pytest.raises(FeishuLiveE2EError):
            store.read_committed(now=datetime(2026, 8, 12, 8, 1, tzinfo=UTC))
        assert paths.live_lock.exists()
    finally:
        lease.release()


def test_supervisor_pass_timeout_early_exit_and_kill_cleanup(tmp_path: Path) -> None:
    async def scenario() -> None:
        passing_process = _Process()
        clock = _Clock()
        probes = iter((_evidence(passed=False), _evidence(passed=True)))

        async def passing_probe() -> FeishuLiveEvidence:
            return next(probes)

        dispatcher = _Process()
        status = await supervise_message_e2e(
            worker_process_factory=lambda: passing_process,
            dispatcher_process_factory=lambda: dispatcher,
            evidence_probe=passing_probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=2,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )
        assert status == MESSAGE_E2E_PASSED
        assert passing_process.terminated
        assert dispatcher.terminated
        assert (tmp_path / "message-evidence.json").exists()

        timeout_process = _Process(terminate_fails=True)
        timeout_clock = _Clock()

        async def pending_probe() -> FeishuLiveEvidence:
            return _evidence(passed=False)

        timeout_dispatcher = _Process()
        status = await supervise_message_e2e(
            worker_process_factory=lambda: timeout_process,
            dispatcher_process_factory=lambda: timeout_dispatcher,
            evidence_probe=pending_probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=1,
            monotonic=timeout_clock.monotonic,
            sleep=timeout_clock.sleep,
        )
        assert status == MESSAGE_E2E_INCONCLUSIVE
        assert timeout_process.killed

        exited = _Process(exited=True)
        status = await supervise_message_e2e(
            worker_process_factory=lambda: exited,
            dispatcher_process_factory=_Process,
            evidence_probe=pending_probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=1,
            monotonic=timeout_clock.monotonic,
            sleep=timeout_clock.sleep,
        )
        assert status == MESSAGE_E2E_WORKER_FAILED
        assert exited.exited
        assert not exited.killed

        live_worker = _Process()
        exited_dispatcher = _Process(exited=True)
        assert (
            await supervise_message_e2e(
                worker_process_factory=lambda: live_worker,
                dispatcher_process_factory=lambda: exited_dispatcher,
                evidence_probe=pending_probe,
                evidence_writer=FeishuLiveEvidenceWriter(
                    tmp_path,
                    allowed_root=tmp_path,
                ),
                deadline_seconds=1,
                sleep=asyncio.sleep,
            )
            == MESSAGE_E2E_DISPATCHER_FAILED
        )
        assert live_worker.terminated

    asyncio.run(scenario())


def test_worker_exit_restarts_once_without_interrupting_in_flight_formal(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        first_worker = _Process(returncode=2)
        recovered_worker = _Process()
        workers = iter((first_worker, recovered_worker))
        dispatcher = _Process()
        worker_starts = 0
        dispatcher_starts = 0
        probes = 0
        clock = _Clock()

        def start_worker() -> _Process:
            nonlocal worker_starts
            worker_starts += 1
            assert not dispatcher.terminated
            return next(workers)

        def start_dispatcher() -> _Process:
            nonlocal dispatcher_starts
            dispatcher_starts += 1
            return dispatcher

        async def probe() -> FeishuLiveEvidence:
            nonlocal probes
            probes += 1
            assert not dispatcher.terminated
            return _evidence(
                passed=probes == 2,
                in_flight=probes == 1,
                group_in_flight=probes == 1,
            )

        status = await supervise_message_e2e(
            worker_process_factory=start_worker,
            dispatcher_process_factory=start_dispatcher,
            evidence_probe=probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=1,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )

        assert status == MESSAGE_E2E_PASSED
        assert worker_starts == 2
        assert dispatcher_starts == 1
        assert recovered_worker.terminated and dispatcher.terminated

    asyncio.run(scenario())


def test_normal_child_return_is_attributed_as_fixed_stopped_status(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        clock = _Clock()

        async def pending_probe() -> FeishuLiveEvidence:
            return _evidence(passed=False)

        stopped_worker = _Process(returncode=0)
        worker_status = await supervise_message_e2e(
            worker_process_factory=lambda: stopped_worker,
            dispatcher_process_factory=_Process,
            evidence_probe=pending_probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=1,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )
        assert worker_status == MESSAGE_E2E_WORKER_STOPPED

        live_worker = _Process()
        dispatcher_status = await supervise_message_e2e(
            worker_process_factory=lambda: live_worker,
            dispatcher_process_factory=lambda: _Process(returncode=0),
            evidence_probe=pending_probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=1,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )
        assert dispatcher_status == MESSAGE_E2E_DISPATCHER_STOPPED
        assert live_worker.terminated

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("returncode", "expected"),
    [
        (FEISHU_WORKER_EXIT_WS_STOPPED, MESSAGE_E2E_WS_STOPPED),
        (FEISHU_WORKER_EXIT_WS_FAILED, MESSAGE_E2E_WS_FAILED),
        (FEISHU_WORKER_EXIT_OUTBOUND_STOPPED, MESSAGE_E2E_OUTBOUND_STOPPED),
        (FEISHU_WORKER_EXIT_OUTBOUND_FAILED, MESSAGE_E2E_OUTBOUND_FAILED),
    ],
)
def test_worker_process_exit_code_has_fixed_sanitized_attribution(
    returncode: int,
    expected: str,
) -> None:
    assert _process_exit_status(_Process(returncode=returncode), role="worker") == expected


def test_persistent_worker_exit_drains_formal_before_fixed_failure(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        workers = iter((_Process(returncode=2), _Process(returncode=2)))
        dispatcher = _Process()
        clock = _Clock()
        dispatcher_starts = 0

        def start_dispatcher() -> _Process:
            nonlocal dispatcher_starts
            dispatcher_starts += 1
            return dispatcher

        async def probe() -> FeishuLiveEvidence:
            assert not dispatcher.terminated
            in_flight = clock.value < 2.0
            return _evidence(
                passed=False,
                in_flight=in_flight,
                group_in_flight=in_flight,
            )

        status = await supervise_message_e2e(
            worker_process_factory=lambda: next(workers),
            dispatcher_process_factory=start_dispatcher,
            evidence_probe=probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=1,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )

        assert status == MESSAGE_E2E_WORKER_FAILED
        assert clock.value >= 2.0
        assert dispatcher_starts == 1
        assert dispatcher.terminated

    asyncio.run(scenario())


def test_supervisor_keeps_both_exact_runtimes_alive_during_pending_soak(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        worker = _Process()
        dispatcher = _Process()
        clock = _Clock()
        calls = 0

        async def probe() -> FeishuLiveEvidence:
            nonlocal calls
            calls += 1
            return _evidence(passed=calls == 20)

        status = await supervise_message_e2e(
            worker_process_factory=lambda: worker,
            dispatcher_process_factory=lambda: dispatcher,
            evidence_probe=probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=30,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )
        assert status == MESSAGE_E2E_PASSED
        assert calls == 20
        assert worker.terminated and dispatcher.terminated
        assert not worker.killed and not dispatcher.killed

    asyncio.run(scenario())


def test_supervisor_drain_covers_two_serial_gateway_calls_and_final_delivery(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        gateway_timeout = FormalApiSettings.for_openapi().gateway_timeout_seconds
        completion_at = gateway_timeout * 2 + 1.0
        assert gateway_timeout * 2 + 30.0 == FORMAL_COMPLETION_DRAIN_SECONDS
        assert (
            completion_at > 60.0
            and completion_at < FORMAL_COMPLETION_DRAIN_SECONDS
        )
        worker = _Process()
        dispatcher = _Process()
        clock = _Clock()

        async def probe() -> FeishuLiveEvidence:
            return _evidence(
                passed=clock.value >= completion_at,
                in_flight=clock.value < completion_at,
                group_in_flight=clock.value < completion_at,
            )

        status = await supervise_message_e2e(
            worker_process_factory=lambda: worker,
            dispatcher_process_factory=lambda: dispatcher,
            evidence_probe=probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=1.0,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )

        assert status == MESSAGE_E2E_PASSED
        assert 60.0 < clock.value < FORMAL_COMPLETION_DRAIN_SECONDS
        assert worker.terminated and dispatcher.terminated

    asyncio.run(scenario())


def test_hanging_probe_and_cancellation_clean_both_runtimes(tmp_path: Path) -> None:
    async def scenario() -> None:
        worker = _Process()
        dispatcher = _Process()
        blocked = asyncio.Event()

        async def hanging_probe() -> FeishuLiveEvidence:
            await blocked.wait()
            return _evidence(passed=True)

        status = await supervise_message_e2e(
            worker_process_factory=lambda: worker,
            dispatcher_process_factory=lambda: dispatcher,
            evidence_probe=hanging_probe,
            evidence_writer=FeishuLiveEvidenceWriter(tmp_path, allowed_root=tmp_path),
            deadline_seconds=0.01,
            sleep=asyncio.sleep,
        )
        assert status == MESSAGE_E2E_FAILED
        assert worker.terminated and dispatcher.terminated

        cancelled_worker = _Process()
        cancelled_dispatcher = _Process()
        task = asyncio.create_task(
            supervise_message_e2e(
                worker_process_factory=lambda: cancelled_worker,
                dispatcher_process_factory=lambda: cancelled_dispatcher,
                evidence_probe=hanging_probe,
                evidence_writer=FeishuLiveEvidenceWriter(
                    tmp_path,
                    allowed_root=tmp_path,
                ),
                deadline_seconds=30,
                sleep=asyncio.sleep,
            )
        )
        await asyncio.sleep(0)
        task.cancel()
        assert await task == MESSAGE_E2E_FAILED
        assert cancelled_worker.terminated and cancelled_dispatcher.terminated

        class HangingEngine:
            async def dispose(self) -> None:
                await blocked.wait()

        assert not await e2e_cli._dispose_engine_bounded(
            HangingEngine(),
            timeout_seconds=0.01,
        )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("probe_result", "expected"),
    [
        ("passed", MESSAGE_E2E_PASSED),
        ("pending", MESSAGE_E2E_INCONCLUSIVE),
        ("failed", MESSAGE_E2E_FAILED),
    ],
)
def test_supervisor_reaps_every_owned_runtime_tree_on_all_results(
    tmp_path: Path,
    probe_result: str,
    expected: str,
) -> None:
    async def scenario() -> None:
        worker = _Process()
        dispatcher = _Process()
        stopped: list[_Process] = []

        def stop_tree(process: Any) -> bool:
            stopped.append(cast(_Process, process))
            process.terminate()
            process.wait(timeout=2.0)
            return True

        async def probe() -> FeishuLiveEvidence:
            if probe_result == "failed":
                raise RuntimeError("synthetic")
            return _evidence(passed=probe_result == "passed")

        status = await supervise_message_e2e(
            worker_process_factory=lambda: worker,
            dispatcher_process_factory=lambda: dispatcher,
            evidence_probe=probe,
            evidence_writer=FeishuLiveEvidenceWriter(
                tmp_path,
                allowed_root=tmp_path,
            ),
            deadline_seconds=0.01,
            sleep=asyncio.sleep,
            process_tree_stopper=stop_tree,
        )

        assert status == expected
        assert stopped == [worker, dispatcher]

    asyncio.run(scenario())


def test_outer_supervisor_accepts_only_fixed_command_and_status() -> None:
    captured: list[str] = []

    def process_factory(command: Sequence[str]) -> _Process:
        captured.extend(command)
        return _Process(
            stdout=f"{MESSAGE_E2E_INCONCLUSIVE}\n",
            returncode=3,
        )

    code, status = launch_message_e2e_supervisor(
        profile_exists=lambda path: path.name == ".env.task011a.local",
        profile_is_ignored=lambda path: path.name == ".env.task011a.local",
        process_factory=process_factory,
    )
    assert (code, status) == (3, MESSAGE_E2E_INCONCLUSIVE)
    assert captured == [
        "uv",
        "run",
        "--no-sync",
        "--env-file",
        ".env.task011a.local",
        "python",
        "scripts/run_feishu_message_e2e.py",
        "--inner",
        "run-message-e2e",
    ]

    for fixed_failure in (
        MESSAGE_E2E_WORKER_STOPPED,
        MESSAGE_E2E_WORKER_FAILED,
        MESSAGE_E2E_WS_STOPPED,
        MESSAGE_E2E_WS_FAILED,
        MESSAGE_E2E_OUTBOUND_STOPPED,
        MESSAGE_E2E_OUTBOUND_FAILED,
        MESSAGE_E2E_DISPATCHER_STOPPED,
        MESSAGE_E2E_DISPATCHER_FAILED,
    ):
        def fixed_failure_process(
            command: Sequence[str], fixed_status: str = fixed_failure
        ) -> _Process:
            del command
            return _Process(stdout=f"{fixed_status}\n", returncode=2)

        code, status = launch_message_e2e_supervisor(
            profile_exists=lambda path: path.name == ".env.task011a.local",
            profile_is_ignored=lambda path: path.name == ".env.task011a.local",
            process_factory=fixed_failure_process,
        )
        assert (code, status) == (2, fixed_failure)


@pytest.mark.parametrize("failure", [KeyboardInterrupt(), TimeoutError()])
def test_outer_supervisor_cleans_hung_or_interrupted_inner(failure: BaseException) -> None:
    class InterruptedProcess(_Process):
        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            del timeout
            raise failure

    process = InterruptedProcess()
    stopped: list[Any] = []

    def stop_tree(child: Any) -> bool:
        stopped.append(child)
        return True

    assert launch_message_e2e_supervisor(
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: True,
        process_factory=lambda command: process,
        process_tree_stopper=stop_tree,
    ) == (2, MESSAGE_E2E_FAILED)
    assert stopped == [process]


def test_outer_supervisor_runs_tree_cleanup_after_normal_inner_exit() -> None:
    process = _Process(
        stdout=f"{MESSAGE_E2E_INCONCLUSIVE}\n",
        returncode=3,
    )
    stopped: list[_Process] = []

    def stop_tree(child: Any) -> bool:
        stopped.append(cast(_Process, child))
        return True

    assert launch_message_e2e_supervisor(
        profile_exists=lambda path: True,
        profile_is_ignored=lambda path: True,
        process_factory=lambda command: process,
        process_tree_stopper=stop_tree,
    ) == (3, MESSAGE_E2E_INCONCLUSIVE)
    assert stopped == [process]


def test_demo_tool_boundary_uses_fixed_formal_profile_and_owned_cleanup(
    tmp_path: Path,
) -> None:
    profile = tmp_path / ".env.task005c.local"
    process = _Process(stdout=LIVE_VERIFICATION_PASSED + "\n", returncode=0)
    commands: list[list[str]] = []
    stopped: list[_Process] = []

    def start(command: Sequence[str]) -> _Process:
        commands.append(list(command))
        return process

    def stop(child: Any) -> bool:
        stopped.append(cast(_Process, child))
        return True

    assert e2e_cli._verify_demo_tool_boundary(
        profile_resolver=lambda: profile,
        process_factory=start,
        process_tree_stopper=stop,
    )
    assert commands == [
        [
            "uv",
            "run",
            "--no-sync",
            "--env-file",
            profile.as_posix(),
            "python",
            "scripts/verify_ephemeral_dify_tunnel.py",
        ]
    ]
    assert stopped == [process]


def test_demo_tool_boundary_interrupt_is_fixed_failure_and_reaps_child(
    tmp_path: Path,
) -> None:
    class InterruptedProcess(_Process):
        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            del timeout
            raise KeyboardInterrupt

    process = InterruptedProcess()
    stopped: list[Any] = []

    def stop(child: Any) -> bool:
        stopped.append(child)
        return True

    assert not e2e_cli._verify_demo_tool_boundary(
        profile_resolver=lambda: tmp_path / ".env.task005c.local",
        process_factory=lambda command: process,
        process_tree_stopper=stop,
    )
    assert stopped == [process]


@pytest.mark.parametrize(
    ("supervisor_result", "expected_result"),
    [
        ((0, MESSAGE_E2E_PASSED), (0, MESSAGE_E2E_DEMO_STOPPED)),
        ((3, MESSAGE_E2E_INCONCLUSIVE), (3, MESSAGE_E2E_DEMO_STOPPED)),
    ],
)
def test_demo_lifecycle_runs_fixed_order_and_always_rolls_back(
    supervisor_result: tuple[int, str],
    expected_result: tuple[int, str],
) -> None:
    order: list[str] = []
    emitted: list[str] = []

    def boundary() -> bool:
        order.append("boundary")
        return True

    def prepare() -> tuple[int, str]:
        order.append("prepare")
        return 0, MESSAGE_E2E_DEMO_REPLAYED

    def supervisor() -> tuple[int, str]:
        order.append("supervisor")
        return supervisor_result

    def rollback() -> tuple[int, str]:
        order.append("rollback")
        return 0, MESSAGE_E2E_ROLLBACK_READY

    assert e2e_cli.run_demo_lifecycle(
        boundary_probe=boundary,
        prepare=prepare,
        supervisor=supervisor,
        rollback=rollback,
        emit=emitted.append,
    ) == expected_result
    assert order == ["boundary", "prepare", "supervisor", "rollback"]
    assert emitted == [MESSAGE_E2E_DEMO_READY]


@pytest.mark.parametrize("failure", [RuntimeError("secret"), KeyboardInterrupt()])
def test_demo_lifecycle_failure_or_ctrl_c_is_redacted_and_rolls_back(
    failure: BaseException,
) -> None:
    order: list[str] = []
    emitted: list[str] = []

    def supervisor() -> tuple[int, str]:
        order.append("supervisor")
        raise failure

    def rollback() -> tuple[int, str]:
        order.append("rollback")
        return 0, MESSAGE_E2E_ROLLBACK_REPLAYED

    assert e2e_cli.run_demo_lifecycle(
        boundary_probe=lambda: True,
        prepare=lambda: (0, MESSAGE_E2E_DEMO_READY),
        supervisor=supervisor,
        rollback=rollback,
        emit=emitted.append,
    ) == (2, MESSAGE_E2E_DEMO_FAILED)
    assert order == ["supervisor", "rollback"]
    assert emitted == [MESSAGE_E2E_DEMO_READY]
    assert "secret" not in "".join(emitted)


def test_demo_lifecycle_fails_before_prepare_and_on_unproven_rollback() -> None:
    calls: list[str] = []
    assert e2e_cli.run_demo_lifecycle(
        boundary_probe=lambda: False,
        prepare=lambda: (_ for _ in ()).throw(AssertionError("must not prepare")),
        supervisor=lambda: (_ for _ in ()).throw(AssertionError("must not run")),
        rollback=lambda: (_ for _ in ()).throw(AssertionError("nothing to roll back")),
        emit=lambda value: calls.append(value),
    ) == (2, MESSAGE_E2E_DEMO_FAILED)
    assert calls == []

    assert e2e_cli.run_demo_lifecycle(
        boundary_probe=lambda: True,
        prepare=lambda: (0, MESSAGE_E2E_DEMO_READY),
        supervisor=lambda: (0, MESSAGE_E2E_PASSED),
        rollback=lambda: (2, "synthetic unsafe detail"),
        emit=lambda value: calls.append(value),
    ) == (2, MESSAGE_E2E_DEMO_FAILED)
    assert calls == [MESSAGE_E2E_DEMO_READY]


def test_demo_cli_prints_only_fixed_ready_and_stopped_statuses(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def lifecycle() -> tuple[int, str]:
        print(MESSAGE_E2E_DEMO_READY)
        return 0, MESSAGE_E2E_DEMO_STOPPED

    monkeypatch.setattr(e2e_cli, "run_demo_lifecycle", lifecycle)
    assert e2e_cli.main([RUN_MESSAGE_E2E_DEMO_COMMAND]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        f"{MESSAGE_E2E_DEMO_READY}\n{MESSAGE_E2E_DEMO_STOPPED}\n"
    )
    assert captured.err == ""


@pytest.mark.skipif(os.name != "nt", reason="Windows taskkill process-tree contract")
def test_windows_tree_cleanup_kills_only_the_owned_descendants(tmp_path: Path) -> None:
    owned_marker = tmp_path / "owned-survived.txt"
    unrelated_marker = tmp_path / "unrelated-survived.txt"
    writer = (
        "import pathlib,sys,time;"
        "time.sleep(0.75);"
        "pathlib.Path(sys.argv[1]).write_text('survived',encoding='utf-8')"
    )
    root_script = (
        "import subprocess,sys,time;"
        "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]);"
        "print('READY',flush=True);"
        "time.sleep(30)"
    )
    unrelated = subprocess.Popen(
        [sys.executable, "-c", writer, str(unrelated_marker)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    owned = subprocess.Popen(
        [sys.executable, "-c", root_script, writer, str(owned_marker)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    try:
        assert owned.stdout is not None
        assert owned.stdout.readline().strip() == "READY"
        assert _stop_process_tree(cast(Any, owned))
        unrelated.wait(timeout=3.0)
        time.sleep(0.25)
        assert not owned_marker.exists()
        assert unrelated_marker.read_text(encoding="utf-8") == "survived"
    finally:
        if owned.poll() is None:
            _stop_process_tree(cast(Any, owned))
        if unrelated.poll() is None:
            unrelated.kill()
            unrelated.wait(timeout=2.0)


def test_owned_tree_reaps_descendant_after_root_exit_without_touching_unrelated(
    tmp_path: Path,
) -> None:
    owned_marker = tmp_path / "owned-after-root-exit.txt"
    unrelated_marker = tmp_path / "unrelated-after-root-exit.txt"
    writer = (
        "import pathlib,sys,time;"
        "time.sleep(0.8);"
        "pathlib.Path(sys.argv[1]).write_text('survived',encoding='utf-8')"
    )
    root_script = (
        "import subprocess,sys;"
        "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]])"
    )
    safe_environment = {
        name: value
        for name in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if (value := os.environ.get(name)) is not None
    }
    unrelated = subprocess.Popen(
        [sys.executable, "-c", writer, str(unrelated_marker)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=safe_environment,
        creationflags=(
            subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        ),
        start_new_session=os.name != "nt",
    )
    owned = start_owned_process(
        [sys.executable, "-c", root_script, writer, str(owned_marker)],
        cwd=tmp_path,
        env=safe_environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        owned.wait(timeout=3.0)
        assert owned.poll() is not None
        assert _stop_process_tree(cast(Any, owned))
        unrelated.wait(timeout=3.0)
        time.sleep(0.25)
        assert not owned_marker.exists()
        assert unrelated_marker.read_text(encoding="utf-8") == "survived"
    finally:
        _stop_process_tree(cast(Any, owned))
        if unrelated.poll() is None:
            unrelated.kill()
            unrelated.wait(timeout=2.0)


@pytest.mark.skipif(os.name != "nt", reason="Windows nested Job Object contract")
def test_windows_owned_tree_supports_nested_supervisor_jobs(tmp_path: Path) -> None:
    nested_script = (
        "import os,subprocess,sys;"
        "from pathlib import Path;"
        "from apps.feishu_worker.process_tree import start_owned_process;"
        "safe={k:v for k in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP') "
        "if (v:=os.environ.get(k)) is not None};"
        "child=start_owned_process([sys.executable,'-c',"
        "'import time;time.sleep(30)'],cwd=Path.cwd(),env=safe,"
        "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);"
        "child.terminate();"
        "child.wait(timeout=3)"
    )
    safe_environment = {
        name: value
        for name in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if (value := os.environ.get(name)) is not None
    }
    outer = start_owned_process(
        [sys.executable, "-c", nested_script],
        cwd=Path.cwd(),
        env=safe_environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert outer.wait(timeout=8.0) == 0
        assert _stop_process_tree(cast(Any, outer))
    finally:
        _stop_process_tree(cast(Any, outer))


def test_exact_worker_and_fixed_original_formal_companion_commands(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = tmp_path / "original"
    common = original / ".git"
    common.mkdir(parents=True)
    formal_profile = original / ".env.task005c.local"
    formal_profile.write_text("synthetic=not-read", encoding="utf-8")
    resolver = FixedFormalProfileResolver(
        workspace_root=tmp_path,
        git_common_dir=lambda root: common,
        is_ignored=lambda root, path: root == original and path == formal_profile,
        acl=_Acl(),
    )
    commands: list[list[str]] = []
    environments: list[dict[str, str]] = []
    def starter(command: Sequence[str], **kwargs: object) -> _Process:
        commands.append(list(command))
        environments.append(dict(cast(Mapping[str, str], kwargs["env"])))
        return _Process()

    monkeypatch.setattr("apps.feishu_worker.live_e2e.start_owned_process", starter)
    source = {
        "Path": "synthetic-safe",
        "FEISHU_APP_SECRET": "ambient-forbidden",
        "DIFY_API_KEY": "ambient-forbidden",
        "DB_URL": (
            "postgresql+psycopg://runtime:synthetic@127.0.0.1/"
            "imaging_business_test?sslmode=disable"
        ),
        "DB_SSL_MODE": "disable",
        "DB_RUNTIME_ROLE": "imaging_runtime",
    }
    build_exact_profile_worker_process(environ=source)
    build_exact_profile_formal_dispatcher_process(
        environ=source,
        resolver=resolver,
    )
    assert commands[0][-2:] == ["python", "scripts/run_feishu_worker.py"]
    assert commands[1][-2:] == [
        "python",
        "scripts/run_feishu_formal_dispatcher.py",
    ]
    assert commands[1][4] == formal_profile.as_posix()
    assert environments[0] == {"Path": "synthetic-safe"}
    assert environments[1] == {
        "Path": "synthetic-safe",
        "DB_URL": source["DB_URL"],
        "DB_SSL_MODE": "disable",
        "DB_RUNTIME_ROLE": "imaging_runtime",
    }


def test_fixed_formal_profile_acl_harden_is_exact_and_idempotent(
    tmp_path: Path,
) -> None:
    original = tmp_path / "original"
    common = original / ".git"
    common.mkdir(parents=True)
    profile = original / ".env.task005c.local"
    profile.write_text("synthetic=not-read", encoding="utf-8")
    acl = _HardenableAcl()
    resolver = FixedFormalProfileResolver(
        workspace_root=tmp_path,
        git_common_dir=lambda root: common,
        is_ignored=lambda root, candidate: root == original and candidate == profile,
        acl=acl,
    )

    assert resolver.harden() is True
    assert resolver.resolve() == profile
    assert resolver.harden() is False
    assert acl.hardened == [profile]


def test_fixed_formal_profile_acl_harden_rejects_wrong_owner(tmp_path: Path) -> None:
    original = tmp_path / "original"
    common = original / ".git"
    common.mkdir(parents=True)
    profile = original / ".env.task005c.local"
    profile.write_text("synthetic=not-read", encoding="utf-8")
    acl = _HardenableAcl(owner_is_current_user=False)
    resolver = FixedFormalProfileResolver(
        workspace_root=tmp_path,
        git_common_dir=lambda root: common,
        is_ignored=lambda root, candidate: root == original and candidate == profile,
        acl=acl,
    )

    with pytest.raises(FeishuLiveE2EError):
        resolver.harden()
    assert acl.hardened == []


@pytest.mark.parametrize(
    ("changed", "expected"),
    [(True, FORMAL_PROFILE_ACL_HARDENED), (False, FORMAL_PROFILE_ACL_REPLAYED)],
)
def test_formal_profile_acl_harden_cli_returns_only_fixed_status(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    changed: bool,
    expected: str,
) -> None:
    class Resolver:
        def harden(self) -> bool:
            return changed

    monkeypatch.setattr(
        "apps.feishu_worker.live_e2e.FixedFormalProfileResolver", Resolver
    )
    assert e2e_cli.main([HARDEN_FORMAL_PROFILE_COMMAND]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"{expected}\n"
    assert captured.err == ""


def test_supervisor_outer_scrubs_ambient_without_a_competing_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_start(*args: object, **kwargs: object) -> _Process:
        captured.update(kwargs)
        return _Process(stdout=f"{MESSAGE_E2E_FAILED}\n", returncode=2)

    monkeypatch.setattr(
        "apps.feishu_worker.live_e2e.start_owned_process",
        fake_start,
    )
    completed = run_message_e2e_inner(
        ("synthetic-uv",),
        environ={
            "Path": "synthetic-safe",
            "FEISHU_APP_SECRET": "ambient-forbidden",
            "DB_URL": "ambient-forbidden",
            "UV_ENV_FILE": "ambient-forbidden",
        },
    )
    assert completed.returncode == 2
    assert captured["env"] == {"Path": "synthetic-safe"}
    assert "timeout" not in captured


def test_windows_selector_policy_is_installed_before_async_runner() -> None:
    order: list[str] = []
    policy = asyncio.DefaultEventLoopPolicy()

    async def operation() -> tuple[int, str]:
        return 0, MESSAGE_E2E_PASSED

    def factory() -> asyncio.AbstractEventLoopPolicy:
        order.append("factory")
        return policy

    def setter(selected: asyncio.AbstractEventLoopPolicy) -> None:
        assert selected is policy
        order.append("set")

    def runner(
        coroutine: Coroutine[Any, Any, tuple[int, str]],
    ) -> tuple[int, str]:
        order.append("run")
        coroutine.close()
        return 0, MESSAGE_E2E_PASSED

    assert e2e_cli._run_with_policy(
        operation,
        platform_name="win32",
        policy_factory=factory,
        policy_setter=setter,
        runner=runner,
    ) == (0, MESSAGE_E2E_PASSED)
    assert order == ["factory", "set", "run"]

    called = False

    def blocked_operation() -> Coroutine[Any, Any, tuple[int, str]]:
        nonlocal called
        called = True
        raise AssertionError

    assert e2e_cli._run_with_policy(
        blocked_operation,
        platform_name="win32",
        policy_factory=lambda: (_ for _ in ()).throw(OSError("synthetic")),
    ) == (2, MESSAGE_E2E_FAILED)
    assert not called

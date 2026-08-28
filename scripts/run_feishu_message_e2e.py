"""Run the fixed TASK-011A foreground live-message E2E supervisor."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable, Coroutine, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
_TOOL_BOUNDARY_TIMEOUT_SECONDS = 15.0


class _SelectorPolicyError(RuntimeError):
    pass


def _selector_policy_factory() -> asyncio.AbstractEventLoopPolicy:
    factory = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
    if not callable(factory):
        raise _SelectorPolicyError
    return cast(asyncio.AbstractEventLoopPolicy, factory())


def _run_with_policy(
    operation: Callable[[], Coroutine[Any, Any, tuple[int, str]]],
    *,
    platform_name: str | None = None,
    policy_factory: Callable[[], asyncio.AbstractEventLoopPolicy] = _selector_policy_factory,
    policy_setter: Callable[[asyncio.AbstractEventLoopPolicy], None] = (
        asyncio.set_event_loop_policy
    ),
    runner: Callable[[Coroutine[Any, Any, tuple[int, str]]], tuple[int, str]] = (
        asyncio.run
    ),
) -> tuple[int, str]:
    try:
        if (sys.platform if platform_name is None else platform_name) == "win32":
            policy_setter(policy_factory())
        return runner(operation())
    except BaseException:
        return 2, "FEISHU_LIVE_MESSAGE_E2E_FAILED"


async def _run_inner() -> tuple[int, str]:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.feishu_worker.live_e2e import (
        MESSAGE_E2E_DISPATCHER_FAILED,
        MESSAGE_E2E_DISPATCHER_STOPPED,
        MESSAGE_E2E_FAILED,
        MESSAGE_E2E_INCONCLUSIVE,
        MESSAGE_E2E_OUTBOUND_FAILED,
        MESSAGE_E2E_OUTBOUND_STOPPED,
        MESSAGE_E2E_PASSED,
        MESSAGE_E2E_WORKER_FAILED,
        MESSAGE_E2E_WORKER_STOPPED,
        MESSAGE_E2E_WS_FAILED,
        MESSAGE_E2E_WS_STOPPED,
        LiveE2EPrivateStore,
        build_exact_profile_formal_dispatcher_process,
        build_exact_profile_worker_process,
        supervise_message_e2e,
    )
    from apps.feishu_worker.live_profile import validate_message_e2e_runtime
    from apps.feishu_worker.live_verify import (
        FeishuLiveEvidenceWriter,
        inspect_message_evidence,
    )
    from database.feishu_live_repository import SqlAlchemyFeishuProvisioningUnitOfWork
    from database.session import create_database_engine, create_session_factory
    from imaging_domain.feishu_live import FeishuProvisioningUnitOfWorkFactory

    engine: Any | None = None
    result = (2, "FEISHU_LIVE_MESSAGE_E2E_FAILED")
    try:
        now = datetime.now(UTC)
        settings, session = validate_message_e2e_runtime(
            environ=os.environ,
            live_store=LiveE2EPrivateStore(),
            now=now,
        )
        database, _ = settings.require_enabled()
        engine = create_database_engine(database)
        session_factory = create_session_factory(engine)
        uow_factory = cast(
            FeishuProvisioningUnitOfWorkFactory,
            partial(SqlAlchemyFeishuProvisioningUnitOfWork, session_factory),
        )

        async def probe() -> Any:
            return await inspect_message_evidence(settings, uow_factory=uow_factory)

        status = await supervise_message_e2e(
            worker_process_factory=build_exact_profile_worker_process,
            dispatcher_process_factory=build_exact_profile_formal_dispatcher_process,
            evidence_probe=probe,
            evidence_writer=FeishuLiveEvidenceWriter(),
            deadline_seconds=max(0.0, (session.expires_at - now).total_seconds()),
            sleep=asyncio.sleep,
        )
        result = {
            MESSAGE_E2E_PASSED: (0, status),
            MESSAGE_E2E_INCONCLUSIVE: (3, status),
            MESSAGE_E2E_FAILED: (2, status),
            MESSAGE_E2E_WORKER_STOPPED: (2, status),
            MESSAGE_E2E_WORKER_FAILED: (2, status),
            MESSAGE_E2E_WS_STOPPED: (2, status),
            MESSAGE_E2E_WS_FAILED: (2, status),
            MESSAGE_E2E_OUTBOUND_STOPPED: (2, status),
            MESSAGE_E2E_OUTBOUND_FAILED: (2, status),
            MESSAGE_E2E_DISPATCHER_STOPPED: (2, status),
            MESSAGE_E2E_DISPATCHER_FAILED: (2, status),
        }.get(status, (2, MESSAGE_E2E_FAILED))
    except Exception:
        result = (2, MESSAGE_E2E_FAILED)
    if engine is not None and not await _dispose_engine_bounded(engine):
        result = (2, MESSAGE_E2E_FAILED)
    return result


async def _dispose_engine_bounded(engine: Any, *, timeout_seconds: float = 2.0) -> bool:
    try:
        await asyncio.wait_for(engine.dispose(), timeout=timeout_seconds)
        return True
    except BaseException:
        return False


def _emit_fixed_status(status: str) -> None:
    print(status, flush=True)


def _verify_demo_tool_boundary(
    *,
    profile_resolver: Callable[[], Path] | None = None,
    process_factory: Callable[[Sequence[str]], Any] | None = None,
    process_tree_stopper: Callable[[Any], bool] | None = None,
) -> bool:
    """Run the fixed boundary verifier without exposing its profile or output."""

    from apps.feishu_worker.live_e2e import (
        FixedFormalProfileResolver,
        _stop_process_tree,
        build_outer_message_e2e_process,
    )
    from scripts.verify_ephemeral_dify_tunnel import LIVE_VERIFICATION_PASSED

    resolve = profile_resolver or FixedFormalProfileResolver().resolve
    start = process_factory or build_outer_message_e2e_process
    stop = process_tree_stopper or _stop_process_tree
    process: Any | None = None
    try:
        profile = resolve()
        process = start(
            (
                "uv",
                "run",
                "--no-sync",
                "--env-file",
                profile.as_posix(),
                "python",
                "scripts/verify_ephemeral_dify_tunnel.py",
            )
        )
        stdout, stderr = process.communicate(timeout=_TOOL_BOUNDARY_TIMEOUT_SECONDS)
        returncode = process.returncode
    except BaseException:
        if process is not None:
            with suppress(BaseException):
                stop(process)
        return False
    if process is None or not stop(process):
        return False
    return (
        returncode == 0
        and stdout == LIVE_VERIFICATION_PASSED + "\n"
        and stderr == ""
    )


def run_demo_lifecycle(
    *,
    boundary_probe: Callable[[], bool] | None = None,
    prepare: Callable[[], tuple[int, str]] | None = None,
    supervisor: Callable[[], tuple[int, str]] | None = None,
    rollback: Callable[[], tuple[int, str]] | None = None,
    emit: Callable[[str], None] = _emit_fixed_status,
) -> tuple[int, str]:
    """Run the fixed 15-minute generation and always restore its predecessor."""

    from apps.feishu_worker.live_e2e import (
        MESSAGE_E2E_DEMO_FAILED,
        MESSAGE_E2E_DEMO_READY,
        MESSAGE_E2E_DEMO_REPLAYED,
        MESSAGE_E2E_DEMO_STOPPED,
        MESSAGE_E2E_INCONCLUSIVE,
        MESSAGE_E2E_PASSED,
        MESSAGE_E2E_ROLLBACK_READY,
        MESSAGE_E2E_ROLLBACK_REPLAYED,
        PREPARE_MESSAGE_E2E_DEMO_COMMAND,
        ROLLBACK_MESSAGE_E2E_COMMAND,
        launch_message_e2e_supervisor,
    )
    from apps.feishu_worker.live_profile import launch_live_profile_transition

    check_boundary = boundary_probe or _verify_demo_tool_boundary

    def default_prepare() -> tuple[int, str]:
        result = launch_live_profile_transition(PREPARE_MESSAGE_E2E_DEMO_COMMAND)
        return result.exit_code, result.status_code

    def default_rollback() -> tuple[int, str]:
        result = launch_live_profile_transition(ROLLBACK_MESSAGE_E2E_COMMAND)
        return result.exit_code, result.status_code

    run_prepare = prepare or default_prepare
    run_supervisor = supervisor or launch_message_e2e_supervisor
    run_rollback = rollback or default_rollback
    prepare_attempted = False
    result = (2, MESSAGE_E2E_DEMO_FAILED)
    try:
        if check_boundary():
            prepare_attempted = True
            prepare_result = run_prepare()
            if prepare_result in {
                (0, MESSAGE_E2E_DEMO_READY),
                (0, MESSAGE_E2E_DEMO_REPLAYED),
            }:
                emit(MESSAGE_E2E_DEMO_READY)
                supervisor_result = run_supervisor()
                if supervisor_result == (0, MESSAGE_E2E_PASSED):
                    result = (0, MESSAGE_E2E_DEMO_STOPPED)
                elif supervisor_result == (3, MESSAGE_E2E_INCONCLUSIVE):
                    result = (3, MESSAGE_E2E_DEMO_STOPPED)
    except BaseException:
        result = (2, MESSAGE_E2E_DEMO_FAILED)
    finally:
        if prepare_attempted:
            try:
                rollback_result = run_rollback()
            except BaseException:
                rollback_result = (2, "")
            if rollback_result not in {
                (0, MESSAGE_E2E_ROLLBACK_READY),
                (0, MESSAGE_E2E_ROLLBACK_REPLAYED),
            }:
                result = (2, MESSAGE_E2E_DEMO_FAILED)
    return result


def main(argv: list[str] | None = None) -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.feishu_worker.live_e2e import (
        FORMAL_PROFILE_ACL_FAILED,
        FORMAL_PROFILE_ACL_HARDENED,
        FORMAL_PROFILE_ACL_REPLAYED,
        HARDEN_FORMAL_PROFILE_COMMAND,
        MESSAGE_E2E_FAILED,
        RUN_MESSAGE_E2E_COMMAND,
        RUN_MESSAGE_E2E_DEMO_COMMAND,
        FixedFormalProfileResolver,
        launch_message_e2e_supervisor,
    )

    arguments = sys.argv[1:] if argv is None else argv
    if arguments == [HARDEN_FORMAL_PROFILE_COMMAND]:
        try:
            changed = FixedFormalProfileResolver().harden()
            status = (
                FORMAL_PROFILE_ACL_HARDENED
                if changed
                else FORMAL_PROFILE_ACL_REPLAYED
            )
            exit_code = 0
        except Exception:
            exit_code, status = 2, FORMAL_PROFILE_ACL_FAILED
    elif arguments == ["--inner", RUN_MESSAGE_E2E_COMMAND]:
        exit_code, status = _run_with_policy(_run_inner)
    elif arguments == [RUN_MESSAGE_E2E_COMMAND]:
        exit_code, status = launch_message_e2e_supervisor()
    elif arguments == [RUN_MESSAGE_E2E_DEMO_COMMAND]:
        exit_code, status = run_demo_lifecycle()
    else:
        exit_code, status = 2, MESSAGE_E2E_FAILED
    print(status, flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

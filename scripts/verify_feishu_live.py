"""Run one explicitly gated TASK-011A provisioning/live verification mode."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable, Coroutine
from functools import partial
from pathlib import Path
from typing import Any, cast

import httpx

ROOT = Path(__file__).resolve().parents[1]
_EVENT_LOOP_POLICY_FAILED = "FEISHU_LIVE_OPERATION_FAILED"


class _FeishuLiveEventLoopPolicyError(RuntimeError):
    """Fixed internal failure for live verifier event-loop policy setup."""


def _windows_selector_policy_factory() -> asyncio.AbstractEventLoopPolicy:
    factory = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
    if not callable(factory):
        raise _FeishuLiveEventLoopPolicyError(_EVENT_LOOP_POLICY_FAILED)
    return cast(asyncio.AbstractEventLoopPolicy, factory())


def _install_windows_selector_event_loop_policy(
    *,
    platform_name: str | None = None,
    policy_factory: Callable[
        [], asyncio.AbstractEventLoopPolicy
    ] = _windows_selector_policy_factory,
    policy_setter: Callable[
        [asyncio.AbstractEventLoopPolicy], None
    ] = asyncio.set_event_loop_policy,
) -> None:
    if (sys.platform if platform_name is None else platform_name) != "win32":
        return
    try:
        policy_setter(policy_factory())
    except Exception:
        raise _FeishuLiveEventLoopPolicyError(
            _EVENT_LOOP_POLICY_FAILED
        ) from None


def _run_with_event_loop_policy(
    mode_value: str,
    *,
    platform_name: str | None = None,
    policy_factory: Callable[
        [], asyncio.AbstractEventLoopPolicy
    ] = _windows_selector_policy_factory,
    policy_setter: Callable[
        [asyncio.AbstractEventLoopPolicy], None
    ] = asyncio.set_event_loop_policy,
    runner: Callable[
        [Coroutine[Any, Any, tuple[int, str]]], tuple[int, str]
    ] = asyncio.run,
) -> tuple[int, str]:
    try:
        _install_windows_selector_event_loop_policy(
            platform_name=platform_name,
            policy_factory=policy_factory,
            policy_setter=policy_setter,
        )
    except _FeishuLiveEventLoopPolicyError:
        return 2, _EVENT_LOOP_POLICY_FAILED
    return runner(_run(mode_value))


async def _run(mode_value: str) -> tuple[int, str]:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.feishu_worker.live_verify import (
        FeishuLiveConfigurationError,
        FeishuLiveEvidenceError,
        FeishuLiveEvidenceWriter,
        FeishuLiveSettings,
        HttpxFeishuBotInfoClient,
        build_worker_subprocess,
        evidence_exit_code,
        run_live_operation,
        safe_status_line,
    )
    from database.feishu_live_repository import (
        SqlAlchemyFeishuProvisioningUnitOfWork,
    )
    from database.session import create_database_engine, create_session_factory
    from imaging_domain.feishu_live import (
        FeishuLiveMode,
        FeishuProvisioningUnitOfWorkFactory,
    )

    try:
        mode = FeishuLiveMode(mode_value)
    except ValueError:
        return 2, "FEISHU_LIVE_MODE_INVALID"
    try:
        settings = FeishuLiveSettings.from_environment(mode, os.environ)
        if not settings.enabled:
            return 0, "FEISHU_LIVE_VERIFY_DISABLED"
        database, _ = settings.require_enabled()
        engine = create_database_engine(database)
        session_factory = create_session_factory(engine)
        uow_factory = cast(
            FeishuProvisioningUnitOfWorkFactory,
            partial(SqlAlchemyFeishuProvisioningUnitOfWork, session_factory),
        )
        try:
            if settings.fetch_bot_info:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(5.0), follow_redirects=False
                ) as client:
                    evidence = await run_live_operation(
                        settings,
                        uow_factory=uow_factory,
                        evidence_writer=FeishuLiveEvidenceWriter(),
                        bot_info_client=HttpxFeishuBotInfoClient(client),
                        process_factory=build_worker_subprocess,
                    )
            else:
                evidence = await run_live_operation(
                    settings,
                    uow_factory=uow_factory,
                    evidence_writer=FeishuLiveEvidenceWriter(),
                    process_factory=build_worker_subprocess,
                )
        finally:
            await engine.dispose()
        return evidence_exit_code(evidence), safe_status_line(evidence)
    except (FeishuLiveConfigurationError, FeishuLiveEvidenceError):
        return 2, "FEISHU_LIVE_CONFIGURATION_INVALID"
    except Exception:
        return 2, "FEISHU_LIVE_OPERATION_FAILED"


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print("FEISHU_LIVE_MODE_REQUIRED")
        return 2
    exit_code, status = _run_with_event_loop_policy(arguments[0])
    print(status)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

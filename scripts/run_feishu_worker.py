"""Run the isolated Feishu long-connection worker."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
_EVENT_LOOP_POLICY_FAILED = "FEISHU_WORKER_EVENT_LOOP_POLICY_FAILED"


class _FeishuWorkerEventLoopPolicyError(RuntimeError):
    """Fixed failure raised before worker/runtime imports."""


def _windows_selector_policy_factory() -> asyncio.AbstractEventLoopPolicy:
    factory = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
    if not callable(factory):
        raise _FeishuWorkerEventLoopPolicyError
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
        raise _FeishuWorkerEventLoopPolicyError from None


def _run() -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.feishu_worker.main import main

    return main()


def _run_with_event_loop_policy(
    *,
    platform_name: str | None = None,
    policy_factory: Callable[
        [], asyncio.AbstractEventLoopPolicy
    ] = _windows_selector_policy_factory,
    policy_setter: Callable[
        [asyncio.AbstractEventLoopPolicy], None
    ] = asyncio.set_event_loop_policy,
    runner: Callable[[], int] = _run,
) -> int:
    try:
        _install_windows_selector_event_loop_policy(
            platform_name=platform_name,
            policy_factory=policy_factory,
            policy_setter=policy_setter,
        )
    except _FeishuWorkerEventLoopPolicyError:
        print(_EVENT_LOOP_POLICY_FAILED)
        return 2
    return runner()

if __name__ == "__main__":
    raise SystemExit(_run_with_event_loop_policy())

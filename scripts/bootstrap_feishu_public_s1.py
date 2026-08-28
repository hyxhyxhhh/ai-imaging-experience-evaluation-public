"""Fixed, explicit TASK-011B bootstrap entrypoint for the controlled test DB."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps.feishu_worker.onboarding_finalize import (  # noqa: E402
    load_task003_allowed_environment,
)
from database.feishu_public_s1_bootstrap import (  # noqa: E402
    FeishuPublicS1BootstrapStatus,
    bootstrap_feishu_public_s1,
    create_feishu_public_s1_bootstrap_engine,
)
from database.session import create_session_factory  # noqa: E402

_FAILED = "FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED"


def _windows_selector_policy_factory() -> asyncio.AbstractEventLoopPolicy:
    factory = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
    if not callable(factory):
        raise RuntimeError(_FAILED)
    return cast(asyncio.AbstractEventLoopPolicy, factory())


def _install_windows_selector_policy(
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
        raise RuntimeError(_FAILED) from None


async def _run() -> str:
    allowed = load_task003_allowed_environment()
    engine = create_feishu_public_s1_bootstrap_engine(allowed.target)
    try:
        status = await bootstrap_feishu_public_s1(create_session_factory(engine))
    finally:
        await engine.dispose()
    return status.value


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments:
        print(_FAILED)
        return 2
    try:
        _install_windows_selector_policy()
        status = asyncio.run(_run())
    except Exception:
        status = _FAILED
    print(status)
    return (
        0
        if status
        in {
            FeishuPublicS1BootstrapStatus.BOOTSTRAPPED.value,
            FeishuPublicS1BootstrapStatus.REPLAYED.value,
        }
        else 2
    )


if __name__ == "__main__":
    raise SystemExit(main())

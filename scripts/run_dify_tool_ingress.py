"""Run the explicit loopback-only Dify Tool ingress."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps.api.dify_scoring_tool_app import (  # noqa: E402
    DifyScoringToolRuntimeSettings,
    create_dify_scoring_tool_app,
)
from apps.api.dify_tool_app import create_dify_tool_app  # noqa: E402
from apps.api.dify_tool_config import (  # noqa: E402
    DIFY_TOOL_FORMAL_INGRESS_PROFILE,
    DIFY_TOOL_SCORING_INGRESS_PROFILE,
    DifyToolIngressSettings,
)
from database.config import DatabaseConfigurationError  # noqa: E402


def _install_windows_selector_policy() -> bool:
    if sys.platform != "win32":
        return True
    try:
        factory = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
        if not callable(factory):
            return False
        asyncio.set_event_loop_policy(factory())
        return True
    except BaseException:
        return False


def main() -> int:
    settings = DifyToolIngressSettings.from_environment()
    if not settings.configured:
        print(f"Dify Tool ingress refused to start: {settings.configuration_error}")
        return 2
    if not _install_windows_selector_policy():
        print("Dify Tool ingress refused to start: event loop policy invalid")
        return 2
    if settings.profile in {
        DIFY_TOOL_SCORING_INGRESS_PROFILE,
        DIFY_TOOL_FORMAL_INGRESS_PROFILE,
    }:
        try:
            runtime_settings = DifyScoringToolRuntimeSettings.from_environment()
        except DatabaseConfigurationError:
            print("Dify scoring Tool ingress refused to start: database configuration invalid")
            return 2
        app = create_dify_scoring_tool_app(
            ingress_settings=settings,
            runtime_settings=runtime_settings,
        )
    else:
        app = create_dify_tool_app(settings=settings)
    uvicorn.run(
        app,
        host=settings.bind_host,
        port=settings.port,
        access_log=False,
        log_level="info",
        # Uvicorn's Windows auto loop selects ProactorEventLoop, while psycopg
        # async requires SelectorEventLoop. Respect the explicit policy above.
        loop="none",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

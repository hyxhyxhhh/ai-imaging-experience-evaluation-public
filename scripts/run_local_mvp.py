"""Safe Windows-compatible Uvicorn launcher for the local-MVP profile."""

import asyncio
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.formal_config import FormalApiSettings  # noqa: E402


def main() -> int:
    settings = FormalApiSettings.from_environment()
    if not settings.configured:
        print(f"Local MVP startup blocked: {settings.configuration_error or 'invalid_config'}")
        return 2
    if settings.bind_host != "127.0.0.1":
        print("Local MVP startup blocked: loopback binding is required.")
        return 2
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    uvicorn.run(
        "apps.api.formal_main:app",
        host=settings.bind_host,
        port=settings.port,
        # Uvicorn's Windows "auto" factory forces ProactorEventLoop; psycopg
        # async requires SelectorEventLoop. "none" respects the policy above.
        loop="none",
        reload=False,
        workers=1,
        log_config=None,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

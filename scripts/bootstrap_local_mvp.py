"""Explicit, idempotent local-MVP principal bootstrap."""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.formal_config import FormalApiSettings  # noqa: E402
from database.bootstrap import LocalMvpBootstrapSpec, bootstrap_local_mvp  # noqa: E402
from database.session import create_database_engine, create_session_factory  # noqa: E402


async def _run() -> int:
    settings = FormalApiSettings.from_environment()
    if not settings.configured or settings.database is None:
        print(f"Local MVP bootstrap blocked: {settings.configuration_error or 'invalid_config'}")
        return 2
    engine = create_database_engine(settings.database)
    try:
        session_factory = create_session_factory(engine)
        await bootstrap_local_mvp(
            session_factory,
            spec=LocalMvpBootstrapSpec(
                tenant_key=settings.tenant_key,
                user_key=settings.user_key,
            ),
        )
    finally:
        await engine.dispose()
    print("Local MVP principal bootstrap completed.")
    return 0


def main() -> int:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())

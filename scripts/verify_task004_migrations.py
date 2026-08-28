"""Run the destructive Alembic cycle only against the controlled test database."""

import os
from pathlib import Path
from urllib.parse import urlsplit

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_HOST = "127.0.0.1"
EXPECTED_DATABASE = "imaging_business_test"


def main() -> int:
    migration_url = os.environ.get("TEST_DATABASE_MIGRATION_URL", "")
    runtime_role = os.environ.get("TEST_DATABASE_RUNTIME_ROLE", "")
    parsed = urlsplit(migration_url)
    if (
        parsed.scheme != "postgresql+psycopg"
        or parsed.hostname != EXPECTED_HOST
        or parsed.path.strip("/") != EXPECTED_DATABASE
        or not runtime_role
    ):
        print("TASK-004 migration verification blocked: controlled test profile required.")
        return 2
    os.environ["DB_MIGRATION_URL"] = migration_url
    os.environ["DB_RUNTIME_ROLE"] = runtime_role
    config = Config(str(ROOT / "alembic.ini"))
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    command.current(config, check_heads=True)
    command.check(config)
    print("TASK-004 controlled test migration base/head/base/head verification passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

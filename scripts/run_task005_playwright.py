"""Run TASK-005 browser tests with an ephemeral server-only Bearer token."""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys


def main() -> int:
    pnpm = shutil.which("pnpm.cmd") or shutil.which("pnpm")
    if pnpm is None:
        print("TASK-005 Playwright blocked: pnpm is unavailable.")
        return 2
    environment = os.environ.copy()
    test_database_url = environment.get("TEST_DATABASE_URL", "")
    if not test_database_url:
        print("TASK-005 Playwright blocked: test database is unavailable.")
        return 2
    environment["APP_ENV"] = "local_mvp_scoring"
    environment["DB_URL"] = test_database_url
    environment["LOCAL_MVP_BIND_HOST"] = "127.0.0.1"
    environment["LOCAL_MVP_PORT"] = "8035"
    environment["FORMAL_API_PORT"] = "8035"
    environment["LOCAL_MVP_SCORING_SCOPE_NAME"] = "本地 MVP 范围"
    environment["LOCAL_MVP_SCORING_CLASSIFICATION"] = "S1"
    isolated_principal = f"task005-{secrets.token_hex(12)}"
    environment["LOCAL_MVP_TENANT_KEY"] = isolated_principal
    environment["LOCAL_MVP_USER_KEY"] = isolated_principal
    # Never persist or print this value. Both Playwright webServer children
    # inherit it, while browser requests only see the same-origin proxy.
    environment["LOCAL_MVP_AUTH_TOKEN"] = secrets.token_urlsafe(48)
    completed = subprocess.run(
        [
            pnpm,
            "--dir",
            "apps/web",
            "exec",
            "playwright",
            "test",
            *sys.argv[1:],
        ],
        env=environment,
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())

"""Run the opt-in MySQL baseline round-trip and real compatibility proof."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env.mysql8-poc.local"


def _load_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        raise RuntimeError("run bootstrap_mysql8_phase1_poc.py before this command")
    values: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value
    return values


def _run(*args: str, env: dict[str, str]) -> None:
    result = subprocess.run(args, cwd=ROOT, env=env, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"command failed with exit {result.returncode}: {args[0]}")
    if result.stdout:
        print(result.stdout.strip())


def main() -> int:
    env = dict(os.environ)
    env.update(_load_env())
    alembic = ("uv", "run", "--frozen", "alembic", "-c", "mysql_poc/alembic.ini")
    _run(*alembic, "downgrade", "base", env=env)
    _run(*alembic, "upgrade", "head", env=env)
    _run(*alembic, "current", env=env)
    _run(*alembic, "downgrade", "base", env=env)
    _run(*alembic, "upgrade", "head", env=env)
    _run(*alembic, "current", env=env)
    _run("uv", "run", "--frozen", "pytest", "tests/mysql_poc", "-q", env=env)
    print("MySQL 8.0 isolated compatibility suite passed; no production profile was enabled.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

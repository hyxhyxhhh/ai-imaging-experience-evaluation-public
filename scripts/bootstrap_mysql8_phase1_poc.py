"""Create a disposable local MySQL 8.0 PoC instance without exposing credentials."""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_ROOT = Path(os.environ.get("TEMP", ".")) / "codex-mysql8-phase1-poc"
MYSQL_HOME = LOCAL_ROOT / "mysql-8.0.44-winx64"
DATA = LOCAL_ROOT / "data-phase1"
PORT = 33307
DATABASE = "imaging_mysql_poc"
MIGRATION_USER = "mysql_poc_migrator"
RUNTIME_USER = "mysql_poc_runtime"
ENV_FILE = ROOT / ".env.mysql8-poc.local"


def _run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, check=check, text=True, capture_output=True)


def main() -> int:
    mysql = MYSQL_HOME / "bin" / "mysql.exe"
    mysqld = MYSQL_HOME / "bin" / "mysqld.exe"
    if not mysql.exists() or not mysqld.exists():
        raise RuntimeError(
            "extract the official MySQL 8.0 ZIP to the controlled TEMP location first"
        )
    if not DATA.exists():
        _run(str(mysqld), "--initialize-insecure", f"--datadir={DATA}")
    ready = _run(
        str(mysql),
        "--protocol=TCP",
        "--host=127.0.0.1",
        f"--port={PORT}",
        "--user=root",
        "-e",
        "SELECT 1",
        check=False,
    )
    if ready.returncode != 0:
        subprocess.Popen(
            [
                str(mysqld),
                f"--datadir={DATA}",
                f"--port={PORT}",
                "--bind-address=127.0.0.1",
                "--log-error-verbosity=2",
                f"--log-error={LOCAL_ROOT / 'mysql.err'}",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        result = _run(
            str(mysql),
            "--protocol=TCP",
            "--host=127.0.0.1",
            f"--port={PORT}",
            "--user=root",
            "-e",
            "SELECT 1",
            check=False,
        )
        if result.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("isolated MySQL 8.0 did not become ready")
    migration_password = secrets.token_urlsafe(32)
    runtime_password = secrets.token_urlsafe(32)
    sql = ";".join(
        [
            f"CREATE DATABASE IF NOT EXISTS `{DATABASE}` "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci",
            f"CREATE USER IF NOT EXISTS '{MIGRATION_USER}'@'127.0.0.1' "
            f"IDENTIFIED BY '{migration_password}'",
            f"ALTER USER '{MIGRATION_USER}'@'127.0.0.1' IDENTIFIED BY '{migration_password}'",
            f"CREATE USER IF NOT EXISTS '{RUNTIME_USER}'@'127.0.0.1' "
            f"IDENTIFIED BY '{runtime_password}'",
            f"ALTER USER '{RUNTIME_USER}'@'127.0.0.1' IDENTIFIED BY '{runtime_password}'",
            f"GRANT ALL PRIVILEGES ON `{DATABASE}`.* TO "
            f"'{MIGRATION_USER}'@'127.0.0.1' WITH GRANT OPTION",
            "FLUSH PRIVILEGES",
        ]
    )
    _run(
        str(mysql),
        "--protocol=TCP",
        "--host=127.0.0.1",
        f"--port={PORT}",
        "--user=root",
        "-e",
        sql,
    )
    ENV_FILE.write_text(
        "\n".join(
            [
                f"MYSQL_POC_MIGRATION_URL=mysql+aiomysql://{MIGRATION_USER}:{migration_password}@127.0.0.1:{PORT}/{DATABASE}",
                f"MYSQL_POC_RUNTIME_URL=mysql+aiomysql://{RUNTIME_USER}:{runtime_password}@127.0.0.1:{PORT}/{DATABASE}",
                f"MYSQL_POC_RUNTIME_ROLE={RUNTIME_USER}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print(
        f"isolated MySQL 8.0 is ready on 127.0.0.1:{PORT}; "
        "credentials were written only to ignored local env"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

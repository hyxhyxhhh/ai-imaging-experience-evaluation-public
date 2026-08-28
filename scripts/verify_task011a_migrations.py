"""Verify TASK-011A migrations only against the dedicated TASK-003 test database."""

from __future__ import annotations

import io
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout, suppress
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config

from database.migration_status import HEAD_REVISION
from database.task011a_target import (
    TASK011A_EXPECTED_DATABASE,
    validate_task011a_connected_target,
    validate_task011a_database_url,
    validate_task011a_runtime_role,
)

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_DATABASE = TASK011A_EXPECTED_DATABASE
ROUNDTRIP_TARGET = "0006_task005c_run_status_task"


class Task011aMigrationVerificationError(RuntimeError):
    """A fixed migration-gate failure that never contains connection values."""


@dataclass(frozen=True, slots=True)
class _ControlledTestTarget:
    migration_url: str = field(repr=False)
    runtime_role: str = field(repr=False)

    def __repr__(self) -> str:
        return "_ControlledTestTarget(migration_url='[REDACTED]', runtime_role='[REDACTED]')"


def _validated_target(environ: Mapping[str, str]) -> _ControlledTestTarget:
    migration_url = environ.get("TEST_DATABASE_MIGRATION_URL", "")
    runtime_role = environ.get("TEST_DATABASE_RUNTIME_ROLE", "")
    try:
        validate_task011a_database_url(migration_url)
        validate_task011a_runtime_role(runtime_role)
    except ValueError:
        raise Task011aMigrationVerificationError(
            "TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED"
        ) from None
    return _ControlledTestTarget(
        migration_url=migration_url,
        runtime_role=runtime_role,
    )


def _configure_alembic(target: _ControlledTestTarget) -> Config:
    os.environ["DB_MIGRATION_URL"] = target.migration_url
    os.environ["DB_RUNTIME_ROLE"] = target.runtime_role
    return Config(str(ROOT / "alembic.ini"), stdout=io.StringIO())


def _read_revision_and_verify_database(target: _ControlledTestTarget) -> str:
    dsn = target.migration_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(dsn, connect_timeout=5) as connection:
        endpoint = connection.execute(
            "SELECT current_database(), host(inet_server_addr())"
        ).fetchone()
        try:
            if endpoint is None:
                raise ValueError
            validate_task011a_connected_target(endpoint[0], endpoint[1])
        except ValueError:
            raise Task011aMigrationVerificationError(
                "TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED"
            ) from None
        revision = connection.execute(
            "SELECT version_num FROM public.alembic_version"
        ).fetchone()
    return "base" if revision is None else str(revision[0])


def _run_silently(action: Callable[[], None]) -> None:
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        action()


def _check(config: Config) -> None:
    _run_silently(lambda: command.current(config, check_heads=True))
    _run_silently(lambda: command.check(config))


def _roundtrip(config: Config, target: _ControlledTestTarget) -> bool:
    recovery_required = False
    try:
        _run_silently(lambda: command.upgrade(config, "head"))
        _check(config)
        recovery_required = True
        _run_silently(lambda: command.downgrade(config, ROUNDTRIP_TARGET))
        if _read_revision_and_verify_database(target) != ROUNDTRIP_TARGET:
            return False
        _run_silently(lambda: command.upgrade(config, "head"))
        _check(config)
        if _read_revision_and_verify_database(target) != HEAD_REVISION:
            return False
        recovery_required = False
        return True
    except Exception:
        return False
    finally:
        if recovery_required:
            with suppress(Exception):
                _run_silently(lambda: command.upgrade(config, "head"))


def main(
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments not in (["check"], ["roundtrip"]):
        print("TASK011A_MIGRATION_MODE_ALLOWED=false")
        return 2
    try:
        target = _validated_target(os.environ if environ is None else environ)
        initial_revision = _read_revision_and_verify_database(target)
    except Exception:
        print("TASK011A_POSTGRES_TARGET_SAFE=false")
        return 2

    print("TASK011A_POSTGRES_TARGET_SAFE=true")
    print(f"TASK011A_POSTGRES_INITIAL_REVISION={initial_revision}")
    config = _configure_alembic(target)
    if arguments == ["check"]:
        try:
            _check(config)
        except Exception:
            print("TASK011A_ALEMBIC_CHECK=false")
            return 2
        print("TASK011A_ALEMBIC_CHECK=true")
        print(f"TASK011A_POSTGRES_FINAL_REVISION={HEAD_REVISION}")
        return 0

    passed = _roundtrip(config, target)
    final_revision = "unavailable"
    with suppress(Exception):
        final_revision = _read_revision_and_verify_database(target)
    print(f"TASK011A_POSTGRES_FINAL_REVISION={final_revision}")
    print(f"TASK011A_MIGRATION_ROUNDTRIP={str(passed).lower()}")
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())

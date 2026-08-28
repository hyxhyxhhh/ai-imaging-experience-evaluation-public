"""Explicit, secret-safe verification for a user-approved company MySQL test database."""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env.mysql8-company-test.local"
REQUIRED = (
    "MYSQL_COMPANY_TEST_HOST",
    "MYSQL_COMPANY_TEST_PORT",
    "MYSQL_COMPANY_TEST_DATABASE",
    "MYSQL_COMPANY_TEST_USER",
    "MYSQL_COMPANY_TEST_PASSWORD",
)
PLANNED_TABLES = (
    "imaging_ai_phase2_tenants",
    "imaging_ai_phase2_users",
    "imaging_ai_phase2_jobs",
    "imaging_ai_phase2_conversations",
    "imaging_ai_phase2_conversation_messages",
)
VERSION_TABLE = "imaging_ai_alembic_version"
EXPECTED_REVISION = "0001_company_phase2_minimal"


def _load() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value
    if values.get("MYSQL_COMPANY_TEST_APPROVED") != "YES":
        raise RuntimeError(
            "set MYSQL_COMPANY_TEST_APPROVED=YES only for the approved company TEST database"
        )
    missing = [key for key in REQUIRED if not values.get(key)]
    if missing:
        raise RuntimeError("company MySQL local configuration is incomplete")
    return values


def _url(values: dict[str, str]) -> str:
    return URL.create(
        "mysql+aiomysql",
        username=values["MYSQL_COMPANY_TEST_USER"],
        password=values["MYSQL_COMPANY_TEST_PASSWORD"],
        host=values["MYSQL_COMPANY_TEST_HOST"],
        port=int(values["MYSQL_COMPANY_TEST_PORT"]),
        database=values["MYSQL_COMPANY_TEST_DATABASE"],
    ).render_as_string(hide_password=False)


async def _inspect(url: str, *, probe_ddl: bool) -> bool:
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,
    )
    try:
        async with engine.begin() as connection:
            version = await connection.scalar(text("SELECT VERSION()"))
            database = await connection.scalar(text("SELECT DATABASE()"))
            charset = (
                await connection.execute(
                    text(
                        "SELECT @@character_set_connection, @@collation_connection, "
                        "@@character_set_database, @@collation_database"
                    )
                )
            ).one()
            innodb = await connection.scalar(
                text("SELECT SUPPORT FROM information_schema.ENGINES WHERE ENGINE = 'InnoDB'")
            )
            isolation = await connection.scalar(text("SELECT @@transaction_isolation"))
            timezone = await connection.scalar(text("SELECT @@session.time_zone"))
            grants = [row[0] for row in (await connection.execute(text("SHOW GRANTS"))).all()]
            ddl = False
            if probe_ddl:
                probe = f"_mysql_poc_permission_probe_{os.urandom(6).hex()}"
                created = False
                try:
                    await connection.execute(
                        text(f"CREATE TABLE `{probe}` (id INT PRIMARY KEY) ENGINE=InnoDB")
                    )
                    created = True
                    await connection.execute(
                        text(f"ALTER TABLE `{probe}` ADD COLUMN marker INT NULL")
                    )
                    await connection.execute(text(f"DROP TABLE `{probe}`"))
                    created = False
                    ddl = True
                except Exception:
                    ddl = False
                finally:
                    if created:
                        try:
                            await connection.execute(text(f"DROP TABLE `{probe}`"))
                        except Exception:
                            ddl = False
            print(f"version={version}")
            print(f"database={database}")
            print("charset_collation=" + ",".join(str(item) for item in charset))
            print(f"innodb={innodb}; isolation={isolation}; session_timezone={timezone}")
            print("grants=" + " | ".join(grants))
            print(f"ddl_probe={'PASS' if ddl else 'NOT_RUN'}")
            return ddl
    finally:
        await engine.dispose()


async def _schema_preflight(url: str) -> bool:
    """Run only metadata SELECT queries against the approved company test database."""
    engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            table_names = [
                row[0]
                for row in (
                    await connection.execute(
                        text(
                            "SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' "
                            "ORDER BY table_name"
                        )
                    )
                ).all()
            ]
            version_tables = [
                row[0]
                for row in (
                    await connection.execute(
                        text(
                            "SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema = DATABASE() "
                            "AND table_name IN ('alembic_version', 'imaging_ai_alembic_version') "
                            "ORDER BY table_name"
                        )
                    )
                ).all()
            ]
    finally:
        await engine.dispose()
    collisions = sorted(set(table_names).intersection((*PLANNED_TABLES, VERSION_TABLE)))
    print(f"existing_table_count={len(table_names)}")
    print("existing_tables=" + ",".join(table_names))
    print("planned_tables=" + ",".join(PLANNED_TABLES))
    print("planned_table_collisions=" + (",".join(collisions) if collisions else "NONE"))
    print("existing_version_tables=" + (",".join(version_tables) if version_tables else "NONE"))
    print(f"configured_version_table={VERSION_TABLE}")
    return not collisions


async def _schema_postflight(url: str) -> bool:
    """Read back only this project's tables after a successful migration."""
    engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            tables = [
                tuple(row)
                for row in (
                    await connection.execute(
                        text(
                            "SELECT table_name, engine, table_collation "
                            "FROM information_schema.tables "
                            "WHERE table_schema = DATABASE() "
                            "AND table_name IN "
                            "('imaging_ai_phase2_tenants', 'imaging_ai_phase2_users', "
                            "'imaging_ai_phase2_jobs', 'imaging_ai_phase2_conversations', "
                            "'imaging_ai_phase2_conversation_messages') "
                            "ORDER BY table_name"
                        )
                    )
                ).all()
            ]
            foreign_keys = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM information_schema.table_constraints "
                    "WHERE table_schema = DATABASE() "
                    "AND table_name IN "
                    "('imaging_ai_phase2_tenants', 'imaging_ai_phase2_users', "
                    "'imaging_ai_phase2_jobs', 'imaging_ai_phase2_conversations', "
                    "'imaging_ai_phase2_conversation_messages') "
                    "AND constraint_type = 'FOREIGN KEY'"
                )
            )
            indexes = await connection.scalar(
                text(
                    "SELECT COUNT(DISTINCT CONCAT(table_name, ':', index_name)) "
                    "FROM information_schema.statistics "
                    "WHERE table_schema = DATABASE() "
                    "AND table_name IN "
                    "('imaging_ai_phase2_tenants', 'imaging_ai_phase2_users', "
                    "'imaging_ai_phase2_jobs', 'imaging_ai_phase2_conversations', "
                    "'imaging_ai_phase2_conversation_messages')"
                )
            )
            revision = await connection.scalar(
                text("SELECT version_num FROM imaging_ai_alembic_version")
            )
    finally:
        await engine.dispose()
    expected_tables = set(PLANNED_TABLES)
    actual_tables = {row[0] for row in tables}
    expected_options = all(row[1:] == ("InnoDB", "utf8mb4_0900_ai_ci") for row in tables)
    passed = (
        actual_tables == expected_tables
        and expected_options
        and foreign_keys == 6
        and revision == EXPECTED_REVISION
    )
    print("project_tables=" + ",".join(row[0] for row in tables))
    print("table_options=" + ",".join("|".join(row) for row in tables))
    print(f"foreign_key_count={foreign_keys}; distinct_index_count={indexes}")
    print(f"alembic_revision={revision}")
    print(f"schema_postflight={'PASS' if passed else 'FAIL'}")
    return passed


def _run(args: list[str], env: dict[str, str]) -> None:
    result = subprocess.run(args, cwd=ROOT, env=env, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"command failed with exit {result.returncode}: {args[-1]}")
    if result.stdout:
        print(result.stdout.strip())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--schema-preflight", action="store_true")
    parser.add_argument("--schema-postflight", action="store_true")
    args = parser.parse_args()
    selected_modes = sum((args.read_only, args.schema_preflight, args.schema_postflight))
    if selected_modes > 1:
        raise RuntimeError("choose one company MySQL verification mode")
    values = _load()
    company_url = _url(values)
    if args.schema_preflight:
        if not asyncio.run(_schema_preflight(company_url)):
            raise RuntimeError("project-scoped table name conflict")
        print("schema_preflight=PASS")
        return 0
    if args.schema_postflight:
        if not asyncio.run(_schema_postflight(company_url)):
            raise RuntimeError("company MySQL project schema does not match the expected lineage")
        return 0
    if args.read_only:
        awaitable = _inspect(company_url, probe_ddl=False)
        asyncio.run(awaitable)
        print("read_only_connection_check=PASS")
        return 0
    if not asyncio.run(_schema_preflight(company_url)):
        raise RuntimeError("project-scoped table name conflict; migration was not started")
    env = dict(os.environ)
    env.update(
        {
            "MYSQL_COMPANY_POC_MIGRATION_URL": company_url,
            "MYSQL_POC_RUNTIME_URL": company_url,
            "MYSQL_POC_ALLOW_REMOTE_TEST": "1",
        }
    )
    alembic = ["uv", "run", "--frozen", "alembic", "-c", "mysql_company_test/alembic.ini"]
    _run([*alembic, "upgrade", "head"], env)
    _run([*alembic, "current"], env)
    _run(
        ["uv", "run", "--frozen", "pytest", "tests/mysql_poc/test_phase2_repositories.py", "-q"],
        env,
    )
    print("migration=PASS; company MySQL single-account repository verification=PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

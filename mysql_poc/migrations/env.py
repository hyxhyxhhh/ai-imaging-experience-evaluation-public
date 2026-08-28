"""Alembic environment isolated from the PostgreSQL revision chain."""

import asyncio
import os
import re
from logging.config import fileConfig
from urllib.parse import urlsplit

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from mysql_poc.models import MySQLPocBase

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = MySQLPocBase.metadata
_ROLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$")


def _url() -> str:
    value = os.environ.get("MYSQL_POC_MIGRATION_URL", "")
    if not value.startswith("mysql+aiomysql://"):
        raise RuntimeError("MYSQL_POC_MIGRATION_URL must use mysql+aiomysql")
    return value


def _runtime_role() -> str:
    value = os.environ.get("MYSQL_POC_RUNTIME_ROLE", "")
    if not _ROLE.fullmatch(value):
        raise RuntimeError("MYSQL_POC_RUNTIME_ROLE must be a MySQL account name")
    return value


def _runtime_grant_enabled() -> bool:
    return os.environ.get("MYSQL_POC_RUNTIME_GRANT_ENABLED", "1") == "1"


def _database_name() -> str:
    name = urlsplit(_url()).path.lstrip("/")
    if not _ROLE.fullmatch(name):
        raise RuntimeError("MySQL PoC database name must be a MySQL identifier")
    return name


def _configure(connection: Connection) -> None:
    config.attributes["runtime_grant_enabled"] = _runtime_grant_enabled()
    if _runtime_grant_enabled():
        config.attributes["runtime_role"] = _runtime_role()
        config.attributes["database_name"] = _database_name()
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        version_table="imaging_ai_alembic_version",
    )


def _configure_offline() -> None:
    config.attributes["runtime_grant_enabled"] = _runtime_grant_enabled()
    if _runtime_grant_enabled():
        config.attributes["runtime_role"] = _runtime_role()
        config.attributes["database_name"] = _database_name()
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "pyformat"},
        version_table="imaging_ai_alembic_version",
    )


def _run_sync(connection: Connection) -> None:
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def _run() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _url()
    engine = async_engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(_run_sync)
    await engine.dispose()


if context.is_offline_mode():
    _configure_offline()
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run())

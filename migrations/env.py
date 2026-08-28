"""Alembic environment for explicit PostgreSQL migrations only."""

import asyncio
import os
import re
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from database.metadata import Base
from database.models import ALL_MODEL_TYPES  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
_ROLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def _migration_url() -> str:
    url = os.environ.get("DB_MIGRATION_URL", "")
    if not url:
        raise RuntimeError("DB_MIGRATION_URL is required for explicit migration commands")
    if not url.startswith("postgresql+psycopg://"):
        raise RuntimeError("migration URL must use postgresql+psycopg")
    return url


def _runtime_role() -> str:
    role = os.environ.get("DB_RUNTIME_ROLE", "")
    if not _ROLE_PATTERN.fullmatch(role):
        raise RuntimeError("DB_RUNTIME_ROLE is required and must be a PostgreSQL identifier")
    return role


def run_migrations_offline() -> None:
    context.configure(
        url=_migration_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_sync_migrations(connection: Connection) -> None:
    config.attributes["runtime_role"] = _runtime_role()
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _migration_url()
    config.attributes["runtime_role"] = _runtime_role()
    engine = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with engine.connect() as connection:
        await connection.run_sync(_run_sync_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    if sys.platform == "win32":
        asyncio.run(run_async_migrations(), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

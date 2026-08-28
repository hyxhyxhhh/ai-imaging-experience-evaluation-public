"""Alembic lineage for the final prefixed MySQL runtime schema."""

import asyncio
import os
import re
from logging.config import fileConfig

from alembic import context
from alembic.operations import Operations
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from mysql_runtime.models import RuntimeBase

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)
target_metadata = RuntimeBase.metadata


# Formal runtime deployments are permitted on MySQL accounts without routine
# privileges.  Earlier revisions are retained for Alembic revision continuity,
# but their legacy routine DDL is intentionally ignored.  Repository writes are
# now implemented in the caller-owned Python transaction.
_operation_execute = Operations.execute


def _execute_without_database_programs(
    self: Operations, sqltext: object, *args: object, **kwargs: object
) -> object:
    statement = str(sqltext)
    if re.search(r"\b(?:CREATE|DROP)\s+(?:PROCEDURE|TRIGGER)\b", statement, re.IGNORECASE):
        return None
    return _operation_execute(self, sqltext, *args, **kwargs)


Operations.execute = _execute_without_database_programs


def _url() -> str:
    value = os.environ.get("MYSQL_RUNTIME_MIGRATION_URL", "")
    if not value.startswith("mysql+aiomysql://"):
        raise RuntimeError("MYSQL_RUNTIME_MIGRATION_URL must use mysql+aiomysql")
    return value


def _configure(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        # The shared company database already has a legacy Phase 2 lineage
        # in imaging_ai_alembic_version.  Runtime history must never stamp or
        # take over that table.
        version_table="imaging_ai_runtime_alembic_version",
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
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "pyformat"},
        version_table="imaging_ai_runtime_alembic_version",
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run())

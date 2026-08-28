"""Company-test-only MySQL lineage for the Phase 2 repository subset."""

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import async_engine_from_config

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _url() -> str:
    value = os.environ.get("MYSQL_COMPANY_POC_MIGRATION_URL", "")
    if not value.startswith("mysql+aiomysql://"):
        raise RuntimeError("MYSQL_COMPANY_POC_MIGRATION_URL must use mysql+aiomysql")
    return value


def _run_sync(connection: Connection) -> None:
    context.configure(connection=connection, version_table="imaging_ai_alembic_version")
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
    context.configure(url=_url(), literal_binds=True, version_table="imaging_ai_alembic_version")
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run())

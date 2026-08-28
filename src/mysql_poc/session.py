"""Explicit MySQL PoC session factory; never used by the default application profile."""

import os
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def create_mysql_poc_engine(url: str) -> AsyncEngine:
    parsed = urlsplit(url)
    local_poc = parsed.hostname == "127.0.0.1" and parsed.port == 33307
    company_test = os.environ.get("MYSQL_POC_ALLOW_REMOTE_TEST") == "1"
    if (
        parsed.scheme != "mysql+aiomysql"
        or not parsed.path.strip("/")
        or not (local_poc or company_test)
    ):
        raise ValueError("MySQL PoC requires its isolated URL or explicit company-test opt-in")
    return create_async_engine(
        url,
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
        hide_parameters=True,
        connect_args={"init_command": "SET time_zone = '+00:00'"},
    )


def create_mysql_poc_session_factory(
    engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

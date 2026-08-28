"""Async SQLAlchemy session factory for explicit database profiles."""

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from database.config import DatabaseSettings


def create_database_engine(settings: DatabaseSettings) -> AsyncEngine:
    settings.validate()
    database_url = make_url(settings.url).update_query_dict({"sslmode": settings.ssl_mode})
    return create_async_engine(
        database_url,
        pool_size=settings.pool_max,
        max_overflow=0,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "options": f"-c statement_timeout={settings.statement_timeout_ms} -c timezone=UTC"
        },
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

"""Explicit real-PostgreSQL fixtures for TASK-003 integration tests."""

import asyncio
import os
import sys
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, delete, text
from sqlalchemy.ext.asyncio import AsyncEngine

from database.config import DatabaseSettings
from database.models import (
    ConversationMessageRow,
    ConversationRow,
    JobRow,
    OutboxEventRow,
    PermissionScopeRow,
    RoleRow,
    TenantRow,
    UserRoleRow,
    UserRow,
)
from database.session import create_database_engine

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_TEST_DATABASE = "imaging_business_test"


def pytest_asyncio_loop_factories(
    config: pytest.Config,
    item: pytest.Item,
) -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    del config, item
    if sys.platform == "win32":
        return {"selector": asyncio.SelectorEventLoop}
    return {"default": asyncio.new_event_loop}


@pytest.fixture(scope="session")
def postgres_urls() -> tuple[str, str, str]:
    runtime_url = os.environ.get("TEST_DATABASE_URL", "")
    migration_url = os.environ.get("TEST_DATABASE_MIGRATION_URL", "")
    runtime_role = os.environ.get("TEST_DATABASE_RUNTIME_ROLE", "")
    if not runtime_url or not migration_url or not runtime_role:
        if os.environ.get("TASK003_POSTGRES_REQUIRED", "").lower() == "true":
            pytest.fail("TASK-003 PostgreSQL profile is required but incomplete")
        pytest.skip("TASK-003 PostgreSQL profile is not enabled")
    for url in (runtime_url, migration_url):
        parsed = urlsplit(url)
        if parsed.scheme != "postgresql+psycopg":
            pytest.fail("PostgreSQL integration URL uses an unsupported scheme")
        if parsed.hostname != "127.0.0.1" or parsed.path.strip("/") != EXPECTED_TEST_DATABASE:
            pytest.fail("refusing to migrate a database outside the TASK-003 test target")
    return runtime_url, migration_url, runtime_role


@pytest.fixture(scope="session")
def migrated_test_database(postgres_urls: tuple[str, str, str]) -> Iterator[None]:
    _, migration_url, runtime_role = postgres_urls
    original_url = os.environ.get("DB_MIGRATION_URL")
    original_role = os.environ.get("DB_RUNTIME_ROLE")
    os.environ["DB_MIGRATION_URL"] = migration_url
    os.environ["DB_RUNTIME_ROLE"] = runtime_role
    config = Config(str(ROOT / "alembic.ini"))
    sync_engine = create_engine(migration_url, hide_parameters=True)
    try:
        with sync_engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS btree_gist"))
        command.downgrade(config, "base")
        with sync_engine.connect() as connection:
            extension = connection.scalar(
                text("SELECT extname FROM pg_extension WHERE extname='btree_gist'")
            )
        if extension != "btree_gist":
            pytest.fail("TASK-003 downgrade removed a database-level shared extension")
        command.upgrade(config, "head")
        yield
    finally:
        sync_engine.dispose()
        if original_url is None:
            os.environ.pop("DB_MIGRATION_URL", None)
        else:
            os.environ["DB_MIGRATION_URL"] = original_url
        if original_role is None:
            os.environ.pop("DB_RUNTIME_ROLE", None)
        else:
            os.environ["DB_RUNTIME_ROLE"] = original_role


@pytest_asyncio.fixture(scope="session")
async def database_engine(
    postgres_urls: tuple[str, str, str],
    migrated_test_database: None,
) -> AsyncIterator[AsyncEngine]:
    del migrated_test_database
    runtime_url, _, _ = postgres_urls
    engine = create_database_engine(
        DatabaseSettings(
            url=runtime_url,
            pool_max=5,
            statement_timeout_ms=10_000,
            ssl_mode="disable",
        )
    )
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(scope="session")
async def migration_engine(
    postgres_urls: tuple[str, str, str],
    migrated_test_database: None,
) -> AsyncIterator[AsyncEngine]:
    del migrated_test_database
    _, migration_url, _ = postgres_urls
    engine = create_database_engine(
        DatabaseSettings(
            url=migration_url,
            pool_max=2,
            statement_timeout_ms=10_000,
            ssl_mode="disable",
        )
    )
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def clean_database(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> AsyncIterator[None]:
    await _delete_test_rows(database_engine, migration_engine)
    yield
    await _delete_test_rows(database_engine, migration_engine)


async def _delete_test_rows(engine: AsyncEngine, migration_engine: AsyncEngine) -> None:
    async with migration_engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE TABLE "
                "imaging_business.feishu_card_delivery_attempts, "
                "imaging_business.feishu_card_deliveries, "
                "imaging_business.feishu_ingress_events, "
                "imaging_business.feishu_chat_bindings, "
                "imaging_business.feishu_identity_bindings, "
                "imaging_business.feishu_app_bindings, "
                "imaging_business.dify_orchestration_turns, "
                "imaging_business.scoring_evidence, "
                "imaging_business.scoring_results, "
                "imaging_business.scoring_measurements, "
                "imaging_business.scoring_rules, "
                "imaging_business.scoring_sources"
            )
        )
    ordered = (
        OutboxEventRow,
        ConversationMessageRow,
        UserRoleRow,
        ConversationRow,
        JobRow,
        RoleRow,
        PermissionScopeRow,
        UserRow,
        TenantRow,
    )
    async with engine.begin() as connection:
        for model in ordered:
            await connection.execute(delete(model))

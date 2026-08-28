"""Real PostgreSQL schema, migration, and default-profile boundaries."""

import importlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import inspect, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.config import Settings
from apps.api.main import create_app
from contracts.domain_v1.conversation import (
    ConversationStatus,
    MessageStatus,
    MessageType,
    SourceChannel,
)
from contracts.domain_v1.enums import Classification
from database.config import DatabaseConfigurationError, DatabaseSettings
from database.metadata import SCHEMA_NAME
from database.migration_status import (
    HEAD_REVISION,
    MigrationState,
    check_migration_status,
    classify_migration_revision,
)
from database.models import (
    ConversationMessageRow,
    ConversationRow,
    PermissionScopeRow,
    RoleRow,
    UserRoleRow,
)
from database.session import create_session_factory
from tests.database.helpers import seed_tenant, synthetic_uuid

EXPECTED_TABLES = {
    "tenants",
    "users",
    "roles",
    "user_roles",
    "permission_scopes",
    "conversations",
    "conversation_messages",
    "jobs",
    "outbox_events",
    "scoring_sources",
    "scoring_rules",
    "scoring_measurements",
    "scoring_results",
    "scoring_evidence",
    "dify_orchestration_turns",
    "feishu_app_bindings",
    "feishu_identity_bindings",
    "feishu_chat_bindings",
    "feishu_ingress_events",
    "feishu_card_deliveries",
    "feishu_card_delivery_attempts",
}


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_migration_is_current_and_schema_matches_approved_tables(
    database_engine: AsyncEngine,
) -> None:
    status = await check_migration_status(database_engine)
    assert status.state is MigrationState.CURRENT
    assert status.database_revision == HEAD_REVISION

    async with database_engine.connect() as connection:
        table_names = await connection.run_sync(
            lambda sync_connection: set(
                inspect(sync_connection).get_table_names(schema=SCHEMA_NAME)
            )
        )
        extension = await connection.scalar(
            text("SELECT extname FROM pg_extension WHERE extname='btree_gist'")
        )
    assert table_names == EXPECTED_TABLES
    assert extension == "btree_gist"


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_revision_status_rejects_future_and_reports_empty_as_upgrade_required(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    async with migration_engine.begin() as connection:
        await connection.execute(
            text("UPDATE public.alembic_version SET version_num='future_revision_not_supported'")
        )
    assert (await check_migration_status(database_engine)).state is MigrationState.INCOMPATIBLE
    async with migration_engine.begin() as connection:
        await connection.execute(text("DELETE FROM public.alembic_version"))
    assert (await check_migration_status(database_engine)).state is MigrationState.UPGRADE_REQUIRED
    async with migration_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO public.alembic_version(version_num) VALUES (:revision)"),
            {"revision": HEAD_REVISION},
        )


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_schema_types_constraints_indexes_and_delete_policies(
    database_engine: AsyncEngine,
) -> None:
    async with database_engine.connect() as connection:
        details = await connection.run_sync(_schema_details)
        outbox_index_names = await connection.run_sync(
            lambda sync_connection: {
                item["name"]
                for item in inspect(sync_connection).get_indexes(
                    "outbox_events", schema=SCHEMA_NAME
                )
            }
        )
        dify_turn_indexes = await connection.run_sync(
            lambda sync_connection: {
                item["name"]: item
                for item in inspect(sync_connection).get_indexes(
                    "dify_orchestration_turns", schema=SCHEMA_NAME
                )
            }
        )
        dify_trigger_names = set(
            await connection.scalars(
                text(
                    "SELECT tgname FROM pg_trigger "
                    "WHERE tgrelid IN ("
                    "'imaging_business.dify_orchestration_turns'::regclass, "
                    "'imaging_business.conversation_messages'::regclass, "
                    "'imaging_business.jobs'::regclass) AND NOT tgisinternal"
                )
            )
        )
        feishu_trigger_names = set(
            await connection.scalars(
                text(
                    "SELECT tgname FROM pg_trigger "
                    "WHERE tgrelid = 'imaging_business.feishu_card_deliveries'::regclass "
                    "AND NOT tgisinternal"
                )
            )
        )
        feishu_trigger_definition = await connection.scalar(
            text(
                "SELECT pg_get_functiondef("
                "'imaging_business.enforce_feishu_card_delivery_monotonicity()'"
                "::regprocedure)"
            )
        )
        constraints = (
            await connection.execute(
                text(
                    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE connamespace = 'imaging_business'::regnamespace"
                )
            )
        ).all()
        current_user = await connection.scalar(text("SELECT current_user"))
        is_super = await connection.scalar(
            text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        )
    assert current_user == "imaging_app_test"
    assert is_super is False
    assert details["conversation_messages"]["content_json"] == "JSONB"
    assert "classification_clearance" in details["permission_scopes"]
    assert "classification" not in details["permission_scopes"]
    assert details["jobs"]["row_version"] == "BIGINT"
    assert details["jobs"]["lease_token"] == "UUID"
    assert details["feishu_card_deliveries"]["projection_json"] == "JSONB"
    assert details["feishu_card_deliveries"]["initial_delivery_started_at"] == "TIMESTAMP"
    assert details["jobs"]["request_fingerprint"] == "VARCHAR"
    assert details["outbox_events"]["created_at"] == "TIMESTAMP"
    assert "ix_outbox_events_conversation_replay" in outbox_index_names
    assert dify_turn_indexes["uq_dify_turns_tenant_provider_message"]["unique"] is True
    assert {
        "trg_dify_turns_state_machine",
        "trg_dify_turns_message_binding",
        "trg_dify_provider_conversation_boundary",
        "trg_conversation_messages_dify_turn_immutable",
        "trg_jobs_dify_turn_immutable",
    } <= dify_trigger_names
    assert "trg_feishu_card_delivery_monotonicity" in feishu_trigger_names
    assert feishu_trigger_definition is not None
    assert "initial_delivery_started_at" in feishu_trigger_definition
    assert "prompt" not in details["conversation_messages"]
    assert "thought" not in details["conversation_messages"]
    assert "provider_raw" not in details["conversation_messages"]
    combined = "\n".join(definition for _, definition in constraints)
    expected_values = [
        *(item.value for item in Classification),
        *(item.value for item in ConversationStatus),
        *(item.value for item in SourceChannel),
        *(item.value for item in MessageType),
        *(item.value for item in MessageStatus),
    ]
    for expected in expected_values:
        assert expected in combined
    assert "classification_clearance" in combined
    assert "request_fingerprint" in combined
    assert "lease_token" in combined
    assert "ON DELETE RESTRICT" in combined
    assert "WITHOUT OVERLAPS" not in combined
    assert "EXCLUDE USING gist" in combined


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_scope_default_deny_and_overlapping_active_authorization_are_enforced(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(
        database_engine,
        "constraints",
        classification_clearance="S1",
    )
    factory = create_session_factory(database_engine)
    now = datetime(2026, 8, 6, 5, 0, tzinfo=UTC)
    role_id = synthetic_uuid("role:constraints")
    async with factory.begin() as session:
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    ConversationRow(
                        id=synthetic_uuid("conversation:clearance-bypass"),
                        tenant_id=tenant.tenant_id,
                        owner_user_id=tenant.user_id,
                        title="Invalid S4 conversation using S1 scope",
                        status="active",
                        source_channel="web",
                        classification="S4",
                        permission_scope_id=tenant.scope_id,
                        row_version=0,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.flush()
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    PermissionScopeRow(
                        id=synthetic_uuid("scope:empty"),
                        tenant_id=tenant.tenant_id,
                        name="Invalid implicit public scope",
                        classification_clearance="S1",
                        project_ids_json=[],
                        scenario_ids_json=[],
                        source_ids_json=[],
                        document_ids_json=[],
                        valid_from=now,
                    )
                )
                await session.flush()
        session.add(
            RoleRow(
                id=role_id,
                tenant_id=tenant.tenant_id,
                code="reviewer",
                name="Synthetic Reviewer",
            )
        )
        session.add(
            UserRoleRow(
                id=synthetic_uuid("user-role:first"),
                tenant_id=tenant.tenant_id,
                user_id=tenant.user_id,
                role_id=role_id,
                permission_scope_id=tenant.scope_id,
                valid_from=now,
                valid_to=now + timedelta(days=2),
            )
        )
        await session.flush()
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    UserRoleRow(
                        id=synthetic_uuid("user-role:overlap"),
                        tenant_id=tenant.tenant_id,
                        user_id=tenant.user_id,
                        role_id=role_id,
                        permission_scope_id=tenant.scope_id,
                        valid_from=now + timedelta(days=1),
                        valid_to=now + timedelta(days=3),
                    )
                )
                await session.flush()


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_reverse_classification_updates_cannot_break_existing_resources(
    database_engine: AsyncEngine,
) -> None:
    tenant = await seed_tenant(
        database_engine,
        "reverse-clearance",
        classification_clearance="S4",
    )
    factory = create_session_factory(database_engine)
    now = datetime(2026, 8, 6, 5, 30, tzinfo=UTC)
    conversation_id = synthetic_uuid("conversation:reverse-clearance")
    async with factory.begin() as session:
        session.add(
            ConversationRow(
                id=conversation_id,
                tenant_id=tenant.tenant_id,
                owner_user_id=tenant.user_id,
                title="Synthetic S4 conversation",
                status="active",
                source_channel="web",
                classification="S4",
                permission_scope_id=tenant.scope_id,
                row_version=0,
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
        session.add(
            ConversationMessageRow(
                id=synthetic_uuid("message:reverse-clearance"),
                tenant_id=tenant.tenant_id,
                conversation_id=conversation_id,
                role="user",
                message_type="user_text",
                content_json={"kind": "user_text", "text": "Synthetic S4 message"},
                status="accepted",
                classification="S4",
                permission_scope_id=tenant.scope_id,
                correlation_id="correlation:reverse-clearance",
                created_at=now,
            )
        )
        await session.flush()

        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                await session.execute(
                    update(PermissionScopeRow)
                    .where(PermissionScopeRow.id == tenant.scope_id)
                    .values(classification_clearance="S1")
                )

        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                await session.execute(
                    update(ConversationRow)
                    .where(ConversationRow.id == conversation_id)
                    .values(classification="S1")
                )

        stored_scope = await session.scalar(
            select(PermissionScopeRow).where(PermissionScopeRow.id == tenant.scope_id)
        )
        stored_conversation = await session.scalar(
            select(ConversationRow).where(ConversationRow.id == conversation_id)
        )
        assert stored_scope is not None
        assert stored_scope.classification_clearance == "S4"
        assert stored_conversation is not None
        assert stored_conversation.classification == "S4"


def _schema_details(sync_connection: Connection) -> dict[str, dict[str, str]]:
    inspector = inspect(sync_connection)
    output: dict[str, dict[str, str]] = {}
    for table in EXPECTED_TABLES:
        output[table] = {
            column["name"]: column["type"].__class__.__name__.upper()
            for column in inspector.get_columns(table, schema=SCHEMA_NAME)
        }
        indexes = inspector.get_indexes(table, schema=SCHEMA_NAME)
        indexed_columns = {
            column
            for item in indexes
            if (columns := item.get("column_names"))
            for column in columns
            if column is not None
        }
        for foreign_key in inspector.get_foreign_keys(table, schema=SCHEMA_NAME):
            for column in foreign_key["constrained_columns"]:
                assert column == "tenant_id" or column in indexed_columns
            assert foreign_key["options"].get("ondelete") == "RESTRICT"
    return output


def test_database_settings_are_explicit_and_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DB_URL", raising=False)
    with pytest.raises(DatabaseConfigurationError, match="DB_URL is required"):
        DatabaseSettings.from_environment()
    settings = DatabaseSettings(url="postgresql+psycopg://user:secret@127.0.0.1:5432/synthetic")
    assert "secret" not in repr(settings)
    assert "[REDACTED]" in repr(settings)


def test_known_older_revision_is_upgrade_required_and_unknown_revision_is_incompatible() -> None:
    supported = ("0001_m0_postgresql_baseline", "0002_synthetic_future")
    older = classify_migration_revision(
        "0001_m0_postgresql_baseline",
        supported_revisions=supported,
    )
    current = classify_migration_revision(
        "0002_synthetic_future",
        supported_revisions=supported,
    )
    unknown = classify_migration_revision(
        "unknown_or_future_revision",
        supported_revisions=supported,
    )
    assert older.state is MigrationState.UPGRADE_REQUIRED
    assert older.database_revision == "0001_m0_postgresql_baseline"
    assert older.supported_revision == "0002_synthetic_future"
    assert current.state is MigrationState.CURRENT
    assert unknown.state is MigrationState.INCOMPATIBLE


def test_default_fake_profile_does_not_create_database_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []

    def forbidden_engine(*args: object, **kwargs: object) -> None:
        calls.append((args, kwargs))
        raise AssertionError("default profile attempted a database connection")

    module = importlib.import_module("sqlalchemy.ext.asyncio")
    monkeypatch.setattr(module, "create_async_engine", forbidden_engine)
    app = create_app(settings=Settings())
    assert app is not None
    assert calls == []


def test_initial_migration_never_drops_the_shared_extension() -> None:
    migration = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "versions"
        / "0001_m0_postgresql_baseline.py"
    ).read_text(encoding="utf-8")
    assert "CREATE EXTENSION IF NOT EXISTS btree_gist" in migration
    assert "DROP EXTENSION" not in migration

"""M0 PostgreSQL tenant and repository baseline

Revision ID: 0001_m0_postgresql_baseline
Revises:
Create Date: 2026-08-06 15:54:24.961040
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_m0_postgresql_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    runtime_role = _runtime_role()
    op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS btree_gist"))
    op.execute(sa.text("CREATE SCHEMA imaging_business"))
    op.create_table(
        "tenants",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_key", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active','disabled')", name=op.f("ck_tenants_status_allowed")
        ),
        sa.CheckConstraint("row_version >= 0", name=op.f("ck_tenants_row_version_nonnegative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenants")),
        sa.UniqueConstraint("tenant_key", name=op.f("uq_tenants_tenant_key")),
        schema="imaging_business",
    )
    op.create_table(
        "jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("job_type", sa.String(length=120), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="queued", nullable=False),
        sa.Column("priority", sa.Integer(), server_default="0", nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("lease_owner", sa.String(length=120), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_token", sa.UUID(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("error_code", sa.String(length=120), nullable=True),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status <> 'running' OR "
            "(lease_owner IS NOT NULL AND lease_until IS NOT NULL AND lease_token IS NOT NULL)",
            name=op.f("ck_jobs_running_has_lease"),
        ),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','dead','cancelled')",
            name=op.f("ck_jobs_status_allowed"),
        ),
        sa.CheckConstraint(
            "attempt >= 0 AND attempt <= max_attempts", name=op.f("ck_jobs_attempt_range")
        ),
        sa.CheckConstraint("max_attempts > 0", name=op.f("ck_jobs_max_attempts_positive")),
        sa.CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_jobs_request_fingerprint_sha256"),
        ),
        sa.CheckConstraint("row_version >= 0", name=op.f("ck_jobs_row_version_nonnegative")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["imaging_business.tenants.id"],
            name=op.f("fk_jobs_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        sa.UniqueConstraint("idempotency_key", name="uq_jobs_idempotency_key"),
        schema="imaging_business",
    )
    op.create_index(
        "ix_jobs_claim",
        "jobs",
        ["tenant_id", "status", "available_at", sa.literal_column("priority DESC"), "created_at"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_jobs_lease_until", "jobs", ["lease_until"], unique=False, schema="imaging_business"
    )
    op.create_index(
        "ix_jobs_tenant_id", "jobs", ["tenant_id"], unique=False, schema="imaging_business"
    )
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("aggregate_type", sa.String(length=120), nullable=False),
        sa.Column("aggregate_id", sa.UUID(), nullable=False),
        sa.Column("event_type", sa.String(length=160), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(payload_json) = 'object'", name=op.f("ck_outbox_events_payload_object")
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_outbox_events_attempts_nonnegative")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["imaging_business.tenants.id"],
            name=op.f("fk_outbox_events_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_events")),
        schema="imaging_business",
    )
    op.create_index(
        "ix_outbox_events_tenant_id",
        "outbox_events",
        ["tenant_id"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_outbox_events_unpublished",
        "outbox_events",
        ["created_at"],
        unique=False,
        schema="imaging_business",
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.create_table(
        "permission_scopes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("classification_clearance", sa.String(length=2), nullable=False),
        sa.Column(
            "project_ids_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "scenario_ids_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "source_ids_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "document_ids_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "classification_clearance IN ('S1','S2','S3','S4')",
            name=op.f("ck_permission_scopes_classification_clearance_allowed"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(document_ids_json) = 'array'",
            name=op.f("ck_permission_scopes_documents_array"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(project_ids_json) = 'array'",
            name=op.f("ck_permission_scopes_projects_array"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(scenario_ids_json) = 'array'",
            name=op.f("ck_permission_scopes_scenarios_array"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(source_ids_json) = 'array'",
            name=op.f("ck_permission_scopes_sources_array"),
        ),
        sa.CheckConstraint(
            "NOT jsonb_path_exists(project_ids_json, '$[*] ? (@.type() != \"string\")') AND "
            "NOT jsonb_path_exists(scenario_ids_json, '$[*] ? (@.type() != \"string\")') AND "
            "NOT jsonb_path_exists(source_ids_json, '$[*] ? (@.type() != \"string\")') AND "
            "NOT jsonb_path_exists(document_ids_json, '$[*] ? (@.type() != \"string\")') AND "
            "jsonb_array_length(project_ids_json) <= 500 AND "
            "jsonb_array_length(scenario_ids_json) <= 500 AND "
            "jsonb_array_length(source_ids_json) <= 500 AND "
            "jsonb_array_length(document_ids_json) <= 500",
            name=op.f("ck_permission_scopes_controlled_identifier_arrays"),
        ),
        sa.CheckConstraint(
            "status IN ('active','disabled')", name=op.f("ck_permission_scopes_status_allowed")
        ),
        sa.CheckConstraint(
            "jsonb_array_length(project_ids_json) > 0 OR "
            "jsonb_array_length(scenario_ids_json) > 0 OR "
            "jsonb_array_length(source_ids_json) > 0 OR "
            "jsonb_array_length(document_ids_json) > 0",
            name=op.f("ck_permission_scopes_not_implicit_public"),
        ),
        sa.CheckConstraint(
            "row_version >= 0", name=op.f("ck_permission_scopes_row_version_nonnegative")
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from",
            name=op.f("ck_permission_scopes_valid_range"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["imaging_business.tenants.id"],
            name=op.f("fk_permission_scopes_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_permission_scopes")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_permission_scopes_tenant_id_id"),
        schema="imaging_business",
    )
    op.create_index(
        "ix_permission_scopes_tenant_id",
        "permission_scopes",
        ["tenant_id"],
        unique=False,
        schema="imaging_business",
    )
    op.execute(
        sa.text(
            """
            CREATE FUNCTION imaging_business.enforce_resource_scope_clearance()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, imaging_business
            AS $function$
            DECLARE
                scope_clearance text;
                parent_classification text;
            BEGIN
                SELECT classification_clearance
                  INTO scope_clearance
                  FROM imaging_business.permission_scopes
                 WHERE tenant_id = NEW.tenant_id
                   AND id = NEW.permission_scope_id
                   AND status = 'active'
                   AND valid_from <= CURRENT_TIMESTAMP
                   AND (valid_to IS NULL OR valid_to > CURRENT_TIMESTAMP)
                   FOR SHARE;

                IF scope_clearance IS NULL
                   OR (CASE scope_clearance
                          WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                          WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 0
                       END)
                      < (CASE NEW.classification
                          WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                          WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 5
                         END) THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23514',
                        MESSAGE = 'resource classification exceeds permission scope clearance',
                        CONSTRAINT = 'scope_clearance_enforced';
                END IF;

                IF TG_TABLE_NAME = 'conversation_messages' THEN
                    SELECT classification
                      INTO parent_classification
                      FROM imaging_business.conversations
                     WHERE tenant_id = NEW.tenant_id
                       AND id = NEW.conversation_id
                     FOR SHARE;
                    IF parent_classification IS NULL
                       OR (CASE parent_classification
                              WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                              WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 0
                           END)
                          < (CASE NEW.classification
                              WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                              WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 5
                             END) THEN
                        RAISE EXCEPTION USING
                            ERRCODE = '23514',
                            MESSAGE = 'message classification exceeds conversation classification',
                            CONSTRAINT = 'conversation_classification_enforced';
                    END IF;
                END IF;

                IF TG_TABLE_NAME = 'conversations' AND TG_OP = 'UPDATE'
                   AND NEW.classification IS DISTINCT FROM OLD.classification
                   AND EXISTS (
                       SELECT 1
                         FROM imaging_business.conversation_messages AS message
                        WHERE message.tenant_id = NEW.tenant_id
                          AND message.conversation_id = NEW.id
                          AND (CASE message.classification
                                  WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                  WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 5
                               END)
                              > (CASE NEW.classification
                                  WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                  WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 0
                                 END)
                   ) THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23514',
                        MESSAGE = 'conversation classification is below an existing message',
                        CONSTRAINT = 'conversation_message_classification_enforced';
                END IF;
                RETURN NEW;
            END;
            $function$
            """
        )
    )
    op.create_table(
        "roles",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('active','disabled')", name=op.f("ck_roles_status_allowed")),
        sa.CheckConstraint("row_version >= 0", name=op.f("ck_roles_row_version_nonnegative")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["imaging_business.tenants.id"],
            name=op.f("fk_roles_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_roles")),
        sa.UniqueConstraint("tenant_id", "code", name="uq_roles_tenant_id_code"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_roles_tenant_id_id"),
        schema="imaging_business",
    )
    op.create_index(
        "ix_roles_tenant_id", "roles", ["tenant_id"], unique=False, schema="imaging_business"
    )
    op.create_table(
        "users",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("user_key", sa.String(length=120), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('active','disabled')", name=op.f("ck_users_status_allowed")),
        sa.CheckConstraint("row_version >= 0", name=op.f("ck_users_row_version_nonnegative")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["imaging_business.tenants.id"],
            name=op.f("fk_users_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_users_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "user_key", name="uq_users_tenant_id_user_key"),
        schema="imaging_business",
    )
    op.create_index(
        "ix_users_tenant_id", "users", ["tenant_id"], unique=False, schema="imaging_business"
    )
    op.create_table(
        "conversations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("owner_user_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("source_channel", sa.String(length=20), nullable=False),
        sa.Column("classification", sa.String(length=2), nullable=False),
        sa.Column("permission_scope_id", sa.UUID(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'active' AND archived_at IS NULL) OR "
            "(status = 'archived' AND archived_at IS NOT NULL)",
            name=op.f("ck_conversations_archive_state"),
        ),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')",
            name=op.f("ck_conversations_classification_allowed"),
        ),
        sa.CheckConstraint(
            "source_channel IN ('web','feishu','cli','mcp')",
            name=op.f("ck_conversations_channel_allowed"),
        ),
        sa.CheckConstraint(
            "status IN ('active','archived')", name=op.f("ck_conversations_status_allowed")
        ),
        sa.CheckConstraint(
            "archived_at IS NULL OR archived_at >= created_at",
            name=op.f("ck_conversations_archive_time"),
        ),
        sa.CheckConstraint(
            "last_message_at IS NULL OR last_message_at >= created_at",
            name=op.f("ck_conversations_last_message_time"),
        ),
        sa.CheckConstraint(
            "row_version >= 0", name=op.f("ck_conversations_row_version_nonnegative")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "owner_user_id"],
            ["imaging_business.users.tenant_id", "imaging_business.users.id"],
            name="fk_conversations_tenant_owner",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                "imaging_business.permission_scopes.tenant_id",
                "imaging_business.permission_scopes.id",
            ],
            name="fk_conversations_tenant_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id_id"),
        schema="imaging_business",
    )
    op.create_index(
        "ix_conversations_owner_user_id",
        "conversations",
        ["owner_user_id"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_conversations_permission_scope_id",
        "conversations",
        ["permission_scope_id"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_conversations_tenant_id",
        "conversations",
        ["tenant_id"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_conversations_tenant_updated",
        "conversations",
        ["tenant_id", sa.literal_column("updated_at DESC"), sa.literal_column("id ASC")],
        unique=False,
        schema="imaging_business",
    )
    op.execute(
        sa.text(
            "CREATE TRIGGER trg_conversations_scope_clearance "
            "BEFORE INSERT OR UPDATE OF tenant_id, permission_scope_id, classification "
            "ON imaging_business.conversations FOR EACH ROW "
            "EXECUTE FUNCTION imaging_business.enforce_resource_scope_clearance()"
        )
    )
    op.create_table(
        "user_roles",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("role_id", sa.UUID(), nullable=False),
        sa.Column("permission_scope_id", sa.UUID(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        postgresql.ExcludeConstraint(
            (sa.column("tenant_id"), "="),
            (sa.column("user_id"), "="),
            (sa.column("role_id"), "="),
            (sa.column("permission_scope_id"), "="),
            (sa.text("tstzrange(valid_from, valid_to, '[)')"), "&&"),
            where=sa.text("status = 'active'"),
            using="gist",
            name="ex_user_roles_no_active_overlap",
        ),
        sa.CheckConstraint(
            "status IN ('active','revoked')", name=op.f("ck_user_roles_status_allowed")
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from", name=op.f("ck_user_roles_valid_range")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                "imaging_business.permission_scopes.tenant_id",
                "imaging_business.permission_scopes.id",
            ],
            name="fk_user_roles_tenant_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "role_id"],
            ["imaging_business.roles.tenant_id", "imaging_business.roles.id"],
            name="fk_user_roles_tenant_role",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["imaging_business.users.tenant_id", "imaging_business.users.id"],
            name="fk_user_roles_tenant_user",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_roles")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_user_roles_tenant_id_id"),
        schema="imaging_business",
    )
    op.create_index(
        "ix_user_roles_permission_scope_id",
        "user_roles",
        ["permission_scope_id"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_user_roles_role_id", "user_roles", ["role_id"], unique=False, schema="imaging_business"
    )
    op.create_index(
        "ix_user_roles_tenant_id",
        "user_roles",
        ["tenant_id"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_user_roles_user_id", "user_roles", ["user_id"], unique=False, schema="imaging_business"
    )
    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=False),
        sa.Column("message_type", sa.String(length=40), nullable=False),
        sa.Column("content_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("classification", sa.String(length=2), nullable=False),
        sa.Column("permission_scope_id", sa.UUID(), nullable=False),
        sa.Column("correlation_id", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(role = 'user' AND message_type = 'user_text' AND "
            "content_json->>'kind' = 'user_text') OR "
            "(role = 'assistant' AND message_type = 'assistant_answer' AND "
            "content_json->>'kind' = 'assistant_answer') OR "
            "(role = 'business_event' AND message_type = 'business_event' AND "
            "content_json->>'kind' = 'business_event')",
            name=op.f("ck_conversation_messages_role_content_match"),
        ),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')",
            name=op.f("ck_conversation_messages_classification_allowed"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(content_json) = 'object'",
            name=op.f("ck_conversation_messages_content_object"),
        ),
        sa.CheckConstraint(
            "message_type IN ('user_text','assistant_answer','business_event')",
            name=op.f("ck_conversation_messages_message_type_allowed"),
        ),
        sa.CheckConstraint(
            "role IN ('user','assistant','business_event')",
            name=op.f("ck_conversation_messages_role_allowed"),
        ),
        sa.CheckConstraint(
            "status IN ('accepted','failed','redacted')",
            name=op.f("ck_conversation_messages_status_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["imaging_business.conversations.tenant_id", "imaging_business.conversations.id"],
            name="fk_conversation_messages_tenant_conversation",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                "imaging_business.permission_scopes.tenant_id",
                "imaging_business.permission_scopes.id",
            ],
            name="fk_conversation_messages_tenant_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_messages")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_conversation_messages_tenant_id_id"),
        schema="imaging_business",
    )
    op.create_index(
        "ix_conversation_messages_conversation_id",
        "conversation_messages",
        ["conversation_id"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_conversation_messages_page",
        "conversation_messages",
        ["tenant_id", "conversation_id", "created_at", "id"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_conversation_messages_permission_scope_id",
        "conversation_messages",
        ["permission_scope_id"],
        unique=False,
        schema="imaging_business",
    )
    op.create_index(
        "ix_conversation_messages_tenant_id",
        "conversation_messages",
        ["tenant_id"],
        unique=False,
        schema="imaging_business",
    )
    op.execute(
        sa.text(
            "CREATE TRIGGER trg_conversation_messages_scope_clearance "
            "BEFORE INSERT OR UPDATE OF tenant_id, conversation_id, permission_scope_id, "
            "classification ON imaging_business.conversation_messages FOR EACH ROW "
            "EXECUTE FUNCTION imaging_business.enforce_resource_scope_clearance()"
        )
    )
    op.execute(
        sa.text(
            """
            CREATE FUNCTION imaging_business.enforce_scope_clearance_reduction()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = pg_catalog, imaging_business
            AS $function$
            BEGIN
                IF NEW.classification_clearance IS DISTINCT FROM OLD.classification_clearance
                   AND (
                       EXISTS (
                           SELECT 1
                             FROM imaging_business.conversations AS conversation
                            WHERE conversation.tenant_id = NEW.tenant_id
                              AND conversation.permission_scope_id = NEW.id
                              AND (CASE conversation.classification
                                      WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                      WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 5
                                   END)
                                  > (CASE NEW.classification_clearance
                                      WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                      WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 0
                                     END)
                       )
                       OR EXISTS (
                           SELECT 1
                             FROM imaging_business.conversation_messages AS message
                            WHERE message.tenant_id = NEW.tenant_id
                              AND message.permission_scope_id = NEW.id
                              AND (CASE message.classification
                                      WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                      WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 5
                                   END)
                                  > (CASE NEW.classification_clearance
                                      WHEN 'S1' THEN 1 WHEN 'S2' THEN 2
                                      WHEN 'S3' THEN 3 WHEN 'S4' THEN 4 ELSE 0
                                     END)
                       )
                   ) THEN
                    RAISE EXCEPTION USING
                        ERRCODE = '23514',
                        MESSAGE = 'permission scope clearance is below an existing resource',
                        CONSTRAINT = 'scope_clearance_reduction_enforced';
                END IF;
                RETURN NEW;
            END;
            $function$
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE TRIGGER trg_permission_scopes_clearance_reduction "
            "BEFORE UPDATE OF classification_clearance "
            "ON imaging_business.permission_scopes FOR EACH ROW "
            "EXECUTE FUNCTION imaging_business.enforce_scope_clearance_reduction()"
        )
    )
    op.execute(sa.text(f'GRANT USAGE ON SCHEMA imaging_business TO "{runtime_role}"'))
    op.execute(
        sa.text(
            "REVOKE ALL ON FUNCTION "
            "imaging_business.enforce_resource_scope_clearance() FROM PUBLIC"
        )
    )
    op.execute(
        sa.text(
            "GRANT EXECUTE ON FUNCTION "
            f'imaging_business.enforce_resource_scope_clearance() TO "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            "REVOKE ALL ON FUNCTION "
            "imaging_business.enforce_scope_clearance_reduction() FROM PUBLIC"
        )
    )
    op.execute(
        sa.text(
            "GRANT EXECUTE ON FUNCTION "
            f'imaging_business.enforce_scope_clearance_reduction() TO "{runtime_role}"'
        )
    )
    op.execute(sa.text(f'GRANT SELECT ON public.alembic_version TO "{runtime_role}"'))
    op.execute(
        sa.text(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "
            f'imaging_business TO "{runtime_role}"'
        )
    )


def downgrade() -> None:
    runtime_role = _runtime_role()
    op.execute(sa.text(f'REVOKE SELECT ON public.alembic_version FROM "{runtime_role}"'))
    op.execute(
        sa.text(
            f'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA imaging_business FROM "{runtime_role}"'
        )
    )
    op.execute(sa.text(f'REVOKE USAGE ON SCHEMA imaging_business FROM "{runtime_role}"'))
    op.drop_index(
        "ix_conversation_messages_tenant_id",
        table_name="conversation_messages",
        schema="imaging_business",
    )
    op.drop_index(
        "ix_conversation_messages_permission_scope_id",
        table_name="conversation_messages",
        schema="imaging_business",
    )
    op.drop_index(
        "ix_conversation_messages_page",
        table_name="conversation_messages",
        schema="imaging_business",
    )
    op.drop_index(
        "ix_conversation_messages_conversation_id",
        table_name="conversation_messages",
        schema="imaging_business",
    )
    op.drop_table("conversation_messages", schema="imaging_business")
    op.drop_index("ix_user_roles_user_id", table_name="user_roles", schema="imaging_business")
    op.drop_index("ix_user_roles_tenant_id", table_name="user_roles", schema="imaging_business")
    op.drop_index("ix_user_roles_role_id", table_name="user_roles", schema="imaging_business")
    op.drop_index(
        "ix_user_roles_permission_scope_id", table_name="user_roles", schema="imaging_business"
    )
    op.drop_table("user_roles", schema="imaging_business")
    op.drop_index(
        "ix_conversations_tenant_updated", table_name="conversations", schema="imaging_business"
    )
    op.drop_index(
        "ix_conversations_tenant_id", table_name="conversations", schema="imaging_business"
    )
    op.drop_index(
        "ix_conversations_permission_scope_id",
        table_name="conversations",
        schema="imaging_business",
    )
    op.drop_index(
        "ix_conversations_owner_user_id", table_name="conversations", schema="imaging_business"
    )
    op.drop_table("conversations", schema="imaging_business")
    op.execute(
        sa.text(
            "DROP TRIGGER IF EXISTS trg_permission_scopes_clearance_reduction "
            "ON imaging_business.permission_scopes"
        )
    )
    op.execute(
        sa.text(
            "DROP FUNCTION IF EXISTS imaging_business.enforce_scope_clearance_reduction()"
        )
    )
    op.execute(
        sa.text("DROP FUNCTION IF EXISTS imaging_business.enforce_resource_scope_clearance()")
    )
    op.drop_index("ix_users_tenant_id", table_name="users", schema="imaging_business")
    op.drop_table("users", schema="imaging_business")
    op.drop_index("ix_roles_tenant_id", table_name="roles", schema="imaging_business")
    op.drop_table("roles", schema="imaging_business")
    op.drop_index(
        "ix_permission_scopes_tenant_id", table_name="permission_scopes", schema="imaging_business"
    )
    op.drop_table("permission_scopes", schema="imaging_business")
    op.drop_index(
        "ix_outbox_events_unpublished",
        table_name="outbox_events",
        schema="imaging_business",
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.drop_index(
        "ix_outbox_events_tenant_id", table_name="outbox_events", schema="imaging_business"
    )
    op.drop_table("outbox_events", schema="imaging_business")
    op.drop_index("ix_jobs_tenant_id", table_name="jobs", schema="imaging_business")
    op.drop_index("ix_jobs_lease_until", table_name="jobs", schema="imaging_business")
    op.drop_index("ix_jobs_claim", table_name="jobs", schema="imaging_business")
    op.drop_table("jobs", schema="imaging_business")
    op.drop_table("tenants", schema="imaging_business")
    op.execute(sa.text("DROP SCHEMA imaging_business"))


def _runtime_role() -> str:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("Alembic config is required")
    value = config.attributes.get("runtime_role")
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", value) is None:
        raise RuntimeError("validated runtime_role is required")
    return value

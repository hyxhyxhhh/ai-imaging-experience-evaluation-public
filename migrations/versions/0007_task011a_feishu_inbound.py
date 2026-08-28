"""Add the TASK-011A Feishu inbound identity and idempotency facts.

Revision ID: 0007_task011a_feishu_inbound
Revises: 0006_task005c_run_status_task
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "0007_task011a_feishu_inbound"
down_revision: str | None = "0006_task005c_run_status_task"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "imaging_business"
_ROLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def upgrade() -> None:
    op.create_table(
        "feishu_app_bindings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("app_id", sa.String(length=128), nullable=False),
        sa.Column("tenant_key", sa.String(length=128), nullable=False),
        sa.Column("bot_open_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active','disabled')",
            name=op.f("ck_feishu_app_bindings_status_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            [f"{SCHEMA}.tenants.id"],
            name=op.f("fk_feishu_app_bindings_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feishu_app_bindings")),
        sa.UniqueConstraint("app_id", name="uq_feishu_app_bindings_app_id"),
        sa.UniqueConstraint(
            "tenant_id", "app_id", name="uq_feishu_app_bindings_tenant_app"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_app_bindings_tenant_id",
        "feishu_app_bindings",
        ["tenant_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "feishu_identity_bindings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("app_id", sa.String(length=128), nullable=False),
        sa.Column("open_id", sa.String(length=128), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("permission_scope_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("classification", sa.String(length=2), server_default="S1", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "classification = 'S1'",
            name=op.f("ck_feishu_identity_bindings_classification_public_only"),
        ),
        sa.CheckConstraint(
            "status IN ('active','disabled')",
            name=op.f("ck_feishu_identity_bindings_status_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "app_id"],
            [f"{SCHEMA}.feishu_app_bindings.tenant_id", f"{SCHEMA}.feishu_app_bindings.app_id"],
            name="fk_feishu_identity_tenant_app",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [f"{SCHEMA}.permission_scopes.tenant_id", f"{SCHEMA}.permission_scopes.id"],
            name="fk_feishu_identity_tenant_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            [f"{SCHEMA}.users.tenant_id", f"{SCHEMA}.users.id"],
            name="fk_feishu_identity_tenant_user",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feishu_identity_bindings")),
        sa.UniqueConstraint("app_id", "open_id", name="uq_feishu_identity_app_open"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_identity_tenant_scope",
        "feishu_identity_bindings",
        ["tenant_id", "permission_scope_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_identity_tenant_user",
        "feishu_identity_bindings",
        ["tenant_id", "user_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "feishu_chat_bindings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("app_id", sa.String(length=128), nullable=False),
        sa.Column("chat_id", sa.String(length=128), nullable=False),
        sa.Column("chat_type", sa.String(length=20), server_default="group", nullable=False),
        sa.Column("internal", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "chat_type = 'group'",
            name=op.f("ck_feishu_chat_bindings_group_only"),
        ),
        sa.CheckConstraint(
            "status IN ('active','disabled')",
            name=op.f("ck_feishu_chat_bindings_status_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "app_id"],
            [f"{SCHEMA}.feishu_app_bindings.tenant_id", f"{SCHEMA}.feishu_app_bindings.app_id"],
            name="fk_feishu_chat_tenant_app",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feishu_chat_bindings")),
        sa.UniqueConstraint("app_id", "chat_id", name="uq_feishu_chat_app_chat"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_chat_tenant_id",
        "feishu_chat_bindings",
        ["tenant_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "feishu_ingress_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("message_id", sa.String(length=128)),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True)),
        sa.Column("app_id", sa.String(length=128), nullable=False),
        sa.Column("tenant_key", sa.String(length=128), nullable=False),
        sa.Column("sender_open_id", sa.String(length=128)),
        sa.Column("sender_type", sa.String(length=20)),
        sa.Column("chat_id", sa.String(length=128)),
        sa.Column("chat_type", sa.String(length=20)),
        sa.Column("schema_version", sa.String(length=20)),
        sa.Column("event_type", sa.String(length=80)),
        sa.Column("message_type", sa.String(length=40)),
        sa.Column("content_sha256", sa.String(length=64)),
        sa.Column("event_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("message_fingerprint", sa.String(length=64)),
        sa.Column(
            "status", sa.String(length=30), server_default="received", nullable=False
        ),
        sa.Column("decision_code", sa.String(length=80)),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True)),
        sa.Column("command_id", postgresql.UUID(as_uuid=True)),
        sa.Column("audit_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('received','ignored','rejected','command_submitted')",
            name=op.f("ck_feishu_ingress_events_status_allowed"),
        ),
        sa.CheckConstraint(
            "decision_code IS NULL OR decision_code IN ("
            "'accepted','event_replayed','message_replayed','unknown_app','cross_tenant',"
            "'unknown_identity','bot_sender','app_sender','group_not_mentioned',"
            "'group_not_authorized','invalid_event','unsupported_schema',"
            "'unsupported_event_type','unsupported_message_type','empty_message',"
            "'idempotency_conflict')",
            name=op.f("ck_feishu_ingress_events_decision_allowed"),
        ),
        sa.CheckConstraint(
            "event_fingerprint ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_feishu_ingress_events_event_hash_valid"),
        ),
        sa.CheckConstraint(
            "message_fingerprint IS NULL OR message_fingerprint ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_feishu_ingress_events_message_hash_valid"),
        ),
        sa.CheckConstraint(
            "content_sha256 IS NULL OR content_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_feishu_ingress_events_content_hash_valid"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(audit_json) = 'object'",
            name=op.f("ck_feishu_ingress_events_audit_object"),
        ),
        sa.CheckConstraint(
            "(status = 'received' AND decision_code IS NULL AND processed_at IS NULL "
            "AND conversation_id IS NULL AND command_id IS NULL) OR "
            "(status IN ('ignored','rejected') AND decision_code IS NOT NULL "
            "AND processed_at IS NOT NULL AND conversation_id IS NULL AND command_id IS NULL) OR "
            "(status = 'command_submitted' AND decision_code = 'accepted' "
            "AND processed_at IS NOT NULL AND tenant_id IS NOT NULL "
            "AND conversation_id IS NOT NULL AND command_id IS NOT NULL)",
            name=op.f("ck_feishu_ingress_events_state_binding_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "command_id"],
            [f"{SCHEMA}.jobs.tenant_id", f"{SCHEMA}.jobs.id"],
            name="fk_feishu_ingress_tenant_command",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
            name="fk_feishu_ingress_tenant_conversation",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            [f"{SCHEMA}.tenants.id"],
            name=op.f("fk_feishu_ingress_events_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feishu_ingress_events")),
        sa.UniqueConstraint("event_id", name="uq_feishu_ingress_event_id"),
        sa.UniqueConstraint("message_id", name="uq_feishu_ingress_message_id"),
        sa.UniqueConstraint("trace_id", name="uq_feishu_ingress_trace_id"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_ingress_app_chat",
        "feishu_ingress_events",
        ["app_id", "chat_id", "received_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_ingress_tenant_received",
        "feishu_ingress_events",
        ["tenant_id", "received_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_ingress_tenant_conversation",
        "feishu_ingress_events",
        ["tenant_id", "conversation_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_ingress_tenant_command",
        "feishu_ingress_events",
        ["tenant_id", "command_id"],
        schema=SCHEMA,
    )
    runtime_role = _runtime_role()
    for table in (
        "feishu_app_bindings",
        "feishu_identity_bindings",
        "feishu_chat_bindings",
    ):
        op.execute(
            sa.text(f'GRANT SELECT ON {SCHEMA}."{table}" TO "{runtime_role}"')
        )
    op.execute(
        sa.text(
            f'GRANT SELECT, INSERT, UPDATE ON {SCHEMA}."feishu_ingress_events" '
            f'TO "{runtime_role}"'
        )
    )


def downgrade() -> None:
    runtime_role = _runtime_role()
    for table in (
        "feishu_ingress_events",
        "feishu_chat_bindings",
        "feishu_identity_bindings",
        "feishu_app_bindings",
    ):
        op.execute(
            sa.text(f'REVOKE ALL PRIVILEGES ON {SCHEMA}."{table}" FROM "{runtime_role}"')
        )
    op.drop_index(
        "ix_feishu_ingress_tenant_command",
        table_name="feishu_ingress_events",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_feishu_ingress_tenant_conversation",
        table_name="feishu_ingress_events",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_feishu_ingress_tenant_received",
        table_name="feishu_ingress_events",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_feishu_ingress_app_chat",
        table_name="feishu_ingress_events",
        schema=SCHEMA,
    )
    op.drop_table("feishu_ingress_events", schema=SCHEMA)
    op.drop_index(
        "ix_feishu_chat_tenant_id",
        table_name="feishu_chat_bindings",
        schema=SCHEMA,
    )
    op.drop_table("feishu_chat_bindings", schema=SCHEMA)
    op.drop_index(
        "ix_feishu_identity_tenant_scope",
        table_name="feishu_identity_bindings",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_feishu_identity_tenant_user",
        table_name="feishu_identity_bindings",
        schema=SCHEMA,
    )
    op.drop_table("feishu_identity_bindings", schema=SCHEMA)
    op.drop_index(
        "ix_feishu_app_bindings_tenant_id",
        table_name="feishu_app_bindings",
        schema=SCHEMA,
    )
    op.drop_table("feishu_app_bindings", schema=SCHEMA)


def _runtime_role() -> str:
    value = context.config.attributes.get("runtime_role")
    if not isinstance(value, str) or not _ROLE_PATTERN.fullmatch(value):
        raise RuntimeError("validated runtime_role is required")
    return value

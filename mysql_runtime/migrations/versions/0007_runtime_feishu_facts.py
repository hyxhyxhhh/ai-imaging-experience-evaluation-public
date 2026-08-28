# ruff: noqa: E501
"""Formal MySQL equivalents of the deployed TASK-011A Feishu facts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0007_runtime_feishu_facts"
down_revision: str | Sequence[str] | None = "0006_runtime_dify_turns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}
U = mysql.BINARY(16)
DT = mysql.DATETIME(fsp=6)


def upgrade() -> None:
    op.create_table(
        "imaging_ai_feishu_app_bindings",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("app_id", sa.String(128), nullable=False),
        sa.Column("tenant_key", sa.String(128), nullable=False),
        sa.Column("bot_open_id", sa.String(128), nullable=False),
        sa.Column("audience_mode", sa.String(30), nullable=False, server_default="mapped_only"),
        sa.Column("public_user_id", U),
        sa.Column("public_permission_scope_id", U),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.Column("updated_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(["tenant_id"], ["imaging_ai_tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "public_user_id"],
            ["imaging_ai_users.tenant_id", "imaging_ai_users.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "public_permission_scope_id"],
            ["imaging_ai_scopes.tenant_id", "imaging_ai_scopes.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("app_id", name="uq_imaging_ai_feishu_app_id"),
        sa.UniqueConstraint("tenant_id", "app_id", name="uq_imaging_ai_feishu_tenant_app"),
        sa.CheckConstraint("status IN ('active','disabled')", name="feishu_app_status"),
        sa.CheckConstraint(
            "audience_mode IN ('mapped_only','tenant_s1_public')", name="feishu_app_audience"
        ),
        sa.CheckConstraint(
            "(audience_mode='mapped_only' AND public_user_id IS NULL AND public_permission_scope_id IS NULL) OR (audience_mode='tenant_s1_public' AND public_user_id IS NOT NULL AND public_permission_scope_id IS NOT NULL)",
            name="feishu_app_audience_binding",
        ),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_feishu_identity_bindings",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("app_id", sa.String(128), nullable=False),
        sa.Column("open_id", sa.String(128), nullable=False),
        sa.Column("user_id", U, nullable=False),
        sa.Column("permission_scope_id", U, nullable=False),
        sa.Column("classification", sa.String(2), nullable=False, server_default="S1"),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "app_id"],
            ["imaging_ai_feishu_app_bindings.tenant_id", "imaging_ai_feishu_app_bindings.app_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["imaging_ai_users.tenant_id", "imaging_ai_users.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_scopes.tenant_id", "imaging_ai_scopes.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("app_id", "open_id", name="uq_imaging_ai_feishu_identity"),
        sa.CheckConstraint("classification='S1'", name="feishu_identity_s1"),
        sa.CheckConstraint("status IN ('active','disabled')", name="feishu_identity_status"),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_feishu_chat_bindings",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("app_id", sa.String(128), nullable=False),
        sa.Column("chat_id", sa.String(128), nullable=False),
        sa.Column("chat_type", sa.String(20), nullable=False, server_default="group"),
        sa.Column("internal", mysql.BOOLEAN, nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "app_id"],
            ["imaging_ai_feishu_app_bindings.tenant_id", "imaging_ai_feishu_app_bindings.app_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("app_id", "chat_id", name="uq_imaging_ai_feishu_chat"),
        sa.CheckConstraint("chat_type='group'", name="feishu_chat_group"),
        sa.CheckConstraint("status IN ('active','disabled')", name="feishu_chat_status"),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_feishu_ingress",
        sa.Column("id", U, primary_key=True),
        sa.Column("event_id", sa.String(128), nullable=False),
        sa.Column("message_id", sa.String(128)),
        sa.Column("tenant_id", U),
        sa.Column("app_id", sa.String(128), nullable=False),
        sa.Column("tenant_key", sa.String(128), nullable=False),
        sa.Column("sender_open_id", sa.String(128)),
        sa.Column("chat_id", sa.String(128)),
        sa.Column("event_fingerprint", sa.String(64), nullable=False),
        sa.Column("message_fingerprint", sa.String(64)),
        sa.Column("status", sa.String(30), nullable=False, server_default="received"),
        sa.Column("decision_code", sa.String(80)),
        sa.Column("trace_id", sa.String(128), nullable=False),
        sa.Column("conversation_id", U),
        sa.Column("command_id", U),
        sa.Column("principal_source", sa.String(40)),
        sa.Column("audit_json", mysql.JSON, nullable=False),
        sa.Column("received_at", DT, nullable=False),
        sa.Column("processed_at", DT),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["imaging_ai_conversations.tenant_id", "imaging_ai_conversations.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "command_id"],
            ["imaging_ai_jobs.tenant_id", "imaging_ai_jobs.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("event_id", name="uq_imaging_ai_feishu_event"),
        sa.UniqueConstraint("message_id", name="uq_imaging_ai_feishu_message"),
        sa.UniqueConstraint("trace_id", name="uq_imaging_ai_feishu_trace"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_feishu_ingress_tenant_id_id"),
        sa.CheckConstraint(
            "status IN ('received','ignored','rejected','command_submitted')",
            name="feishu_ingress_status",
        ),
        sa.CheckConstraint("JSON_TYPE(audit_json)='OBJECT'", name="feishu_ingress_audit"),
        **OPTIONS,
    )
    for table in (
        "imaging_ai_feishu_app_bindings",
        "imaging_ai_feishu_identity_bindings",
        "imaging_ai_feishu_chat_bindings",
        "imaging_ai_feishu_ingress",
    ):
        for event in ("INSERT", "UPDATE", "DELETE"):
            op.execute(
                sa.text(
                    f"CREATE TRIGGER trg_{table}_{event.lower()}_gate BEFORE {event} ON {table} FOR EACH ROW BEGIN IF COALESCE(@imaging_ai_feishu_write,0)<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu facts require controlled procedure'; END IF; END"
                )
            )


def downgrade() -> None:
    for table in (
        "imaging_ai_feishu_ingress",
        "imaging_ai_feishu_chat_bindings",
        "imaging_ai_feishu_identity_bindings",
        "imaging_ai_feishu_app_bindings",
    ):
        for event in ("insert", "update", "delete"):
            op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{table}_{event}_gate"))
        op.drop_table(table)

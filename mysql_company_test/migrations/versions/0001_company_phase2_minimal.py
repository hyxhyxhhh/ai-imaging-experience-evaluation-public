"""Company shared-test minimum Phase 2 repository schema.

Revision ID: 0001_company_phase2_minimal
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0001_company_phase2_minimal"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
_TABLE_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}


def _timestamp(name: str) -> sa.Column[object]:
    return sa.Column(
        name,
        mysql.DATETIME(fsp=6),
        server_default=sa.text("UTC_TIMESTAMP(6)"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "imaging_ai_phase2_tenants",
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("tenant_key", sa.String(80), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("status", sa.String(20), server_default="active", nullable=False),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            "status IN ('active', 'disabled')", name="imaging_ai_tenants_status_allowed"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_key", name="imaging_ai_tenants_key"),
        **_TABLE_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase2_users",
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("user_key", sa.String(120), nullable=False),
        sa.Column("display_name", sa.String(160), nullable=False),
        sa.Column("status", sa.String(20), server_default="active", nullable=False),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["imaging_ai_phase2_tenants.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "user_key", name="imaging_ai_users_tenant_key"),
        **_TABLE_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase2_jobs",
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("job_type", sa.String(120), nullable=False),
        sa.Column("payload_json", mysql.JSON(), nullable=False),
        sa.Column("status", sa.String(20), server_default="queued", nullable=False),
        sa.Column("priority", sa.Integer(), server_default="0", nullable=False),
        sa.Column("available_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("lease_owner", sa.String(120)),
        sa.Column("lease_until", mysql.DATETIME(fsp=6)),
        sa.Column("lease_token", mysql.BINARY(16)),
        sa.Column("heartbeat_at", mysql.DATETIME(fsp=6)),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("error_code", sa.String(120)),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'dead', 'cancelled')",
            name="imaging_ai_jobs_status_allowed",
        ),
        sa.CheckConstraint(
            "attempt >= 0 AND attempt <= max_attempts", name="imaging_ai_jobs_attempt_range"
        ),
        sa.CheckConstraint(
            "JSON_TYPE(payload_json) = 'OBJECT'", name="imaging_ai_jobs_payload_object"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["imaging_ai_phase2_tenants.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="imaging_ai_jobs_idempotency_key"),
        **_TABLE_OPTIONS,
    )
    op.create_index(
        "imaging_ai_jobs_claim",
        "imaging_ai_phase2_jobs",
        ["tenant_id", "status", sa.text("priority DESC"), "available_at", "created_at", "id"],
    )
    op.create_table(
        "imaging_ai_phase2_conversations",
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("owner_user_id", mysql.BINARY(16), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("status", sa.String(20), server_default="active", nullable=False),
        sa.Column("source_channel", sa.String(20), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("permission_scope_id", mysql.BINARY(16), nullable=False),
        sa.Column("last_message_at", mysql.DATETIME(fsp=6)),
        sa.Column("row_version", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("archived_at", mysql.DATETIME(fsp=6)),
        sa.CheckConstraint(
            "status IN ('active', 'archived')", name="imaging_ai_conversations_status_allowed"
        ),
        sa.CheckConstraint(
            "source_channel IN ('web', 'feishu')",
            name="imaging_ai_conversations_channel_allowed",
        ),
        sa.CheckConstraint(
            "classification IN ('S1', 'S2', 'S3', 'S4')",
            name="imaging_ai_conversations_classification_allowed",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["imaging_ai_phase2_tenants.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"], ["imaging_ai_phase2_users.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        **_TABLE_OPTIONS,
    )
    op.create_index(
        "imaging_ai_conversations_owner",
        "imaging_ai_phase2_conversations",
        ["tenant_id", "owner_user_id", "updated_at", "id"],
    )
    op.create_table(
        "imaging_ai_phase2_conversation_messages",
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("conversation_id", mysql.BINARY(16), nullable=False),
        sa.Column("role", sa.String(30), nullable=False),
        sa.Column("message_type", sa.String(40), nullable=False),
        sa.Column("content_json", mysql.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("permission_scope_id", mysql.BINARY(16), nullable=False),
        sa.Column("correlation_id", sa.String(128), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.CheckConstraint(
            "role IN ('user', 'assistant', 'business_event')",
            name="imaging_ai_messages_role_allowed",
        ),
        sa.CheckConstraint(
            "message_type IN ('user_text', 'assistant_answer', 'business_event')",
            name="imaging_ai_messages_type_allowed",
        ),
        sa.CheckConstraint(
            "status IN ('accepted', 'failed', 'redacted')",
            name="imaging_ai_messages_status_allowed",
        ),
        sa.CheckConstraint(
            "classification IN ('S1', 'S2', 'S3', 'S4')",
            name="imaging_ai_messages_classification_allowed",
        ),
        sa.CheckConstraint(
            "JSON_TYPE(content_json) = 'OBJECT'", name="imaging_ai_messages_content_object"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["imaging_ai_phase2_tenants.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["imaging_ai_phase2_conversations.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        **_TABLE_OPTIONS,
    )
    op.create_index(
        "imaging_ai_messages_page",
        "imaging_ai_phase2_conversation_messages",
        ["tenant_id", "conversation_id", "created_at", "id"],
    )


def downgrade() -> None:
    raise RuntimeError("Company shared-test lineage does not permit downgrade")

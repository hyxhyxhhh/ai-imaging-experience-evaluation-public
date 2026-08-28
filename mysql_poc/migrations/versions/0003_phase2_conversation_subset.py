"""MySQL-only low-risk Conversation/Message repository subset.

Revision ID: 0003_phase2_conversation_subset
Revises: 0002_phase2_repository_subset
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0003_phase2_conversation_subset"
down_revision: str | Sequence[str] | None = "0002_phase2_repository_subset"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
_TABLE_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}


def upgrade() -> None:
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
            "status IN ('active', 'archived')", name="phase2_conversations_status_allowed"
        ),
        sa.CheckConstraint(
            "source_channel IN ('web', 'feishu')", name="phase2_conversations_channel_allowed"
        ),
        sa.CheckConstraint(
            "classification IN ('S1', 'S2', 'S3', 'S4')",
            name="phase2_conversations_classification_allowed",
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
        "ix_phase2_conversations_owner",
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
            "role IN ('user', 'assistant', 'business_event')", name="phase2_messages_role_allowed"
        ),
        sa.CheckConstraint(
            "message_type IN ('user_text', 'assistant_answer', 'business_event')",
            name="phase2_messages_type_allowed",
        ),
        sa.CheckConstraint(
            "status IN ('accepted', 'failed', 'redacted')", name="phase2_messages_status_allowed"
        ),
        sa.CheckConstraint(
            "classification IN ('S1', 'S2', 'S3', 'S4')",
            name="phase2_messages_classification_allowed",
        ),
        sa.CheckConstraint(
            "JSON_TYPE(content_json) = 'OBJECT'", name="phase2_messages_content_object"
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
        "ix_phase2_messages_page",
        "imaging_ai_phase2_conversation_messages",
        ["tenant_id", "conversation_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("imaging_ai_phase2_conversation_messages")
    op.drop_table("imaging_ai_phase2_conversations")

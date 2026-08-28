"""Transactional public-event outbox used by the deployed Feishu projector."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0010_feishu_outbox"
down_revision: str | Sequence[str] | None = "0009_feishu_delivery_proc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "imaging_ai_outbox_events",
        sa.Column("id", mysql.BINARY(16), primary_key=True),
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("aggregate_type", sa.String(120), nullable=False),
        sa.Column("aggregate_id", mysql.BINARY(16), nullable=False),
        sa.Column("event_type", sa.String(160), nullable=False),
        sa.Column("payload_json", mysql.JSON, nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("UTC_TIMESTAMP(6)"),
        ),
        sa.Column("published_at", mysql.DATETIME(fsp=6)),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["tenant_id"], ["imaging_ai_tenants.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("JSON_TYPE(payload_json)='OBJECT'", name="outbox_payload_object"),
        sa.CheckConstraint("attempts>=0", name="outbox_attempts_nonnegative"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index(
        "ix_imaging_ai_outbox_conversation_replay",
        "imaging_ai_outbox_events",
        ["tenant_id", "aggregate_type", "aggregate_id", "created_at", "id"],
    )


def downgrade() -> None:
    # MySQL may use this composite replay index to support the tenant FK.
    # Dropping the table removes both safely; dropping the index first fails.
    op.drop_table("imaging_ai_outbox_events")

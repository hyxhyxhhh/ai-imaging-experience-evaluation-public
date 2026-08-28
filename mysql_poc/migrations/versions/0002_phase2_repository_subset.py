"""MySQL Phase 2 tenant/user/job repository subset.

Revision ID: 0002_phase2_repository_subset
Revises: 0001_mysql8_poc_baseline
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0002_phase2_repository_subset"
down_revision: str | Sequence[str] | None = "0001_mysql8_poc_baseline"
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
            "status IN ('active', 'disabled')", name="phase2_tenants_status_allowed"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_key", name="tenant_key"),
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
        sa.UniqueConstraint("tenant_id", "user_key", name="tenant_user_key"),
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
            name="phase2_jobs_status_allowed",
        ),
        sa.CheckConstraint(
            "attempt >= 0 AND attempt <= max_attempts", name="phase2_jobs_attempt_range"
        ),
        sa.CheckConstraint("JSON_TYPE(payload_json) = 'OBJECT'", name="phase2_jobs_payload_object"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["imaging_ai_phase2_tenants.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="idempotency_key"),
        **_TABLE_OPTIONS,
    )
    op.create_index(
        "ix_phase2_jobs_claim",
        "imaging_ai_phase2_jobs",
        ["tenant_id", "status", sa.text("priority DESC"), "available_at", "created_at", "id"],
    )


def downgrade() -> None:
    # InnoDB may select ix_phase2_jobs_claim to enforce the tenant FK. Dropping
    # the table removes both safely; an explicit DROP INDEX is not portable.
    op.drop_table("imaging_ai_phase2_jobs")
    op.drop_table("imaging_ai_phase2_users")
    op.drop_table("imaging_ai_phase2_tenants")

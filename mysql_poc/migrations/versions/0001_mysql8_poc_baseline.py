"""MySQL 8.0 isolated compatibility baseline.

Revision ID: 0001_mysql8_poc_baseline
Revises:
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0001_mysql8_poc_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
_TABLE_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}


def _runtime_role() -> str:
    value = op.get_context().config.attributes.get("runtime_role")
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,31}", value) is None:
        raise RuntimeError("validated MySQL runtime role is required")
    return value


def _database_name() -> str:
    value = op.get_context().config.attributes.get("database_name")
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,31}", value) is None:
        raise RuntimeError("validated MySQL database name is required")
    return value


def upgrade() -> None:
    op.create_table(
        "imaging_ai_poc_records",
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("payload", mysql.JSON(), nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("UTC_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.CheckConstraint("JSON_TYPE(payload) = 'OBJECT'", name="phase1_records_payload_object"),
        sa.PrimaryKeyConstraint("id"),
        **_TABLE_OPTIONS,
    )
    op.create_table(
        "imaging_ai_poc_jobs",
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("status", sa.String(20), server_default="queued", nullable=False),
        sa.Column("priority", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("UTC_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('queued', 'running')", name="phase1_jobs_status_allowed"),
        sa.PrimaryKeyConstraint("id"),
        **_TABLE_OPTIONS,
    )
    op.create_index(
        "ix_poc_jobs_claim",
        "imaging_ai_poc_jobs",
        ["status", sa.text("priority DESC"), "created_at", "id"],
    )
    op.create_table(
        "imaging_ai_poc_upserts",
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("value", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
        **_TABLE_OPTIONS,
    )
    if op.get_context().config.attributes.get("runtime_grant_enabled", True):
        database = _database_name()
        role = _runtime_role()
        op.execute(
            sa.text(
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON `{database}`.* TO `{role}`@`127.0.0.1`"
            )
        )


def downgrade() -> None:
    if op.get_context().config.attributes.get("runtime_grant_enabled", True):
        database = _database_name()
        role = _runtime_role()
        op.execute(
            sa.text(
                f"REVOKE SELECT, INSERT, UPDATE, DELETE ON `{database}`.* FROM `{role}`@`127.0.0.1`"
            )
        )
    op.drop_table("imaging_ai_poc_upserts")
    op.drop_index("ix_poc_jobs_claim", table_name="imaging_ai_poc_jobs")
    op.drop_table("imaging_ai_poc_jobs")
    op.drop_table("imaging_ai_poc_records")

# ruff: noqa: E501
"""Claim projection for a single MySQL SKIP LOCKED access path."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0002_job_claim_projection"
down_revision: str | Sequence[str] | None = "0001_runtime_core"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "imaging_ai_jobs",
        sa.Column("claim_enabled", mysql.BOOLEAN, nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "imaging_ai_jobs",
        sa.Column(
            "claim_ready_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("UTC_TIMESTAMP(6)"),
        ),
    )
    op.execute(
        sa.text(
            "UPDATE imaging_ai_jobs SET claim_enabled=status IN ('queued','running'), claim_ready_at=CASE WHEN status='running' THEN lease_until ELSE available_at END"
        )
    )
    op.create_index(
        "ix_imaging_ai_jobs_claim_projection",
        "imaging_ai_jobs",
        [
            "tenant_id",
            "claim_enabled",
            sa.text("priority DESC"),
            "available_at",
            "created_at",
            "id",
        ],
    )


def downgrade() -> None:
    op.drop_index("ix_imaging_ai_jobs_claim_projection", table_name="imaging_ai_jobs")
    op.drop_column("imaging_ai_jobs", "claim_ready_at")
    op.drop_column("imaging_ai_jobs", "claim_enabled")

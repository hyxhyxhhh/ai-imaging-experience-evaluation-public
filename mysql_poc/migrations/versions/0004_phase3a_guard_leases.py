"""MySQL-only guard lease and fencing primitive.

Revision ID: 0004_phase3a_guard_leases
Revises: 0003_phase2_conversation_subset
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0004_phase3a_guard_leases"
down_revision: str | Sequence[str] | None = "0003_phase2_conversation_subset"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "imaging_ai_phase3_guard_leases",
        sa.Column("lock_namespace", sa.String(64), nullable=False),
        sa.Column("business_key", sa.String(191), nullable=False),
        sa.Column("lease_owner", sa.String(120)),
        sa.Column("lease_expires_at", mysql.DATETIME(fsp=6)),
        sa.Column("fencing_token", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("UTC_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.CheckConstraint("fencing_token >= 0", name="phase3_guard_fencing_nonnegative"),
        sa.CheckConstraint(
            "(lease_owner IS NULL AND lease_expires_at IS NULL) "
            "OR (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="phase3_guard_lease_pair",
        ),
        sa.PrimaryKeyConstraint("lock_namespace", "business_key"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )


def downgrade() -> None:
    op.drop_table("imaging_ai_phase3_guard_leases")

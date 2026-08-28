"""MySQL user-role timeline guards; no PostgreSQL migration is changed."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0005_phase3b_user_role_timeline"
down_revision: str | Sequence[str] | None = "0004_phase3a_guard_leases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}


def upgrade() -> None:
    keys = ("tenant_id", "user_id", "role_id", "permission_scope_id")
    columns = [sa.Column(key, mysql.BINARY(16), nullable=False) for key in keys]
    op.create_table(
        "imaging_ai_phase3_user_role_timeline_guards",
        *columns,
        sa.PrimaryKeyConstraint(*keys),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_user_roles",
        sa.Column("id", mysql.BINARY(16), primary_key=True),
        *columns,
        sa.Column("valid_from", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("valid_to", mysql.DATETIME(fsp=6)),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.CheckConstraint("status IN ('active', 'revoked')", name="phase3_user_roles_status"),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from", name="phase3_user_roles_range"
        ),
        **_OPTIONS,
    )
    op.create_index(
        "imaging_ai_phase3_user_roles_overlap",
        "imaging_ai_phase3_user_roles",
        [*keys, "status", "valid_from", "valid_to"],
    )


def downgrade() -> None:
    op.drop_table("imaging_ai_phase3_user_roles")
    op.drop_table("imaging_ai_phase3_user_role_timeline_guards")

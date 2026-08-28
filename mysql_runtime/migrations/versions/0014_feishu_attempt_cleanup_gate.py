# ruff: noqa: E501
"""Permit migration-owned cleanup marker without opening runtime attempt mutation."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0014_feishu_attempt_gate"
down_revision: str | Sequence[str] | None = "0013_feishu_binding_proc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for event in ("update", "delete"):
        op.execute(
            sa.text(
                f"DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_attempts_immutable_{event}"
            )
        )
    for event in ("UPDATE", "DELETE"):
        op.execute(
            sa.text(
                f"CREATE TRIGGER trg_imaging_ai_feishu_delivery_attempts_immutable_{event.lower()} BEFORE {event} ON imaging_ai_feishu_delivery_attempts FOR EACH ROW BEGIN IF COALESCE(@imaging_ai_feishu_write,0)<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery attempts are append-only'; END IF; END"
            )
        )


def downgrade() -> None:
    for event in ("update", "delete"):
        op.execute(
            sa.text(
                f"DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_attempts_immutable_{event}"
            )
        )

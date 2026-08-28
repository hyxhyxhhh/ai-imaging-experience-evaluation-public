# ruff: noqa: E501
"""Database-side final gates for the deployed Feishu delivery state facts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0017_feishu_state_gates"
down_revision: str | Sequence[str] | None = "0016_feishu_ingress_contract"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for name in (
        "trg_imaging_ai_feishu_delivery_attempts_immutable_update",
        "trg_imaging_ai_feishu_delivery_attempts_immutable_delete",
    ):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {name}"))
    op.execute(
        sa.text(
            "CREATE TRIGGER trg_imaging_ai_feishu_delivery_attempts_immutable_update "
            "BEFORE UPDATE ON imaging_ai_feishu_delivery_attempts FOR EACH ROW "
            "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery attempts are append-only'"
        )
    )
    op.execute(
        sa.text(
            "CREATE TRIGGER trg_imaging_ai_feishu_delivery_attempts_immutable_delete "
            "BEFORE DELETE ON imaging_ai_feishu_delivery_attempts FOR EACH ROW "
            "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery attempts are append-only'"
        )
    )
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_state"))
    op.execute(
        sa.text(
            """
CREATE TRIGGER trg_imaging_ai_feishu_delivery_state
BEFORE UPDATE ON imaging_ai_feishu_deliveries FOR EACH ROW
BEGIN
  IF COALESCE(@imaging_ai_feishu_write,0)<>1 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery requires controlled procedure';
  END IF;
  IF NEW.stage_rank < OLD.stage_rank OR OLD.stage_rank=5 THEN
    IF NOT (NEW.stage_rank=OLD.stage_rank AND NEW.stage=OLD.stage) THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery stage cannot regress';
    END IF;
  END IF;
  IF OLD.status='terminal' AND NEW.status<>'terminal' AND NEW.manual_replay_at IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu terminal delivery requires controlled replay';
  END IF;
  IF OLD.initial_reply_message_id IS NOT NULL AND NEW.initial_reply_message_id<>OLD.initial_reply_message_id THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu initial reply binding is immutable';
  END IF;
  IF OLD.card_message_id IS NOT NULL AND NEW.card_message_id<>OLD.card_message_id THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu card binding is immutable';
  END IF;
END
"""
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_state"))
    op.execute(
        sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_attempts_immutable_update")
    )
    op.execute(
        sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_feishu_delivery_attempts_immutable_delete")
    )

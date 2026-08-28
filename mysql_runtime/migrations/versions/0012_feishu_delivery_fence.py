# ruff: noqa: E501
"""Lease renewal, terminal replay, and fenced delivery transitions."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0012_feishu_delivery_fence"
down_revision: str | Sequence[str] | None = "0011_feishu_cursor_proc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_heartbeat_delivery"))
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_replay_delivery"))
    op.execute(
        sa.text("""CREATE PROCEDURE imaging_ai_feishu_heartbeat_delivery(IN p_delivery BINARY(16),IN p_worker VARCHAR(120),IN p_token BINARY(16),IN p_attempt INT,IN p_lease_seconds INT) SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
  DECLARE v_id BINARY(16); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  IF p_worker='' OR p_lease_seconds<=0 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid Feishu lease'; END IF;
  SELECT id INTO v_id FROM imaging_ai_feishu_deliveries WHERE id=p_delivery AND status='leased' AND lease_owner=p_worker AND lease_token=p_token AND attempt=p_attempt AND lease_until>UTC_TIMESTAMP(6) FOR UPDATE;
  IF v_id IS NULL THEN SELECT 0 accepted; ELSE SET @imaging_ai_feishu_write=1; UPDATE imaging_ai_feishu_deliveries SET lease_until=DATE_ADD(UTC_TIMESTAMP(6),INTERVAL p_lease_seconds SECOND),updated_at=UTC_TIMESTAMP(6) WHERE id=p_delivery; SET @imaging_ai_feishu_write=0; SELECT 1 accepted; END IF;
END""")
    )
    op.execute(
        sa.text("""CREATE PROCEDURE imaging_ai_feishu_replay_delivery(IN p_delivery BINARY(16)) SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
  DECLARE v_id BINARY(16); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  SELECT id INTO v_id FROM imaging_ai_feishu_deliveries WHERE id=p_delivery AND status='terminal' AND terminal_code='RETRY_EXHAUSTED' FOR UPDATE;
  IF v_id IS NULL THEN SELECT 0 accepted; ELSE SET @imaging_ai_feishu_write=1; UPDATE imaging_ai_feishu_deliveries SET status='retryable',max_attempts=attempt+5,next_attempt_at=UTC_TIMESTAMP(6),terminal_code=NULL,terminal_at=NULL,manual_replay_at=UTC_TIMESTAMP(6),updated_at=UTC_TIMESTAMP(6) WHERE id=p_delivery; SET @imaging_ai_feishu_write=0; SELECT 1 accepted; END IF;
END""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_replay_delivery"))
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_heartbeat_delivery"))

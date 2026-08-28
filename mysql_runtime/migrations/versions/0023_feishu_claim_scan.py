# ruff: noqa: E501
"""Use ordered candidate scanning before precise primary-key Feishu locking."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0023_feishu_claim_scan"
down_revision: str | Sequence[str] | None = "0022_feishu_claim_projection"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_claim_delivery"))
    op.execute(
        sa.text(
            """
CREATE PROCEDURE imaging_ai_feishu_claim_delivery(IN p_worker VARCHAR(120), IN p_lease_seconds INT)
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
  DECLARE v_candidate BINARY(16); DECLARE v_locked BINARY(16); DECLARE v_id BINARY(16) DEFAULT NULL;
  DECLARE v_token BINARY(16); DECLARE v_now DATETIME(6); DECLARE v_status VARCHAR(20); DECLARE v_attempt INT; DECLARE v_max INT; DECLARE v_ready DATETIME(6); DECLARE v_done BOOL DEFAULT FALSE;
  DECLARE candidate_cursor CURSOR FOR
    SELECT id FROM imaging_ai_feishu_deliveries FORCE INDEX (ix_imaging_ai_feishu_delivery_claim_projection)
    WHERE claim_enabled=1 AND claim_ready_at<=v_now ORDER BY next_attempt_at,created_at,id LIMIT 32;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done=TRUE;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  IF p_worker='' OR p_lease_seconds<=0 OR p_lease_seconds>3600 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid Feishu lease'; END IF;
  SET v_now=UTC_TIMESTAMP(6); OPEN candidate_cursor;
  candidate_loop: LOOP
    FETCH candidate_cursor INTO v_candidate;
    IF v_done THEN LEAVE candidate_loop; END IF;
    SET v_locked=NULL;
    BEGIN
      DECLARE v_not_locked BOOL DEFAULT FALSE;
      DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_locked=TRUE;
      SELECT id INTO v_locked FROM imaging_ai_feishu_deliveries WHERE id=v_candidate FOR UPDATE SKIP LOCKED;
      IF v_not_locked THEN SET v_locked=NULL; END IF;
    END;
    IF v_locked IS NOT NULL THEN
      SELECT status,attempt,max_attempts,claim_ready_at INTO v_status,v_attempt,v_max,v_ready FROM imaging_ai_feishu_deliveries WHERE id=v_locked;
      IF v_ready<=v_now AND ((v_status IN ('pending','retryable') AND v_attempt<v_max) OR v_status='leased') THEN SET v_id=v_locked; LEAVE candidate_loop; END IF;
    END IF;
  END LOOP;
  CLOSE candidate_cursor;
  IF v_id IS NULL THEN SELECT NULL delivery_id,NULL lease_token,NULL attempt,NULL projection_version;
  ELSEIF v_status='leased' AND v_attempt>=v_max THEN
    SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status='terminal',lease_owner=NULL,lease_until=NULL,lease_token=NULL,lease_projection_version=NULL,terminal_code='FEISHU_DELIVERY_OUTCOME_UNKNOWN',terminal_at=v_now,updated_at=v_now WHERE id=v_id;
    INSERT INTO imaging_ai_feishu_delivery_attempts(id,tenant_id,delivery_id,operation,projection_version,attempt,outcome,failure_code,occurred_at) SELECT UUID_TO_BIN(UUID(),1),tenant_id,id,IF(card_message_id IS NULL,'initial_reply_and_card','update_card'),projection_version,attempt,'terminal','FEISHU_DELIVERY_OUTCOME_UNKNOWN',v_now FROM imaging_ai_feishu_deliveries WHERE id=v_id;
    SET @imaging_ai_feishu_write=0; SELECT NULL delivery_id,NULL lease_token,NULL attempt,NULL projection_version;
  ELSE
    SET v_token=UUID_TO_BIN(UUID(),1); SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status='leased',attempt=attempt+1,lease_owner=p_worker,lease_until=DATE_ADD(v_now,INTERVAL p_lease_seconds SECOND),lease_token=v_token,lease_projection_version=projection_version,last_attempt_at=v_now,initial_delivery_started_at=IF(card_message_id IS NULL,COALESCE(initial_delivery_started_at,v_now),initial_delivery_started_at),updated_at=v_now WHERE id=v_id;
    SET @imaging_ai_feishu_write=0; SELECT BIN_TO_UUID(id,1) delivery_id,BIN_TO_UUID(v_token,1) lease_token,attempt,lease_projection_version projection_version FROM imaging_ai_feishu_deliveries WHERE id=v_id;
  END IF;
END
"""
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_claim_delivery"))

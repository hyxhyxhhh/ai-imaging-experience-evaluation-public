# ruff: noqa: E501
"""Procedure-only MySQL write gate for formal Feishu delivery lifecycle."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0009_feishu_delivery_proc"
down_revision: str | Sequence[str] | None = "0008_runtime_feishu_delivery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # MySQL DDL is implicitly committed.  If a process fails after one CREATE
    # PROCEDURE but before Alembic records this revision, re-running upgrade
    # must replace only these project-owned routines deterministically.
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_finish_delivery"))
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_claim_delivery"))
    op.execute(
        sa.text("""CREATE PROCEDURE imaging_ai_feishu_claim_delivery(IN p_worker VARCHAR(120), IN p_lease_seconds INT) SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
  DECLARE v_id BINARY(16); DECLARE v_token BINARY(16); DECLARE v_attempt INT;
  IF p_worker='' OR p_lease_seconds<=0 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid Feishu lease'; END IF;
  SELECT id INTO v_id FROM imaging_ai_feishu_deliveries
   WHERE ((status IN ('pending','retryable') AND next_attempt_at<=UTC_TIMESTAMP(6) AND attempt<max_attempts) OR (status='leased' AND lease_until<=UTC_TIMESTAMP(6)))
   ORDER BY next_attempt_at,created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED;
  IF v_id IS NULL THEN SELECT NULL delivery_id,NULL lease_token,NULL attempt; ELSE
    SET v_token=UUID_TO_BIN(UUID(),1); SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status='leased',attempt=attempt+1,lease_owner=p_worker,lease_until=DATE_ADD(UTC_TIMESTAMP(6),INTERVAL p_lease_seconds SECOND),lease_token=v_token,last_attempt_at=UTC_TIMESTAMP(6),initial_delivery_started_at=COALESCE(initial_delivery_started_at,UTC_TIMESTAMP(6)),updated_at=UTC_TIMESTAMP(6) WHERE id=v_id;
    SET @imaging_ai_feishu_write=0; SELECT BIN_TO_UUID(id,1) delivery_id,BIN_TO_UUID(v_token,1) lease_token,attempt FROM imaging_ai_feishu_deliveries WHERE id=v_id;
  END IF;
END""")
    )
    op.execute(
        sa.text("""CREATE PROCEDURE imaging_ai_feishu_finish_delivery(IN p_delivery BINARY(16),IN p_worker VARCHAR(120),IN p_token BINARY(16),IN p_attempt INT,IN p_ok BOOLEAN,IN p_failure VARCHAR(120)) SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
  DECLARE v_found BINARY(16); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  SELECT id INTO v_found FROM imaging_ai_feishu_deliveries WHERE id=p_delivery AND status='leased' AND lease_owner=p_worker AND lease_token=p_token AND attempt=p_attempt AND lease_until>UTC_TIMESTAMP(6) FOR UPDATE;
  IF v_found IS NULL THEN SELECT 0 accepted; ELSE SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status=IF(p_ok,'delivered','terminal'),lease_owner=NULL,lease_until=NULL,lease_token=NULL,last_delivered_at=IF(p_ok,UTC_TIMESTAMP(6),last_delivered_at),terminal_code=IF(p_ok,NULL,p_failure),terminal_at=IF(p_ok,NULL,UTC_TIMESTAMP(6)),updated_at=UTC_TIMESTAMP(6) WHERE id=p_delivery;
    INSERT INTO imaging_ai_feishu_delivery_attempts(id,tenant_id,delivery_id,operation,projection_version,attempt,outcome,failure_code,occurred_at) SELECT UUID_TO_BIN(UUID(),1),tenant_id,id,IF(card_message_id IS NULL,'initial_reply_and_card','update_card'),projection_version,attempt,IF(p_ok,'succeeded','terminal'),IF(p_ok,NULL,p_failure),UTC_TIMESTAMP(6) FROM imaging_ai_feishu_deliveries WHERE id=p_delivery;
    SET @imaging_ai_feishu_write=0; SELECT 1 accepted; END IF;
END""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_finish_delivery"))
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_claim_delivery"))

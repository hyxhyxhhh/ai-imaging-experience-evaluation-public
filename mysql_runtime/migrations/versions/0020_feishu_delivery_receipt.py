# ruff: noqa: E501
"""Persist the claimed projection version and enforce PG receipt/fencing semantics."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0020_feishu_delivery_receipt"
down_revision: str | Sequence[str] | None = "0019_feishu_binding_conv"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "imaging_ai_feishu_deliveries",
        sa.Column("lease_projection_version", sa.Integer),
    )
    for procedure in ("imaging_ai_feishu_claim_delivery", "imaging_ai_feishu_finish_delivery"):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_claim_delivery(IN p_worker VARCHAR(120), IN p_lease_seconds INT)
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
  DECLARE v_id BINARY(16) DEFAULT NULL; DECLARE v_token BINARY(16); DECLARE v_now DATETIME(6); DECLARE v_status VARCHAR(20); DECLARE v_attempt INT; DECLARE v_max INT;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  IF p_worker='' OR p_lease_seconds<=0 OR p_lease_seconds>3600 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid Feishu lease'; END IF;
  SET v_now=UTC_TIMESTAMP(6);
  SELECT d.id,d.status,d.attempt,d.max_attempts INTO v_id,v_status,v_attempt,v_max FROM imaging_ai_feishu_deliveries d JOIN imaging_ai_tenants t ON t.id=d.tenant_id AND t.status='active' JOIN imaging_ai_feishu_app_bindings a ON a.tenant_id=d.tenant_id AND a.app_id=d.app_id AND a.status='active' WHERE ((d.status IN ('pending','retryable') AND d.next_attempt_at<=v_now AND d.attempt<d.max_attempts) OR (d.status='leased' AND d.lease_until<=v_now)) ORDER BY d.next_attempt_at,d.created_at,d.id LIMIT 1 FOR UPDATE SKIP LOCKED;
  IF v_id IS NULL THEN SELECT NULL delivery_id,NULL lease_token,NULL attempt,NULL projection_version;
  ELSEIF v_status='leased' AND v_attempt>=v_max THEN SET @imaging_ai_feishu_write=1; UPDATE imaging_ai_feishu_deliveries SET status='terminal',lease_owner=NULL,lease_until=NULL,lease_token=NULL,lease_projection_version=NULL,terminal_code='FEISHU_DELIVERY_OUTCOME_UNKNOWN',terminal_at=v_now,updated_at=v_now WHERE id=v_id; INSERT INTO imaging_ai_feishu_delivery_attempts(id,tenant_id,delivery_id,operation,projection_version,attempt,outcome,failure_code,occurred_at) SELECT UUID_TO_BIN(UUID(),1),tenant_id,id,IF(card_message_id IS NULL,'initial_reply_and_card','update_card'),projection_version,attempt,'terminal','FEISHU_DELIVERY_OUTCOME_UNKNOWN',v_now FROM imaging_ai_feishu_deliveries WHERE id=v_id; SET @imaging_ai_feishu_write=0; SELECT NULL delivery_id,NULL lease_token,NULL attempt,NULL projection_version;
  ELSE SET v_token=UUID_TO_BIN(UUID(),1); SET @imaging_ai_feishu_write=1; UPDATE imaging_ai_feishu_deliveries SET status='leased',attempt=attempt+1,lease_owner=p_worker,lease_until=DATE_ADD(v_now,INTERVAL p_lease_seconds SECOND),lease_token=v_token,lease_projection_version=projection_version,last_attempt_at=v_now,initial_delivery_started_at=IF(card_message_id IS NULL,COALESCE(initial_delivery_started_at,v_now),initial_delivery_started_at),updated_at=v_now WHERE id=v_id; SET @imaging_ai_feishu_write=0; SELECT BIN_TO_UUID(id,1) delivery_id,BIN_TO_UUID(v_token,1) lease_token,attempt,lease_projection_version projection_version FROM imaging_ai_feishu_deliveries WHERE id=v_id;
  END IF;
END
""")
    )
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_finish_delivery(IN p_delivery BINARY(16),IN p_worker VARCHAR(120),IN p_token BINARY(16),IN p_attempt INT,IN p_ok BOOLEAN,IN p_failure VARCHAR(120),IN p_reply VARCHAR(160),IN p_card VARCHAR(160))
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
  DECLARE v_found BINARY(16) DEFAULT NULL; DECLARE v_now DATETIME(6); DECLARE v_card VARCHAR(160); DECLARE v_reply VARCHAR(160);
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  SET v_now=UTC_TIMESTAMP(6); SELECT id,card_message_id,initial_reply_message_id INTO v_found,v_card,v_reply FROM imaging_ai_feishu_deliveries WHERE id=p_delivery AND status='leased' AND lease_owner=p_worker AND lease_token=p_token AND attempt=p_attempt AND lease_until>v_now FOR UPDATE;
  IF v_found IS NULL THEN SELECT 0 accepted;
  ELSEIF p_ok AND v_card IS NULL AND (p_reply IS NULL OR p_card IS NULL) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='initial Feishu receipt invalid';
  ELSEIF p_ok AND v_card IS NOT NULL AND (p_reply IS NOT NULL OR p_card<>v_card) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu card receipt invalid';
  ELSE SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status=IF(p_ok,IF(projection_version>lease_projection_version,'pending','delivered'),'terminal'),lease_owner=NULL,lease_until=NULL,lease_token=NULL,lease_projection_version=NULL,initial_reply_message_id=IF(p_ok AND v_card IS NULL,p_reply,initial_reply_message_id),card_message_id=IF(p_ok AND v_card IS NULL,p_card,card_message_id),initial_sent_at=IF(p_ok AND v_card IS NULL,v_now,initial_sent_at),last_delivered_at=IF(p_ok,v_now,last_delivered_at),next_attempt_at=IF(p_ok AND projection_version>lease_projection_version,v_now,next_attempt_at),terminal_code=IF(p_ok,NULL,p_failure),terminal_at=IF(p_ok,NULL,v_now),updated_at=v_now WHERE id=p_delivery;
    INSERT INTO imaging_ai_feishu_delivery_attempts(id,tenant_id,delivery_id,operation,projection_version,attempt,outcome,failure_code,occurred_at) SELECT UUID_TO_BIN(UUID(),1),tenant_id,id,IF(v_card IS NULL,'initial_reply_and_card','update_card'),projection_version,attempt,IF(p_ok,'succeeded','terminal'),IF(p_ok,NULL,p_failure),v_now FROM imaging_ai_feishu_deliveries WHERE id=p_delivery;
    SET @imaging_ai_feishu_write=0; SELECT 1 accepted;
  END IF;
END
""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_finish_delivery"))
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_claim_delivery"))
    op.drop_column("imaging_ai_feishu_deliveries", "lease_projection_version")

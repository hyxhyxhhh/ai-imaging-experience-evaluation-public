# ruff: noqa: E501
"""Complete the deployed Feishu delivery lifecycle without changing PG semantics."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0015_feishu_delivery_life"
down_revision: str | Sequence[str] | None = "0014_feishu_attempt_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for procedure in (
        "imaging_ai_feishu_claim_delivery",
        "imaging_ai_feishu_finish_delivery",
        "imaging_ai_feishu_fail_delivery",
        "imaging_ai_feishu_apply_projection",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_claim_delivery(IN p_worker VARCHAR(120), IN p_lease_seconds INT)
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
  DECLARE v_id BINARY(16) DEFAULT NULL; DECLARE v_token BINARY(16); DECLARE v_now DATETIME(6);
  DECLARE v_status VARCHAR(20); DECLARE v_attempt INT; DECLARE v_max INT;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  IF p_worker='' OR p_lease_seconds<=0 OR p_lease_seconds>3600 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid Feishu lease'; END IF;
  SET v_now=UTC_TIMESTAMP(6);
  SELECT d.id,d.status,d.attempt,d.max_attempts INTO v_id,v_status,v_attempt,v_max
    FROM imaging_ai_feishu_deliveries d
    JOIN imaging_ai_tenants t ON t.id=d.tenant_id AND t.status='active'
    JOIN imaging_ai_feishu_app_bindings a ON a.tenant_id=d.tenant_id AND a.app_id=d.app_id AND a.status='active'
   WHERE ((d.status IN ('pending','retryable') AND d.next_attempt_at<=v_now AND d.attempt<d.max_attempts)
       OR (d.status='leased' AND d.lease_until<=v_now))
   ORDER BY d.next_attempt_at,d.created_at,d.id LIMIT 1 FOR UPDATE SKIP LOCKED;
  IF v_id IS NULL THEN SELECT NULL delivery_id,NULL lease_token,NULL attempt;
  ELSEIF v_status='leased' AND v_attempt>=v_max THEN
    SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status='terminal',lease_owner=NULL,lease_until=NULL,lease_token=NULL,terminal_code='FEISHU_DELIVERY_OUTCOME_UNKNOWN',terminal_at=v_now,updated_at=v_now WHERE id=v_id;
    INSERT INTO imaging_ai_feishu_delivery_attempts(id,tenant_id,delivery_id,operation,projection_version,attempt,outcome,failure_code,occurred_at)
      SELECT UUID_TO_BIN(UUID(),1),tenant_id,id,IF(card_message_id IS NULL,'initial_reply_and_card','update_card'),projection_version,attempt,'terminal','FEISHU_DELIVERY_OUTCOME_UNKNOWN',v_now FROM imaging_ai_feishu_deliveries WHERE id=v_id;
    SET @imaging_ai_feishu_write=0; SELECT NULL delivery_id,NULL lease_token,NULL attempt;
  ELSE
    SET v_token=UUID_TO_BIN(UUID(),1); SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status='leased',attempt=attempt+1,lease_owner=p_worker,lease_until=DATE_ADD(v_now,INTERVAL p_lease_seconds SECOND),lease_token=v_token,last_attempt_at=v_now,initial_delivery_started_at=IF(card_message_id IS NULL,COALESCE(initial_delivery_started_at,v_now),initial_delivery_started_at),updated_at=v_now WHERE id=v_id;
    SET @imaging_ai_feishu_write=0; SELECT BIN_TO_UUID(id,1) delivery_id,BIN_TO_UUID(v_token,1) lease_token,attempt FROM imaging_ai_feishu_deliveries WHERE id=v_id;
  END IF;
END
""")
    )
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_finish_delivery(IN p_delivery BINARY(16),IN p_worker VARCHAR(120),IN p_token BINARY(16),IN p_attempt INT,IN p_ok BOOLEAN,IN p_failure VARCHAR(120))
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
  DECLARE v_found BINARY(16) DEFAULT NULL; DECLARE v_now DATETIME(6);
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  SET v_now=UTC_TIMESTAMP(6);
  SELECT id INTO v_found FROM imaging_ai_feishu_deliveries WHERE id=p_delivery AND status='leased' AND lease_owner=p_worker AND lease_token=p_token AND attempt=p_attempt AND lease_until>v_now FOR UPDATE;
  IF v_found IS NULL THEN SELECT 0 accepted; ELSE
    SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status=IF(p_ok,IF(projection_version>(SELECT projection_version FROM (SELECT projection_version FROM imaging_ai_feishu_deliveries WHERE id=p_delivery) AS current_projection),'pending','delivered'),'terminal'),lease_owner=NULL,lease_until=NULL,lease_token=NULL,last_delivered_at=IF(p_ok,v_now,last_delivered_at),terminal_code=IF(p_ok,NULL,p_failure),terminal_at=IF(p_ok,NULL,v_now),updated_at=v_now WHERE id=p_delivery;
    INSERT INTO imaging_ai_feishu_delivery_attempts(id,tenant_id,delivery_id,operation,projection_version,attempt,outcome,failure_code,occurred_at) SELECT UUID_TO_BIN(UUID(),1),tenant_id,id,IF(card_message_id IS NULL,'initial_reply_and_card','update_card'),projection_version,attempt,IF(p_ok,'succeeded','terminal'),IF(p_ok,NULL,p_failure),v_now FROM imaging_ai_feishu_deliveries WHERE id=p_delivery;
    SET @imaging_ai_feishu_write=0; SELECT 1 accepted;
  END IF;
END
""")
    )
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_fail_delivery(IN p_delivery BINARY(16),IN p_worker VARCHAR(120),IN p_token BINARY(16),IN p_attempt INT,IN p_failure VARCHAR(120),IN p_retry_at DATETIME(6))
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
  DECLARE v_found BINARY(16) DEFAULT NULL; DECLARE v_now DATETIME(6);
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  SET v_now=UTC_TIMESTAMP(6);
  SELECT id INTO v_found FROM imaging_ai_feishu_deliveries WHERE id=p_delivery AND status='leased' AND lease_owner=p_worker AND lease_token=p_token AND attempt=p_attempt AND lease_until>v_now FOR UPDATE;
  IF v_found IS NULL THEN SELECT 0 accepted; ELSE SET @imaging_ai_feishu_write=1;
    UPDATE imaging_ai_feishu_deliveries SET status=IF(p_retry_at IS NULL,'terminal','retryable'),lease_owner=NULL,lease_until=NULL,lease_token=NULL,next_attempt_at=IFNULL(p_retry_at,next_attempt_at),terminal_code=IF(p_retry_at IS NULL,p_failure,NULL),terminal_at=IF(p_retry_at IS NULL,v_now,NULL),updated_at=v_now WHERE id=p_delivery;
    INSERT INTO imaging_ai_feishu_delivery_attempts(id,tenant_id,delivery_id,operation,projection_version,attempt,outcome,failure_code,occurred_at) SELECT UUID_TO_BIN(UUID(),1),tenant_id,id,IF(card_message_id IS NULL,'initial_reply_and_card','update_card'),projection_version,attempt,IF(p_retry_at IS NULL,'terminal','retry_scheduled'),p_failure,v_now FROM imaging_ai_feishu_deliveries WHERE id=p_delivery;
    SET @imaging_ai_feishu_write=0; SELECT 1 accepted;
  END IF;
END
""")
    )
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_apply_projection(IN p_delivery BINARY(16),IN p_event BINARY(16),IN p_stage VARCHAR(20),IN p_projection JSON)
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
  DECLARE v_tenant BINARY(16) DEFAULT NULL; DECLARE v_conversation BINARY(16); DECLARE v_cursor BINARY(16); DECLARE v_cursor_at DATETIME(6); DECLARE v_event_at DATETIME(6); DECLARE v_rank INT; DECLARE v_old_rank INT; DECLARE v_status VARCHAR(20); DECLARE v_projection JSON;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  SET v_rank=FIELD(p_stage,'queued','understanding','retrieving','validating','composing','final')-1;
  IF v_rank<0 OR JSON_TYPE(p_projection)<>'OBJECT' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid Feishu projection'; END IF;
  SELECT tenant_id,conversation_id,last_public_event_id,stage_rank,status,projection_json INTO v_tenant,v_conversation,v_cursor,v_old_rank,v_status,v_projection FROM imaging_ai_feishu_deliveries WHERE id=p_delivery FOR UPDATE;
  IF v_tenant IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='delivery not found'; END IF;
  SELECT created_at INTO v_event_at FROM imaging_ai_outbox_events WHERE id=p_event AND tenant_id=v_tenant AND aggregate_type='Conversation' AND aggregate_id=v_conversation AND event_type IN ('conversation.message.accepted','conversation.analysis.started','conversation.retrieval.started','conversation.gateway.received','conversation.answer.composing','conversation.answer.completed','conversation.answer.failed');
  IF v_event_at IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='public event not found for delivery'; END IF;
  IF v_cursor=p_event THEN SELECT 1 accepted; LEAVE proc; END IF;
  IF v_cursor IS NOT NULL THEN SELECT created_at INTO v_cursor_at FROM imaging_ai_outbox_events WHERE id=v_cursor; IF v_event_at<v_cursor_at OR (v_event_at=v_cursor_at AND p_event<v_cursor) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='public event cursor regression'; END IF; END IF;
  SET @imaging_ai_feishu_write=1;
  IF v_status='terminal' OR v_rank<v_old_rank OR v_old_rank=5 OR (v_rank=v_old_rank AND CAST(v_projection AS CHAR)=CAST(p_projection AS CHAR)) THEN
    UPDATE imaging_ai_feishu_deliveries SET last_public_event_id=p_event,updated_at=UTC_TIMESTAMP(6) WHERE id=p_delivery;
  ELSE
    UPDATE imaging_ai_feishu_deliveries SET last_public_event_id=p_event,stage=p_stage,stage_rank=v_rank,projection_version=projection_version+1,projection_json=p_projection,status=IF(status IN ('pending','retryable','delivered'),'pending',status),next_attempt_at=IF(status IN ('pending','retryable','delivered'),UTC_TIMESTAMP(6),next_attempt_at),updated_at=UTC_TIMESTAMP(6) WHERE id=p_delivery;
  END IF;
  SET @imaging_ai_feishu_write=0; SELECT 1 accepted;
END
""")
    )


def downgrade() -> None:
    for procedure in (
        "imaging_ai_feishu_apply_projection",
        "imaging_ai_feishu_fail_delivery",
        "imaging_ai_feishu_finish_delivery",
        "imaging_ai_feishu_claim_delivery",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))

# ruff: noqa: E501
"""Controlled creation of the deterministic deployed Feishu delivery fact."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0021_feishu_ensure_delivery"
down_revision: str | Sequence[str] | None = "0020_feishu_delivery_receipt"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_ensure_delivery"))
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_ensure_delivery(IN p_id BINARY(16),IN p_ingress BINARY(16),IN p_reply BINARY(16),IN p_card BINARY(16),IN p_projection JSON,IN p_max INT)
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
 DECLARE v_tenant BINARY(16); DECLARE v_command BINARY(16); DECLARE v_conversation BINARY(16); DECLARE v_app VARCHAR(128); DECLARE v_message VARCHAR(128); DECLARE v_trace VARCHAR(128); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
 IF p_max<1 OR JSON_TYPE(p_projection)<>'OBJECT' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid Feishu delivery'; END IF;
 SELECT i.tenant_id,i.command_id,i.conversation_id,i.app_id,i.message_id,i.trace_id INTO v_tenant,v_command,v_conversation,v_app,v_message,v_trace FROM imaging_ai_feishu_ingress i JOIN imaging_ai_tenants t ON t.id=i.tenant_id AND t.status='active' JOIN imaging_ai_feishu_app_bindings a ON a.tenant_id=i.tenant_id AND a.app_id=i.app_id AND a.status='active' WHERE i.id=p_ingress AND i.status='command_submitted' AND i.decision_code='accepted' FOR UPDATE;
 IF v_tenant IS NULL OR v_command IS NULL OR v_conversation IS NULL OR v_message IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='accepted Feishu ingress invalid'; END IF;
 SET @imaging_ai_feishu_write=1; INSERT INTO imaging_ai_feishu_deliveries(id,tenant_id,ingress_id,command_id,conversation_id,app_id,source_message_id,trace_id,request_id,reply_idempotency_key,card_idempotency_key,projection_json,max_attempts,next_attempt_at) VALUES(p_id,v_tenant,p_ingress,v_command,v_conversation,v_app,v_message,v_trace,BIN_TO_UUID(v_command,1),p_reply,p_card,p_projection,p_max,UTC_TIMESTAMP(6)) ON DUPLICATE KEY UPDATE id=id; SET @imaging_ai_feishu_write=0; SELECT BIN_TO_UUID(id,1) delivery_id FROM imaging_ai_feishu_deliveries WHERE ingress_id=p_ingress;
END
""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_ensure_delivery"))

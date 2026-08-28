# ruff: noqa: E501
"""Controlled monotonic Feishu projection cursor advancement."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0011_feishu_cursor_proc"
down_revision: str | Sequence[str] | None = "0010_feishu_outbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_advance_cursor"))
    op.execute(
        sa.text("""CREATE PROCEDURE imaging_ai_feishu_advance_cursor(IN p_delivery BINARY(16),IN p_event BINARY(16)) SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
  DECLARE v_tenant BINARY(16); DECLARE v_conversation BINARY(16); DECLARE v_last BINARY(16); DECLARE v_anchor DATETIME(6); DECLARE v_created DATETIME(6);
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
  SELECT tenant_id,conversation_id,last_public_event_id INTO v_tenant,v_conversation,v_last FROM imaging_ai_feishu_deliveries WHERE id=p_delivery FOR UPDATE;
  IF v_tenant IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery not found'; END IF;
  SELECT created_at INTO v_created FROM imaging_ai_outbox_events WHERE id=p_event AND tenant_id=v_tenant AND aggregate_type='Conversation' AND aggregate_id=v_conversation AND event_type IN ('conversation.message.accepted','conversation.analysis.started','conversation.retrieval.started','conversation.gateway.received','conversation.answer.composing','conversation.answer.completed','conversation.answer.failed');
  IF v_created IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu public event boundary invalid'; END IF;
  IF v_last=p_event THEN SELECT 1 accepted; LEAVE proc; END IF;
  IF v_last IS NOT NULL THEN SELECT created_at INTO v_anchor FROM imaging_ai_outbox_events WHERE id=v_last AND tenant_id=v_tenant AND aggregate_type='Conversation' AND aggregate_id=v_conversation; IF v_anchor IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu cursor anchor not found'; END IF; IF v_created<v_anchor OR (v_created=v_anchor AND p_event<v_last) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu cursor cannot regress'; END IF; END IF;
  SET @imaging_ai_feishu_write=1; UPDATE imaging_ai_feishu_deliveries SET last_public_event_id=p_event,updated_at=UTC_TIMESTAMP(6) WHERE id=p_delivery; SET @imaging_ai_feishu_write=0; SELECT 1 accepted;
END""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_advance_cursor"))

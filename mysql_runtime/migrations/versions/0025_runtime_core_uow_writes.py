# ruff: noqa: E501
"""Controlled core writes required by the formal MySQL unit of work.

The procedures deliberately participate in the caller's transaction.  A
Feishu callback can therefore atomically register ingress, append its formal
message, enqueue its command and append its public event.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0025_runtime_core_uow"
down_revision: str | Sequence[str] | None = "0024_feishu_ingress_decision"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for trigger in (
        "trg_imaging_ai_messages_insert_gate",
        "trg_imaging_ai_outbox_insert_gate",
    ):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {trigger}"))
    for procedure in (
        "imaging_ai_append_conversation_message",
        "imaging_ai_append_outbox_event",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))
    op.execute(
        sa.text(
            """CREATE TRIGGER trg_imaging_ai_messages_insert_gate BEFORE INSERT ON imaging_ai_conversation_messages FOR EACH ROW BEGIN
              IF COALESCE(@imaging_ai_message_write,0)<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conversation messages require controlled procedure'; END IF;
            END"""
        )
    )
    op.execute(
        sa.text(
            """CREATE TRIGGER trg_imaging_ai_outbox_insert_gate BEFORE INSERT ON imaging_ai_outbox_events FOR EACH ROW BEGIN
              IF COALESCE(@imaging_ai_outbox_write,0)<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='outbox events require controlled procedure'; END IF;
            END"""
        )
    )
    op.execute(
        sa.text(
            """CREATE PROCEDURE imaging_ai_append_conversation_message(
              IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_conversation BINARY(16),IN p_owner BINARY(16),
              IN p_role VARCHAR(30),IN p_type VARCHAR(40),IN p_content JSON,IN p_status VARCHAR(20),
              IN p_classification VARCHAR(2),IN p_scope BINARY(16),IN p_correlation VARCHAR(128),IN p_created DATETIME(6)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_owner BINARY(16); DECLARE v_scope BINARY(16); DECLARE v_class VARCHAR(2); DECLARE v_status VARCHAR(20); DECLARE v_clearance VARCHAR(2);
              DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_message_write=0; RESIGNAL; END;
              SELECT owner_user_id,permission_scope_id,classification,status INTO v_owner,v_scope,v_class,v_status FROM imaging_ai_conversations WHERE tenant_id=p_tenant AND id=p_conversation FOR UPDATE;
              SELECT classification_clearance INTO v_clearance FROM imaging_ai_scopes WHERE tenant_id=p_tenant AND id=p_scope AND status='active' AND valid_from<=UTC_TIMESTAMP(6) AND (valid_to IS NULL OR valid_to>UTC_TIMESTAMP(6));
              IF v_owner IS NULL OR v_owner<>p_owner OR v_status<>'active' OR v_scope<>p_scope OR FIELD(v_class,'S1','S2','S3','S4')<FIELD(p_classification,'S1','S2','S3','S4') OR v_clearance IS NULL OR FIELD(v_clearance,'S1','S2','S3','S4')<FIELD(p_classification,'S1','S2','S3','S4') OR JSON_TYPE(p_content)<>'OBJECT' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='message parent boundary invalid'; END IF;
              SET @imaging_ai_message_write=1;
              INSERT INTO imaging_ai_conversation_messages(id,tenant_id,conversation_id,role,message_type,content_json,status,classification,permission_scope_id,correlation_id,created_at) VALUES(p_id,p_tenant,p_conversation,p_role,p_type,p_content,p_status,p_classification,p_scope,p_correlation,p_created);
              UPDATE imaging_ai_conversations SET last_message_at=GREATEST(COALESCE(last_message_at,p_created),p_created),updated_at=GREATEST(updated_at,p_created),row_version=row_version+1 WHERE tenant_id=p_tenant AND id=p_conversation;
              SET @imaging_ai_message_write=0;
            END"""
        )
    )
    op.execute(
        sa.text(
            """CREATE PROCEDURE imaging_ai_append_outbox_event(
              IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_aggregate_type VARCHAR(120),IN p_aggregate BINARY(16),IN p_event_type VARCHAR(160),IN p_payload JSON
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_outbox_write=0; RESIGNAL; END;
              IF JSON_TYPE(p_payload)<>'OBJECT' OR (p_aggregate_type='Conversation' AND NOT EXISTS(SELECT 1 FROM imaging_ai_conversations WHERE tenant_id=p_tenant AND id=p_aggregate)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='outbox parent boundary invalid'; END IF;
              SET @imaging_ai_outbox_write=1;
              INSERT INTO imaging_ai_outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload_json) VALUES(p_id,p_tenant,p_aggregate_type,p_aggregate,p_event_type,p_payload);
              SET @imaging_ai_outbox_write=0;
              SELECT BIN_TO_UUID(p_id,1) event_id;
            END"""
        )
    )


def downgrade() -> None:
    for procedure in ("imaging_ai_append_outbox_event", "imaging_ai_append_conversation_message"):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))
    for trigger in ("trg_imaging_ai_outbox_insert_gate", "trg_imaging_ai_messages_insert_gate"):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {trigger}"))

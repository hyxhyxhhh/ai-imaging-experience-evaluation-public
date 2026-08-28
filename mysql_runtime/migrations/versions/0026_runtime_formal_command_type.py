# ruff: noqa: E501
"""Align the controlled message-command payload with PostgreSQL job type."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0026_runtime_command_type"
down_revision: str | Sequence[str] | None = "0025_runtime_core_uow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_enqueue_message_command"))
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_enqueue_message_command(
 IN p_job_id BINARY(16),IN p_tenant_id BINARY(16),IN p_payload JSON,IN p_idempotency_key VARCHAR(160),IN p_request_fingerprint VARCHAR(64)
) SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
 DECLARE v_conversation BINARY(16); DECLARE v_owner BINARY(16); DECLARE v_scope BINARY(16); DECLARE v_classification VARCHAR(2); DECLARE v_channel VARCHAR(20);
 IF JSON_TYPE(p_payload)<>'OBJECT' OR JSON_LENGTH(p_payload)<>7 OR JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.schemaVersion'))<>'message-command.v1' OR JSON_CONTAINS_PATH(p_payload,'all','$.conversationId','$.ownerUserId','$.userMessageId','$.assistantMessageId','$.requestHash','$.pageContext')<>1 OR JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.requestHash')) NOT REGEXP '^[0-9a-f]{64}$' OR JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.conversationId')) NOT REGEXP '^[0-9a-fA-F-]{36}$' OR JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.ownerUserId')) NOT REGEXP '^[0-9a-fA-F-]{36}$' OR JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.userMessageId')) NOT REGEXP '^[0-9a-fA-F-]{36}$' OR JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.assistantMessageId')) NOT REGEXP '^[0-9a-fA-F-]{36}$' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid message-command.v1 payload'; END IF;
 SET v_conversation=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.conversationId')),1); SET v_owner=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.ownerUserId')),1);
 SET @imaging_ai_command_user_message=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.userMessageId')),1);
 SET @imaging_ai_command_assistant_message=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.assistantMessageId')),1);
 SELECT owner_user_id,permission_scope_id,classification,source_channel INTO v_owner,v_scope,v_classification,v_channel FROM imaging_ai_conversations WHERE tenant_id=p_tenant_id AND id=v_conversation AND owner_user_id=v_owner AND status='active' FOR UPDATE;
 IF v_scope IS NULL OR NOT EXISTS(SELECT 1 FROM imaging_ai_scopes WHERE tenant_id=p_tenant_id AND id=v_scope AND status='active' AND valid_from<=UTC_TIMESTAMP(6) AND (valid_to IS NULL OR valid_to>UTC_TIMESTAMP(6)) AND FIELD(classification_clearance,'S1','S2','S3','S4')>=FIELD(v_classification,'S1','S2','S3','S4')) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='message command parent validation failed'; END IF;
 INSERT INTO imaging_ai_jobs(id,tenant_id,job_type,payload_json,status,priority,available_at,attempt,max_attempts,idempotency_key,request_fingerprint) VALUES(p_job_id,p_tenant_id,'conversation.message.generate.v1',p_payload,'queued',0,UTC_TIMESTAMP(6),0,3,p_idempotency_key,p_request_fingerprint) ON DUPLICATE KEY UPDATE id=id;
END
""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_enqueue_message_command"))
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_enqueue_message_command(IN p_job_id BINARY(16),IN p_tenant_id BINARY(16),IN p_payload JSON,IN p_idempotency_key VARCHAR(160),IN p_request_fingerprint VARCHAR(64)) SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 IF JSON_TYPE(p_payload)<>'OBJECT' OR JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.schemaVersion'))<>'message-command.v1' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid message-command.v1 payload'; END IF;
 INSERT INTO imaging_ai_jobs(id,tenant_id,job_type,payload_json,status,priority,available_at,attempt,max_attempts,idempotency_key,request_fingerprint) VALUES(p_job_id,p_tenant_id,'message-command.v1',p_payload,'queued',0,UTC_TIMESTAMP(6),0,3,p_idempotency_key,p_request_fingerprint) ON DUPLICATE KEY UPDATE id=id;
END
""")
    )

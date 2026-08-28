# ruff: noqa: E501
"""Preserve the deployed ingress decision payload update contract."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0024_feishu_ingress_decision"
down_revision: str | Sequence[str] | None = "0023_feishu_claim_scan"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_mark_ingress"))
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_mark_ingress(IN p_ingress BINARY(16),IN p_tenant BINARY(16),IN p_status VARCHAR(30),IN p_decision VARCHAR(80),IN p_conversation BINARY(16),IN p_command BINARY(16),IN p_source VARCHAR(40),IN p_content_sha VARCHAR(64))
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
 DECLARE v_id BINARY(16) DEFAULT NULL; DECLARE v_app VARCHAR(128); DECLARE v_sender VARCHAR(128); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
 SELECT id,app_id,sender_open_id INTO v_id,v_app,v_sender FROM imaging_ai_feishu_ingress WHERE id=p_ingress AND status='received' FOR UPDATE;
 IF v_id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu ingress state conflict'; END IF;
 IF p_status NOT IN ('command_submitted','ignored','rejected') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu ingress status invalid'; END IF;
 IF p_content_sha IS NOT NULL AND p_content_sha NOT REGEXP '^[0-9a-f]{64}$' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu content hash invalid'; END IF;
 IF p_status='command_submitted' THEN
   IF p_tenant IS NULL OR p_conversation IS NULL OR p_command IS NULL OR p_decision<>'accepted' OR p_source NOT IN ('explicit_identity','tenant_s1_public') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu ingress parent boundary invalid'; END IF;
   IF NOT EXISTS(SELECT 1 FROM imaging_ai_tenants WHERE id=p_tenant AND status='active') OR NOT EXISTS(SELECT 1 FROM imaging_ai_feishu_app_bindings WHERE tenant_id=p_tenant AND app_id=v_app AND status='active') OR NOT EXISTS(SELECT 1 FROM imaging_ai_conversations WHERE tenant_id=p_tenant AND id=p_conversation AND source_channel='feishu' AND classification='S1' AND status='active') OR NOT EXISTS(SELECT 1 FROM imaging_ai_jobs WHERE tenant_id=p_tenant AND id=p_command) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu ingress parent boundary invalid'; END IF;
   IF p_source='explicit_identity' AND NOT EXISTS(SELECT 1 FROM imaging_ai_feishu_identity_bindings WHERE tenant_id=p_tenant AND app_id=v_app AND open_id=v_sender AND status='active' AND classification='S1') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu identity boundary invalid'; END IF;
 END IF;
 IF p_status<>'command_submitted' AND (p_tenant IS NOT NULL OR p_conversation IS NOT NULL OR p_command IS NOT NULL OR p_source IS NOT NULL) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu terminal ingress cannot bind parents'; END IF;
 SET @imaging_ai_feishu_write=1;
 UPDATE imaging_ai_feishu_ingress SET tenant_id=p_tenant,status=p_status,decision_code=p_decision,conversation_id=p_conversation,command_id=p_command,principal_source=p_source,content_sha256=COALESCE(p_content_sha,content_sha256),processed_at=UTC_TIMESTAMP(6) WHERE id=p_ingress;
 SET @imaging_ai_feishu_write=0;
END
""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_mark_ingress"))

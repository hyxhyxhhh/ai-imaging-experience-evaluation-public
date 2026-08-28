# ruff: noqa: E501
"""Controlled formal Feishu binding and ingress decision writes."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0013_feishu_binding_proc"
down_revision: str | Sequence[str] | None = "0012_feishu_delivery_fence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for name in ("imaging_ai_feishu_mark_ingress", "imaging_ai_feishu_bind_identity"):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {name}"))
    op.execute(
        sa.text("""CREATE PROCEDURE imaging_ai_feishu_bind_identity(IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_app VARCHAR(128),IN p_open VARCHAR(128),IN p_user BINARY(16),IN p_scope BINARY(16)) SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE v_clearance VARCHAR(2); DECLARE v_existing BINARY(16); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
 SELECT classification_clearance INTO v_clearance FROM imaging_ai_scopes WHERE tenant_id=p_tenant AND id=p_scope AND status='active' AND valid_from<=UTC_TIMESTAMP(6) AND (valid_to IS NULL OR valid_to>UTC_TIMESTAMP(6)) FOR UPDATE;
 IF v_clearance IS NULL OR v_clearance<>'S1' OR NOT EXISTS(SELECT 1 FROM imaging_ai_users WHERE tenant_id=p_tenant AND id=p_user AND status='active') OR NOT EXISTS(SELECT 1 FROM imaging_ai_feishu_app_bindings WHERE tenant_id=p_tenant AND app_id=p_app AND status='active') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu identity parent boundary invalid'; END IF;
 SELECT id INTO v_existing FROM imaging_ai_feishu_identity_bindings WHERE app_id=p_app AND open_id=p_open FOR UPDATE;
 IF v_existing IS NOT NULL AND v_existing<>p_id THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu identity binding conflict'; END IF;
 IF v_existing IS NULL THEN SET @imaging_ai_feishu_write=1; INSERT INTO imaging_ai_feishu_identity_bindings(id,tenant_id,app_id,open_id,user_id,permission_scope_id,classification,status) VALUES(p_id,p_tenant,p_app,p_open,p_user,p_scope,'S1','active'); SET @imaging_ai_feishu_write=0; END IF;
END""")
    )
    op.execute(
        sa.text("""CREATE PROCEDURE imaging_ai_feishu_mark_ingress(IN p_ingress BINARY(16),IN p_tenant BINARY(16),IN p_status VARCHAR(30),IN p_decision VARCHAR(80),IN p_conversation BINARY(16),IN p_command BINARY(16),IN p_source VARCHAR(40)) SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE v_id BINARY(16); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
 SELECT id INTO v_id FROM imaging_ai_feishu_ingress WHERE id=p_ingress AND status='received' FOR UPDATE;
 IF v_id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu ingress state conflict'; END IF;
 IF p_status='command_submitted' AND (p_tenant IS NULL OR p_conversation IS NULL OR p_command IS NULL OR p_decision<>'accepted' OR p_source NOT IN ('explicit_identity','tenant_s1_public') OR NOT EXISTS(SELECT 1 FROM imaging_ai_conversations WHERE tenant_id=p_tenant AND id=p_conversation AND source_channel='feishu' AND classification='S1') OR NOT EXISTS(SELECT 1 FROM imaging_ai_jobs WHERE tenant_id=p_tenant AND id=p_command)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu ingress parent boundary invalid'; END IF;
 IF p_status NOT IN ('command_submitted','ignored','rejected') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu ingress status invalid'; END IF;
 SET @imaging_ai_feishu_write=1; UPDATE imaging_ai_feishu_ingress SET tenant_id=p_tenant,status=p_status,decision_code=p_decision,conversation_id=p_conversation,command_id=p_command,principal_source=p_source,processed_at=UTC_TIMESTAMP(6) WHERE id=p_ingress; SET @imaging_ai_feishu_write=0;
END""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_mark_ingress"))
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_bind_identity"))

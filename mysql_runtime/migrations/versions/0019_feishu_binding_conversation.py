# ruff: noqa: E501
"""Controlled Feishu app/chat binding and formal conversation creation paths."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0019_feishu_binding_conv"
down_revision: str | Sequence[str] | None = "0018_feishu_ingress_parents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for name in (
        "imaging_ai_feishu_bind_app",
        "imaging_ai_feishu_bind_chat",
        "imaging_ai_feishu_ensure_conversation",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {name}"))
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_bind_app(IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_app VARCHAR(128),IN p_key VARCHAR(128),IN p_bot VARCHAR(128),IN p_mode VARCHAR(30),IN p_user BINARY(16),IN p_scope BINARY(16)) SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
 DECLARE v_existing BINARY(16) DEFAULT NULL; DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
 IF NOT EXISTS(SELECT 1 FROM imaging_ai_tenants WHERE id=p_tenant AND status='active') OR p_mode NOT IN ('mapped_only','tenant_s1_public') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu app parent boundary invalid'; END IF;
 IF p_mode='mapped_only' AND (p_user IS NOT NULL OR p_scope IS NOT NULL) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu mapped app cannot have public principal'; END IF;
 IF p_mode='tenant_s1_public' AND (p_user IS NULL OR p_scope IS NULL OR NOT EXISTS(SELECT 1 FROM imaging_ai_users WHERE tenant_id=p_tenant AND id=p_user AND status='active') OR NOT EXISTS(SELECT 1 FROM imaging_ai_scopes WHERE tenant_id=p_tenant AND id=p_scope AND status='active' AND classification_clearance='S1' AND valid_from<=UTC_TIMESTAMP(6) AND (valid_to IS NULL OR valid_to>UTC_TIMESTAMP(6)))) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu public app boundary invalid'; END IF;
 SELECT id INTO v_existing FROM imaging_ai_feishu_app_bindings WHERE app_id=p_app FOR UPDATE;
 IF v_existing IS NOT NULL AND v_existing<>p_id THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu app binding conflict'; END IF;
 IF v_existing IS NULL THEN SET @imaging_ai_feishu_write=1; INSERT INTO imaging_ai_feishu_app_bindings(id,tenant_id,app_id,tenant_key,bot_open_id,audience_mode,public_user_id,public_permission_scope_id,status) VALUES(p_id,p_tenant,p_app,p_key,p_bot,p_mode,p_user,p_scope,'active'); SET @imaging_ai_feishu_write=0; END IF;
END
""")
    )
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_bind_chat(IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_app VARCHAR(128),IN p_chat VARCHAR(128),IN p_internal BOOLEAN) SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
 DECLARE v_existing BINARY(16) DEFAULT NULL; DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
 IF NOT EXISTS(SELECT 1 FROM imaging_ai_feishu_app_bindings WHERE tenant_id=p_tenant AND app_id=p_app AND status='active') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu chat app boundary invalid'; END IF;
 SELECT id INTO v_existing FROM imaging_ai_feishu_chat_bindings WHERE app_id=p_app AND chat_id=p_chat FOR UPDATE;
 IF v_existing IS NOT NULL AND v_existing<>p_id THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu chat binding conflict'; END IF;
 IF v_existing IS NULL THEN SET @imaging_ai_feishu_write=1; INSERT INTO imaging_ai_feishu_chat_bindings(id,tenant_id,app_id,chat_id,chat_type,internal,status) VALUES(p_id,p_tenant,p_app,p_chat,'group',p_internal,'active'); SET @imaging_ai_feishu_write=0; END IF;
END
""")
    )
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_ensure_conversation(IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_user BINARY(16),IN p_scope BINARY(16),IN p_title VARCHAR(120)) SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
 DECLARE v_owner BINARY(16); DECLARE v_scope BINARY(16); DECLARE v_channel VARCHAR(20); DECLARE v_class VARCHAR(2); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
 IF NOT EXISTS(SELECT 1 FROM imaging_ai_users WHERE tenant_id=p_tenant AND id=p_user AND status='active') OR NOT EXISTS(SELECT 1 FROM imaging_ai_scopes WHERE tenant_id=p_tenant AND id=p_scope AND status='active' AND classification_clearance='S1' AND valid_from<=UTC_TIMESTAMP(6) AND (valid_to IS NULL OR valid_to>UTC_TIMESTAMP(6))) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu conversation principal invalid'; END IF;
 SET @imaging_ai_feishu_write=1; INSERT INTO imaging_ai_conversations(id,tenant_id,owner_user_id,title,status,source_channel,classification,permission_scope_id) VALUES(p_id,p_tenant,p_user,p_title,'active','feishu','S1',p_scope) ON DUPLICATE KEY UPDATE id=id; SET @imaging_ai_feishu_write=0;
 SELECT owner_user_id,permission_scope_id,source_channel,classification INTO v_owner,v_scope,v_channel,v_class FROM imaging_ai_conversations WHERE id=p_id AND tenant_id=p_tenant;
 IF v_owner<>p_user OR v_scope<>p_scope OR v_channel<>'feishu' OR v_class<>'S1' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu conversation binding conflict'; END IF;
 SELECT BIN_TO_UUID(p_id,1) conversation_id;
END
""")
    )


def downgrade() -> None:
    for name in (
        "imaging_ai_feishu_ensure_conversation",
        "imaging_ai_feishu_bind_chat",
        "imaging_ai_feishu_bind_app",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {name}"))

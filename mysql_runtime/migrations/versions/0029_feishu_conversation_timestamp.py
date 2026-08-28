"""Preserve the Formal Runtime timestamp when Feishu creates a conversation.

PostgreSQL persists the callback's controlled ``created_at`` on the formal
conversation.  Reusing MySQL's server default here can make a following
message (which uses the same application clock) predate its parent when the
two clocks differ.  The procedure remains transaction-neutral.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0029_feishu_conv_time"
down_revision: str | Sequence[str] | None = "0028_runtime_formal_uow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_ensure_conversation"))
    op.execute(
        sa.text(
            """
            CREATE PROCEDURE imaging_ai_feishu_ensure_conversation(
              IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_user BINARY(16),
              IN p_scope BINARY(16),IN p_title VARCHAR(120),IN p_created DATETIME(6)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
              DECLARE v_owner BINARY(16); DECLARE v_scope BINARY(16);
              DECLARE v_channel VARCHAR(20); DECLARE v_class VARCHAR(2);
              DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN
                SET @imaging_ai_feishu_write=0; RESIGNAL;
              END;
              IF NOT EXISTS(
                SELECT 1 FROM imaging_ai_users
                 WHERE tenant_id=p_tenant AND id=p_user AND status='active'
              ) OR NOT EXISTS(
                SELECT 1 FROM imaging_ai_scopes
                 WHERE tenant_id=p_tenant AND id=p_scope AND status='active'
                   AND classification_clearance='S1' AND valid_from<=UTC_TIMESTAMP(6)
                   AND (valid_to IS NULL OR valid_to>UTC_TIMESTAMP(6))
              ) THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu conversation principal invalid';
              END IF;
              SET @imaging_ai_feishu_write=1;
              INSERT INTO imaging_ai_conversations(
                id,tenant_id,owner_user_id,title,status,source_channel,classification,
                permission_scope_id,created_at,updated_at
              ) VALUES(
                p_id,p_tenant,p_user,p_title,'active','feishu','S1',p_scope,p_created,p_created
              ) ON DUPLICATE KEY UPDATE id=id;
              SET @imaging_ai_feishu_write=0;
              SELECT owner_user_id,permission_scope_id,source_channel,classification
                INTO v_owner,v_scope,v_channel,v_class
                FROM imaging_ai_conversations WHERE id=p_id AND tenant_id=p_tenant;
              IF v_owner<>p_user OR v_scope<>p_scope OR v_channel<>'feishu' OR v_class<>'S1' THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu conversation binding conflict';
              END IF;
              SELECT BIN_TO_UUID(p_id,1) conversation_id;
            END
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_ensure_conversation"))

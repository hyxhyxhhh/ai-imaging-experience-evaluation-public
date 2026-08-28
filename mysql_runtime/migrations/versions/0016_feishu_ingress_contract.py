# ruff: noqa: E501
"""Fill the PostgreSQL-deployed Feishu ingress fact fields and idempotent write path."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision = "0016_feishu_ingress_contract"
down_revision: str | Sequence[str] | None = "0015_feishu_delivery_life"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # MySQL DDL autocommits.  A process failure after one ADD COLUMN but
    # before Alembic advances its version row must therefore be resumable.
    # Introspect the isolated runtime schema rather than requiring manual
    # cleanup of an otherwise valid partially-applied revision.
    if context.is_offline_mode():
        # Offline SQL generation has no inspectable schema.  It represents the
        # clean-schema path; the online path below remains DDL-retry safe.
        existing_columns: set[str] = set()
        existing_indexes: set[str] = set()
    else:
        bind = op.get_bind()
        inspector = sa.inspect(bind)
        existing_columns = {
            column["name"] for column in inspector.get_columns("imaging_ai_feishu_ingress")
        }
        existing_indexes = {
            index["name"] for index in inspector.get_indexes("imaging_ai_feishu_ingress")
        }
    for column in (
        sa.Column("sender_type", sa.String(20)),
        sa.Column("chat_type", sa.String(20)),
        sa.Column("schema_version", sa.String(20)),
        sa.Column("event_type", sa.String(80)),
        sa.Column("message_type", sa.String(40)),
        sa.Column("content_sha256", sa.String(64)),
    ):
        if column.name not in existing_columns:
            op.add_column("imaging_ai_feishu_ingress", column)
    for name, columns in (
        ("ix_imaging_ai_feishu_ingress_tenant_received", ["tenant_id", "received_at"]),
        ("ix_imaging_ai_feishu_ingress_app_chat", ["app_id", "chat_id", "received_at"]),
        ("ix_imaging_ai_feishu_ingress_tenant_conversation", ["tenant_id", "conversation_id"]),
        ("ix_imaging_ai_feishu_ingress_tenant_command", ["tenant_id", "command_id"]),
    ):
        if name not in existing_indexes:
            op.create_index(name, "imaging_ai_feishu_ingress", columns)
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_register_ingress"))
    op.execute(
        sa.text("""
CREATE PROCEDURE imaging_ai_feishu_register_ingress(
 IN p_id BINARY(16),IN p_event_id VARCHAR(128),IN p_message_id VARCHAR(128),IN p_app_id VARCHAR(128),IN p_tenant_key VARCHAR(128),IN p_sender_open_id VARCHAR(128),IN p_sender_type VARCHAR(20),IN p_chat_id VARCHAR(128),IN p_chat_type VARCHAR(20),IN p_schema_version VARCHAR(20),IN p_event_type VARCHAR(80),IN p_message_type VARCHAR(40),IN p_content_sha VARCHAR(64),IN p_event_hash VARCHAR(64),IN p_message_hash VARCHAR(64),IN p_trace VARCHAR(128),IN p_audit JSON)
SQL SECURITY DEFINER MODIFIES SQL DATA
proc: BEGIN
 DECLARE v_existing BINARY(16) DEFAULT NULL; DECLARE v_event_hash VARCHAR(64); DECLARE v_message_hash VARCHAR(64); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_feishu_write=0; RESIGNAL; END;
 IF p_event_hash NOT REGEXP '^[0-9a-f]{64}$' OR (p_message_hash IS NOT NULL AND p_message_hash NOT REGEXP '^[0-9a-f]{64}$') OR JSON_TYPE(p_audit)<>'OBJECT' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid Feishu ingress'; END IF;
 SELECT id,event_fingerprint,message_fingerprint INTO v_existing,v_event_hash,v_message_hash FROM imaging_ai_feishu_ingress WHERE event_id=p_event_id OR (p_message_id IS NOT NULL AND message_id=p_message_id) LIMIT 1 FOR UPDATE;
 IF v_existing IS NOT NULL THEN
   IF (v_event_hash=p_event_hash) OR (p_message_id IS NOT NULL AND v_message_hash=p_message_hash) THEN SELECT BIN_TO_UUID(v_existing,1) ingress_id,1 replay; ELSE SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu ingress idempotency conflict'; END IF;
 ELSE SET @imaging_ai_feishu_write=1;
   INSERT INTO imaging_ai_feishu_ingress(id,event_id,message_id,app_id,tenant_key,sender_open_id,sender_type,chat_id,chat_type,schema_version,event_type,message_type,content_sha256,event_fingerprint,message_fingerprint,trace_id,audit_json,received_at) VALUES(p_id,p_event_id,p_message_id,p_app_id,p_tenant_key,p_sender_open_id,p_sender_type,p_chat_id,p_chat_type,p_schema_version,p_event_type,p_message_type,p_content_sha,p_event_hash,p_message_hash,p_trace,p_audit,UTC_TIMESTAMP(6));
   SET @imaging_ai_feishu_write=0; SELECT BIN_TO_UUID(p_id,1) ingress_id,0 replay;
 END IF;
END
""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_feishu_register_ingress"))
    # The tenant/parent composite indexes can be selected by InnoDB as the
    # supporting indexes for the ingress foreign keys introduced earlier in
    # this lineage.  They must remain until that table is dropped by 0007.
    for index in (
        "ix_imaging_ai_feishu_ingress_app_chat",
        "ix_imaging_ai_feishu_ingress_tenant_received",
    ):
        op.drop_index(index, table_name="imaging_ai_feishu_ingress")
    for column in (
        "content_sha256",
        "message_type",
        "event_type",
        "schema_version",
        "chat_type",
        "sender_type",
    ):
        op.drop_column("imaging_ai_feishu_ingress", column)

# ruff: noqa: E501
"""Final prefixed runtime core; independent of mysql_poc lineage."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0001_runtime_core"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}
U = mysql.BINARY(16)
DT = mysql.DATETIME(fsp=6)


def upgrade() -> None:
    op.create_table(
        "imaging_ai_tenants",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_key", sa.String(80), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("row_version", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.Column("updated_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.UniqueConstraint("tenant_key", name="uq_imaging_ai_tenants_key"),
        sa.CheckConstraint("status IN ('active','disabled')", name="tenants_status"),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_users",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("user_key", sa.String(120), nullable=False),
        sa.Column("display_name", sa.String(160), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("row_version", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.Column("updated_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(["tenant_id"], ["imaging_ai_tenants.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_users_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "user_key", name="uq_imaging_ai_users_tenant_key"),
        sa.CheckConstraint("status IN ('active','disabled')", name="users_status"),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_roles",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.ForeignKeyConstraint(["tenant_id"], ["imaging_ai_tenants.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_roles_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_imaging_ai_roles_tenant_code"),
        sa.CheckConstraint("status IN ('active','disabled')", name="roles_status"),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_scopes",
        sa.Column("id", U, nullable=False),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("classification_clearance", sa.String(2), nullable=False),
        sa.Column("project_ids_json", mysql.JSON, nullable=False),
        sa.Column("scenario_ids_json", mysql.JSON, nullable=False),
        sa.Column("source_ids_json", mysql.JSON, nullable=False),
        sa.Column("document_ids_json", mysql.JSON, nullable=False),
        sa.Column("valid_from", DT, nullable=False),
        sa.Column("valid_to", DT),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.ForeignKeyConstraint(["tenant_id"], ["imaging_ai_tenants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        sa.CheckConstraint(
            "classification_clearance IN ('S1','S2','S3','S4')", name="scopes_clearance"
        ),
        sa.CheckConstraint("status IN ('active','disabled')", name="scopes_status"),
        sa.CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="scopes_range"),
        sa.CheckConstraint(
            "JSON_TYPE(project_ids_json) = 'ARRAY' AND JSON_TYPE(scenario_ids_json) = 'ARRAY' AND JSON_TYPE(source_ids_json) = 'ARRAY' AND JSON_TYPE(document_ids_json) = 'ARRAY'",
            name="scopes_arrays",
        ),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_user_role_guards",
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("user_id", U, nullable=False),
        sa.Column("role_id", U, nullable=False),
        sa.Column("permission_scope_id", U, nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "user_id", "role_id", "permission_scope_id"),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_user_roles",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("user_id", U, nullable=False),
        sa.Column("role_id", U, nullable=False),
        sa.Column("permission_scope_id", U, nullable=False),
        sa.Column("valid_from", DT, nullable=False),
        sa.Column("valid_to", DT),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["imaging_ai_users.tenant_id", "imaging_ai_users.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "role_id"],
            ["imaging_ai_roles.tenant_id", "imaging_ai_roles.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_scopes.tenant_id", "imaging_ai_scopes.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("status IN ('active','revoked')", name="user_roles_status"),
        sa.CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="user_roles_range"),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_conversations",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("owner_user_id", U, nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source_channel", sa.String(20), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("permission_scope_id", U, nullable=False),
        sa.Column("last_message_at", DT),
        sa.Column("row_version", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.Column("updated_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.Column("archived_at", DT),
        sa.ForeignKeyConstraint(
            ["tenant_id", "owner_user_id"],
            ["imaging_ai_users.tenant_id", "imaging_ai_users.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_scopes.tenant_id", "imaging_ai_scopes.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_conversations_tenant_id_id"),
        sa.CheckConstraint("status IN ('active','archived')", name="conversations_status"),
        sa.CheckConstraint(
            "source_channel IN ('web','feishu','cli','mcp')", name="conversations_channel"
        ),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')", name="conversations_classification"
        ),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_conversation_messages",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("conversation_id", U, nullable=False),
        sa.Column("role", sa.String(30), nullable=False),
        sa.Column("message_type", sa.String(40), nullable=False),
        sa.Column("content_json", mysql.JSON, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("permission_scope_id", U, nullable=False),
        sa.Column("correlation_id", sa.String(128), nullable=False),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["imaging_ai_conversations.tenant_id", "imaging_ai_conversations.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_scopes.tenant_id", "imaging_ai_scopes.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')", name="messages_classification"
        ),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_jobs",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("job_type", sa.String(120), nullable=False),
        sa.Column("payload_json", mysql.JSON, nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("priority", sa.Integer, nullable=False, server_default="0"),
        sa.Column("available_at", DT, nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer, nullable=False),
        sa.Column("lease_owner", sa.String(120)),
        sa.Column("lease_until", DT),
        sa.Column("lease_token", U),
        sa.Column("heartbeat_at", DT),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("error_code", sa.String(120)),
        sa.Column("row_version", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.Column("updated_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(["tenant_id"], ["imaging_ai_tenants.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_jobs_tenant_id_id"),
        sa.UniqueConstraint("idempotency_key", name="uq_imaging_ai_jobs_idempotency"),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','dead','cancelled')",
            name="jobs_status",
        ),
        sa.CheckConstraint(
            "attempt >= 0 AND attempt <= max_attempts AND max_attempts > 0", name="jobs_attempt"
        ),
        sa.CheckConstraint("request_fingerprint REGEXP '^[0-9a-f]{64}$'", name="jobs_fingerprint"),
        **OPTIONS,
    )
    op.create_index(
        "ix_imaging_ai_jobs_claim",
        "imaging_ai_jobs",
        ["tenant_id", "status", "available_at", "priority", "created_at"],
    )
    # The eligibility predicate contains a queued/expired-lease OR.  Put the
    # deterministic queue order before that residual predicate so MySQL can
    # scan it in order and SKIP LOCKED can advance beyond a locked first row.
    op.create_index(
        "ix_imaging_ai_jobs_claim_order",
        "imaging_ai_jobs",
        ["tenant_id", sa.text("priority DESC"), "created_at", "id", "status", "available_at"],
    )
    # High-risk writes are implemented by the Python runtime UoW.  Schema
    # migrations intentionally create only native MySQL objects so the formal
    # runtime can deploy under accounts without routine privileges.


def _procedures() -> None:
    op.execute(
        sa.text(
            """
    CREATE PROCEDURE imaging_ai_grant_user_role(
      IN p_id BINARY(16), IN p_tenant BINARY(16), IN p_user BINARY(16),
      IN p_role BINARY(16), IN p_scope BINARY(16), IN p_from DATETIME(6), IN p_to DATETIME(6)
    ) SQL SECURITY DEFINER MODIFIES SQL DATA
    proc: BEGIN
      IF p_to IS NOT NULL AND p_to <= p_from THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid role range'; END IF;
      INSERT IGNORE INTO imaging_ai_user_role_guards VALUES(p_tenant,p_user,p_role,p_scope);
      SELECT user_id INTO @guard FROM imaging_ai_user_role_guards WHERE tenant_id=p_tenant AND user_id=p_user AND role_id=p_role AND permission_scope_id=p_scope FOR UPDATE;
      IF EXISTS(SELECT 1 FROM imaging_ai_user_roles WHERE tenant_id=p_tenant AND user_id=p_user AND role_id=p_role AND permission_scope_id=p_scope AND status='active' AND valid_from < COALESCE(p_to, '9999-12-31 23:59:59.999999') AND COALESCE(valid_to, '9999-12-31 23:59:59.999999') > p_from) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='active user role interval overlaps';
      END IF;
      INSERT INTO imaging_ai_user_roles(id,tenant_id,user_id,role_id,permission_scope_id,valid_from,valid_to,status) VALUES(p_id,p_tenant,p_user,p_role,p_scope,p_from,p_to,'active');
    END
    """
        )
    )
    op.execute(
        sa.text("""
    CREATE PROCEDURE imaging_ai_enqueue_message_command(
      IN p_job_id BINARY(16), IN p_tenant_id BINARY(16), IN p_payload JSON,
      IN p_idempotency_key VARCHAR(160), IN p_request_fingerprint VARCHAR(64)
    ) SQL SECURITY DEFINER MODIFIES SQL DATA
    proc: BEGIN
      DECLARE v_conversation BINARY(16); DECLARE v_owner BINARY(16); DECLARE v_scope BINARY(16); DECLARE v_classification VARCHAR(2); DECLARE v_channel VARCHAR(20);
      IF JSON_TYPE(p_payload) <> 'OBJECT' OR JSON_LENGTH(p_payload) <> 7 OR JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.schemaVersion')) <> 'message-command.v1' OR JSON_CONTAINS_PATH(p_payload,'all','$.conversationId','$.ownerUserId','$.userMessageId','$.assistantMessageId','$.requestHash','$.pageContext') <> 1 OR JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.requestHash')) NOT REGEXP '^[0-9a-f]{64}$' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid message-command.v1 payload';
      END IF;
      SET v_conversation=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.conversationId')),1); SET v_owner=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.ownerUserId')),1);
      SET @imaging_ai_command_user_message=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.userMessageId')),1);
      SET @imaging_ai_command_assistant_message=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.assistantMessageId')),1);
      SELECT owner_user_id,permission_scope_id,classification,source_channel INTO v_owner,v_scope,v_classification,v_channel FROM imaging_ai_conversations WHERE tenant_id=p_tenant_id AND id=v_conversation AND owner_user_id=v_owner AND status='active' FOR UPDATE;
      IF v_scope IS NULL OR v_channel NOT IN ('web','feishu','cli','mcp') OR NOT EXISTS(SELECT 1 FROM imaging_ai_scopes WHERE tenant_id=p_tenant_id AND id=v_scope AND status='active' AND valid_from <= UTC_TIMESTAMP(6) AND (valid_to IS NULL OR valid_to > UTC_TIMESTAMP(6)) AND FIELD(classification_clearance,'S1','S2','S3','S4') >= FIELD(v_classification,'S1','S2','S3','S4')) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='message command parent validation failed'; END IF;
      INSERT INTO imaging_ai_jobs(id,tenant_id,job_type,payload_json,status,priority,available_at,attempt,max_attempts,idempotency_key,request_fingerprint) VALUES(p_job_id,p_tenant_id,'message-command.v1',p_payload,'queued',0,UTC_TIMESTAMP(6),0,3,p_idempotency_key,p_request_fingerprint) ON DUPLICATE KEY UPDATE id=id;
    END
    """)
    )


def downgrade() -> None:
    for table in (
        "imaging_ai_jobs",
        "imaging_ai_conversation_messages",
        "imaging_ai_conversations",
        "imaging_ai_user_roles",
        "imaging_ai_user_role_guards",
        "imaging_ai_scopes",
        "imaging_ai_roles",
        "imaging_ai_users",
        "imaging_ai_tenants",
    ):
        op.drop_table(table)

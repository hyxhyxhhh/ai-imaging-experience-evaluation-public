# ruff: noqa: E501
"""Formal MySQL equivalent of the PostgreSQL Dify orchestration turn binding."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0006_runtime_dify_turns"
down_revision: str | Sequence[str] | None = "0005_runtime_scoring_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}
U = mysql.BINARY(16)
TURNS = "imaging_ai_dify_orchestration_turns"
GUARDS = "imaging_ai_dify_provider_guards"


def upgrade() -> None:
    op.create_table(
        GUARDS,
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("provider_conversation_id", sa.String(128), nullable=False),
        sa.Column("owner_user_id", U),
        sa.Column("conversation_id", U),
        sa.Column("conversation_ref", sa.String(42)),
        sa.PrimaryKeyConstraint("tenant_id", "provider_conversation_id"),
        **OPTIONS,
    )
    op.create_table(
        TURNS,
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("owner_user_id", U, nullable=False),
        sa.Column("permission_scope_id", U, nullable=False),
        sa.Column("conversation_id", U, nullable=False),
        sa.Column("user_message_id", U, nullable=False),
        sa.Column("assistant_message_id", U, nullable=False),
        sa.Column("turn_ref", sa.String(128), nullable=False),
        sa.Column("conversation_ref", sa.String(42), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("source_capability", sa.String(40)),
        sa.Column("query_intent", sa.String(40)),
        sa.Column("result_id", U),
        sa.Column("run_status_job_id", U),
        sa.Column("provider_conversation_id", sa.String(128)),
        sa.Column("provider_message_id", sa.String(128)),
        sa.Column("provider_task_id", sa.String(128)),
        sa.Column(
            "provider_task_id_missing_legacy",
            mysql.BOOLEAN,
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("UTC_TIMESTAMP(6)"),
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("UTC_TIMESTAMP(6)"),
        ),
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
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["imaging_ai_conversations.tenant_id", "imaging_ai_conversations.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "result_id"],
            ["imaging_ai_scoring_results.tenant_id", "imaging_ai_scoring_results.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_status_job_id"],
            ["imaging_ai_jobs.tenant_id", "imaging_ai_jobs.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_dify_turn_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "turn_ref", name="uq_imaging_ai_dify_turn_tenant_ref"),
        sa.UniqueConstraint(
            "tenant_id", "provider_message_id", name="uq_imaging_ai_dify_turn_provider_message"
        ),
        sa.UniqueConstraint(
            "tenant_id", "provider_task_id", name="uq_imaging_ai_dify_turn_provider_task"
        ),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')", name="dify_turn_classification"
        ),
        sa.CheckConstraint(
            "status IN ('pending','dispatching','completed','failed')", name="dify_turn_status"
        ),
        sa.CheckConstraint(
            "(result_id IS NULL AND run_status_job_id IS NULL AND source_capability IS NULL AND query_intent IS NULL) OR ((result_id IS NULL) <> (run_status_job_id IS NULL) AND source_capability IS NOT NULL AND query_intent IS NOT NULL)",
            name="dify_turn_result_binding",
        ),
        sa.CheckConstraint(
            "(status='completed' AND provider_conversation_id IS NOT NULL AND provider_message_id IS NOT NULL AND provider_task_id IS NOT NULL AND provider_task_id_missing_legacy=0) OR (status <> 'completed' AND provider_conversation_id IS NULL AND provider_message_id IS NULL AND provider_task_id IS NULL AND provider_task_id_missing_legacy=0)",
            name="dify_turn_provider_binding",
        ),
        **OPTIONS,
    )
    for name, columns in (
        ("ix_imaging_ai_dify_turn_owner", ["tenant_id", "owner_user_id"]),
        ("ix_imaging_ai_dify_turn_conversation", ["tenant_id", "conversation_id", "created_at"]),
        ("ix_imaging_ai_dify_turn_scope", ["tenant_id", "permission_scope_id"]),
        ("ix_imaging_ai_dify_turn_result", ["tenant_id", "result_id"]),
    ):
        op.create_index(name, TURNS, columns)
    _triggers()
    _procedures()


def _triggers() -> None:
    for event in ("INSERT", "UPDATE", "DELETE"):
        op.execute(
            sa.text(f"""CREATE TRIGGER trg_{TURNS}_{event.lower()}_gate BEFORE {event} ON {TURNS} FOR EACH ROW BEGIN
          IF COALESCE(@imaging_ai_dify_write,0) <> 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify turns require controlled procedure'; END IF;
        END""")
        )
    # Do not allow a later parent drift to invalidate the immutable audit turn.
    op.execute(
        sa.text(f"""CREATE TRIGGER trg_imaging_ai_conversations_dify_boundary BEFORE UPDATE ON imaging_ai_conversations FOR EACH ROW BEGIN
      IF EXISTS(SELECT 1 FROM {TURNS} t WHERE t.tenant_id=NEW.tenant_id AND t.conversation_id=NEW.id AND (t.owner_user_id<>NEW.owner_user_id OR t.permission_scope_id<>NEW.permission_scope_id OR t.classification<>NEW.classification)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conversation update conflicts with Dify turn'; END IF;
    END""")
    )
    for table, predicate, label in (
        (
            "imaging_ai_conversation_messages",
            "(user_message_id=OLD.id OR assistant_message_id=OLD.id)",
            "message",
        ),
        ("imaging_ai_jobs", "id=OLD.id", "job"),
    ):
        for event in ("UPDATE", "DELETE"):
            op.execute(
                sa.text(f"""CREATE TRIGGER trg_{table}_dify_{event.lower()} BEFORE {event} ON {table} FOR EACH ROW BEGIN
              IF EXISTS(SELECT 1 FROM {TURNS} WHERE tenant_id=OLD.tenant_id AND {predicate}) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify bound {label} is immutable'; END IF;
            END""")
            )


def _procedures() -> None:
    op.execute(
        sa.text(f"""CREATE PROCEDURE imaging_ai_dify_register_turn(
      IN p_id BINARY(16),IN p_tenant BINARY(16),IN p_owner BINARY(16),IN p_scope BINARY(16),IN p_conversation BINARY(16),IN p_user_message BINARY(16),IN p_assistant_message BINARY(16),IN p_turn_ref VARCHAR(128),IN p_conversation_ref VARCHAR(42),IN p_classification VARCHAR(2)
    ) SQL SECURITY DEFINER MODIFIES SQL DATA
    proc: BEGIN
      DECLARE v_owner BINARY(16); DECLARE v_scope BINARY(16); DECLARE v_class VARCHAR(2); DECLARE v_clearance VARCHAR(2); DECLARE v_turn BINARY(16);
      DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write=0; RESIGNAL; END;
      SELECT id INTO v_turn FROM {TURNS} WHERE tenant_id=p_tenant AND turn_ref=p_turn_ref FOR UPDATE;
      IF v_turn IS NOT NULL THEN
        IF v_turn<>p_id THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify turn binding conflicts'; END IF;
        LEAVE proc;
      END IF;
      SELECT owner_user_id,permission_scope_id,classification INTO v_owner,v_scope,v_class FROM imaging_ai_conversations WHERE tenant_id=p_tenant AND id=p_conversation FOR UPDATE;
      SELECT classification_clearance INTO v_clearance FROM imaging_ai_scopes WHERE tenant_id=p_tenant AND id=p_scope AND status='active' AND valid_from<=UTC_TIMESTAMP(6) AND (valid_to IS NULL OR valid_to>UTC_TIMESTAMP(6)) FOR UPDATE;
      IF v_owner IS NULL OR v_owner<>p_owner OR v_scope<>p_scope OR v_class<>p_classification OR v_clearance IS NULL OR FIELD(v_clearance,'S1','S2','S3','S4')<FIELD(p_classification,'S1','S2','S3','S4') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify turn conversation/scope boundary invalid'; END IF;
      IF NOT EXISTS(SELECT 1 FROM imaging_ai_jobs WHERE tenant_id=p_tenant AND id=p_id AND job_type='conversation.message.generate.v1' AND JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.ownerUserId'))=BIN_TO_UUID(p_owner,1) AND JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.conversationId'))=BIN_TO_UUID(p_conversation,1) AND JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.userMessageId'))=BIN_TO_UUID(p_user_message,1) AND JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.assistantMessageId'))=BIN_TO_UUID(p_assistant_message,1)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify turn job binding invalid'; END IF;
      IF NOT EXISTS(SELECT 1 FROM imaging_ai_conversation_messages WHERE tenant_id=p_tenant AND id=p_user_message AND conversation_id=p_conversation AND permission_scope_id=p_scope AND classification=p_classification AND role='user' AND message_type='user_text' AND correlation_id=BIN_TO_UUID(p_id,1)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify user message binding invalid'; END IF;
      SET @imaging_ai_dify_write=1;
      INSERT INTO {TURNS}(id,tenant_id,owner_user_id,permission_scope_id,conversation_id,user_message_id,assistant_message_id,turn_ref,conversation_ref,classification,status) VALUES(p_id,p_tenant,p_owner,p_scope,p_conversation,p_user_message,p_assistant_message,p_turn_ref,p_conversation_ref,p_classification,'pending');
      SET @imaging_ai_dify_write=0;
    END""")
    )
    op.execute(
        sa.text(f"""CREATE PROCEDURE imaging_ai_dify_begin_dispatch(IN p_tenant BINARY(16),IN p_owner BINARY(16),IN p_conversation BINARY(16),IN p_turn_ref VARCHAR(128)) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN
      DECLARE v_status VARCHAR(20); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write=0; RESIGNAL; END;
      SELECT status INTO v_status FROM {TURNS} WHERE tenant_id=p_tenant AND owner_user_id=p_owner AND conversation_id=p_conversation AND turn_ref=p_turn_ref FOR UPDATE;
      IF v_status<>'pending' THEN SELECT 0 accepted; ELSE SET @imaging_ai_dify_write=1; UPDATE {TURNS} SET status='dispatching',updated_at=UTC_TIMESTAMP(6) WHERE tenant_id=p_tenant AND owner_user_id=p_owner AND conversation_id=p_conversation AND turn_ref=p_turn_ref; SET @imaging_ai_dify_write=0; SELECT 1 accepted; END IF;
    END""")
    )
    op.execute(
        sa.text(f"""CREATE PROCEDURE imaging_ai_dify_bind_result(IN p_tenant BINARY(16),IN p_owner BINARY(16),IN p_conversation_ref VARCHAR(42),IN p_turn_ref VARCHAR(128),IN p_capability VARCHAR(40),IN p_intent VARCHAR(40),IN p_result BINARY(16)) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN
      DECLARE v_scope BINARY(16); DECLARE v_class VARCHAR(2); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write=0; RESIGNAL; END;
      SELECT permission_scope_id,classification INTO v_scope,v_class FROM {TURNS} WHERE tenant_id=p_tenant AND owner_user_id=p_owner AND conversation_ref=p_conversation_ref AND turn_ref=p_turn_ref AND status='dispatching' AND result_id IS NULL AND run_status_job_id IS NULL FOR UPDATE;
      IF v_scope IS NULL OR NOT EXISTS(SELECT 1 FROM imaging_ai_scoring_results WHERE tenant_id=p_tenant AND id=p_result AND owner_user_id=p_owner AND permission_scope_id=v_scope AND classification=v_class) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify result binding invalid'; END IF;
      SET @imaging_ai_dify_write=1; UPDATE {TURNS} SET result_id=p_result,source_capability=p_capability,query_intent=p_intent,updated_at=UTC_TIMESTAMP(6) WHERE tenant_id=p_tenant AND owner_user_id=p_owner AND conversation_ref=p_conversation_ref AND turn_ref=p_turn_ref; SET @imaging_ai_dify_write=0;
    END""")
    )
    op.execute(
        sa.text(f"""CREATE PROCEDURE imaging_ai_dify_bind_run_status(IN p_tenant BINARY(16),IN p_owner BINARY(16),IN p_conversation_ref VARCHAR(42),IN p_turn_ref VARCHAR(128),IN p_job BINARY(16)) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN
      DECLARE v_id BINARY(16); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write=0; RESIGNAL; END;
      SELECT id INTO v_id FROM {TURNS} WHERE tenant_id=p_tenant AND owner_user_id=p_owner AND conversation_ref=p_conversation_ref AND turn_ref=p_turn_ref AND status='dispatching' AND result_id IS NULL AND run_status_job_id IS NULL FOR UPDATE;
      IF v_id IS NULL OR NOT EXISTS(SELECT 1 FROM imaging_ai_jobs WHERE tenant_id=p_tenant AND id=p_job) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify run status binding invalid'; END IF;
      SET @imaging_ai_dify_write=1; UPDATE {TURNS} SET run_status_job_id=p_job,source_capability='context_read',query_intent='run_status',updated_at=UTC_TIMESTAMP(6) WHERE id=v_id AND tenant_id=p_tenant; SET @imaging_ai_dify_write=0;
    END""")
    )
    op.execute(
        sa.text(f"""CREATE PROCEDURE imaging_ai_dify_complete(IN p_tenant BINARY(16),IN p_owner BINARY(16),IN p_conversation BINARY(16),IN p_turn_ref VARCHAR(128),IN p_provider_conversation VARCHAR(128),IN p_provider_message VARCHAR(128),IN p_provider_task VARCHAR(128)) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN
      DECLARE v_id BINARY(16); DECLARE v_owner BINARY(16); DECLARE v_conversation BINARY(16); DECLARE v_ref VARCHAR(42); DECLARE g_owner BINARY(16); DECLARE g_conversation BINARY(16); DECLARE g_ref VARCHAR(42); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write=0; RESIGNAL; END;
      SELECT id,owner_user_id,conversation_id,conversation_ref INTO v_id,v_owner,v_conversation,v_ref FROM {TURNS} WHERE tenant_id=p_tenant AND owner_user_id=p_owner AND conversation_id=p_conversation AND turn_ref=p_turn_ref AND status='dispatching' FOR UPDATE;
      IF v_id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='illegal Dify state transition'; END IF;
      INSERT IGNORE INTO {GUARDS}(tenant_id,provider_conversation_id) VALUES(p_tenant,p_provider_conversation);
      SELECT owner_user_id,conversation_id,conversation_ref INTO g_owner,g_conversation,g_ref FROM {GUARDS} WHERE tenant_id=p_tenant AND provider_conversation_id=p_provider_conversation FOR UPDATE;
      IF g_owner IS NOT NULL AND (g_owner<>v_owner OR g_conversation<>v_conversation OR g_ref<>v_ref) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Provider conversation belongs to another local conversation'; END IF;
      IF NOT EXISTS(SELECT 1 FROM imaging_ai_conversation_messages WHERE tenant_id=p_tenant AND id=(SELECT assistant_message_id FROM {TURNS} WHERE id=v_id) AND conversation_id=v_conversation AND role='assistant' AND message_type='assistant_answer' AND correlation_id=BIN_TO_UUID(v_id,1)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify assistant message binding invalid'; END IF;
      SET @imaging_ai_dify_write=1; UPDATE {GUARDS} SET owner_user_id=v_owner,conversation_id=v_conversation,conversation_ref=v_ref WHERE tenant_id=p_tenant AND provider_conversation_id=p_provider_conversation; UPDATE {TURNS} SET status='completed',provider_conversation_id=p_provider_conversation,provider_message_id=p_provider_message,provider_task_id=p_provider_task,updated_at=UTC_TIMESTAMP(6) WHERE id=v_id; SET @imaging_ai_dify_write=0;
    END""")
    )
    op.execute(
        sa.text(f"""CREATE PROCEDURE imaging_ai_dify_fail(IN p_tenant BINARY(16),IN p_owner BINARY(16),IN p_conversation BINARY(16),IN p_turn_ref VARCHAR(128)) SQL SECURITY DEFINER MODIFIES SQL DATA BEGIN
      DECLARE v_id BINARY(16); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write=0; RESIGNAL; END;
      SELECT id INTO v_id FROM {TURNS} WHERE tenant_id=p_tenant AND owner_user_id=p_owner AND conversation_id=p_conversation AND turn_ref=p_turn_ref AND status='dispatching' FOR UPDATE;
      IF v_id IS NULL THEN SELECT 0 accepted; ELSE SET @imaging_ai_dify_write=1; UPDATE {TURNS} SET status='failed',updated_at=UTC_TIMESTAMP(6) WHERE id=v_id; SET @imaging_ai_dify_write=0; SELECT 1 accepted; END IF;
    END""")
    )


def downgrade() -> None:
    for procedure in (
        "imaging_ai_dify_fail",
        "imaging_ai_dify_complete",
        "imaging_ai_dify_bind_run_status",
        "imaging_ai_dify_bind_result",
        "imaging_ai_dify_begin_dispatch",
        "imaging_ai_dify_register_turn",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))
    for trigger in (
        "trg_imaging_ai_conversations_dify_boundary",
        "trg_imaging_ai_conversation_messages_dify_update",
        "trg_imaging_ai_conversation_messages_dify_delete",
        "trg_imaging_ai_jobs_dify_update",
        "trg_imaging_ai_jobs_dify_delete",
    ):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {trigger}"))
    for event in ("insert", "update", "delete"):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{TURNS}_{event}_gate"))
    op.drop_table(TURNS)
    op.drop_table(GUARDS)

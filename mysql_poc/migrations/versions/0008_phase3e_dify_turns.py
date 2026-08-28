# ruff: noqa: E501
"""Controlled Dify turn bindings for the local MySQL Phase 3 PoC.

Revision ID: 0008_phase3e_dify_turns
Revises: 0007_phase3c_scoring_facts
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0008_phase3e_dify_turns"
down_revision: str | Sequence[str] | None = "0007_phase3c_scoring_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}
_TURNS = "imaging_ai_phase3_dify_turns"
_GUARDS = "imaging_ai_phase3_dify_provider_guards"


def _role() -> str:
    value = op.get_context().config.attributes.get("runtime_role")
    if not isinstance(value, str):
        raise RuntimeError("validated MySQL runtime role is required")
    return value


def _database() -> str:
    value = op.get_context().config.attributes.get("database_name")
    if not isinstance(value, str):
        raise RuntimeError("validated MySQL database name is required")
    return value


def upgrade() -> None:
    op.create_table(
        _GUARDS,
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("provider_conversation_id", sa.String(128), nullable=False),
        sa.Column("owner_user_id", mysql.BINARY(16)),
        sa.Column("conversation_id", mysql.BINARY(16)),
        sa.Column("conversation_ref", sa.String(42)),
        sa.PrimaryKeyConstraint("tenant_id", "provider_conversation_id"),
        **_OPTIONS,
    )
    op.create_table(
        _TURNS,
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("owner_user_id", mysql.BINARY(16), nullable=False),
        sa.Column("permission_scope_id", mysql.BINARY(16), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("conversation_id", mysql.BINARY(16), nullable=False),
        sa.Column("user_message_id", mysql.BINARY(16), nullable=False),
        sa.Column("assistant_message_id", mysql.BINARY(16), nullable=False),
        sa.Column("turn_ref", sa.String(128), nullable=False),
        sa.Column("conversation_ref", sa.String(42), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source_capability", sa.String(40)),
        sa.Column("query_intent", sa.String(40)),
        sa.Column("result_id", mysql.BINARY(16)),
        sa.Column("run_status_job_id", mysql.BINARY(16)),
        sa.Column("provider_conversation_id", sa.String(128)),
        sa.Column("provider_message_id", sa.String(128)),
        sa.Column("provider_task_id", sa.String(128)),
        sa.CheckConstraint("classification IN ('S1','S2','S3','S4')", name="dify_classification"),
        sa.CheckConstraint(
            "status IN ('pending','dispatching','completed','failed')", name="dify_status"
        ),
        sa.CheckConstraint(
            "(result_id IS NULL) <> (run_status_job_id IS NULL) OR (result_id IS NULL AND run_status_job_id IS NULL)",
            name="dify_result_xor",
        ),
        sa.CheckConstraint(
            "(result_id IS NULL AND run_status_job_id IS NULL AND source_capability IS NULL AND query_intent IS NULL) OR ((result_id IS NOT NULL OR run_status_job_id IS NOT NULL) AND source_capability IS NOT NULL AND query_intent IS NOT NULL)",
            name="dify_result_binding",
        ),
        sa.CheckConstraint(
            "(status = 'completed' AND provider_conversation_id IS NOT NULL AND provider_message_id IS NOT NULL AND provider_task_id IS NOT NULL) OR (status <> 'completed' AND provider_conversation_id IS NULL AND provider_message_id IS NULL AND provider_task_id IS NULL)",
            name="dify_completed_provider",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_phase3_scopes.tenant_id", "imaging_ai_phase3_scopes.id"],
        ),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        sa.UniqueConstraint("tenant_id", "turn_ref"),
        sa.UniqueConstraint("tenant_id", "provider_message_id"),
        **_OPTIONS,
    )
    op.create_index("ix_phase3_dify_turn_conversation", _TURNS, ["tenant_id", "conversation_id"])
    for event in ("INSERT", "UPDATE", "DELETE"):
        op.execute(
            sa.text(
                f"CREATE TRIGGER `trg_{_TURNS}_{event.lower()}_gate` BEFORE {event} ON `{_TURNS}` FOR EACH ROW BEGIN IF COALESCE(@imaging_ai_dify_write, 0) <> 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Dify turns require a controlled procedure'; END IF; END"
            )
        )
    _create_procedures()
    if op.get_context().config.attributes.get("runtime_grant_enabled", True):
        database, role = _database(), _role()
        for table in (_TURNS, _GUARDS):
            op.execute(sa.text(f"GRANT SELECT ON `{database}`.`{table}` TO `{role}`@`127.0.0.1`"))
        for procedure in (
            "imaging_ai_phase3_dify_create",
            "imaging_ai_phase3_dify_dispatch",
            "imaging_ai_phase3_dify_complete",
            "imaging_ai_phase3_dify_fail",
        ):
            op.execute(
                sa.text(
                    f"GRANT EXECUTE ON PROCEDURE `{database}`.`{procedure}` TO `{role}`@`127.0.0.1`"
                )
            )


def _create_procedures() -> None:
    op.execute(
        sa.text("""
    CREATE PROCEDURE imaging_ai_phase3_dify_create(
        IN p_tenant BINARY(16), IN p_id BINARY(16), IN p_owner BINARY(16), IN p_scope BINARY(16), IN p_classification VARCHAR(2), IN p_conversation BINARY(16), IN p_user_message BINARY(16), IN p_assistant_message BINARY(16), IN p_turn_ref VARCHAR(128), IN p_conversation_ref VARCHAR(42)
    ) SQL SECURITY DEFINER MODIFIES SQL DATA
    proc: BEGIN
        DECLARE v_clearance VARCHAR(2); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write = NULL; RESIGNAL; END;
        INSERT IGNORE INTO imaging_ai_phase3_scope_guards (tenant_id, scope_id) VALUES (p_tenant,p_scope);
        SELECT scope_id INTO @dify_scope_guard FROM imaging_ai_phase3_scope_guards WHERE tenant_id=p_tenant AND scope_id=p_scope FOR UPDATE;
        SELECT classification_clearance INTO v_clearance FROM imaging_ai_phase3_scopes WHERE tenant_id=p_tenant AND id=p_scope AND status='active' AND valid_from <= UTC_TIMESTAMP(6) AND (valid_to IS NULL OR valid_to > UTC_TIMESTAMP(6)) FOR UPDATE;
        IF v_clearance IS NULL OR FIELD(p_classification,'S1','S2','S3','S4') > FIELD(v_clearance,'S1','S2','S3','S4') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify classification exceeds active scope clearance'; END IF;
        SET @imaging_ai_dify_write = 1;
        INSERT INTO imaging_ai_phase3_dify_turns (tenant_id,id,owner_user_id,permission_scope_id,classification,conversation_id,user_message_id,assistant_message_id,turn_ref,conversation_ref,status) VALUES (p_tenant,p_id,p_owner,p_scope,p_classification,p_conversation,p_user_message,p_assistant_message,p_turn_ref,p_conversation_ref,'pending');
        SET @imaging_ai_dify_write = NULL;
    END
    """)
    )
    op.execute(
        sa.text("""
    CREATE PROCEDURE imaging_ai_phase3_dify_dispatch(IN p_tenant BINARY(16), IN p_id BINARY(16)) SQL SECURITY DEFINER MODIFIES SQL DATA
    proc: BEGIN
        DECLARE v_status VARCHAR(20); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write = NULL; RESIGNAL; END;
        SELECT status INTO v_status FROM imaging_ai_phase3_dify_turns WHERE tenant_id=p_tenant AND id=p_id FOR UPDATE;
        IF v_status <> 'pending' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='illegal Dify state transition'; END IF;
        SET @imaging_ai_dify_write=1; UPDATE imaging_ai_phase3_dify_turns SET status='dispatching' WHERE tenant_id=p_tenant AND id=p_id; SET @imaging_ai_dify_write=NULL;
    END
    """)
    )
    op.execute(
        sa.text("""
    CREATE PROCEDURE imaging_ai_phase3_dify_complete(
        IN p_tenant BINARY(16), IN p_id BINARY(16), IN p_provider_conversation VARCHAR(128), IN p_provider_message VARCHAR(128), IN p_provider_task VARCHAR(128), IN p_capability VARCHAR(40), IN p_intent VARCHAR(40), IN p_result BINARY(16), IN p_run_job BINARY(16)
    ) SQL SECURITY DEFINER MODIFIES SQL DATA
    proc: BEGIN
        DECLARE v_status VARCHAR(20); DECLARE v_owner BINARY(16); DECLARE v_conversation BINARY(16); DECLARE v_ref VARCHAR(42); DECLARE v_guard_owner BINARY(16); DECLARE v_guard_conversation BINARY(16); DECLARE v_guard_ref VARCHAR(42); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write = NULL; RESIGNAL; END;
        IF (p_result IS NULL) = (p_run_job IS NULL) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dify completion requires exactly one result binding'; END IF;
        INSERT IGNORE INTO imaging_ai_phase3_dify_provider_guards (tenant_id,provider_conversation_id) VALUES(p_tenant,p_provider_conversation);
        SELECT owner_user_id,conversation_id,conversation_ref INTO v_guard_owner,v_guard_conversation,v_guard_ref FROM imaging_ai_phase3_dify_provider_guards WHERE tenant_id=p_tenant AND provider_conversation_id=p_provider_conversation FOR UPDATE;
        SELECT status,owner_user_id,conversation_id,conversation_ref INTO v_status,v_owner,v_conversation,v_ref FROM imaging_ai_phase3_dify_turns WHERE tenant_id=p_tenant AND id=p_id FOR UPDATE;
        IF v_status <> 'dispatching' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='illegal Dify state transition'; END IF;
        IF v_guard_owner IS NOT NULL AND (v_guard_owner <> v_owner OR v_guard_conversation <> v_conversation OR v_guard_ref <> v_ref) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Provider conversation belongs to another local conversation'; END IF;
        SET @imaging_ai_dify_write=1;
        UPDATE imaging_ai_phase3_dify_provider_guards SET owner_user_id=v_owner,conversation_id=v_conversation,conversation_ref=v_ref WHERE tenant_id=p_tenant AND provider_conversation_id=p_provider_conversation;
        UPDATE imaging_ai_phase3_dify_turns SET status='completed',provider_conversation_id=p_provider_conversation,provider_message_id=p_provider_message,provider_task_id=p_provider_task,source_capability=p_capability,query_intent=p_intent,result_id=p_result,run_status_job_id=p_run_job WHERE tenant_id=p_tenant AND id=p_id;
        SET @imaging_ai_dify_write=NULL;
    END
    """)
    )
    op.execute(
        sa.text("""
    CREATE PROCEDURE imaging_ai_phase3_dify_fail(IN p_tenant BINARY(16), IN p_id BINARY(16)) SQL SECURITY DEFINER MODIFIES SQL DATA
    proc: BEGIN
        DECLARE v_status VARCHAR(20); DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_dify_write = NULL; RESIGNAL; END;
        SELECT status INTO v_status FROM imaging_ai_phase3_dify_turns WHERE tenant_id=p_tenant AND id=p_id FOR UPDATE;
        IF v_status <> 'dispatching' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='illegal Dify state transition'; END IF;
        SET @imaging_ai_dify_write=1; UPDATE imaging_ai_phase3_dify_turns SET status='failed' WHERE tenant_id=p_tenant AND id=p_id; SET @imaging_ai_dify_write=NULL;
    END
    """)
    )


def downgrade() -> None:
    for procedure in (
        "imaging_ai_phase3_dify_fail",
        "imaging_ai_phase3_dify_complete",
        "imaging_ai_phase3_dify_dispatch",
        "imaging_ai_phase3_dify_create",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS {procedure}"))
    for event in ("INSERT", "UPDATE", "DELETE"):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS `trg_{_TURNS}_{event.lower()}_gate`"))
    op.drop_table(_TURNS)
    op.drop_table(_GUARDS)

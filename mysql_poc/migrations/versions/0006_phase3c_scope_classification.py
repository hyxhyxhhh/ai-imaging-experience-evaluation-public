# ruff: noqa: E501
"""MySQL-only scope/classification write gate.

Revision ID: 0006_phase3c_scope_gate
Revises: 0005_phase3b_user_role_timeline
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0006_phase3c_scope_gate"
down_revision: str | Sequence[str] | None = "0005_phase3b_user_role_timeline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}
_TABLES = (
    "imaging_ai_phase3_scopes",
    "imaging_ai_phase3_scope_conversations",
    "imaging_ai_phase3_scope_messages",
)


def _rank(value: str) -> str:
    return f"ELT(FIELD({value}, 'S1', 'S2', 'S3', 'S4'), 1, 2, 3, 4)"


def _runtime_role() -> str:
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
        "imaging_ai_phase3_scope_guards",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("scope_id", mysql.BINARY(16), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "scope_id"),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_conversation_guards",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("conversation_id", mysql.BINARY(16), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "conversation_id"),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_scopes",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("classification_clearance", sa.String(2), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("valid_from", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("valid_to", mysql.DATETIME(fsp=6)),
        sa.CheckConstraint(
            "classification_clearance IN ('S1', 'S2', 'S3', 'S4')",
            name="phase3_scopes_clearance_allowed",
        ),
        sa.CheckConstraint("status IN ('active', 'disabled')", name="phase3_scopes_status_allowed"),
        sa.CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="phase3_scopes_range"),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_scope_conversations",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("permission_scope_id", mysql.BINARY(16), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.CheckConstraint(
            "classification IN ('S1', 'S2', 'S3', 'S4')",
            name="phase3_scope_conversations_classification_allowed",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_phase3_scopes.tenant_id", "imaging_ai_phase3_scopes.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_scope_messages",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("conversation_id", mysql.BINARY(16), nullable=False),
        sa.Column("permission_scope_id", mysql.BINARY(16), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.CheckConstraint(
            "classification IN ('S1', 'S2', 'S3', 'S4')",
            name="phase3_scope_messages_classification_allowed",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [
                "imaging_ai_phase3_scope_conversations.tenant_id",
                "imaging_ai_phase3_scope_conversations.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_phase3_scopes.tenant_id", "imaging_ai_phase3_scopes.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        **_OPTIONS,
    )
    op.create_index(
        "ix_phase3_scope_messages_conversation",
        "imaging_ai_phase3_scope_messages",
        ["tenant_id", "conversation_id", "classification"],
    )
    op.create_index(
        "ix_phase3_scope_conversations_scope",
        "imaging_ai_phase3_scope_conversations",
        ["tenant_id", "permission_scope_id", "classification"],
    )
    op.create_index(
        "ix_phase3_scope_messages_scope",
        "imaging_ai_phase3_scope_messages",
        ["tenant_id", "permission_scope_id", "classification"],
    )
    _create_direct_dml_triggers()
    _create_procedures()
    if op.get_context().config.attributes.get("runtime_grant_enabled", True):
        role = _runtime_role()
        database = _database()
        # 0001 granted broad local-PoC DML.  Replace it with an allow-list so
        # Phase 3C tables have no direct runtime write privilege at all.
        op.execute(
            sa.text(f"REVOKE INSERT, UPDATE, DELETE ON `{database}`.* FROM `{role}`@`127.0.0.1`")
        )
        for table in (
            "imaging_ai_poc_records",
            "imaging_ai_poc_jobs",
            "imaging_ai_poc_upserts",
            "imaging_ai_phase2_tenants",
            "imaging_ai_phase2_users",
            "imaging_ai_phase2_jobs",
            "imaging_ai_phase2_conversations",
            "imaging_ai_phase2_conversation_messages",
            "imaging_ai_phase3_guard_leases",
            "imaging_ai_phase3_user_role_timeline_guards",
            "imaging_ai_phase3_user_roles",
        ):
            op.execute(
                sa.text(
                    f"GRANT INSERT, UPDATE, DELETE ON `{database}`.`{table}` "
                    f"TO `{role}`@`127.0.0.1`"
                )
            )
        for table in _TABLES:
            op.execute(sa.text(f"GRANT SELECT ON `{database}`.`{table}` TO `{role}`@`127.0.0.1`"))
        for procedure in (
            "imaging_ai_phase3_scope_upsert",
            "imaging_ai_phase3_scope_conversation_upsert",
            "imaging_ai_phase3_scope_message_upsert",
        ):
            op.execute(
                sa.text(
                    f"GRANT EXECUTE ON PROCEDURE `{database}`.`{procedure}` TO `{role}`@`127.0.0.1`"
                )
            )


def _create_direct_dml_triggers() -> None:
    for table in _TABLES:
        for event in ("INSERT", "UPDATE", "DELETE"):
            op.execute(
                sa.text(
                    f"""
                    CREATE TRIGGER `trg_{table}_{event.lower()}_gate`
                    BEFORE {event} ON `{table}` FOR EACH ROW
                    BEGIN
                        IF COALESCE(@imaging_ai_scope_write, 0) <> 1 THEN
                            SIGNAL SQLSTATE '45000'
                                SET MESSAGE_TEXT = 'scope/classification writes require a controlled procedure';
                        END IF;
                    END
                    """
                )
            )


def _create_procedures() -> None:
    op.execute(
        sa.text(
            f"""
            CREATE PROCEDURE imaging_ai_phase3_scope_upsert(
                IN p_tenant_id BINARY(16), IN p_scope_id BINARY(16),
                IN p_clearance VARCHAR(2), IN p_status VARCHAR(20),
                IN p_valid_from DATETIME(6), IN p_valid_to DATETIME(6)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
                DECLARE v_old_clearance VARCHAR(2);
                DECLARE v_exists INT DEFAULT 0;
                DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN
                    SET @imaging_ai_scope_write = NULL; RESIGNAL;
                END;
                IF p_clearance NOT IN ('S1', 'S2', 'S3', 'S4')
                   OR p_status NOT IN ('active', 'disabled')
                   OR p_valid_from IS NULL OR (p_valid_to IS NOT NULL AND p_valid_to <= p_valid_from) THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'invalid scope input';
                END IF;
                INSERT IGNORE INTO imaging_ai_phase3_scope_guards (tenant_id, scope_id)
                VALUES (p_tenant_id, p_scope_id);
                SELECT scope_id INTO @scope_guard FROM imaging_ai_phase3_scope_guards
                 WHERE tenant_id = p_tenant_id AND scope_id = p_scope_id FOR UPDATE;
                SET v_old_clearance = NULL;
                SELECT classification_clearance INTO v_old_clearance FROM imaging_ai_phase3_scopes
                 WHERE tenant_id = p_tenant_id AND id = p_scope_id FOR UPDATE;
                IF v_old_clearance IS NOT NULL AND {_rank("p_clearance")} < {_rank("v_old_clearance")} THEN
                    SELECT EXISTS(
                        SELECT 1 FROM imaging_ai_phase3_scope_conversations
                         WHERE tenant_id = p_tenant_id AND permission_scope_id = p_scope_id
                           AND {_rank("classification")} > {_rank("p_clearance")}
                        UNION ALL
                        SELECT 1 FROM imaging_ai_phase3_scope_messages
                         WHERE tenant_id = p_tenant_id AND permission_scope_id = p_scope_id
                           AND {_rank("classification")} > {_rank("p_clearance")}
                    ) INTO v_exists;
                    IF v_exists THEN
                        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'scope clearance is below an existing resource';
                    END IF;
                END IF;
                SET @imaging_ai_scope_write = 1;
                INSERT INTO imaging_ai_phase3_scopes
                    (tenant_id, id, classification_clearance, status, valid_from, valid_to)
                VALUES (p_tenant_id, p_scope_id, p_clearance, p_status, p_valid_from, p_valid_to)
                ON DUPLICATE KEY UPDATE classification_clearance = VALUES(classification_clearance),
                    status = VALUES(status), valid_from = VALUES(valid_from), valid_to = VALUES(valid_to);
                SET @imaging_ai_scope_write = NULL;
            END
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            CREATE PROCEDURE imaging_ai_phase3_scope_conversation_upsert(
                IN p_tenant_id BINARY(16), IN p_conversation_id BINARY(16),
                IN p_scope_id BINARY(16), IN p_classification VARCHAR(2)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
                DECLARE v_clearance VARCHAR(2);
                DECLARE v_messages_too_high INT DEFAULT 0;
                DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN
                    SET @imaging_ai_scope_write = NULL; RESIGNAL;
                END;
                IF p_classification NOT IN ('S1', 'S2', 'S3', 'S4') THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'invalid conversation classification';
                END IF;
                INSERT IGNORE INTO imaging_ai_phase3_scope_guards (tenant_id, scope_id)
                VALUES (p_tenant_id, p_scope_id);
                SELECT scope_id INTO @scope_guard FROM imaging_ai_phase3_scope_guards
                 WHERE tenant_id = p_tenant_id AND scope_id = p_scope_id FOR UPDATE;
                INSERT IGNORE INTO imaging_ai_phase3_conversation_guards (tenant_id, conversation_id)
                VALUES (p_tenant_id, p_conversation_id);
                SELECT conversation_id INTO @conversation_guard FROM imaging_ai_phase3_conversation_guards
                 WHERE tenant_id = p_tenant_id AND conversation_id = p_conversation_id FOR UPDATE;
                SET v_clearance = NULL;
                SELECT classification_clearance INTO v_clearance FROM imaging_ai_phase3_scopes
                 WHERE tenant_id = p_tenant_id AND id = p_scope_id AND status = 'active'
                   AND valid_from <= UTC_TIMESTAMP(6)
                   AND (valid_to IS NULL OR valid_to > UTC_TIMESTAMP(6)) FOR UPDATE;
                IF v_clearance IS NULL OR {_rank("p_classification")} > {_rank("v_clearance")} THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'resource classification exceeds active scope clearance';
                END IF;
                SELECT EXISTS(SELECT 1 FROM imaging_ai_phase3_scope_messages
                    WHERE tenant_id = p_tenant_id AND conversation_id = p_conversation_id
                      AND {_rank("classification")} > {_rank("p_classification")}) INTO v_messages_too_high;
                IF v_messages_too_high THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'conversation classification is below an existing message';
                END IF;
                SET @imaging_ai_scope_write = 1;
                INSERT INTO imaging_ai_phase3_scope_conversations
                    (tenant_id, id, permission_scope_id, classification)
                VALUES (p_tenant_id, p_conversation_id, p_scope_id, p_classification)
                ON DUPLICATE KEY UPDATE permission_scope_id = VALUES(permission_scope_id),
                    classification = VALUES(classification);
                SET @imaging_ai_scope_write = NULL;
            END
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            CREATE PROCEDURE imaging_ai_phase3_scope_message_upsert(
                IN p_tenant_id BINARY(16), IN p_message_id BINARY(16),
                IN p_conversation_id BINARY(16), IN p_scope_id BINARY(16),
                IN p_classification VARCHAR(2)
            ) SQL SECURITY DEFINER MODIFIES SQL DATA
            proc: BEGIN
                DECLARE v_clearance VARCHAR(2);
                DECLARE v_conversation_clearance VARCHAR(2);
                DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN
                    SET @imaging_ai_scope_write = NULL; RESIGNAL;
                END;
                IF p_classification NOT IN ('S1', 'S2', 'S3', 'S4') THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'invalid message classification';
                END IF;
                INSERT IGNORE INTO imaging_ai_phase3_scope_guards (tenant_id, scope_id)
                VALUES (p_tenant_id, p_scope_id);
                SELECT scope_id INTO @scope_guard FROM imaging_ai_phase3_scope_guards
                 WHERE tenant_id = p_tenant_id AND scope_id = p_scope_id FOR UPDATE;
                INSERT IGNORE INTO imaging_ai_phase3_conversation_guards (tenant_id, conversation_id)
                VALUES (p_tenant_id, p_conversation_id);
                SELECT conversation_id INTO @conversation_guard FROM imaging_ai_phase3_conversation_guards
                 WHERE tenant_id = p_tenant_id AND conversation_id = p_conversation_id FOR UPDATE;
                SET v_clearance = NULL;
                SELECT classification_clearance INTO v_clearance FROM imaging_ai_phase3_scopes
                 WHERE tenant_id = p_tenant_id AND id = p_scope_id AND status = 'active'
                   AND valid_from <= UTC_TIMESTAMP(6)
                   AND (valid_to IS NULL OR valid_to > UTC_TIMESTAMP(6)) FOR UPDATE;
                SET v_conversation_clearance = NULL;
                SELECT classification INTO v_conversation_clearance FROM imaging_ai_phase3_scope_conversations
                 WHERE tenant_id = p_tenant_id AND id = p_conversation_id FOR UPDATE;
                IF v_clearance IS NULL OR v_conversation_clearance IS NULL
                   OR {_rank("p_classification")} > {_rank("v_clearance")}
                   OR {_rank("p_classification")} > {_rank("v_conversation_clearance")} THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'message classification violates scope or conversation';
                END IF;
                SET @imaging_ai_scope_write = 1;
                INSERT INTO imaging_ai_phase3_scope_messages
                    (tenant_id, id, conversation_id, permission_scope_id, classification)
                VALUES (p_tenant_id, p_message_id, p_conversation_id, p_scope_id, p_classification)
                ON DUPLICATE KEY UPDATE conversation_id = VALUES(conversation_id),
                    permission_scope_id = VALUES(permission_scope_id), classification = VALUES(classification);
                SET @imaging_ai_scope_write = NULL;
            END
            """
        )
    )


def downgrade() -> None:
    for procedure in (
        "imaging_ai_phase3_scope_message_upsert",
        "imaging_ai_phase3_scope_conversation_upsert",
        "imaging_ai_phase3_scope_upsert",
    ):
        op.execute(sa.text(f"DROP PROCEDURE IF EXISTS `{procedure}`"))
    for table in _TABLES:
        for event in ("INSERT", "UPDATE", "DELETE"):
            op.execute(sa.text(f"DROP TRIGGER IF EXISTS `trg_{table}_{event.lower()}_gate`"))
    op.drop_table("imaging_ai_phase3_scope_messages")
    op.drop_table("imaging_ai_phase3_scope_conversations")
    op.drop_table("imaging_ai_phase3_scopes")
    op.drop_table("imaging_ai_phase3_conversation_guards")
    op.drop_table("imaging_ai_phase3_scope_guards")

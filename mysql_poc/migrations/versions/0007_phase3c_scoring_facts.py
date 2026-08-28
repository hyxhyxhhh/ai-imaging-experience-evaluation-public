# ruff: noqa: E501
"""Append-only scoring fact bundle behind an EXECUTE-only procedure.

Revision ID: 0007_phase3c_scoring_facts
Revises: 0006_phase3c_scope_gate
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0007_phase3c_scoring_facts"
down_revision: str | Sequence[str] | None = "0006_phase3c_scope_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}
_TABLES = (
    "imaging_ai_phase3_scoring_sources",
    "imaging_ai_phase3_scoring_rules",
    "imaging_ai_phase3_scoring_measurements",
    "imaging_ai_phase3_scoring_results",
    "imaging_ai_phase3_scoring_evidence",
)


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
        "imaging_ai_phase3_scoring_sources",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("permission_scope_id", mysql.BINARY(16), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("source_key", sa.String(120), nullable=False),
        sa.Column("source_json", mysql.JSON(), nullable=False),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')", name="phase3_scoring_source_classification"
        ),
        sa.CheckConstraint("JSON_TYPE(source_json) = 'OBJECT'", name="phase3_scoring_source_json"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_phase3_scopes.tenant_id", "imaging_ai_phase3_scopes.id"],
        ),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        sa.UniqueConstraint("tenant_id", "source_key"),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_scoring_rules",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("source_id", mysql.BINARY(16), nullable=False),
        sa.Column("rule_key", sa.String(120), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.Column("dsl_json", mysql.JSON(), nullable=False),
        sa.CheckConstraint("JSON_TYPE(dsl_json) = 'OBJECT'", name="phase3_scoring_rule_json"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["imaging_ai_phase3_scoring_sources.tenant_id", "imaging_ai_phase3_scoring_sources.id"],
        ),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        sa.UniqueConstraint("tenant_id", "rule_key", "version"),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_scoring_measurements",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("source_id", mysql.BINARY(16), nullable=False),
        sa.Column("measurement_key", sa.String(140), nullable=False),
        sa.Column("measurement_json", mysql.JSON(), nullable=False),
        sa.CheckConstraint(
            "JSON_TYPE(measurement_json) = 'OBJECT'", name="phase3_scoring_measurement_json"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["imaging_ai_phase3_scoring_sources.tenant_id", "imaging_ai_phase3_scoring_sources.id"],
        ),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        sa.UniqueConstraint("tenant_id", "measurement_key"),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_scoring_results",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("permission_scope_id", mysql.BINARY(16), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("source_id", mysql.BINARY(16), nullable=False),
        sa.Column("rule_id", mysql.BINARY(16), nullable=False),
        sa.Column("idempotency_key", sa.String(180), nullable=False),
        sa.Column("result_json", mysql.JSON(), nullable=False),
        sa.Column("supersedes_result_id", mysql.BINARY(16)),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')", name="phase3_scoring_result_classification"
        ),
        sa.CheckConstraint("JSON_TYPE(result_json) = 'OBJECT'", name="phase3_scoring_result_json"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_phase3_scopes.tenant_id", "imaging_ai_phase3_scopes.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["imaging_ai_phase3_scoring_sources.tenant_id", "imaging_ai_phase3_scoring_sources.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "rule_id"],
            ["imaging_ai_phase3_scoring_rules.tenant_id", "imaging_ai_phase3_scoring_rules.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "supersedes_result_id"],
            ["imaging_ai_phase3_scoring_results.tenant_id", "imaging_ai_phase3_scoring_results.id"],
        ),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        sa.UniqueConstraint("tenant_id", "idempotency_key"),
        **_OPTIONS,
    )
    op.create_table(
        "imaging_ai_phase3_scoring_evidence",
        sa.Column("tenant_id", mysql.BINARY(16), nullable=False),
        sa.Column("id", mysql.BINARY(16), nullable=False),
        sa.Column("result_id", mysql.BINARY(16), nullable=False),
        sa.Column("evidence_key", sa.String(180), nullable=False),
        sa.Column("source_id", mysql.BINARY(16), nullable=False),
        sa.Column("rule_id", mysql.BINARY(16), nullable=False),
        sa.Column("measurement_id", mysql.BINARY(16), nullable=False),
        sa.Column("locator", sa.String(300), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "result_id"],
            ["imaging_ai_phase3_scoring_results.tenant_id", "imaging_ai_phase3_scoring_results.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["imaging_ai_phase3_scoring_sources.tenant_id", "imaging_ai_phase3_scoring_sources.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "rule_id"],
            ["imaging_ai_phase3_scoring_rules.tenant_id", "imaging_ai_phase3_scoring_rules.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "measurement_id"],
            [
                "imaging_ai_phase3_scoring_measurements.tenant_id",
                "imaging_ai_phase3_scoring_measurements.id",
            ],
        ),
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        sa.UniqueConstraint("tenant_id", "result_id", "evidence_key"),
        **_OPTIONS,
    )
    for table in _TABLES:
        for event in ("INSERT", "UPDATE", "DELETE"):
            op.execute(
                sa.text(
                    f"CREATE TRIGGER `trg_{table}_{event.lower()}_gate` BEFORE {event} ON `{table}` FOR EACH ROW BEGIN IF COALESCE(@imaging_ai_scoring_write, 0) <> 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'scoring facts require a controlled procedure'; END IF; END"
                )
            )
    op.execute(
        sa.text("""
        CREATE PROCEDURE imaging_ai_phase3_scoring_append_bundle(
            IN p_tenant BINARY(16), IN p_scope BINARY(16), IN p_classification VARCHAR(2),
            IN p_source BINARY(16), IN p_rule BINARY(16), IN p_measurement BINARY(16), IN p_result BINARY(16), IN p_evidence BINARY(16),
            IN p_source_key VARCHAR(120), IN p_rule_key VARCHAR(120), IN p_measurement_key VARCHAR(140), IN p_idempotency_key VARCHAR(180),
            IN p_source_json JSON, IN p_rule_json JSON, IN p_measurement_json JSON, IN p_result_json JSON, IN p_supersedes BINARY(16)
        ) SQL SECURITY DEFINER MODIFIES SQL DATA
        proc: BEGIN
            DECLARE v_clearance VARCHAR(2);
            DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_scoring_write = NULL; RESIGNAL; END;
            INSERT IGNORE INTO imaging_ai_phase3_scope_guards (tenant_id, scope_id) VALUES (p_tenant, p_scope);
            SELECT scope_id INTO @scope_guard FROM imaging_ai_phase3_scope_guards WHERE tenant_id=p_tenant AND scope_id=p_scope FOR UPDATE;
            SET v_clearance = NULL;
            SELECT classification_clearance INTO v_clearance FROM imaging_ai_phase3_scopes WHERE tenant_id=p_tenant AND id=p_scope AND status='active' AND valid_from <= UTC_TIMESTAMP(6) AND (valid_to IS NULL OR valid_to > UTC_TIMESTAMP(6)) FOR UPDATE;
            IF v_clearance IS NULL OR FIELD(p_classification,'S1','S2','S3','S4') > FIELD(v_clearance,'S1','S2','S3','S4') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scoring classification exceeds active scope clearance'; END IF;
            SET @imaging_ai_scoring_write = 1;
            INSERT INTO imaging_ai_phase3_scoring_sources VALUES (p_tenant,p_source,p_scope,p_classification,p_source_key,p_source_json);
            INSERT INTO imaging_ai_phase3_scoring_rules VALUES (p_tenant,p_rule,p_source,p_rule_key,'v1',p_rule_json);
            INSERT INTO imaging_ai_phase3_scoring_measurements VALUES (p_tenant,p_measurement,p_source,p_measurement_key,p_measurement_json);
            INSERT INTO imaging_ai_phase3_scoring_results VALUES (p_tenant,p_result,p_scope,p_classification,p_source,p_rule,p_idempotency_key,p_result_json,p_supersedes);
            INSERT INTO imaging_ai_phase3_scoring_evidence VALUES (p_tenant,p_evidence,p_result,'evidence:primary',p_source,p_rule,p_measurement,'controlled-bundle');
            SET @imaging_ai_scoring_write = NULL;
        END
    """)
    )
    if op.get_context().config.attributes.get("runtime_grant_enabled", True):
        database, role = _database(), _role()
        for table in _TABLES:
            op.execute(sa.text(f"GRANT SELECT ON `{database}`.`{table}` TO `{role}`@`127.0.0.1`"))
        op.execute(
            sa.text(
                f"GRANT EXECUTE ON PROCEDURE `{database}`.`imaging_ai_phase3_scoring_append_bundle` TO `{role}`@`127.0.0.1`"
            )
        )


def downgrade() -> None:
    op.execute(sa.text("DROP PROCEDURE IF EXISTS imaging_ai_phase3_scoring_append_bundle"))
    for table in _TABLES:
        for event in ("INSERT", "UPDATE", "DELETE"):
            op.execute(sa.text(f"DROP TRIGGER IF EXISTS `trg_{table}_{event.lower()}_gate`"))
    for table in reversed(_TABLES):
        op.drop_table(table)

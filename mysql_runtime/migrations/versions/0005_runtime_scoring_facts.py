# ruff: noqa: E501
"""Formal MySQL runtime scoring facts matching the current PostgreSQL slice."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0005_runtime_scoring_facts"
down_revision: str | Sequence[str] | None = "0004_runtime_job_procedures"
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
        "imaging_ai_scoring_sources",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("permission_scope_id", U, nullable=False),
        sa.Column("source_key", sa.String(120), nullable=False),
        sa.Column("file_name", sa.String(240), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("sheet_name", sa.String(160), nullable=False),
        sa.Column("test_case_id", sa.String(120), nullable=False),
        sa.Column("authority_status", sa.String(40), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("published_at", DT, nullable=False),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(["tenant_id"], ["imaging_ai_tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            ["imaging_ai_scopes.tenant_id", "imaging_ai_scopes.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_scoring_sources_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "source_key", name="uq_imaging_ai_scoring_sources_tenant_key"
        ),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')", name="scoring_sources_classification"
        ),
        sa.CheckConstraint(
            "authority_status = 'department_approved'", name="scoring_sources_authority"
        ),
        sa.CheckConstraint("sha256 REGEXP '^[0-9A-F]{64}$'", name="scoring_sources_sha256"),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_scoring_rules",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("source_id", U, nullable=False),
        sa.Column("rule_key", sa.String(120), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.Column("source_cell", sa.String(16), nullable=False),
        sa.Column("rule_hash", sa.String(64), nullable=False),
        sa.Column("publication_status", sa.String(40), nullable=False),
        sa.Column("executable", mysql.BOOLEAN, nullable=False),
        sa.Column("dsl_json", mysql.JSON, nullable=False),
        sa.Column("source_text", sa.Text, nullable=False),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(["tenant_id"], ["imaging_ai_tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["imaging_ai_scoring_sources.tenant_id", "imaging_ai_scoring_sources.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_scoring_rules_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "rule_key", "version", name="uq_imaging_ai_scoring_rules_version"
        ),
        sa.CheckConstraint(
            "publication_status IN ('published','registered_not_executable')",
            name="scoring_rules_status",
        ),
        sa.CheckConstraint("rule_hash REGEXP '^[0-9a-f]{64}$'", name="scoring_rules_hash"),
        sa.CheckConstraint("JSON_TYPE(dsl_json) = 'OBJECT'", name="scoring_rules_dsl"),
        sa.CheckConstraint(
            "(executable AND publication_status='published') OR ((NOT executable) AND publication_status='registered_not_executable')",
            name="scoring_rules_matrix",
        ),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_scoring_measurements",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("source_id", U, nullable=False),
        sa.Column("measurement_key", sa.String(140), nullable=False),
        sa.Column("subject", sa.String(120), nullable=False),
        sa.Column("run_label", sa.String(80), nullable=False),
        sa.Column("maximum_dropped_frames", sa.Integer),
        sa.Column("generic_continuous_drop_count", sa.Integer),
        sa.Column("source_cell", sa.String(16), nullable=False),
        sa.Column("source_text_hash", sa.String(64), nullable=False),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(["tenant_id"], ["imaging_ai_tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["imaging_ai_scoring_sources.tenant_id", "imaging_ai_scoring_sources.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "tenant_id", "id", name="uq_imaging_ai_scoring_measurements_tenant_id_id"
        ),
        sa.UniqueConstraint(
            "tenant_id", "measurement_key", name="uq_imaging_ai_scoring_measurements_key"
        ),
        sa.CheckConstraint(
            "maximum_dropped_frames IS NULL OR maximum_dropped_frames >= 0",
            name="scoring_measurements_frames",
        ),
        sa.CheckConstraint(
            "source_text_hash REGEXP '^[0-9a-f]{64}$'", name="scoring_measurements_hash"
        ),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_scoring_results",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("owner_user_id", U, nullable=False),
        sa.Column("permission_scope_id", U, nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("query_kind", sa.String(20), nullable=False),
        sa.Column("idempotency_key", sa.String(180), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("calculation_hash", sa.String(64), nullable=False),
        sa.Column("result_json", mysql.JSON, nullable=False),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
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
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_scoring_results_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_imaging_ai_scoring_results_idempotency"
        ),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')", name="scoring_results_classification"
        ),
        sa.CheckConstraint(
            "query_kind IN ('score','comparison','explanation','quality')",
            name="scoring_results_kind",
        ),
        sa.CheckConstraint(
            "calculation_hash REGEXP '^[0-9a-f]{64}$'", name="scoring_results_calculation_hash"
        ),
        sa.CheckConstraint(
            "request_fingerprint REGEXP '^[0-9a-f]{64}$'", name="scoring_results_fingerprint"
        ),
        sa.CheckConstraint("JSON_TYPE(result_json) = 'OBJECT'", name="scoring_results_json"),
        **OPTIONS,
    )
    op.create_table(
        "imaging_ai_scoring_evidence",
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("result_id", U, nullable=False),
        sa.Column("evidence_key", sa.String(180), nullable=False),
        sa.Column("source_id", U, nullable=False),
        sa.Column("rule_id", U, nullable=False),
        sa.Column("measurement_id", U, nullable=False),
        sa.Column("locator", sa.String(300), nullable=False),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "result_id"],
            ["imaging_ai_scoring_results.tenant_id", "imaging_ai_scoring_results.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["imaging_ai_scoring_sources.tenant_id", "imaging_ai_scoring_sources.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "rule_id"],
            ["imaging_ai_scoring_rules.tenant_id", "imaging_ai_scoring_rules.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "measurement_id"],
            ["imaging_ai_scoring_measurements.tenant_id", "imaging_ai_scoring_measurements.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "result_id",
            "evidence_key",
            name="uq_imaging_ai_scoring_evidence_result_key",
        ),
        **OPTIONS,
    )
    for name, table, columns in (
        (
            "ix_imaging_ai_scoring_sources_scope",
            "imaging_ai_scoring_sources",
            ["tenant_id", "permission_scope_id"],
        ),
        (
            "ix_imaging_ai_scoring_rules_source",
            "imaging_ai_scoring_rules",
            ["tenant_id", "source_id"],
        ),
        (
            "ix_imaging_ai_scoring_measurements_subject",
            "imaging_ai_scoring_measurements",
            ["tenant_id", "subject"],
        ),
        (
            "ix_imaging_ai_scoring_measurements_source",
            "imaging_ai_scoring_measurements",
            ["tenant_id", "source_id"],
        ),
        (
            "ix_imaging_ai_scoring_results_owner",
            "imaging_ai_scoring_results",
            ["tenant_id", "owner_user_id", "created_at"],
        ),
        (
            "ix_imaging_ai_scoring_results_scope",
            "imaging_ai_scoring_results",
            ["tenant_id", "permission_scope_id"],
        ),
        (
            "ix_imaging_ai_scoring_evidence_result",
            "imaging_ai_scoring_evidence",
            ["tenant_id", "result_id"],
        ),
        (
            "ix_imaging_ai_scoring_evidence_source",
            "imaging_ai_scoring_evidence",
            ["tenant_id", "source_id"],
        ),
        (
            "ix_imaging_ai_scoring_evidence_rule",
            "imaging_ai_scoring_evidence",
            ["tenant_id", "rule_id"],
        ),
        (
            "ix_imaging_ai_scoring_evidence_measurement",
            "imaging_ai_scoring_evidence",
            ["tenant_id", "measurement_id"],
        ),
    ):
        op.create_index(name, table, columns)
    # Append-only and clearance validation are enforced by the transaction-bound
    # Python scoring repository; no trigger or routine privilege is required.


def _triggers() -> None:
    for table in (
        "imaging_ai_scoring_sources",
        "imaging_ai_scoring_rules",
        "imaging_ai_scoring_measurements",
        "imaging_ai_scoring_results",
        "imaging_ai_scoring_evidence",
    ):
        for event in ("INSERT", "UPDATE", "DELETE"):
            op.execute(
                sa.text(f"""
                CREATE TRIGGER trg_{table}_{event.lower()}_gate BEFORE {event} ON {table} FOR EACH ROW
                BEGIN
                  IF COALESCE(@imaging_ai_scoring_write, 0) <> 1 THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scoring facts require controlled procedure';
                  END IF;
                  IF '{event}' IN ('UPDATE','DELETE') THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='published scoring facts are immutable';
                  END IF;
                END
            """)
            )
    op.execute(
        sa.text("""
        CREATE TRIGGER trg_imaging_ai_scopes_scoring_clearance
        BEFORE UPDATE ON imaging_ai_scopes FOR EACH ROW
        BEGIN
          IF FIELD(NEW.classification_clearance,'S1','S2','S3','S4') < FIELD(OLD.classification_clearance,'S1','S2','S3','S4')
             AND (EXISTS(SELECT 1 FROM imaging_ai_scoring_sources WHERE tenant_id=NEW.tenant_id AND permission_scope_id=NEW.id AND FIELD(classification,'S1','S2','S3','S4') > FIELD(NEW.classification_clearance,'S1','S2','S3','S4'))
                  OR EXISTS(SELECT 1 FROM imaging_ai_scoring_results WHERE tenant_id=NEW.tenant_id AND permission_scope_id=NEW.id AND FIELD(classification,'S1','S2','S3','S4') > FIELD(NEW.classification_clearance,'S1','S2','S3','S4'))) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope clearance would invalidate scoring facts';
          END IF;
        END
    """)
    )


def _procedures() -> None:
    op.execute(
        sa.text("""
        CREATE PROCEDURE imaging_ai_seed_scoring_facts(
          IN p_tenant BINARY(16), IN p_scope BINARY(16), IN p_classification VARCHAR(2),
          IN p_source JSON, IN p_rules JSON, IN p_measurements JSON
        ) SQL SECURITY DEFINER MODIFIES SQL DATA
        proc: BEGIN
          DECLARE v_clearance VARCHAR(2); DECLARE i INT DEFAULT 0; DECLARE n INT;
          DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_scoring_write=0; RESIGNAL; END;
          SELECT classification_clearance INTO v_clearance FROM imaging_ai_scopes WHERE tenant_id=p_tenant AND id=p_scope FOR UPDATE;
          IF v_clearance IS NULL OR FIELD(v_clearance,'S1','S2','S3','S4') < FIELD(p_classification,'S1','S2','S3','S4') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid scoring source scope'; END IF;
          SET @imaging_ai_scoring_write=1;
          INSERT INTO imaging_ai_scoring_sources(id,tenant_id,permission_scope_id,source_key,file_name,sha256,sheet_name,test_case_id,authority_status,classification,published_at)
          VALUES(UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_source,'$.id')),1),p_tenant,p_scope,JSON_UNQUOTE(JSON_EXTRACT(p_source,'$.sourceKey')),JSON_UNQUOTE(JSON_EXTRACT(p_source,'$.fileName')),JSON_UNQUOTE(JSON_EXTRACT(p_source,'$.sha256')),JSON_UNQUOTE(JSON_EXTRACT(p_source,'$.sheetName')),JSON_UNQUOTE(JSON_EXTRACT(p_source,'$.testCaseId')),'department_approved',p_classification,STR_TO_DATE(JSON_UNQUOTE(JSON_EXTRACT(p_source,'$.publishedAt')),'%Y-%m-%dT%H:%i:%s.%fZ'));
          SET n=JSON_LENGTH(p_rules);
          WHILE i<n DO
            INSERT INTO imaging_ai_scoring_rules(id,tenant_id,source_id,rule_key,version,source_cell,rule_hash,publication_status,executable,dsl_json,source_text)
            VALUES(UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_rules,CONCAT('$[',i,'].id'))),1),p_tenant,UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_source,'$.id')),1),JSON_UNQUOTE(JSON_EXTRACT(p_rules,CONCAT('$[',i,'].ruleKey'))),JSON_UNQUOTE(JSON_EXTRACT(p_rules,CONCAT('$[',i,'].version'))),JSON_UNQUOTE(JSON_EXTRACT(p_rules,CONCAT('$[',i,'].sourceCell'))),JSON_UNQUOTE(JSON_EXTRACT(p_rules,CONCAT('$[',i,'].ruleHash'))),JSON_UNQUOTE(JSON_EXTRACT(p_rules,CONCAT('$[',i,'].publicationStatus'))),JSON_EXTRACT(p_rules,CONCAT('$[',i,'].executable')),JSON_EXTRACT(p_rules,CONCAT('$[',i,'].dsl')),JSON_UNQUOTE(JSON_EXTRACT(p_rules,CONCAT('$[',i,'].sourceText'))));
            SET i=i+1;
          END WHILE;
          SET i=0; SET n=JSON_LENGTH(p_measurements);
          WHILE i<n DO
            INSERT INTO imaging_ai_scoring_measurements(id,tenant_id,source_id,measurement_key,subject,run_label,maximum_dropped_frames,generic_continuous_drop_count,source_cell,source_text_hash)
            VALUES(UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_measurements,CONCAT('$[',i,'].id'))),1),p_tenant,UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_source,'$.id')),1),JSON_UNQUOTE(JSON_EXTRACT(p_measurements,CONCAT('$[',i,'].measurementKey'))),JSON_UNQUOTE(JSON_EXTRACT(p_measurements,CONCAT('$[',i,'].subject'))),JSON_UNQUOTE(JSON_EXTRACT(p_measurements,CONCAT('$[',i,'].runLabel'))),CAST(NULLIF(JSON_UNQUOTE(JSON_EXTRACT(p_measurements,CONCAT('$[',i,'].maximumDroppedFrames'))),'null') AS SIGNED),CAST(NULLIF(JSON_UNQUOTE(JSON_EXTRACT(p_measurements,CONCAT('$[',i,'].genericContinuousDropCount'))),'null') AS SIGNED),JSON_UNQUOTE(JSON_EXTRACT(p_measurements,CONCAT('$[',i,'].sourceCell'))),JSON_UNQUOTE(JSON_EXTRACT(p_measurements,CONCAT('$[',i,'].sourceTextHash'))));
            SET i=i+1;
          END WHILE;
          SET @imaging_ai_scoring_write=0;
        END
    """)
    )
    op.execute(
        sa.text("""
        CREATE PROCEDURE imaging_ai_append_scoring_result(
          IN p_id BINARY(16), IN p_tenant BINARY(16), IN p_owner BINARY(16), IN p_scope BINARY(16), IN p_classification VARCHAR(2), IN p_query_kind VARCHAR(20), IN p_idempotency_key VARCHAR(180), IN p_request_fingerprint VARCHAR(64), IN p_calculation_hash VARCHAR(64), IN p_result JSON, IN p_evidence JSON
        ) SQL SECURITY DEFINER MODIFIES SQL DATA
        proc: BEGIN
          DECLARE v_clearance VARCHAR(2); DECLARE i INT DEFAULT 0; DECLARE n INT;
          DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN SET @imaging_ai_scoring_write=0; RESIGNAL; END;
          SELECT classification_clearance INTO v_clearance FROM imaging_ai_scopes WHERE tenant_id=p_tenant AND id=p_scope FOR UPDATE;
          IF v_clearance IS NULL OR FIELD(v_clearance,'S1','S2','S3','S4') < FIELD(p_classification,'S1','S2','S3','S4') OR NOT EXISTS(SELECT 1 FROM imaging_ai_users WHERE tenant_id=p_tenant AND id=p_owner) OR JSON_TYPE(p_result)<>'OBJECT' OR JSON_UNQUOTE(JSON_EXTRACT(p_result,'$.resultId'))<>BIN_TO_UUID(p_id,1) OR JSON_UNQUOTE(JSON_EXTRACT(p_result,'$.tenantId'))<>BIN_TO_UUID(p_tenant,1) OR JSON_UNQUOTE(JSON_EXTRACT(p_result,'$.ownerUserId'))<>BIN_TO_UUID(p_owner,1) OR JSON_UNQUOTE(JSON_EXTRACT(p_result,'$.permissionScopeId'))<>BIN_TO_UUID(p_scope,1) OR JSON_UNQUOTE(JSON_EXTRACT(p_result,'$.classification'))<>p_classification OR JSON_UNQUOTE(JSON_EXTRACT(p_result,'$.calculationHash'))<>p_calculation_hash THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid authoritative scoring result'; END IF;
          SET @imaging_ai_scoring_write=1;
          INSERT INTO imaging_ai_scoring_results(id,tenant_id,owner_user_id,permission_scope_id,classification,query_kind,idempotency_key,request_fingerprint,calculation_hash,result_json) VALUES(p_id,p_tenant,p_owner,p_scope,p_classification,p_query_kind,p_idempotency_key,p_request_fingerprint,p_calculation_hash,p_result);
          SET n=JSON_LENGTH(p_evidence);
          WHILE i<n DO
            IF NOT EXISTS(SELECT 1 FROM imaging_ai_scoring_sources WHERE tenant_id=p_tenant AND id=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_evidence,CONCAT('$[',i,'].sourceId'))),1)) OR NOT EXISTS(SELECT 1 FROM imaging_ai_scoring_rules WHERE tenant_id=p_tenant AND id=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_evidence,CONCAT('$[',i,'].ruleId'))),1)) OR NOT EXISTS(SELECT 1 FROM imaging_ai_scoring_measurements WHERE tenant_id=p_tenant AND id=UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_evidence,CONCAT('$[',i,'].measurementId'))),1)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid scoring evidence binding'; END IF;
            INSERT INTO imaging_ai_scoring_evidence(id,tenant_id,result_id,evidence_key,source_id,rule_id,measurement_id,locator) VALUES(UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_evidence,CONCAT('$[',i,'].id'))),1),p_tenant,p_id,JSON_UNQUOTE(JSON_EXTRACT(p_evidence,CONCAT('$[',i,'].evidenceKey'))),UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_evidence,CONCAT('$[',i,'].sourceId'))),1),UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_evidence,CONCAT('$[',i,'].ruleId'))),1),UUID_TO_BIN(JSON_UNQUOTE(JSON_EXTRACT(p_evidence,CONCAT('$[',i,'].measurementId'))),1),JSON_UNQUOTE(JSON_EXTRACT(p_evidence,CONCAT('$[',i,'].locator'))));
            SET i=i+1;
          END WHILE;
          SET @imaging_ai_scoring_write=0;
        END
    """)
    )


def downgrade() -> None:
    for table in (
        "imaging_ai_scoring_evidence",
        "imaging_ai_scoring_results",
        "imaging_ai_scoring_measurements",
        "imaging_ai_scoring_rules",
        "imaging_ai_scoring_sources",
    ):
        op.drop_table(table)

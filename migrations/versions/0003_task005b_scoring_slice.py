"""Add the bounded approved scoring source, rule, measurement and result facts.

Revision ID: 0003_task005b_scoring_slice
Revises: 0002_task004_public_event_replay
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "0003_task005b_scoring_slice"
down_revision: str | None = "0002_task004_public_event_replay"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "imaging_business"
_ROLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def upgrade() -> None:
    op.create_table(
        "scoring_sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("permission_scope_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_key", sa.String(120), nullable=False),
        sa.Column("file_name", sa.String(240), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("sheet_name", sa.String(160), nullable=False),
        sa.Column("test_case_id", sa.String(120), nullable=False),
        sa.Column("authority_status", sa.String(40), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["tenant_id"], [f"{SCHEMA}.tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [f"{SCHEMA}.permission_scopes.tenant_id", f"{SCHEMA}.permission_scopes.id"],
            ondelete="RESTRICT",
            name="fk_scoring_sources_tenant_scope",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_scoring_sources_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "source_key", name="uq_scoring_sources_tenant_key"),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')",
            name="classification_allowed",
        ),
        sa.CheckConstraint(
            "authority_status = 'department_approved'", name="authority_approved"
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9A-F]{64}$'", name="sha256_upper_hex"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_scoring_sources_tenant_scope",
        "scoring_sources",
        ["tenant_id", "permission_scope_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "scoring_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_key", sa.String(120), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.Column("source_cell", sa.String(16), nullable=False),
        sa.Column("rule_hash", sa.String(64), nullable=False),
        sa.Column("publication_status", sa.String(40), nullable=False),
        sa.Column("executable", sa.Boolean(), nullable=False),
        sa.Column("dsl_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["tenant_id"], [f"{SCHEMA}.tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            [f"{SCHEMA}.scoring_sources.tenant_id", f"{SCHEMA}.scoring_sources.id"],
            ondelete="RESTRICT",
            name="fk_scoring_rules_tenant_source",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_scoring_rules_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "rule_key", "version", name="uq_scoring_rules_version"),
        sa.CheckConstraint(
            "publication_status IN ('published','registered_not_executable')",
            name="publication_status_allowed",
        ),
        sa.CheckConstraint(
            "rule_hash ~ '^[0-9a-f]{64}$'", name="rule_hash_lower_hex"
        ),
        sa.CheckConstraint("jsonb_typeof(dsl_json) = 'object'", name="dsl_object"),
        sa.CheckConstraint(
            "executable OR publication_status = 'registered_not_executable'",
            name="non_executable_registered",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_scoring_rules_tenant_source", "scoring_rules", ["tenant_id", "source_id"], schema=SCHEMA
    )
    op.create_table(
        "scoring_measurements",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("measurement_key", sa.String(140), nullable=False),
        sa.Column("subject", sa.String(120), nullable=False),
        sa.Column("run_label", sa.String(80), nullable=False),
        sa.Column("maximum_dropped_frames", sa.Integer(), nullable=True),
        sa.Column("generic_continuous_drop_count", sa.Integer(), nullable=True),
        sa.Column("source_cell", sa.String(16), nullable=False),
        sa.Column("source_text_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["tenant_id"], [f"{SCHEMA}.tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            [f"{SCHEMA}.scoring_sources.tenant_id", f"{SCHEMA}.scoring_sources.id"],
            ondelete="RESTRICT",
            name="fk_scoring_measurements_tenant_source",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_scoring_measurements_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "measurement_key", name="uq_scoring_measurements_key"),
        sa.CheckConstraint(
            "maximum_dropped_frames IS NULL OR maximum_dropped_frames >= 0",
            name="maximum_dropped_frames_nonnegative",
        ),
        sa.CheckConstraint(
            "source_text_hash ~ '^[0-9a-f]{64}$'",
            name="source_text_hash_lower_hex",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_scoring_measurements_tenant_subject",
        "scoring_measurements",
        ["tenant_id", "subject"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_scoring_measurements_source",
        "scoring_measurements",
        ["tenant_id", "source_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "scoring_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("permission_scope_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("classification", sa.String(2), nullable=False),
        sa.Column("query_kind", sa.String(20), nullable=False),
        sa.Column("idempotency_key", sa.String(180), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("calculation_hash", sa.String(64), nullable=False),
        sa.Column("result_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "owner_user_id"],
            [f"{SCHEMA}.users.tenant_id", f"{SCHEMA}.users.id"],
            ondelete="RESTRICT",
            name="fk_scoring_results_tenant_owner",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [f"{SCHEMA}.permission_scopes.tenant_id", f"{SCHEMA}.permission_scopes.id"],
            ondelete="RESTRICT",
            name="fk_scoring_results_tenant_scope",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_scoring_results_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_scoring_results_idempotency"),
        sa.CheckConstraint(
            "classification IN ('S1','S2','S3','S4')",
            name="classification_allowed",
        ),
        sa.CheckConstraint(
            "query_kind IN ('score','comparison','explanation','quality')",
            name="query_kind_allowed",
        ),
        sa.CheckConstraint(
            "calculation_hash ~ '^[0-9a-f]{64}$'",
            name="calculation_hash_lower_hex",
        ),
        sa.CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name="request_fingerprint_lower_hex",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(result_json) = 'object'", name="result_object"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_scoring_results_owner",
        "scoring_results",
        ["tenant_id", "owner_user_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_scoring_results_scope",
        "scoring_results",
        ["tenant_id", "permission_scope_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "scoring_evidence",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("result_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("evidence_key", sa.String(180), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("measurement_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("locator", sa.String(300), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "result_id"],
            [f"{SCHEMA}.scoring_results.tenant_id", f"{SCHEMA}.scoring_results.id"],
            ondelete="RESTRICT",
            name="fk_scoring_evidence_tenant_result",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            [f"{SCHEMA}.scoring_sources.tenant_id", f"{SCHEMA}.scoring_sources.id"],
            ondelete="RESTRICT",
            name="fk_scoring_evidence_tenant_source",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "rule_id"],
            [f"{SCHEMA}.scoring_rules.tenant_id", f"{SCHEMA}.scoring_rules.id"],
            ondelete="RESTRICT",
            name="fk_scoring_evidence_tenant_rule",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "measurement_id"],
            [f"{SCHEMA}.scoring_measurements.tenant_id", f"{SCHEMA}.scoring_measurements.id"],
            ondelete="RESTRICT",
            name="fk_scoring_evidence_tenant_measurement",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "result_id",
            "evidence_key",
            name="uq_scoring_evidence_result_key",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_scoring_evidence_result", "scoring_evidence", ["tenant_id", "result_id"], schema=SCHEMA
    )
    for name, column in (
        ("ix_scoring_evidence_source", "source_id"),
        ("ix_scoring_evidence_rule", "rule_id"),
        ("ix_scoring_evidence_measurement", "measurement_id"),
    ):
        op.create_index(name, "scoring_evidence", ["tenant_id", column], schema=SCHEMA)
    for table in ("scoring_sources", "scoring_results"):
        op.execute(
            sa.text(
                f"CREATE TRIGGER trg_{table}_scope_clearance "
                f"BEFORE INSERT OR UPDATE OF tenant_id, permission_scope_id, classification "
                f"ON {SCHEMA}.{table} FOR EACH ROW "
                f"EXECUTE FUNCTION {SCHEMA}.enforce_resource_scope_clearance()"
            )
        )
    op.execute(
        sa.text(
            f"CREATE FUNCTION {SCHEMA}.reject_scoring_fact_mutation() RETURNS trigger "
            "LANGUAGE plpgsql AS $$ BEGIN "
            "RAISE EXCEPTION 'published scoring facts are immutable' USING ERRCODE='23514'; "
            "END; $$"
        )
    )
    for table in (
        "scoring_sources",
        "scoring_rules",
        "scoring_measurements",
        "scoring_results",
        "scoring_evidence",
    ):
        op.execute(
            sa.text(
                f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE "
                f"ON {SCHEMA}.{table} FOR EACH ROW "
                f"EXECUTE FUNCTION {SCHEMA}.reject_scoring_fact_mutation()"
            )
        )
    runtime_role = _runtime_role()
    for table in (
        "scoring_sources",
        "scoring_rules",
        "scoring_measurements",
        "scoring_results",
        "scoring_evidence",
    ):
        op.execute(
            sa.text(
                f'GRANT SELECT, INSERT ON {SCHEMA}."{table}" TO "{runtime_role}"'
            )
        )


def downgrade() -> None:
    runtime_role = _runtime_role()
    for table in (
        "scoring_evidence",
        "scoring_results",
        "scoring_measurements",
        "scoring_rules",
        "scoring_sources",
    ):
        op.execute(sa.text(f'REVOKE ALL PRIVILEGES ON {SCHEMA}."{table}" FROM "{runtime_role}"'))
        op.drop_table(table, schema=SCHEMA)
    op.execute(sa.text(f"DROP FUNCTION {SCHEMA}.reject_scoring_fact_mutation()"))


def _runtime_role() -> str:
    value = context.config.attributes.get("runtime_role")
    if not isinstance(value, str) or not _ROLE_PATTERN.fullmatch(value):
        raise RuntimeError("validated runtime_role is required")
    return value

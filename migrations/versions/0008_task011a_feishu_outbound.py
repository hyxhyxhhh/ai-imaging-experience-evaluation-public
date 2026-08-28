"""Add reliable offline Feishu public-card projection and delivery facts.

Revision ID: 0008_task011a_feishu_outbound
Revises: 0007_task011a_feishu_inbound
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "0008_task011a_feishu_outbound"
down_revision: str | None = "0007_task011a_feishu_inbound"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "imaging_business"
_ROLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_feishu_ingress_tenant_id_id",
        "feishu_ingress_events",
        ["tenant_id", "id"],
        schema=SCHEMA,
    )
    op.create_table(
        "feishu_card_deliveries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ingress_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("command_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("app_id", sa.String(length=128), nullable=False),
        sa.Column("source_message_id", sa.String(length=128), nullable=False),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("reply_idempotency_key", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("card_idempotency_key", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("stage", sa.String(length=20), server_default="queued", nullable=False),
        sa.Column("stage_rank", sa.Integer(), server_default="0", nullable=False),
        sa.Column("projection_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("projection_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("last_public_event_id", postgresql.UUID(as_uuid=True)),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(length=120)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True)),
        sa.Column("initial_reply_message_id", sa.String(length=160)),
        sa.Column("card_message_id", sa.String(length=160)),
        sa.Column("initial_delivery_started_at", sa.DateTime(timezone=True)),
        sa.Column("initial_sent_at", sa.DateTime(timezone=True)),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("last_delivered_at", sa.DateTime(timezone=True)),
        sa.Column("terminal_code", sa.String(length=120)),
        sa.Column("terminal_at", sa.DateTime(timezone=True)),
        sa.Column("manual_replay_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "stage IN ('queued','understanding','retrieving','validating','composing','final')",
            name=op.f("ck_feishu_card_deliveries_stage_allowed"),
        ),
        sa.CheckConstraint(
            "stage_rank BETWEEN 0 AND 5",
            name=op.f("ck_feishu_card_deliveries_stage_rank_range"),
        ),
        sa.CheckConstraint(
            "(stage = 'queued' AND stage_rank = 0) OR "
            "(stage = 'understanding' AND stage_rank = 1) OR "
            "(stage = 'retrieving' AND stage_rank = 2) OR "
            "(stage = 'validating' AND stage_rank = 3) OR "
            "(stage = 'composing' AND stage_rank = 4) OR "
            "(stage = 'final' AND stage_rank = 5)",
            name=op.f("ck_feishu_card_deliveries_stage_rank_matches_stage"),
        ),
        sa.CheckConstraint(
            "status IN ('pending','leased','retryable','delivered','terminal')",
            name=op.f("ck_feishu_card_deliveries_status_allowed"),
        ),
        sa.CheckConstraint(
            "attempt >= 0 AND attempt <= max_attempts AND max_attempts > 0",
            name=op.f("ck_feishu_card_deliveries_attempt_range"),
        ),
        sa.CheckConstraint(
            "projection_version > 0",
            name=op.f("ck_feishu_card_deliveries_projection_version_positive"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(projection_json) = 'object'",
            name=op.f("ck_feishu_card_deliveries_projection_object"),
        ),
        sa.CheckConstraint(
            "status <> 'leased' OR "
            "(lease_owner IS NOT NULL AND lease_until IS NOT NULL AND lease_token IS NOT NULL)",
            name=op.f("ck_feishu_card_deliveries_leased_has_claim"),
        ),
        sa.CheckConstraint(
            "status = 'terminal' OR (terminal_code IS NULL AND terminal_at IS NULL)",
            name=op.f("ck_feishu_card_deliveries_terminal_fields_only_for_terminal"),
        ),
        sa.CheckConstraint(
            "status <> 'terminal' OR (terminal_code IS NOT NULL AND terminal_at IS NOT NULL)",
            name=op.f("ck_feishu_card_deliveries_terminal_has_audit"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "app_id"],
            [f"{SCHEMA}.feishu_app_bindings.tenant_id", f"{SCHEMA}.feishu_app_bindings.app_id"],
            name="fk_feishu_card_deliveries_tenant_app",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "command_id"],
            [f"{SCHEMA}.jobs.tenant_id", f"{SCHEMA}.jobs.id"],
            name="fk_feishu_card_deliveries_tenant_command",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
            name="fk_feishu_card_deliveries_tenant_conversation",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "ingress_id"],
            [
                f"{SCHEMA}.feishu_ingress_events.tenant_id",
                f"{SCHEMA}.feishu_ingress_events.id",
            ],
            name="fk_feishu_card_deliveries_tenant_ingress",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feishu_card_deliveries")),
        sa.UniqueConstraint("ingress_id", name="uq_feishu_card_deliveries_ingress_id"),
        sa.UniqueConstraint("command_id", name="uq_feishu_card_deliveries_command_id"),
        sa.UniqueConstraint(
            "tenant_id", "id", name="uq_feishu_card_deliveries_tenant_id_id"
        ),
        sa.UniqueConstraint(
            "reply_idempotency_key",
            name="uq_feishu_card_deliveries_reply_idempotency_key",
        ),
        sa.UniqueConstraint(
            "card_idempotency_key",
            name="uq_feishu_card_deliveries_card_idempotency_key",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_card_deliveries_claim",
        "feishu_card_deliveries",
        ["status", "next_attempt_at", "lease_until", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_card_deliveries_conversation",
        "feishu_card_deliveries",
        ["tenant_id", "conversation_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_card_deliveries_tenant_id",
        "feishu_card_deliveries",
        ["tenant_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "feishu_card_delivery_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("delivery_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation", sa.String(length=40), nullable=False),
        sa.Column("projection_version", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("failure_code", sa.String(length=120)),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "operation IN ('initial_reply_and_card','update_card')",
            name=op.f("ck_feishu_card_delivery_attempts_operation_allowed"),
        ),
        sa.CheckConstraint(
            "projection_version > 0",
            name=op.f("ck_feishu_card_delivery_attempts_projection_version_positive"),
        ),
        sa.CheckConstraint(
            "attempt > 0",
            name=op.f("ck_feishu_card_delivery_attempts_attempt_positive"),
        ),
        sa.CheckConstraint(
            "outcome IN ('succeeded','retry_scheduled','terminal')",
            name=op.f("ck_feishu_card_delivery_attempts_outcome_allowed"),
        ),
        sa.CheckConstraint(
            "(outcome = 'succeeded' AND failure_code IS NULL) OR "
            "(outcome <> 'succeeded' AND failure_code IS NOT NULL)",
            name=op.f("ck_feishu_card_delivery_attempts_outcome_failure_consistent"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "delivery_id"],
            [
                f"{SCHEMA}.feishu_card_deliveries.tenant_id",
                f"{SCHEMA}.feishu_card_deliveries.id",
            ],
            name="fk_feishu_card_delivery_attempts_tenant_delivery",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feishu_card_delivery_attempts")),
        sa.UniqueConstraint(
            "delivery_id", "attempt", name="uq_feishu_card_delivery_attempts_delivery_attempt"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_card_delivery_attempts_delivery",
        "feishu_card_delivery_attempts",
        ["delivery_id", "attempt"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_card_delivery_attempts_tenant",
        "feishu_card_delivery_attempts",
        ["tenant_id", "occurred_at"],
        schema=SCHEMA,
    )
    op.execute(
        sa.text(
            f"""
            CREATE FUNCTION {SCHEMA}.enforce_feishu_card_delivery_monotonicity()
            RETURNS trigger AS $$
            BEGIN
                IF NEW.stage_rank < OLD.stage_rank THEN
                    RAISE EXCEPTION 'Feishu card stage cannot regress';
                END IF;
                IF OLD.stage_rank = 5 AND (
                    NEW.projection_version <> OLD.projection_version
                    OR NEW.projection_json IS DISTINCT FROM OLD.projection_json
                    OR NEW.stage <> OLD.stage
                ) THEN
                    RAISE EXCEPTION 'Final Feishu card projection cannot be overwritten';
                END IF;
                IF OLD.initial_reply_message_id IS NOT NULL
                    AND NEW.initial_reply_message_id IS DISTINCT FROM
                        OLD.initial_reply_message_id THEN
                    RAISE EXCEPTION 'Initial reply binding cannot be overwritten';
                END IF;
                IF OLD.card_message_id IS NOT NULL
                    AND NEW.card_message_id IS DISTINCT FROM OLD.card_message_id THEN
                    RAISE EXCEPTION 'Initial card binding cannot be overwritten';
                END IF;
                IF OLD.initial_delivery_started_at IS NOT NULL
                    AND NEW.initial_delivery_started_at IS DISTINCT FROM
                        OLD.initial_delivery_started_at THEN
                    RAISE EXCEPTION 'Initial delivery start cannot be overwritten';
                END IF;
                IF NEW.status IS DISTINCT FROM OLD.status THEN
                    IF OLD.status IN ('pending', 'retryable') AND NEW.status = 'leased' THEN
                        NULL;
                    ELSIF OLD.status = 'leased' AND NEW.status IN (
                        'delivered', 'retryable', 'terminal'
                    ) THEN
                        NULL;
                    ELSIF OLD.status = 'leased' AND NEW.status = 'pending'
                        AND NEW.projection_version > OLD.projection_version THEN
                        NULL;
                    ELSIF OLD.status IN ('retryable', 'delivered')
                        AND NEW.status = 'pending'
                        AND NEW.projection_version > OLD.projection_version THEN
                        NULL;
                    ELSIF OLD.status = 'terminal' AND NEW.status = 'retryable'
                        AND OLD.terminal_code = 'RETRY_EXHAUSTED'
                        AND NEW.manual_replay_at IS NOT NULL
                        AND NEW.max_attempts > OLD.max_attempts
                        AND NEW.terminal_code IS NULL
                        AND NEW.terminal_at IS NULL THEN
                        NULL;
                    ELSE
                        RAISE EXCEPTION 'Feishu card delivery status transition is invalid';
                    END IF;
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            CREATE TRIGGER trg_feishu_card_delivery_monotonicity
            BEFORE UPDATE ON {SCHEMA}.feishu_card_deliveries
            FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.enforce_feishu_card_delivery_monotonicity()
            """
        )
    )
    runtime_role = _runtime_role()
    op.execute(
        sa.text(
            f'GRANT SELECT, INSERT, UPDATE ON {SCHEMA}."feishu_card_deliveries" '
            f'TO "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            f'GRANT SELECT, INSERT ON {SCHEMA}."feishu_card_delivery_attempts" '
            f'TO "{runtime_role}"'
        )
    )


def downgrade() -> None:
    runtime_role = _runtime_role()
    op.execute(
        sa.text(
            f'REVOKE ALL PRIVILEGES ON {SCHEMA}."feishu_card_delivery_attempts" '
            f'FROM "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            f'REVOKE ALL PRIVILEGES ON {SCHEMA}."feishu_card_deliveries" '
            f'FROM "{runtime_role}"'
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER trg_feishu_card_delivery_monotonicity "
            f"ON {SCHEMA}.feishu_card_deliveries"
        )
    )
    op.execute(
        sa.text(f"DROP FUNCTION {SCHEMA}.enforce_feishu_card_delivery_monotonicity()")
    )
    op.drop_index(
        "ix_feishu_card_delivery_attempts_tenant",
        table_name="feishu_card_delivery_attempts",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_feishu_card_delivery_attempts_delivery",
        table_name="feishu_card_delivery_attempts",
        schema=SCHEMA,
    )
    op.drop_table("feishu_card_delivery_attempts", schema=SCHEMA)
    op.drop_index(
        "ix_feishu_card_deliveries_tenant_id",
        table_name="feishu_card_deliveries",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_feishu_card_deliveries_conversation",
        table_name="feishu_card_deliveries",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_feishu_card_deliveries_claim",
        table_name="feishu_card_deliveries",
        schema=SCHEMA,
    )
    op.drop_table("feishu_card_deliveries", schema=SCHEMA)
    op.drop_constraint(
        "uq_feishu_ingress_tenant_id_id",
        "feishu_ingress_events",
        schema=SCHEMA,
        type_="unique",
    )


def _runtime_role() -> str:
    value = context.config.attributes.get("runtime_role")
    if not isinstance(value, str) or not _ROLE_PATTERN.fullmatch(value):
        raise RuntimeError("validated runtime_role is required")
    return value

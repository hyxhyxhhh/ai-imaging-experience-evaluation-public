# ruff: noqa: E501
"""Formal MySQL Feishu delivery, append-only audit, and controlled lifecycle."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0008_runtime_feishu_delivery"
down_revision: str | Sequence[str] | None = "0007_runtime_feishu_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}
U = mysql.BINARY(16)
DT = mysql.DATETIME(fsp=6)
DELIVERY = "imaging_ai_feishu_deliveries"
ATTEMPT = "imaging_ai_feishu_delivery_attempts"


def upgrade() -> None:
    op.create_table(
        DELIVERY,
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("ingress_id", U, nullable=False),
        sa.Column("command_id", U, nullable=False),
        sa.Column("conversation_id", U, nullable=False),
        sa.Column("app_id", sa.String(128), nullable=False),
        sa.Column("source_message_id", sa.String(128), nullable=False),
        sa.Column("trace_id", sa.String(128), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("reply_idempotency_key", U, nullable=False),
        sa.Column("card_idempotency_key", U, nullable=False),
        sa.Column("stage", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("stage_rank", sa.Integer, nullable=False, server_default="0"),
        sa.Column("projection_version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("projection_json", mysql.JSON, nullable=False),
        sa.Column("last_public_event_id", U),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("attempt", sa.Integer, nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer, nullable=False),
        sa.Column("next_attempt_at", DT, nullable=False),
        sa.Column("lease_owner", sa.String(120)),
        sa.Column("lease_until", DT),
        sa.Column("lease_token", U),
        sa.Column("initial_reply_message_id", sa.String(160)),
        sa.Column("card_message_id", sa.String(160)),
        sa.Column("initial_delivery_started_at", DT),
        sa.Column("initial_sent_at", DT),
        sa.Column("last_attempt_at", DT),
        sa.Column("last_delivered_at", DT),
        sa.Column("terminal_code", sa.String(120)),
        sa.Column("terminal_at", DT),
        sa.Column("manual_replay_at", DT),
        sa.Column("created_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.Column("updated_at", DT, nullable=False, server_default=sa.text("UTC_TIMESTAMP(6)")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "ingress_id"],
            ["imaging_ai_feishu_ingress.tenant_id", "imaging_ai_feishu_ingress.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "command_id"],
            ["imaging_ai_jobs.tenant_id", "imaging_ai_jobs.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["imaging_ai_conversations.tenant_id", "imaging_ai_conversations.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "app_id"],
            ["imaging_ai_feishu_app_bindings.tenant_id", "imaging_ai_feishu_app_bindings.app_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("ingress_id", name="uq_imaging_ai_feishu_delivery_ingress"),
        sa.UniqueConstraint("command_id", name="uq_imaging_ai_feishu_delivery_command"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_imaging_ai_feishu_delivery_tenant_id_id"),
        sa.UniqueConstraint("reply_idempotency_key", name="uq_imaging_ai_feishu_reply_key"),
        sa.UniqueConstraint("card_idempotency_key", name="uq_imaging_ai_feishu_card_key"),
        sa.CheckConstraint(
            "stage IN ('queued','understanding','retrieving','validating','composing','final')",
            name="feishu_delivery_stage",
        ),
        sa.CheckConstraint(
            "(stage='queued' AND stage_rank=0) OR (stage='understanding' AND stage_rank=1) OR (stage='retrieving' AND stage_rank=2) OR (stage='validating' AND stage_rank=3) OR (stage='composing' AND stage_rank=4) OR (stage='final' AND stage_rank=5)",
            name="feishu_delivery_stage_rank",
        ),
        sa.CheckConstraint(
            "status IN ('pending','leased','retryable','delivered','terminal')",
            name="feishu_delivery_status",
        ),
        sa.CheckConstraint(
            "attempt>=0 AND attempt<=max_attempts AND max_attempts>0",
            name="feishu_delivery_attempt",
        ),
        sa.CheckConstraint(
            "projection_version>0 AND JSON_TYPE(projection_json)='OBJECT'",
            name="feishu_delivery_projection",
        ),
        sa.CheckConstraint(
            "status<>'leased' OR (lease_owner IS NOT NULL AND lease_until IS NOT NULL AND lease_token IS NOT NULL)",
            name="feishu_delivery_lease",
        ),
        **OPTIONS,
    )
    op.create_index(
        "ix_imaging_ai_feishu_delivery_claim",
        DELIVERY,
        ["status", "next_attempt_at", "lease_until", "created_at"],
    )
    op.create_table(
        ATTEMPT,
        sa.Column("id", U, primary_key=True),
        sa.Column("tenant_id", U, nullable=False),
        sa.Column("delivery_id", U, nullable=False),
        sa.Column("operation", sa.String(40), nullable=False),
        sa.Column("projection_version", sa.Integer, nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("outcome", sa.String(30), nullable=False),
        sa.Column("failure_code", sa.String(120)),
        sa.Column("occurred_at", DT, nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "delivery_id"],
            [f"{DELIVERY}.tenant_id", f"{DELIVERY}.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("delivery_id", "attempt", name="uq_imaging_ai_feishu_attempt"),
        sa.CheckConstraint(
            "operation IN ('initial_reply_and_card','update_card')", name="feishu_attempt_operation"
        ),
        sa.CheckConstraint(
            "outcome IN ('succeeded','retry_scheduled','terminal')", name="feishu_attempt_outcome"
        ),
        sa.CheckConstraint(
            "(outcome='succeeded' AND failure_code IS NULL) OR (outcome<>'succeeded' AND failure_code IS NOT NULL)",
            name="feishu_attempt_failure",
        ),
        **OPTIONS,
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_{ATTEMPT}_immutable_update BEFORE UPDATE ON {ATTEMPT} FOR EACH ROW BEGIN IF COALESCE(@imaging_ai_feishu_write,0)<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery attempts are append-only'; END IF; END"
        )
    )
    op.execute(
        sa.text(
            f"CREATE TRIGGER trg_{ATTEMPT}_immutable_delete BEFORE DELETE ON {ATTEMPT} FOR EACH ROW BEGIN IF COALESCE(@imaging_ai_feishu_write,0)<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery attempts are append-only'; END IF; END"
        )
    )
    for event in ("INSERT", "UPDATE", "DELETE"):
        op.execute(
            sa.text(
                f"CREATE TRIGGER trg_{DELIVERY}_{event.lower()}_gate BEFORE {event} ON {DELIVERY} FOR EACH ROW BEGIN IF COALESCE(@imaging_ai_feishu_write,0)<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Feishu delivery requires controlled procedure'; END IF; END"
            )
        )


def downgrade() -> None:
    for event in ("insert", "update", "delete"):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{DELIVERY}_{event}_gate"))
    op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{ATTEMPT}_immutable_update"))
    op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{ATTEMPT}_immutable_delete"))
    op.drop_table(ATTEMPT)
    op.drop_index("ix_imaging_ai_feishu_delivery_claim", table_name=DELIVERY)
    op.drop_table(DELIVERY)

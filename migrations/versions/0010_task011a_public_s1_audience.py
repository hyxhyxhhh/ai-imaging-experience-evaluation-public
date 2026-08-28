"""Add explicit tenant-public S1 audience and ingress principal provenance.

Revision ID: 0010_task011a_public_s1_audience
Revises: 0009_task011a_delivery_app_idx
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_task011a_public_s1_audience"
down_revision: str | None = "0009_task011a_delivery_app_idx"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "imaging_business"


def upgrade() -> None:
    op.add_column(
        "feishu_app_bindings",
        sa.Column(
            "audience_mode",
            sa.String(length=30),
            server_default="mapped_only",
            nullable=False,
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "feishu_app_bindings",
        sa.Column("public_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "feishu_app_bindings",
        sa.Column(
            "public_permission_scope_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_feishu_app_bindings_audience_mode_allowed"),
        "feishu_app_bindings",
        "audience_mode IN ('mapped_only','tenant_s1_public')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_feishu_app_bindings_audience_binding_valid"),
        "feishu_app_bindings",
        "(audience_mode = 'mapped_only' AND public_user_id IS NULL "
        "AND public_permission_scope_id IS NULL) OR "
        "(audience_mode = 'tenant_s1_public' AND public_user_id IS NOT NULL "
        "AND public_permission_scope_id IS NOT NULL)",
        schema=SCHEMA,
    )
    op.create_foreign_key(
        "fk_feishu_app_public_tenant_user",
        "feishu_app_bindings",
        "users",
        ["tenant_id", "public_user_id"],
        ["tenant_id", "id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_feishu_app_public_tenant_scope",
        "feishu_app_bindings",
        "permission_scopes",
        ["tenant_id", "public_permission_scope_id"],
        ["tenant_id", "id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_feishu_app_bindings_public_user",
        "feishu_app_bindings",
        ["tenant_id", "public_user_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_feishu_app_bindings_public_scope",
        "feishu_app_bindings",
        ["tenant_id", "public_permission_scope_id"],
        schema=SCHEMA,
    )

    op.add_column(
        "feishu_ingress_events",
        sa.Column("principal_source", sa.String(length=40), nullable=True),
        schema=SCHEMA,
    )
    op.drop_constraint(
        op.f("ck_feishu_ingress_events_decision_allowed"),
        "feishu_ingress_events",
        schema=SCHEMA,
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_feishu_ingress_events_state_binding_valid"),
        "feishu_ingress_events",
        schema=SCHEMA,
        type_="check",
    )
    op.execute(
        sa.text(
            f"UPDATE {SCHEMA}.feishu_ingress_events "
            "SET principal_source = 'explicit_identity', "
            "audit_json = audit_json || "
            "'{\"principalSource\":\"explicit_identity\"}'::jsonb "
            "WHERE status = 'command_submitted'"
        )
    )
    op.create_check_constraint(
        op.f("ck_feishu_ingress_events_decision_allowed"),
        "feishu_ingress_events",
        "decision_code IS NULL OR decision_code IN ("
        "'accepted','event_replayed','message_replayed','unknown_app','cross_tenant',"
        "'unknown_identity','identity_not_authorized','bot_sender','app_sender',"
        "'group_not_mentioned','group_not_authorized','invalid_event',"
        "'unsupported_schema','unsupported_event_type','unsupported_message_type',"
        "'empty_message','idempotency_conflict')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_feishu_ingress_events_principal_source_allowed"),
        "feishu_ingress_events",
        "principal_source IS NULL OR principal_source IN "
        "('explicit_identity','tenant_s1_public')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_feishu_ingress_events_state_binding_valid"),
        "feishu_ingress_events",
        "(status = 'received' AND decision_code IS NULL AND processed_at IS NULL "
        "AND conversation_id IS NULL AND command_id IS NULL "
        "AND principal_source IS NULL AND NOT (audit_json ? 'principalSource')) OR "
        "(status IN ('ignored','rejected') AND decision_code IS NOT NULL "
        "AND processed_at IS NOT NULL AND conversation_id IS NULL AND command_id IS NULL "
        "AND principal_source IS NULL AND NOT (audit_json ? 'principalSource')) OR "
        "(status = 'command_submitted' AND decision_code = 'accepted' "
        "AND processed_at IS NOT NULL AND tenant_id IS NOT NULL "
        "AND conversation_id IS NOT NULL AND command_id IS NOT NULL "
        "AND principal_source IS NOT NULL "
        "AND audit_json ->> 'principalSource' = principal_source)",
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_feishu_ingress_events_state_binding_valid"),
        "feishu_ingress_events",
        schema=SCHEMA,
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_feishu_ingress_events_principal_source_allowed"),
        "feishu_ingress_events",
        schema=SCHEMA,
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_feishu_ingress_events_decision_allowed"),
        "feishu_ingress_events",
        schema=SCHEMA,
        type_="check",
    )
    op.execute(
        sa.text(
            f"UPDATE {SCHEMA}.feishu_ingress_events "
            "SET audit_json = audit_json - 'principalSource' "
            "WHERE principal_source IS NOT NULL"
        )
    )
    op.execute(
        sa.text(
            f"UPDATE {SCHEMA}.feishu_ingress_events "
            "SET decision_code = 'unknown_identity' "
            "WHERE decision_code = 'identity_not_authorized'"
        )
    )
    op.drop_column("feishu_ingress_events", "principal_source", schema=SCHEMA)
    op.create_check_constraint(
        op.f("ck_feishu_ingress_events_decision_allowed"),
        "feishu_ingress_events",
        "decision_code IS NULL OR decision_code IN ("
        "'accepted','event_replayed','message_replayed','unknown_app','cross_tenant',"
        "'unknown_identity','bot_sender','app_sender','group_not_mentioned',"
        "'group_not_authorized','invalid_event','unsupported_schema',"
        "'unsupported_event_type','unsupported_message_type','empty_message',"
        "'idempotency_conflict')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_feishu_ingress_events_state_binding_valid"),
        "feishu_ingress_events",
        "(status = 'received' AND decision_code IS NULL AND processed_at IS NULL "
        "AND conversation_id IS NULL AND command_id IS NULL) OR "
        "(status IN ('ignored','rejected') AND decision_code IS NOT NULL "
        "AND processed_at IS NOT NULL AND conversation_id IS NULL AND command_id IS NULL) OR "
        "(status = 'command_submitted' AND decision_code = 'accepted' "
        "AND processed_at IS NOT NULL AND tenant_id IS NOT NULL "
        "AND conversation_id IS NOT NULL AND command_id IS NOT NULL)",
        schema=SCHEMA,
    )

    op.drop_index(
        "ix_feishu_app_bindings_public_scope",
        table_name="feishu_app_bindings",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_feishu_app_bindings_public_user",
        table_name="feishu_app_bindings",
        schema=SCHEMA,
    )
    op.drop_constraint(
        "fk_feishu_app_public_tenant_scope",
        "feishu_app_bindings",
        schema=SCHEMA,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_feishu_app_public_tenant_user",
        "feishu_app_bindings",
        schema=SCHEMA,
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("ck_feishu_app_bindings_audience_binding_valid"),
        "feishu_app_bindings",
        schema=SCHEMA,
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_feishu_app_bindings_audience_mode_allowed"),
        "feishu_app_bindings",
        schema=SCHEMA,
        type_="check",
    )
    op.drop_column(
        "feishu_app_bindings", "public_permission_scope_id", schema=SCHEMA
    )
    op.drop_column("feishu_app_bindings", "public_user_id", schema=SCHEMA)
    op.drop_column("feishu_app_bindings", "audience_mode", schema=SCHEMA)

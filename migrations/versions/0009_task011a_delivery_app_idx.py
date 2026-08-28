"""Index the Feishu delivery tenant/app foreign-key lookup.

Revision ID: 0009_task011a_delivery_app_idx
Revises: 0008_task011a_feishu_outbound
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_task011a_delivery_app_idx"
down_revision: str | None = "0008_task011a_feishu_outbound"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "imaging_business"
INDEX = "ix_feishu_card_deliveries_tenant_app"


def upgrade() -> None:
    op.create_index(
        INDEX,
        "feishu_card_deliveries",
        ["tenant_id", "app_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        INDEX,
        table_name="feishu_card_deliveries",
        schema=SCHEMA,
    )

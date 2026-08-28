"""Add the indexed public Conversation event replay path.

Revision ID: 0002_task004_public_event_replay
Revises: 0001_m0_postgresql_baseline
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_task004_public_event_replay"
down_revision: str | None = "0001_m0_postgresql_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "imaging_business"


def upgrade() -> None:
    op.create_index(
        "ix_outbox_events_conversation_replay",
        "outbox_events",
        ["tenant_id", "aggregate_type", "aggregate_id", "created_at", "id"],
        unique=False,
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_outbox_events_conversation_replay",
        table_name="outbox_events",
        schema=SCHEMA,
    )

"""Keep migration fixtures usable while runtime DML stays privilege-denied."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0027_runtime_seed_cleanup"
down_revision: str | Sequence[str] | None = "0026_runtime_command_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Runtime has no table DML grant.  Do not add a session-variable bypass to
    # the migration identity merely to seed integration graphs.
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_messages_insert_gate"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_imaging_ai_outbox_insert_gate"))


def downgrade() -> None:
    pass

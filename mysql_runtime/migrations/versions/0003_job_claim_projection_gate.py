"""Derive the MySQL-only claim projection from authoritative job fields."""

from collections.abc import Sequence

revision = "0003_job_claim_projection_gate"
down_revision: str | Sequence[str] | None = "0002_job_claim_projection"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The runtime maintains the projection atomically in its conditional DML.
    # Do not create a trigger: company MySQL accounts do not have that privilege.
    pass


def downgrade() -> None:
    pass

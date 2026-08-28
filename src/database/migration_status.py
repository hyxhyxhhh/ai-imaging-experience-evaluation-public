"""Read-only Alembic revision status check; never applies migrations."""

from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

SUPPORTED_REVISIONS = (
    "0001_m0_postgresql_baseline",
    "0002_task004_public_event_replay",
    "0003_task005b_scoring_slice",
    "0004_task005b_scoring_hardening",
    "0005_task005c_dify_turn_binding",
    "0006_task005c_run_status_task",
    "0007_task011a_feishu_inbound",
    "0008_task011a_feishu_outbound",
    "0009_task011a_delivery_app_idx",
    "0010_task011a_public_s1_audience",
)
HEAD_REVISION = SUPPORTED_REVISIONS[-1]
VERSION_TABLE = "public.alembic_version"


class MigrationState(StrEnum):
    CURRENT = "current"
    UPGRADE_REQUIRED = "upgrade_required"
    INCOMPATIBLE = "incompatible"


@dataclass(frozen=True, slots=True)
class MigrationStatus:
    state: MigrationState
    database_revision: str | None
    supported_revision: str = HEAD_REVISION


async def check_migration_status(engine: AsyncEngine) -> MigrationStatus:
    """Inspect revision state without creating schemas, tables, or version rows."""

    async with engine.connect() as connection:
        table_exists = await connection.scalar(
            text("SELECT to_regclass(:qualified_name) IS NOT NULL"),
            {"qualified_name": VERSION_TABLE},
        )
        if not table_exists:
            return MigrationStatus(MigrationState.UPGRADE_REQUIRED, None)
        revisions = tuple(
            await connection.scalars(text(f"SELECT version_num FROM {VERSION_TABLE} ORDER BY 1"))
        )
    if not revisions:
        return MigrationStatus(MigrationState.UPGRADE_REQUIRED, None)
    if len(revisions) != 1:
        return MigrationStatus(MigrationState.INCOMPATIBLE, "multiple_heads")
    return classify_migration_revision(str(revisions[0]))


def classify_migration_revision(
    revision: str | None,
    *,
    supported_revisions: tuple[str, ...] = SUPPORTED_REVISIONS,
) -> MigrationStatus:
    """Classify a revision against the code-owned linear migration history."""

    if not supported_revisions or len(set(supported_revisions)) != len(supported_revisions):
        raise ValueError("supported migration revisions must be non-empty and unique")
    head_revision = supported_revisions[-1]
    if revision in {None, ""}:
        return MigrationStatus(
            MigrationState.UPGRADE_REQUIRED,
            None,
            supported_revision=head_revision,
        )
    if revision == head_revision:
        return MigrationStatus(
            MigrationState.CURRENT,
            revision,
            supported_revision=head_revision,
        )
    if revision in supported_revisions[:-1]:
        return MigrationStatus(
            MigrationState.UPGRADE_REQUIRED,
            revision,
            supported_revision=head_revision,
        )
    return MigrationStatus(
        MigrationState.INCOMPATIBLE,
        revision,
        supported_revision=head_revision,
    )

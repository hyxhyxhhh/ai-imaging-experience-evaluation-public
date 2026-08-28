"""Synthetic, deterministic PostgreSQL integration records."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid5

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from database.models import (
    PermissionScopeRow,
    RoleRow,
    TenantRow,
    UserRoleRow,
    UserRow,
)

NAMESPACE = UUID("10000000-0000-0000-0000-000000000003")


def synthetic_uuid(name: str) -> UUID:
    return uuid5(NAMESPACE, name)


@dataclass(frozen=True, slots=True)
class TenantSeed:
    tenant_id: UUID
    user_id: UUID
    scope_id: UUID


async def seed_tenant(
    engine: AsyncEngine,
    key: str,
    *,
    classification_clearance: str = "S2",
    role_codes: tuple[str, ...] = (),
) -> TenantSeed:
    now = datetime(2026, 8, 6, 0, 0, tzinfo=UTC)
    seed = TenantSeed(
        tenant_id=synthetic_uuid(f"tenant:{key}"),
        user_id=synthetic_uuid(f"user:{key}"),
        scope_id=synthetic_uuid(f"scope:{key}"),
    )
    async with engine.begin() as connection:
        await connection.execute(
            insert(TenantRow).values(
                id=seed.tenant_id,
                tenant_key=key,
                name=f"Synthetic {key}",
                status="active",
                row_version=0,
                created_at=now,
                updated_at=now,
            )
        )
        await connection.execute(
            insert(UserRow).values(
                id=seed.user_id,
                tenant_id=seed.tenant_id,
                user_key=f"user-{key}",
                display_name=f"Synthetic User {key}",
                status="active",
                row_version=0,
                created_at=now,
                updated_at=now,
            )
        )
        await connection.execute(
            insert(PermissionScopeRow).values(
                id=seed.scope_id,
                tenant_id=seed.tenant_id,
                name=f"Synthetic Scope {key}",
                classification_clearance=classification_clearance,
                project_ids_json=[f"project-{key}"],
                scenario_ids_json=[],
                source_ids_json=[],
                document_ids_json=[],
                valid_from=now,
                status="active",
                row_version=0,
                created_at=now,
                updated_at=now,
            )
        )
        for code in role_codes:
            role_id = synthetic_uuid(f"role:{key}:{code}")
            await connection.execute(
                insert(RoleRow).values(
                    id=role_id,
                    tenant_id=seed.tenant_id,
                    code=code,
                    name=f"Synthetic {code}",
                    status="active",
                    row_version=0,
                    created_at=now,
                    updated_at=now,
                )
            )
            await connection.execute(
                insert(UserRoleRow).values(
                    id=synthetic_uuid(f"user-role:{key}:{code}"),
                    tenant_id=seed.tenant_id,
                    user_id=seed.user_id,
                    role_id=role_id,
                    permission_scope_id=seed.scope_id,
                    valid_from=now,
                    status="active",
                    created_at=now,
                )
            )
    return seed

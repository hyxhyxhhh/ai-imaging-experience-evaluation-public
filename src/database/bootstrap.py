"""Explicit idempotent local-MVP identity bootstrap; never runs at app startup."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from database.models import (
    PermissionScopeRow,
    RoleRow,
    TenantRow,
    UserRoleRow,
    UserRow,
)
from imaging_domain.persistence import RepositoryError

LOCAL_MVP_NAMESPACE = UUID("ad7f3a46-1f84-4c1d-9ef5-23354591c7ec")


@dataclass(frozen=True, slots=True)
class LocalMvpBootstrapSpec:
    tenant_key: str = "local-mvp"
    tenant_name: str = "影像体验评测"
    user_key: str = "local-mvp-principal"
    user_display_name: str = "本地评测用户"
    role_code: str = "tester"
    role_name: str = "评测人员"
    scope_name: str = "本地 MVP 范围"
    classification_clearance: str = "S2"


@dataclass(frozen=True, slots=True)
class LocalMvpBootstrapResult:
    tenant_id: UUID
    user_id: UUID
    role_id: UUID
    scope_id: UUID
    grant_id: UUID


def stable_local_id(kind: str, key: str) -> UUID:
    return uuid5(LOCAL_MVP_NAMESPACE, f"{kind}:{key}")


async def bootstrap_local_mvp(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    spec: LocalMvpBootstrapSpec,
) -> LocalMvpBootstrapResult:
    """Create or verify the local principal without changing database privileges."""

    now = datetime.now(UTC)
    async with session_factory() as session, session.begin():
        try:
            tenant = await session.scalar(
                select(TenantRow).where(TenantRow.tenant_key == spec.tenant_key)
            )
            if tenant is None:
                tenant = TenantRow(
                    id=stable_local_id("tenant", spec.tenant_key),
                    tenant_key=spec.tenant_key,
                    name=spec.tenant_name,
                    status="active",
                )
                session.add(tenant)
                await session.flush()
            _require(tenant.status == "active", "LOCAL_MVP_TENANT_INVALID")

            user = await session.scalar(
                select(UserRow).where(
                    UserRow.tenant_id == tenant.id,
                    UserRow.user_key == spec.user_key,
                )
            )
            if user is None:
                user = UserRow(
                    id=stable_local_id("user", f"{spec.tenant_key}:{spec.user_key}"),
                    tenant_id=tenant.id,
                    user_key=spec.user_key,
                    display_name=spec.user_display_name,
                    status="active",
                )
                session.add(user)
                await session.flush()
            _require(user.status == "active", "LOCAL_MVP_USER_INVALID")

            role = await session.scalar(
                select(RoleRow).where(
                    RoleRow.tenant_id == tenant.id,
                    RoleRow.code == spec.role_code,
                )
            )
            if role is None:
                role = RoleRow(
                    id=stable_local_id("role", f"{spec.tenant_key}:{spec.role_code}"),
                    tenant_id=tenant.id,
                    code=spec.role_code,
                    name=spec.role_name,
                    status="active",
                )
                session.add(role)
                await session.flush()
            _require(role.status == "active", "LOCAL_MVP_ROLE_INVALID")

            scope_id = stable_local_id("scope", f"{spec.tenant_key}:default")
            scope = await session.get(PermissionScopeRow, scope_id)
            if scope is None:
                scope = PermissionScopeRow(
                    id=scope_id,
                    tenant_id=tenant.id,
                    name=spec.scope_name,
                    classification_clearance=spec.classification_clearance,
                    project_ids_json=["local-mvp"],
                    scenario_ids_json=[],
                    source_ids_json=[],
                    document_ids_json=[],
                    valid_from=now,
                    status="active",
                )
                session.add(scope)
                await session.flush()
            _require(scope.tenant_id == tenant.id, "LOCAL_MVP_SCOPE_INVALID")
            _require(scope.status == "active", "LOCAL_MVP_SCOPE_INVALID")
            _require(
                scope.classification_clearance == spec.classification_clearance,
                "LOCAL_MVP_SCOPE_INVALID",
            )

            grant_id = stable_local_id(
                "grant", f"{tenant.id}:{user.id}:{role.id}:{scope.id}"
            )
            grant = await session.get(UserRoleRow, grant_id)
            if grant is None:
                grant = UserRoleRow(
                    id=grant_id,
                    tenant_id=tenant.id,
                    user_id=user.id,
                    role_id=role.id,
                    permission_scope_id=scope.id,
                    valid_from=now,
                    status="active",
                )
                session.add(grant)
                await session.flush()
            _require(grant.status == "active", "LOCAL_MVP_GRANT_INVALID")
        except RepositoryError:
            raise
        except SQLAlchemyError:
            raise RepositoryError(
                "LOCAL_MVP_BOOTSTRAP_FAILED",
                "Local MVP bootstrap failed.",
            ) from None
    return LocalMvpBootstrapResult(tenant.id, user.id, role.id, scope.id, grant.id)


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise RepositoryError(code, "Existing local MVP identity is incompatible.")

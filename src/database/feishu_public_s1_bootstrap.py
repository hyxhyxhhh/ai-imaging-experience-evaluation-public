"""Explicit atomic bootstrap for the fixed TASK-011B public-S1 principal."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import and_, or_, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.sql.elements import ColumnElement

from database.bootstrap import stable_local_id
from database.feishu_onboarding_repository import (
    SqlAlchemyFeishuOnboardingTargetRepository,
)
from database.models import (
    PermissionScopeRow,
    RoleRow,
    TenantRow,
    UserRoleRow,
    UserRow,
)
from database.task011a_target import (
    Task011aDatabaseTarget,
    validate_task011a_connected_target,
)
from imaging_domain.feishu_onboarding import FeishuOnboardingTargetError

_VALID_FROM = datetime(2026, 1, 1, tzinfo=UTC)


class FeishuPublicS1BootstrapError(RuntimeError):
    """Fixed bootstrap failure that never includes database values."""


class FeishuPublicS1BootstrapStatus(StrEnum):
    BOOTSTRAPPED = "FEISHU_PUBLIC_S1_BOOTSTRAPPED"
    REPLAYED = "FEISHU_PUBLIC_S1_REPLAYED"


@dataclass(frozen=True, slots=True, repr=False)
class FeishuPublicS1BootstrapSpec:
    tenant_key: str = "task011b-feishu-public-s1"
    tenant_name: str = "飞书公开 S1 演示租户"
    user_key: str = "task011b-feishu-public-s1-principal"
    user_display_name: str = "飞书公开 S1 用户"
    role_code: str = "feishu_public_s1_viewer"
    role_name: str = "飞书公开 S1 查看者"
    scope_name: str = "飞书公开知识与 AG23 基础档位"
    scenario_ids: tuple[str, ...] = ("public-knowledge-qa", "ag23-base-tier")

    def __repr__(self) -> str:
        return "FeishuPublicS1BootstrapSpec(values='[CONTROLLED]')"

    @property
    def tenant_id(self) -> UUID:
        return stable_local_id("task011b-tenant", self.tenant_key)

    @property
    def user_id(self) -> UUID:
        return stable_local_id(
            "task011b-user",
            f"{self.tenant_key}:{self.user_key}",
        )

    @property
    def role_id(self) -> UUID:
        return stable_local_id(
            "task011b-role",
            f"{self.tenant_key}:{self.role_code}",
        )

    @property
    def scope_id(self) -> UUID:
        return stable_local_id("task011b-scope", f"{self.tenant_key}:public-s1")

    @property
    def grant_id(self) -> UUID:
        return stable_local_id(
            "task011b-grant",
            f"{self.tenant_id}:{self.user_id}:{self.role_id}:{self.scope_id}",
        )

    @property
    def valid_from(self) -> datetime:
        return _VALID_FROM


@dataclass(frozen=True, slots=True, repr=False)
class _ExistingBundle:
    tenant: TenantRow | None
    user: UserRow | None
    role: RoleRow | None
    scope: PermissionScopeRow | None
    grant: UserRoleRow | None

    def __repr__(self) -> str:
        return "_ExistingBundle(values='[CONTROLLED]')"


def create_feishu_public_s1_bootstrap_engine(
    target: Task011aDatabaseTarget,
) -> AsyncEngine:
    """Create the isolated owner engine without exposing its controlled URL."""

    return create_async_engine(
        make_url(target.migration_url),
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"options": "-c statement_timeout=5000 -c timezone=UTC"},
    )


class SqlAlchemyFeishuPublicS1BootstrapRepository:
    def __init__(
        self,
        session: AsyncSession,
        *,
        spec: FeishuPublicS1BootstrapSpec,
        now: datetime,
    ) -> None:
        self._session = session
        self._spec = spec
        self._now = now

    async def bootstrap(self) -> FeishuPublicS1BootstrapStatus:
        existing = await self._load_existing()
        present = (
            existing.tenant,
            existing.user,
            existing.role,
            existing.scope,
            existing.grant,
        )
        if all(row is None for row in present):
            tenant, user, role, scope, grant = self._new_rows()
            self._session.add_all((tenant,))
            await self._session.flush()
            self._session.add_all((user, role, scope))
            await self._session.flush()
            self._session.add_all((grant,))
            await self._session.flush()
            status = FeishuPublicS1BootstrapStatus.BOOTSTRAPPED
        elif all(row is not None for row in present) and self._matches(existing):
            status = FeishuPublicS1BootstrapStatus.REPLAYED
        else:
            raise FeishuPublicS1BootstrapError("FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED")
        await self._prove_unique_authorization()
        return status

    async def _load_existing(self) -> _ExistingBundle:
        spec = self._spec
        tenant = await _load_single(
            self._session,
            TenantRow,
            or_(TenantRow.id == spec.tenant_id, TenantRow.tenant_key == spec.tenant_key),
        )
        user = await _load_single(
            self._session,
            UserRow,
            or_(
                UserRow.id == spec.user_id,
                and_(
                    UserRow.tenant_id == spec.tenant_id,
                    UserRow.user_key == spec.user_key,
                ),
            ),
        )
        role = await _load_single(
            self._session,
            RoleRow,
            or_(
                RoleRow.id == spec.role_id,
                and_(
                    RoleRow.tenant_id == spec.tenant_id,
                    RoleRow.code == spec.role_code,
                ),
            ),
        )
        scope = await _load_single(
            self._session,
            PermissionScopeRow,
            or_(
                PermissionScopeRow.id == spec.scope_id,
                and_(
                    PermissionScopeRow.tenant_id == spec.tenant_id,
                    PermissionScopeRow.name == spec.scope_name,
                ),
            ),
        )
        grant = await _load_single(
            self._session,
            UserRoleRow,
            or_(
                UserRoleRow.id == spec.grant_id,
                and_(
                    UserRoleRow.tenant_id == spec.tenant_id,
                    UserRoleRow.user_id == spec.user_id,
                    UserRoleRow.role_id == spec.role_id,
                    UserRoleRow.permission_scope_id == spec.scope_id,
                ),
            ),
        )
        return _ExistingBundle(tenant, user, role, scope, grant)

    def _new_rows(
        self,
    ) -> tuple[TenantRow, UserRow, RoleRow, PermissionScopeRow, UserRoleRow]:
        spec = self._spec
        return (
            TenantRow(
                id=spec.tenant_id,
                tenant_key=spec.tenant_key,
                name=spec.tenant_name,
                status="active",
            ),
            UserRow(
                id=spec.user_id,
                tenant_id=spec.tenant_id,
                user_key=spec.user_key,
                display_name=spec.user_display_name,
                status="active",
            ),
            RoleRow(
                id=spec.role_id,
                tenant_id=spec.tenant_id,
                code=spec.role_code,
                name=spec.role_name,
                status="active",
            ),
            PermissionScopeRow(
                id=spec.scope_id,
                tenant_id=spec.tenant_id,
                name=spec.scope_name,
                classification_clearance="S1",
                project_ids_json=[],
                scenario_ids_json=list(spec.scenario_ids),
                source_ids_json=[],
                document_ids_json=[],
                valid_from=spec.valid_from,
                valid_to=None,
                status="active",
            ),
            UserRoleRow(
                id=spec.grant_id,
                tenant_id=spec.tenant_id,
                user_id=spec.user_id,
                role_id=spec.role_id,
                permission_scope_id=spec.scope_id,
                valid_from=spec.valid_from,
                valid_to=None,
                status="active",
            ),
        )

    def _matches(self, bundle: _ExistingBundle) -> bool:
        spec = self._spec
        tenant = bundle.tenant
        user = bundle.user
        role = bundle.role
        scope = bundle.scope
        grant = bundle.grant
        return bool(
            tenant is not None
            and tenant.id == spec.tenant_id
            and tenant.tenant_key == spec.tenant_key
            and tenant.name == spec.tenant_name
            and tenant.status == "active"
            and user is not None
            and user.id == spec.user_id
            and user.tenant_id == spec.tenant_id
            and user.user_key == spec.user_key
            and user.display_name == spec.user_display_name
            and user.status == "active"
            and role is not None
            and role.id == spec.role_id
            and role.tenant_id == spec.tenant_id
            and role.code == spec.role_code
            and role.name == spec.role_name
            and role.status == "active"
            and scope is not None
            and scope.id == spec.scope_id
            and scope.tenant_id == spec.tenant_id
            and scope.name == spec.scope_name
            and scope.classification_clearance == "S1"
            and scope.project_ids_json == []
            and scope.scenario_ids_json == list(spec.scenario_ids)
            and scope.source_ids_json == []
            and scope.document_ids_json == []
            and scope.valid_from == spec.valid_from
            and scope.valid_to is None
            and scope.status == "active"
            and grant is not None
            and grant.id == spec.grant_id
            and grant.tenant_id == spec.tenant_id
            and grant.user_id == spec.user_id
            and grant.role_id == spec.role_id
            and grant.permission_scope_id == spec.scope_id
            and grant.valid_from == spec.valid_from
            and grant.valid_to is None
            and grant.status == "active"
        )

    async def _prove_unique_authorization(self) -> None:
        spec = self._spec
        try:
            target = await SqlAlchemyFeishuOnboardingTargetRepository(
                self._session,
                now_factory=lambda: self._now,
            ).resolve_unique_current_s1()
        except FeishuOnboardingTargetError:
            raise FeishuPublicS1BootstrapError(
                "FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED"
            ) from None
        if (
            target.tenant_id != spec.tenant_id
            or target.user_id != spec.user_id
            or target.permission_scope_id != spec.scope_id
            or target.roles != (spec.role_code,)
        ):
            raise FeishuPublicS1BootstrapError("FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED")


async def bootstrap_feishu_public_s1(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now_factory: Callable[[], datetime] | None = None,
) -> FeishuPublicS1BootstrapStatus:
    """Create or exactly replay the controlled principal in one transaction."""

    controlled_spec = FeishuPublicS1BootstrapSpec()
    now = (now_factory or (lambda: datetime.now(UTC)))()
    session = session_factory()
    try:
        transaction = await session.begin()
    except SQLAlchemyError:
        await session.close()
        raise FeishuPublicS1BootstrapError(
            "FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED"
        ) from None
    try:
        endpoint = (
            await session.execute(
                text("SELECT current_database(), host(inet_server_addr())")
            )
        ).one_or_none()
        if endpoint is None:
            raise FeishuPublicS1BootstrapError("FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED")
        validate_task011a_connected_target(endpoint[0], endpoint[1])
        await session.execute(text("SELECT pg_advisory_xact_lock(11011)"))
        status = await SqlAlchemyFeishuPublicS1BootstrapRepository(
            session,
            spec=controlled_spec,
            now=now,
        ).bootstrap()
        await transaction.commit()
        return status
    except FeishuPublicS1BootstrapError:
        if transaction.is_active:
            await transaction.rollback()
        raise
    except (SQLAlchemyError, ValueError):
        if transaction.is_active:
            await transaction.rollback()
        raise FeishuPublicS1BootstrapError(
            "FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED"
        ) from None
    finally:
        if transaction.is_active:
            await transaction.rollback()
        await session.close()


async def _load_single[Row](
    session: AsyncSession,
    entity: type[Row],
    predicate: ColumnElement[bool],
) -> Row | None:
    rows = list((await session.scalars(select(entity).where(predicate))).all())
    if len(rows) > 1:
        raise FeishuPublicS1BootstrapError("FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED")
    return rows[0] if rows else None

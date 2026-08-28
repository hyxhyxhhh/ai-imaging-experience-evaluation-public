"""Read-only PostgreSQL resolver for one current TASK-011A S1 onboarding target."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from database.feishu_authorization import resolve_current_s1_authorization
from database.models import PermissionScopeRow, RoleRow, TenantRow, UserRoleRow, UserRow
from database.task011a_target import validate_task011a_connected_target
from imaging_domain.feishu_onboarding import (
    FeishuOnboardingInternalTarget,
    FeishuOnboardingTargetError,
)
from imaging_domain.persistence import RepositoryError


def create_feishu_onboarding_engine(runtime_url: str) -> AsyncEngine:
    """Create the isolated finalize engine after the caller validates the target."""

    return create_async_engine(
        make_url(runtime_url),
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"options": "-c statement_timeout=5000 -c timezone=UTC"},
    )


class SqlAlchemyFeishuOnboardingTargetRepository:
    """Resolve a unique tuple, then re-prove it with the shared authorization evaluator."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        now_factory: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._now_factory = now_factory or (lambda: datetime.now(UTC))

    async def resolve_unique_current_s1(self) -> FeishuOnboardingInternalTarget:
        now = self._now_factory()
        statement = (
            select(TenantRow.id, UserRow.id, PermissionScopeRow.id)
            .select_from(TenantRow)
            .join(UserRow, UserRow.tenant_id == TenantRow.id)
            .join(PermissionScopeRow, PermissionScopeRow.tenant_id == TenantRow.id)
            .join(
                UserRoleRow,
                and_(
                    UserRoleRow.tenant_id == TenantRow.id,
                    UserRoleRow.user_id == UserRow.id,
                    UserRoleRow.permission_scope_id == PermissionScopeRow.id,
                ),
            )
            .join(
                RoleRow,
                and_(
                    RoleRow.tenant_id == UserRoleRow.tenant_id,
                    RoleRow.id == UserRoleRow.role_id,
                ),
            )
            .where(
                TenantRow.status == "active",
                UserRow.status == "active",
                PermissionScopeRow.status == "active",
                PermissionScopeRow.classification_clearance == "S1",
                PermissionScopeRow.valid_from <= now,
                or_(PermissionScopeRow.valid_to.is_(None), PermissionScopeRow.valid_to > now),
                UserRoleRow.status == "active",
                UserRoleRow.valid_from <= now,
                or_(UserRoleRow.valid_to.is_(None), UserRoleRow.valid_to > now),
                RoleRow.status == "active",
            )
            .distinct()
        )
        try:
            rows = (await self._session.execute(statement)).all()
        except SQLAlchemyError:
            raise FeishuOnboardingTargetError(
                "FEISHU_ONBOARDING_TARGET_LOOKUP_FAILED"
            ) from None
        candidates = sorted(
            {(row[0], row[1], row[2]) for row in rows},
            key=lambda candidate: tuple(str(value) for value in candidate),
        )
        if not candidates:
            raise FeishuOnboardingTargetError("FEISHU_ONBOARDING_TARGET_MISSING")
        if len(candidates) != 1:
            raise FeishuOnboardingTargetError("FEISHU_ONBOARDING_TARGET_AMBIGUOUS")
        tenant_id, user_id, scope_id = candidates[0]
        try:
            principal = await resolve_current_s1_authorization(
                self._session,
                tenant_id=tenant_id,
                user_id=user_id,
                permission_scope_id=scope_id,
                now=now,
            )
        except RepositoryError:
            raise FeishuOnboardingTargetError(
                "FEISHU_ONBOARDING_TARGET_LOOKUP_FAILED"
            ) from None
        if principal is None:
            raise FeishuOnboardingTargetError("FEISHU_ONBOARDING_TARGET_MISSING")
        return FeishuOnboardingInternalTarget(
            tenant_id=tenant_id,
            user_id=user_id,
            permission_scope_id=scope_id,
            roles=principal.roles,
        )


class SqlAlchemyFeishuOnboardingTargetResolver:
    """Own one explicitly read-only transaction for finalize target resolution."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        expected_runtime_role: str,
        now_factory: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._expected_runtime_role = expected_runtime_role
        self._now_factory = now_factory

    async def resolve_unique_current_s1(self) -> FeishuOnboardingInternalTarget:
        session = self._session_factory()
        transaction = await session.begin()
        try:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            endpoint = (
                await session.execute(
                    text(
                        "SELECT current_database(), host(inet_server_addr()), "
                        "current_user"
                    )
                )
            ).one_or_none()
            if endpoint is None:
                raise FeishuOnboardingTargetError(
                    "FEISHU_ONBOARDING_TARGET_LOOKUP_FAILED"
                )
            try:
                validate_task011a_connected_target(endpoint[0], endpoint[1])
            except ValueError:
                raise FeishuOnboardingTargetError(
                    "FEISHU_ONBOARDING_TARGET_LOOKUP_FAILED"
                ) from None
            current_role = endpoint[2]
            if current_role != self._expected_runtime_role:
                raise FeishuOnboardingTargetError(
                    "FEISHU_ONBOARDING_TARGET_LOOKUP_FAILED"
                )
            return await SqlAlchemyFeishuOnboardingTargetRepository(
                session,
                now_factory=self._now_factory,
            ).resolve_unique_current_s1()
        except FeishuOnboardingTargetError:
            raise
        except SQLAlchemyError:
            raise FeishuOnboardingTargetError(
                "FEISHU_ONBOARDING_TARGET_LOOKUP_FAILED"
            ) from None
        finally:
            if transaction.is_active:
                await transaction.rollback()
            await session.close()

"""Read-only TASK-011A target resolution for the formal Dify Tool ingress."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, or_, select, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    AsyncSessionTransaction,
    async_sessionmaker,
)

from database.feishu_authorization import resolve_current_s1_authorization
from database.models import FeishuAppBindingRow, PermissionScopeRow, TenantRow, UserRow
from database.task011a_target import validate_task011a_connected_target


class FeishuFormalTargetError(RuntimeError):
    """Fixed-code failure for the isolated formal Tool ingress target gate."""


@dataclass(frozen=True, slots=True)
class FeishuFormalRuntimeTarget:
    """Server-derived keys for one authorized tenant-public S1 app binding."""

    tenant_key: str = field(repr=False)
    user_key: str = field(repr=False)
    scope_name: str = field(repr=False)
    app_id: str = field(repr=False)
    tenant_id: UUID = field(repr=False)
    user_id: UUID = field(repr=False)
    permission_scope_id: UUID = field(repr=False)
    roles: tuple[str, ...] = field(repr=False)

    def __repr__(self) -> str:
        return "FeishuFormalRuntimeTarget([REDACTED])"


class SqlAlchemyFeishuFormalTargetResolver:
    """Resolve exactly one active public app and re-prove its S1 grant chain."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        expected_runtime_role: str,
        now_factory: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._expected_runtime_role = expected_runtime_role
        self._now_factory = now_factory or (lambda: datetime.now(UTC))

    async def resolve(self) -> FeishuFormalRuntimeTarget:
        session = self._session_factory()
        transaction: AsyncSessionTransaction | None = None
        target: FeishuFormalRuntimeTarget | None = None
        failure: FeishuFormalTargetError | None = None
        try:
            transaction = await session.begin()
            target = await self._resolve_in_transaction(session)
        except FeishuFormalTargetError as exc:
            failure = exc
        except Exception:
            failure = FeishuFormalTargetError("FEISHU_FORMAL_TARGET_LOOKUP_FAILED")

        cleanup_failed = False
        if transaction is not None:
            try:
                if transaction.is_active:
                    await transaction.rollback()
            except BaseException:
                cleanup_failed = True
        try:
            await session.close()
        except BaseException:
            cleanup_failed = True

        if failure is not None:
            raise failure from None
        if cleanup_failed or target is None:
            raise FeishuFormalTargetError("FEISHU_FORMAL_TARGET_LOOKUP_FAILED")
        return target

    async def _resolve_in_transaction(
        self, session: AsyncSession
    ) -> FeishuFormalRuntimeTarget:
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
            raise FeishuFormalTargetError("FEISHU_FORMAL_TARGET_LOOKUP_FAILED")
        try:
            validate_task011a_connected_target(endpoint[0], endpoint[1])
        except ValueError:
            raise FeishuFormalTargetError("FEISHU_FORMAL_TARGET_LOOKUP_FAILED") from None
        if endpoint[2] != self._expected_runtime_role:
            raise FeishuFormalTargetError("FEISHU_FORMAL_TARGET_LOOKUP_FAILED")

        now = self._now_factory()
        rows = (
            await session.execute(
                select(
                    FeishuAppBindingRow.app_id,
                    FeishuAppBindingRow.tenant_id,
                    FeishuAppBindingRow.public_user_id,
                    FeishuAppBindingRow.public_permission_scope_id,
                    TenantRow.tenant_key,
                    UserRow.user_key,
                    PermissionScopeRow.name,
                )
                .join(TenantRow, TenantRow.id == FeishuAppBindingRow.tenant_id)
                .join(
                    UserRow,
                    and_(
                        UserRow.tenant_id == FeishuAppBindingRow.tenant_id,
                        UserRow.id == FeishuAppBindingRow.public_user_id,
                    ),
                )
                .join(
                    PermissionScopeRow,
                    and_(
                        PermissionScopeRow.tenant_id == FeishuAppBindingRow.tenant_id,
                        PermissionScopeRow.id
                        == FeishuAppBindingRow.public_permission_scope_id,
                    ),
                )
                .where(
                    FeishuAppBindingRow.status == "active",
                    FeishuAppBindingRow.audience_mode == "tenant_s1_public",
                    TenantRow.status == "active",
                    UserRow.status == "active",
                    PermissionScopeRow.status == "active",
                    PermissionScopeRow.classification_clearance == "S1",
                    PermissionScopeRow.valid_from <= now,
                    or_(
                        PermissionScopeRow.valid_to.is_(None),
                        PermissionScopeRow.valid_to > now,
                    ),
                )
            )
        ).all()
        if not rows:
            raise FeishuFormalTargetError("FEISHU_FORMAL_TARGET_MISSING")
        if len(rows) != 1:
            raise FeishuFormalTargetError("FEISHU_FORMAL_TARGET_AMBIGUOUS")
        row = rows[0]
        tenant_id, user_id, scope_id = row[1], row[2], row[3]
        if not all(isinstance(value, UUID) for value in (tenant_id, user_id, scope_id)):
            raise FeishuFormalTargetError("FEISHU_FORMAL_TARGET_LOOKUP_FAILED")
        principal = await resolve_current_s1_authorization(
            session,
            tenant_id=tenant_id,
            user_id=user_id,
            permission_scope_id=scope_id,
            now=now,
        )
        if (
            principal is None
            or principal.tenant_id != tenant_id
            or principal.user_id != user_id
            or principal.roles == ()
            or not any(
                scope.id == scope_id and scope.classification_clearance == "S1"
                for scope in principal.scopes
            )
        ):
            raise FeishuFormalTargetError("FEISHU_FORMAL_TARGET_MISSING")
        return FeishuFormalRuntimeTarget(
            app_id=row[0],
            tenant_id=tenant_id,
            user_id=user_id,
            permission_scope_id=scope_id,
            tenant_key=row[4],
            user_key=row[5],
            scope_name=row[6],
            roles=principal.roles,
        )

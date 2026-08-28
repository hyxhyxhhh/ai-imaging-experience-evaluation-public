"""Shared PostgreSQL proof for a currently authorized Feishu S1 principal."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import PermissionScopeRow, RoleRow, TenantRow, UserRoleRow, UserRow
from imaging_domain.formal_persistence import PrincipalScopeRecord, TrustedPrincipalRecord
from imaging_domain.persistence import RepositoryError


@dataclass(frozen=True, slots=True)
class FeishuAuthorizationGrantFact:
    tenant_status: str
    user_id: UUID
    user_status: str
    display_name: str
    scope_id: UUID
    scope_name: str
    scope_status: str
    scope_classification: str
    scope_valid_from: datetime
    scope_valid_to: datetime | None
    user_role_status: str | None
    user_role_valid_from: datetime | None
    user_role_valid_to: datetime | None
    role_status: str | None
    role_code: str | None


def authorize_s1_grant_facts(
    facts: list[FeishuAuthorizationGrantFact],
    *,
    tenant_id: UUID,
    user_id: UUID,
    permission_scope_id: UUID,
    now: datetime,
) -> TrustedPrincipalRecord | None:
    """Validate one subject and derive only its current, active database roles."""

    if not facts:
        return None
    first = facts[0]
    subject_valid = (
        first.tenant_status == "active"
        and first.user_id == user_id
        and first.user_status == "active"
        and first.scope_id == permission_scope_id
        and first.scope_status == "active"
        and first.scope_classification == "S1"
        and first.scope_valid_from <= now
        and (first.scope_valid_to is None or first.scope_valid_to > now)
    )
    if not subject_valid or any(
        fact.tenant_status != first.tenant_status
        or fact.user_id != first.user_id
        or fact.user_status != first.user_status
        or fact.display_name != first.display_name
        or fact.scope_id != first.scope_id
        or fact.scope_name != first.scope_name
        or fact.scope_status != first.scope_status
        or fact.scope_classification != first.scope_classification
        or fact.scope_valid_from != first.scope_valid_from
        or fact.scope_valid_to != first.scope_valid_to
        for fact in facts
    ):
        return None
    roles = tuple(
        sorted(
            {
                fact.role_code
                for fact in facts
                if fact.user_role_status == "active"
                and fact.user_role_valid_from is not None
                and fact.user_role_valid_from <= now
                and (fact.user_role_valid_to is None or fact.user_role_valid_to > now)
                and fact.role_status == "active"
                and fact.role_code is not None
            }
        )
    )
    if not roles:
        return None
    return TrustedPrincipalRecord(
        tenant_id=tenant_id,
        user_id=user_id,
        display_name=first.display_name,
        roles=roles,
        scopes=(
            PrincipalScopeRecord(
                id=permission_scope_id,
                name=first.scope_name,
                classification_clearance=first.scope_classification,
            ),
        ),
    )


async def resolve_current_s1_authorization(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    user_id: UUID,
    permission_scope_id: UUID,
    now: datetime,
) -> TrustedPrincipalRecord | None:
    """Load and validate the complete tenant/user/scope/UserRole/Role chain."""

    statement = (
        select(
            TenantRow.status.label("tenant_status"),
            UserRow.id.label("user_id"),
            UserRow.status.label("user_status"),
            UserRow.display_name.label("display_name"),
            PermissionScopeRow.id.label("scope_id"),
            PermissionScopeRow.name.label("scope_name"),
            PermissionScopeRow.status.label("scope_status"),
            PermissionScopeRow.classification_clearance.label("scope_classification"),
            PermissionScopeRow.valid_from.label("scope_valid_from"),
            PermissionScopeRow.valid_to.label("scope_valid_to"),
            UserRoleRow.status.label("user_role_status"),
            UserRoleRow.valid_from.label("user_role_valid_from"),
            UserRoleRow.valid_to.label("user_role_valid_to"),
            RoleRow.status.label("role_status"),
            RoleRow.code.label("role_code"),
        )
        .join(UserRow, UserRow.tenant_id == TenantRow.id)
        .join(PermissionScopeRow, PermissionScopeRow.tenant_id == TenantRow.id)
        .outerjoin(
            UserRoleRow,
            and_(
                UserRoleRow.tenant_id == TenantRow.id,
                UserRoleRow.user_id == UserRow.id,
                UserRoleRow.permission_scope_id == PermissionScopeRow.id,
            ),
        )
        .outerjoin(
            RoleRow,
            and_(
                RoleRow.tenant_id == UserRoleRow.tenant_id,
                RoleRow.id == UserRoleRow.role_id,
            ),
        )
        .where(
            TenantRow.id == tenant_id,
            UserRow.id == user_id,
            PermissionScopeRow.id == permission_scope_id,
        )
    )
    try:
        rows = (await session.execute(statement)).mappings().all()
    except SQLAlchemyError as exc:
        retryable = bool(getattr(exc, "connection_invalidated", False))
        raise RepositoryError(
            "REPOSITORY_UNAVAILABLE" if retryable else "REPOSITORY_OPERATION_FAILED",
            "Persistence operation failed.",
            retryable=retryable,
        ) from None
    facts = [FeishuAuthorizationGrantFact(**dict(row)) for row in rows]
    return authorize_s1_grant_facts(
        facts,
        tenant_id=tenant_id,
        user_id=user_id,
        permission_scope_id=permission_scope_id,
        now=now,
    )

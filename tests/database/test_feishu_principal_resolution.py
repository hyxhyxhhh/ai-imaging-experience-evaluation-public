"""Offline repository boundary tests for explicit and tenant-public principals."""

from collections.abc import Callable
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.feishu import FeishuIngressDecision, FeishuPrincipalSource
from database import feishu_repository as repository_module
from database.feishu_repository import SqlAlchemyFeishuIngressRepository
from database.models import FeishuIdentityBindingRow
from imaging_domain.feishu_persistence import FeishuAppBindingRecord
from imaging_domain.formal_persistence import PrincipalScopeRecord, TrustedPrincipalRecord

TENANT_ID = UUID("42000000-0000-4000-8000-000000000001")
EXPLICIT_USER_ID = UUID("42000000-0000-4000-8000-000000000002")
EXPLICIT_SCOPE_ID = UUID("42000000-0000-4000-8000-000000000003")
PUBLIC_USER_ID = UUID("42000000-0000-4000-8000-000000000004")
PUBLIC_SCOPE_ID = UUID("42000000-0000-4000-8000-000000000005")


class _ScalarSession:
    def __init__(self, identity: FeishuIdentityBindingRow | None) -> None:
        self.identity = identity
        self.scalar_calls = 0

    async def scalar(self, statement: object) -> FeishuIdentityBindingRow | None:
        del statement
        self.scalar_calls += 1
        return self.identity


def _app(*, public: bool) -> FeishuAppBindingRecord:
    return FeishuAppBindingRecord(
        tenant_id=TENANT_ID,
        tenant_key="tenant_synthetic",
        app_id="cli_synthetic",
        bot_open_id="ou_synthetic_bot",
        audience_mode="tenant_s1_public" if public else "mapped_only",
        public_user_id=PUBLIC_USER_ID if public else None,
        public_permission_scope_id=PUBLIC_SCOPE_ID if public else None,
    )


def _identity(*, status: str = "active") -> FeishuIdentityBindingRow:
    return FeishuIdentityBindingRow(
        tenant_id=TENANT_ID,
        app_id="cli_synthetic",
        open_id="ou_synthetic_sender",
        user_id=EXPLICIT_USER_ID,
        permission_scope_id=EXPLICIT_SCOPE_ID,
        classification="S1",
        status=status,
    )


def _principal(user_id: UUID, scope_id: UUID) -> TrustedPrincipalRecord:
    return TrustedPrincipalRecord(
        tenant_id=TENANT_ID,
        user_id=user_id,
        display_name="Synthetic User",
        roles=("viewer",),
        scopes=(
            PrincipalScopeRecord(
                id=scope_id,
                name="Synthetic S1",
                classification_clearance="S1",
            ),
        ),
    )


def _install_authorizer(
    monkeypatch: pytest.MonkeyPatch,
    resolver: Callable[[UUID, UUID], TrustedPrincipalRecord | None],
) -> list[tuple[UUID, UUID]]:
    calls: list[tuple[UUID, UUID]] = []

    async def resolve(
        session: AsyncSession,
        *,
        tenant_id: UUID,
        user_id: UUID,
        permission_scope_id: UUID,
        now: object,
    ) -> TrustedPrincipalRecord | None:
        del session, tenant_id, now
        calls.append((user_id, permission_scope_id))
        return resolver(user_id, permission_scope_id)

    monkeypatch.setattr(repository_module, "resolve_current_s1_authorization", resolve)
    return calls


@pytest.mark.asyncio
async def test_explicit_identity_returns_database_roles_and_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_authorizer(monkeypatch, _principal)
    session = _ScalarSession(_identity())
    result = await SqlAlchemyFeishuIngressRepository(
        cast(AsyncSession, session)
    ).resolve_principal(app=_app(public=True), open_id="ou_synthetic_sender")
    assert result.source is FeishuPrincipalSource.EXPLICIT_IDENTITY
    assert result.principal is not None
    assert result.principal.roles == ("viewer",)
    assert calls == [(EXPLICIT_USER_ID, EXPLICIT_SCOPE_ID)]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["disabled", "unexpected"])
async def test_existing_invalid_identity_is_a_negative_override_and_never_falls_back(
    status: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_authorizer(monkeypatch, _principal)
    session = _ScalarSession(_identity(status=status))
    result = await SqlAlchemyFeishuIngressRepository(
        cast(AsyncSession, session)
    ).resolve_principal(app=_app(public=True), open_id="ou_synthetic_sender")
    assert result.principal is None
    assert result.source is None
    assert result.decision is FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED
    assert calls == []


@pytest.mark.asyncio
async def test_revoked_explicit_authorization_blocks_public_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_authorizer(monkeypatch, lambda _user, _scope: None)
    session = _ScalarSession(_identity())
    result = await SqlAlchemyFeishuIngressRepository(
        cast(AsyncSession, session)
    ).resolve_principal(app=_app(public=True), open_id="ou_synthetic_sender")
    assert result.decision is FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED
    assert result.source is None
    assert calls == [(EXPLICIT_USER_ID, EXPLICIT_SCOPE_ID)]


@pytest.mark.asyncio
async def test_no_identity_uses_public_target_only_when_explicitly_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_authorizer(monkeypatch, _principal)
    session = _ScalarSession(None)
    public = await SqlAlchemyFeishuIngressRepository(
        cast(AsyncSession, session)
    ).resolve_principal(app=_app(public=True), open_id="ou_unmapped_employee")
    assert public.source is FeishuPrincipalSource.TENANT_S1_PUBLIC
    assert public.principal is not None
    assert public.principal.user_id == PUBLIC_USER_ID
    assert calls == [(PUBLIC_USER_ID, PUBLIC_SCOPE_ID)]

    calls.clear()
    mapped_only = await SqlAlchemyFeishuIngressRepository(
        cast(AsyncSession, session)
    ).resolve_principal(app=_app(public=False), open_id="ou_unmapped_employee")
    assert mapped_only.decision is FeishuIngressDecision.UNKNOWN_IDENTITY
    assert mapped_only.source is None
    assert calls == []


@pytest.mark.asyncio
async def test_invalid_public_grant_fails_closed_without_a_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_authorizer(monkeypatch, lambda _user, _scope: None)
    result = await SqlAlchemyFeishuIngressRepository(
        cast(AsyncSession, _ScalarSession(None))
    ).resolve_principal(app=_app(public=True), open_id="ou_unmapped_employee")
    assert result.decision is FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED
    assert result.source is None
    assert calls == [(PUBLIC_USER_ID, PUBLIC_SCOPE_ID)]

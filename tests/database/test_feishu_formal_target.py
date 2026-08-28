"""Offline proofs for the formal Tool ingress public-S1 target gate."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from database import feishu_formal_target as target_module
from database.feishu_formal_target import (
    FeishuFormalTargetError,
    SqlAlchemyFeishuFormalTargetResolver,
)
from imaging_domain.formal_persistence import PrincipalScopeRecord, TrustedPrincipalRecord

NOW = datetime(2026, 8, 13, tzinfo=UTC)
TENANT_ID = UUID("71000000-0000-4000-8000-000000000001")
USER_ID = UUID("71000000-0000-4000-8000-000000000002")
SCOPE_ID = UUID("71000000-0000-4000-8000-000000000003")


class _Transaction:
    is_active = True

    def __init__(self, *, rollback_failure: bool = False) -> None:
        self.rolled_back = False
        self.rollback_failure = rollback_failure

    async def rollback(self) -> None:
        if self.rollback_failure:
            raise RuntimeError("synthetic rollback detail")
        self.rolled_back = True
        self.is_active = False


class _Session:
    def __init__(
        self,
        rows: list[tuple[object, ...]],
        *,
        database: object = "imaging_business_test",
        address: object = "127.0.0.1",
        role: object = "task011a_runtime",
        failure_at: int | None = None,
        begin_failure: bool = False,
        rollback_failure: bool = False,
        close_failure: bool = False,
    ) -> None:
        self.rows = rows
        self.database = database
        self.address = address
        self.role = role
        self.failure_at = failure_at
        self.begin_failure = begin_failure
        self.close_failure = close_failure
        self.calls = 0
        self.statements: list[str] = []
        self.transaction = _Transaction(rollback_failure=rollback_failure)
        self.closed = False

    async def begin(self) -> _Transaction:
        if self.begin_failure:
            raise SQLAlchemyError("synthetic begin detail")
        return self.transaction

    async def execute(self, statement: object) -> object:
        self.calls += 1
        rendered = str(statement)
        self.statements.append(rendered)
        if self.failure_at == self.calls:
            raise SQLAlchemyError("synthetic database failure")
        if rendered.startswith("SELECT current_database()"):
            return SimpleNamespace(
                one_or_none=lambda: (self.database, self.address, self.role)
            )
        if rendered.startswith("SELECT imaging_business.feishu_app_bindings.app_id"):
            return SimpleNamespace(all=lambda: self.rows)
        return SimpleNamespace()

    async def close(self) -> None:
        self.closed = True
        if self.close_failure:
            raise RuntimeError("synthetic close detail")


def _row(*, app_id: str = "cli_synthetic") -> tuple[object, ...]:
    return (
        app_id,
        TENANT_ID,
        USER_ID,
        SCOPE_ID,
        "task011b-feishu-public-s1",
        "task011b-feishu-public-s1-principal",
        "Feishu public S1",
    )


def _factory(session: _Session) -> async_sessionmaker[AsyncSession]:
    return cast(async_sessionmaker[AsyncSession], lambda: session)


def _principal() -> TrustedPrincipalRecord:
    return TrustedPrincipalRecord(
        tenant_id=TENANT_ID,
        user_id=USER_ID,
        display_name="Synthetic public S1",
        roles=("feishu_public_s1", "viewer"),
        scopes=(
            PrincipalScopeRecord(
                id=SCOPE_ID,
                name="Feishu public S1",
                classification_clearance="S1",
            ),
        ),
    )


def _install_authorization(monkeypatch: pytest.MonkeyPatch) -> None:
    async def authorize(*args: object, **kwargs: object) -> TrustedPrincipalRecord:
        del args, kwargs
        return _principal()

    monkeypatch.setattr(target_module, "resolve_current_s1_authorization", authorize)


@pytest.mark.asyncio
async def test_unique_public_app_reuses_authoritative_grant_and_actual_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    authorization_calls: list[tuple[UUID, UUID, UUID]] = []

    async def authorize(
        session: AsyncSession,
        *,
        tenant_id: UUID,
        user_id: UUID,
        permission_scope_id: UUID,
        now: datetime,
    ) -> TrustedPrincipalRecord:
        del session
        assert now == NOW
        authorization_calls.append((tenant_id, user_id, permission_scope_id))
        return _principal()

    monkeypatch.setattr(target_module, "resolve_current_s1_authorization", authorize)
    session = _Session([_row()])
    target = await SqlAlchemyFeishuFormalTargetResolver(
        _factory(session),
        expected_runtime_role="task011a_runtime",
        now_factory=lambda: NOW,
    ).resolve()

    assert authorization_calls == [(TENANT_ID, USER_ID, SCOPE_ID)]
    assert target.roles == ("feishu_public_s1", "viewer")
    assert "REDACTED" in repr(target)
    assert "task011b" not in repr(target)
    candidate_sql = session.statements[2]
    for required in (
        "audience_mode",
        "feishu_app_bindings.status",
        "tenants.status",
        "users.status",
        "permission_scopes.status",
        "classification_clearance",
        "valid_from",
        "valid_to",
    ):
        assert required in candidate_sql
    assert session.transaction.rolled_back is True
    assert session.closed is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "code"),
    [
        ([], "FEISHU_FORMAL_TARGET_MISSING"),
        ([_row(), _row(app_id="cli_other")], "FEISHU_FORMAL_TARGET_AMBIGUOUS"),
    ],
)
async def test_zero_or_multiple_public_app_bindings_fail_closed(
    rows: list[tuple[object, ...]], code: str
) -> None:
    with pytest.raises(FeishuFormalTargetError, match=f"^{code}$"):
        await SqlAlchemyFeishuFormalTargetResolver(
            _factory(_Session(rows)),
            expected_runtime_role="task011a_runtime",
            now_factory=lambda: NOW,
        ).resolve()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("database", "address", "role", "failure_at"),
    [
        ("wrong", "127.0.0.1", "task011a_runtime", None),
        ("imaging_business_test", "192.0.2.8", "task011a_runtime", None),
        ("imaging_business_test", "127.0.0.1/32", "task011a_runtime", None),
        ("imaging_business_test", "127.0.0.1", "wrong_role", None),
        ("imaging_business_test", "127.0.0.1", "task011a_runtime", 2),
    ],
)
async def test_invalid_actual_database_or_role_never_queries_candidates(
    database: object, address: object, role: object, failure_at: int | None
) -> None:
    session = _Session(
        [_row()],
        database=database,
        address=address,
        role=role,
        failure_at=failure_at,
    )
    with pytest.raises(
        FeishuFormalTargetError, match=r"^FEISHU_FORMAL_TARGET_LOOKUP_FAILED$"
    ):
        await SqlAlchemyFeishuFormalTargetResolver(
            _factory(session),
            expected_runtime_role="task011a_runtime",
            now_factory=lambda: NOW,
        ).resolve()
    assert not any("feishu_app_bindings.app_id" in item for item in session.statements)


@pytest.mark.asyncio
async def test_inactive_expired_non_s1_or_revoked_authorization_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def reject(*args: object, **kwargs: object) -> None:
        del args, kwargs
        return None

    monkeypatch.setattr(target_module, "resolve_current_s1_authorization", reject)
    with pytest.raises(
        FeishuFormalTargetError, match=r"^FEISHU_FORMAL_TARGET_MISSING$"
    ):
        await SqlAlchemyFeishuFormalTargetResolver(
            _factory(_Session([_row()])),
            expected_runtime_role="task011a_runtime",
            now_factory=lambda: NOW,
        ).resolve()


@pytest.mark.asyncio
async def test_begin_failure_still_closes_and_exposes_only_fixed_code() -> None:
    session = _Session([_row()], begin_failure=True)

    with pytest.raises(
        FeishuFormalTargetError, match=r"^FEISHU_FORMAL_TARGET_LOOKUP_FAILED$"
    ) as caught:
        await SqlAlchemyFeishuFormalTargetResolver(
            _factory(session),
            expected_runtime_role="task011a_runtime",
            now_factory=lambda: NOW,
        ).resolve()

    assert session.closed is True
    assert "synthetic" not in str(caught.value) + repr(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("cleanup", ["rollback", "close"])
async def test_cleanup_failure_replaces_success_with_fixed_code_and_attempts_close(
    cleanup: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_authorization(monkeypatch)
    session = _Session(
        [_row()],
        rollback_failure=cleanup == "rollback",
        close_failure=cleanup == "close",
    )

    with pytest.raises(
        FeishuFormalTargetError, match=r"^FEISHU_FORMAL_TARGET_LOOKUP_FAILED$"
    ) as caught:
        await SqlAlchemyFeishuFormalTargetResolver(
            _factory(session),
            expected_runtime_role="task011a_runtime",
            now_factory=lambda: NOW,
        ).resolve()

    assert session.closed is True
    assert "synthetic" not in str(caught.value) + repr(caught.value)


@pytest.mark.asyncio
async def test_cleanup_failure_never_masks_existing_fixed_target_code() -> None:
    session = _Session([], rollback_failure=True, close_failure=True)

    with pytest.raises(
        FeishuFormalTargetError, match=r"^FEISHU_FORMAL_TARGET_MISSING$"
    ):
        await SqlAlchemyFeishuFormalTargetResolver(
            _factory(session),
            expected_runtime_role="task011a_runtime",
            now_factory=lambda: NOW,
        ).resolve()

    assert session.closed is True

"""Offline tests for the read-only TASK-011A finalize target resolver."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from database import feishu_onboarding_repository as repository_module
from database.feishu_onboarding_repository import (
    SqlAlchemyFeishuOnboardingTargetRepository,
    SqlAlchemyFeishuOnboardingTargetResolver,
)
from imaging_domain.feishu_onboarding import FeishuOnboardingTargetError
from imaging_domain.formal_persistence import PrincipalScopeRecord, TrustedPrincipalRecord

NOW = datetime(2026, 8, 12, 8, 0, tzinfo=UTC)
TENANT_ID = UUID("51000000-0000-4000-8000-000000000001")
USER_ID = UUID("51000000-0000-4000-8000-000000000002")
SCOPE_ID = UUID("51000000-0000-4000-8000-000000000003")


class _Rows:
    def __init__(self, rows: list[tuple[UUID, UUID, UUID]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[UUID, UUID, UUID]]:
        return self._rows


class _CandidateSession:
    def __init__(
        self,
        rows: list[tuple[UUID, UUID, UUID]] | None = None,
        *,
        failure: bool = False,
    ) -> None:
        self.rows = rows or []
        self.failure = failure

    async def execute(self, statement: object) -> _Rows:
        del statement
        if self.failure:
            raise SQLAlchemyError("synthetic database failure")
        return _Rows(self.rows)


def _principal(*roles: str) -> TrustedPrincipalRecord:
    return TrustedPrincipalRecord(
        tenant_id=TENANT_ID,
        user_id=USER_ID,
        display_name="Synthetic S1 User",
        roles=roles,
        scopes=(
            PrincipalScopeRecord(
                id=SCOPE_ID,
                name="Synthetic S1",
                classification_clearance="S1",
            ),
        ),
    )


@pytest.mark.asyncio
async def test_unique_tuple_reuses_authoritative_roles_and_deduplicates_role_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[UUID, UUID, UUID]] = []

    async def authorize(
        session: AsyncSession,
        *,
        tenant_id: UUID,
        user_id: UUID,
        permission_scope_id: UUID,
        now: datetime,
    ) -> TrustedPrincipalRecord:
        del session, now
        calls.append((tenant_id, user_id, permission_scope_id))
        return _principal("analyst", "viewer")

    monkeypatch.setattr(
        repository_module,
        "resolve_current_s1_authorization",
        authorize,
    )
    session = _CandidateSession(
        [(TENANT_ID, USER_ID, SCOPE_ID), (TENANT_ID, USER_ID, SCOPE_ID)]
    )
    target = await SqlAlchemyFeishuOnboardingTargetRepository(
        cast(AsyncSession, session),
        now_factory=lambda: NOW,
    ).resolve_unique_current_s1()
    assert target.roles == ("analyst", "viewer")
    assert calls == [(TENANT_ID, USER_ID, SCOPE_ID)]
    assert "51000000" not in repr(target)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "status"),
    [
        ([], "FEISHU_ONBOARDING_TARGET_MISSING"),
        (
            [
                (TENANT_ID, USER_ID, SCOPE_ID),
                (
                    UUID("52000000-0000-4000-8000-000000000001"),
                    UUID("52000000-0000-4000-8000-000000000002"),
                    UUID("52000000-0000-4000-8000-000000000003"),
                ),
            ],
            "FEISHU_ONBOARDING_TARGET_AMBIGUOUS",
        ),
    ],
)
async def test_zero_or_multiple_distinct_tuples_fail_closed(
    rows: list[tuple[UUID, UUID, UUID]],
    status: str,
) -> None:
    with pytest.raises(FeishuOnboardingTargetError, match=f"^{status}$"):
        await SqlAlchemyFeishuOnboardingTargetRepository(
            cast(AsyncSession, _CandidateSession(rows)),
            now_factory=lambda: NOW,
        ).resolve_unique_current_s1()


@pytest.mark.asyncio
async def test_filtered_or_revoked_candidate_cannot_bypass_authoritative_recheck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def reject(*args: object, **kwargs: object) -> None:
        del args, kwargs
        return None

    monkeypatch.setattr(
        repository_module,
        "resolve_current_s1_authorization",
        reject,
    )
    with pytest.raises(
        FeishuOnboardingTargetError,
        match=r"^FEISHU_ONBOARDING_TARGET_MISSING$",
    ):
        await SqlAlchemyFeishuOnboardingTargetRepository(
            cast(
                AsyncSession,
                _CandidateSession([(TENANT_ID, USER_ID, SCOPE_ID)]),
            ),
            now_factory=lambda: NOW,
        ).resolve_unique_current_s1()


@pytest.mark.asyncio
async def test_database_exception_maps_to_one_fixed_failure() -> None:
    with pytest.raises(
        FeishuOnboardingTargetError,
        match=r"^FEISHU_ONBOARDING_TARGET_LOOKUP_FAILED$",
    ):
        await SqlAlchemyFeishuOnboardingTargetRepository(
            cast(AsyncSession, _CandidateSession(failure=True)),
            now_factory=lambda: NOW,
        ).resolve_unique_current_s1()


class _Transaction:
    is_active = True

    def __init__(self) -> None:
        self.rolled_back = False

    async def rollback(self) -> None:
        self.rolled_back = True
        self.is_active = False


class _ReadOnlySession:
    def __init__(
        self,
        role: str,
        *,
        database: object = "imaging_business_test",
        address: object = "127.0.0.1",
        endpoint_failure: bool = False,
    ) -> None:
        self.role = role
        self.database = database
        self.address = address
        self.endpoint_failure = endpoint_failure
        self.transaction = _Transaction()
        self.statements: list[str] = []
        self.closed = False

    async def begin(self) -> _Transaction:
        return self.transaction

    async def execute(self, statement: object) -> object:
        rendered = str(statement)
        self.statements.append(rendered)
        if rendered.startswith("SELECT current_database()"):
            if self.endpoint_failure:
                raise SQLAlchemyError("synthetic endpoint failure")
            return SimpleNamespace(
                one_or_none=lambda: (self.database, self.address, self.role)
            )
        return SimpleNamespace()

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_resolver_sets_read_only_checks_actual_role_and_always_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _ReadOnlySession("task011a_runtime")

    async def resolve(
        self: SqlAlchemyFeishuOnboardingTargetRepository,
    ) -> object:
        del self
        return SimpleNamespace(roles=("viewer",))

    monkeypatch.setattr(
        SqlAlchemyFeishuOnboardingTargetRepository,
        "resolve_unique_current_s1",
        resolve,
    )
    resolver = SqlAlchemyFeishuOnboardingTargetResolver(
        cast(async_sessionmaker[AsyncSession], lambda: session),
        expected_runtime_role="task011a_runtime",
    )
    result = await resolver.resolve_unique_current_s1()
    assert result.roles == ("viewer",)
    assert session.statements == [
        "SET TRANSACTION READ ONLY",
        "SELECT current_database(), host(inet_server_addr()), current_user",
    ]
    assert session.transaction.rolled_back is True
    assert session.closed is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("database", "address", "role", "endpoint_failure"),
    [
        ("wrong_database", "127.0.0.1", "task011a_runtime", False),
        ("imaging_business_test", "192.0.2.8", "task011a_runtime", False),
        ("imaging_business_test", "127.0.0.1/32", "task011a_runtime", False),
        ("imaging_business_test", None, "task011a_runtime", False),
        ("imaging_business_test", "127.0.0.1", "wrong_runtime", False),
        ("imaging_business_test", "127.0.0.1", "task011a_runtime", True),
    ],
    ids=(
        "wrong-database",
        "non-loopback",
        "masked-address",
        "empty-address",
        "role-mismatch",
        "sql-error",
    ),
)
async def test_resolver_rejects_actual_target_before_candidate_query(
    database: object,
    address: object,
    role: str,
    endpoint_failure: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate_calls = 0

    async def reject_candidate(
        self: SqlAlchemyFeishuOnboardingTargetRepository,
    ) -> object:
        nonlocal candidate_calls
        del self
        candidate_calls += 1
        raise AssertionError("unsafe target reached candidate query")

    monkeypatch.setattr(
        SqlAlchemyFeishuOnboardingTargetRepository,
        "resolve_unique_current_s1",
        reject_candidate,
    )
    session = _ReadOnlySession(
        role,
        database=database,
        address=address,
        endpoint_failure=endpoint_failure,
    )
    resolver = SqlAlchemyFeishuOnboardingTargetResolver(
        cast(async_sessionmaker[AsyncSession], lambda: session),
        expected_runtime_role="task011a_runtime",
    )
    with pytest.raises(
        FeishuOnboardingTargetError,
        match=r"^FEISHU_ONBOARDING_TARGET_LOOKUP_FAILED$",
    ):
        await resolver.resolve_unique_current_s1()
    assert candidate_calls == 0
    assert session.transaction.rolled_back is True
    assert session.closed is True

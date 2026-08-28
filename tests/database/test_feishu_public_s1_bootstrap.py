"""Offline transaction and authorization tests for TASK-011B bootstrap."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from database import feishu_public_s1_bootstrap as bootstrap_module
from database.bootstrap import stable_local_id
from database.feishu_authorization import (
    FeishuAuthorizationGrantFact,
    authorize_s1_grant_facts,
)
from database.feishu_onboarding_repository import (
    SqlAlchemyFeishuOnboardingTargetRepository,
)
from database.feishu_public_s1_bootstrap import (
    FeishuPublicS1BootstrapError,
    FeishuPublicS1BootstrapSpec,
    FeishuPublicS1BootstrapStatus,
    bootstrap_feishu_public_s1,
    create_feishu_public_s1_bootstrap_engine,
)
from database.models import (
    PermissionScopeRow,
    RoleRow,
    TenantRow,
    UserRoleRow,
    UserRow,
)
from database.task011a_target import Task011aDatabaseTarget
from imaging_domain.feishu_onboarding import (
    FeishuOnboardingInternalTarget,
    FeishuOnboardingTargetError,
)

NOW = datetime(2026, 8, 12, 12, 0, tzinfo=UTC)


class _ScalarRows:
    def __init__(self, rows: list[object]) -> None:
        self._rows = rows

    def all(self) -> list[object]:
        return self._rows


class _Transaction:
    def __init__(self, session: _Session) -> None:
        self._session = session
        self.is_active = True
        self.committed = False
        self.rolled_back = False

    async def commit(self) -> None:
        if self._session.commit_failure:
            raise SQLAlchemyError("synthetic commit failure")
        self._session.committed_rows.extend(self._session.pending_rows)
        self._session.pending_rows.clear()
        self.committed = True
        self.is_active = False

    async def rollback(self) -> None:
        self._session.pending_rows.clear()
        self.rolled_back = True
        self.is_active = False


class _Session:
    def __init__(
        self,
        *,
        matches: dict[type[object], list[object]] | None = None,
        database: object = "imaging_business_test",
        address: object = "127.0.0.1",
        endpoint_failure: bool = False,
        flush_failure_stage: int | None = None,
        commit_failure: bool = False,
    ) -> None:
        self.matches = matches or {}
        self.database = database
        self.address = address
        self.endpoint_failure = endpoint_failure
        self.flush_failure_stage = flush_failure_stage
        self.commit_failure = commit_failure
        self.pending_rows: list[object] = []
        self.committed_rows: list[object] = []
        self.add_batches: list[tuple[type[object], ...]] = []
        self.flush_snapshots: list[tuple[type[object], ...]] = []
        self.scalar_entities: list[type[object]] = []
        self.statements: list[str] = []
        self.closed = False
        self.transaction = _Transaction(self)

    async def begin(self) -> _Transaction:
        return self.transaction

    async def execute(self, statement: object) -> object:
        rendered = str(statement)
        self.statements.append(rendered)
        if self.endpoint_failure:
            raise SQLAlchemyError("synthetic endpoint failure")
        return SimpleNamespace(one_or_none=lambda: (self.database, self.address))

    async def scalars(self, statement: object) -> _ScalarRows:
        descriptions = cast(Any, statement).column_descriptions
        entity = descriptions[0]["entity"]
        self.scalar_entities.append(entity)
        return _ScalarRows(list(self.matches.get(entity, [])))

    def add_all(self, rows: tuple[object, ...]) -> None:
        self.add_batches.append(tuple(type(row) for row in rows))
        self.pending_rows.extend(rows)

    async def flush(self) -> None:
        self.flush_snapshots.append(tuple(type(row) for row in self.pending_rows))
        if self.flush_failure_stage == len(self.flush_snapshots):
            raise SQLAlchemyError("synthetic flush failure")

    async def close(self) -> None:
        self.closed = True


def _factory(session: _Session) -> async_sessionmaker[AsyncSession]:
    return cast(async_sessionmaker[AsyncSession], lambda: session)


def _target(
    spec: FeishuPublicS1BootstrapSpec,
    *,
    roles: tuple[str, ...] | None = None,
) -> FeishuOnboardingInternalTarget:
    return FeishuOnboardingInternalTarget(
        tenant_id=spec.tenant_id,
        user_id=spec.user_id,
        permission_scope_id=spec.scope_id,
        roles=roles or (spec.role_code,),
    )


def _install_target_proof(
    monkeypatch: pytest.MonkeyPatch,
    spec: FeishuPublicS1BootstrapSpec,
    *,
    target: FeishuOnboardingInternalTarget | None = None,
    error_code: str | None = None,
    calls: list[str] | None = None,
) -> None:
    async def resolve(
        self: SqlAlchemyFeishuOnboardingTargetRepository,
    ) -> FeishuOnboardingInternalTarget:
        del self
        if calls is not None:
            calls.append("resolve")
        if error_code is not None:
            raise FeishuOnboardingTargetError(error_code)
        return target or _target(spec)

    monkeypatch.setattr(
        SqlAlchemyFeishuOnboardingTargetRepository,
        "resolve_unique_current_s1",
        resolve,
    )


def _exact_rows(
    spec: FeishuPublicS1BootstrapSpec,
) -> tuple[TenantRow, UserRow, RoleRow, PermissionScopeRow, UserRoleRow]:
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


def _matches(rows: tuple[object, ...]) -> dict[type[object], list[object]]:
    return {type(row): [row] for row in rows}


def test_engine_uses_only_redacted_migration_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []
    engine = cast(AsyncEngine, object())

    def make_url(value: str) -> object:
        calls.append(("url", value))
        return "synthetic-parsed-migration-url"

    def create(url: object, **kwargs: object) -> AsyncEngine:
        calls.append(("create", url, kwargs))
        return engine

    monkeypatch.setattr(bootstrap_module, "make_url", make_url)
    monkeypatch.setattr(bootstrap_module, "create_async_engine", create)
    target = Task011aDatabaseTarget(
        migration_url="synthetic-migration-sentinel",
        runtime_url="synthetic-runtime-sentinel",
        runtime_role="synthetic_runtime_role",
    )
    assert create_feishu_public_s1_bootstrap_engine(target) is engine
    assert calls[0] == ("url", "synthetic-migration-sentinel")
    _, parsed, options = cast(tuple[object, object, dict[str, object]], calls[1])
    assert parsed == "synthetic-parsed-migration-url"
    assert options["hide_parameters"] is True
    assert options["pool_size"] == 1
    assert "synthetic-runtime-sentinel" not in repr(calls)


@pytest.mark.asyncio
async def test_create_commits_five_fixed_s1_rows_after_unique_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = FeishuPublicS1BootstrapSpec()
    calls: list[str] = []
    _install_target_proof(monkeypatch, spec, calls=calls)
    session = _Session()
    status = await bootstrap_feishu_public_s1(
        _factory(session),
        now_factory=lambda: NOW,
    )
    assert status is FeishuPublicS1BootstrapStatus.BOOTSTRAPPED
    assert calls == ["resolve"]
    assert session.transaction.committed is True
    assert session.transaction.rolled_back is False
    assert len(session.committed_rows) == 5
    assert session.add_batches == [
        (TenantRow,),
        (UserRow, RoleRow, PermissionScopeRow),
        (UserRoleRow,),
    ]
    assert session.flush_snapshots == [
        (TenantRow,),
        (TenantRow, UserRow, RoleRow, PermissionScopeRow),
        (TenantRow, UserRow, RoleRow, PermissionScopeRow, UserRoleRow),
    ]
    scope = next(
        row for row in session.committed_rows if isinstance(row, PermissionScopeRow)
    )
    assert scope.classification_clearance == "S1"
    assert scope.scenario_ids_json == ["public-knowledge-qa", "ag23-base-tier"]
    assert spec.tenant_id != stable_local_id("tenant", "local-mvp")
    assert "task011b" not in repr(spec)
    assert session.statements == [
        "SELECT current_database(), host(inet_server_addr())",
        "SELECT pg_advisory_xact_lock(11011)",
    ]
    assert session.scalar_entities == [
        TenantRow,
        UserRow,
        RoleRow,
        PermissionScopeRow,
        UserRoleRow,
    ]


@pytest.mark.asyncio
async def test_exact_replay_is_read_only_and_returns_replayed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = FeishuPublicS1BootstrapSpec()
    _install_target_proof(monkeypatch, spec)
    session = _Session(matches=_matches(_exact_rows(spec)))
    status = await bootstrap_feishu_public_s1(
        _factory(session),
        now_factory=lambda: NOW,
    )
    assert status is FeishuPublicS1BootstrapStatus.REPLAYED
    assert session.pending_rows == []
    assert session.committed_rows == []
    assert session.transaction.committed is True


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", ["partial", "mismatch", "duplicate"])
async def test_partial_mismatch_or_duplicate_existing_rows_roll_back_before_proof(
    shape: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = FeishuPublicS1BootstrapSpec()
    rows = _exact_rows(spec)
    matches: dict[type[object], list[object]]
    if shape == "partial":
        matches = {TenantRow: [rows[0]]}
    elif shape == "mismatch":
        rows[3].classification_clearance = "S2"
        matches = _matches(rows)
    else:
        matches = _matches(rows)
        matches[TenantRow] = [rows[0], rows[0]]
    calls: list[str] = []
    _install_target_proof(monkeypatch, spec, calls=calls)
    session = _Session(matches=matches)
    with pytest.raises(
        FeishuPublicS1BootstrapError,
        match=r"^FEISHU_PUBLIC_S1_BOOTSTRAP_FAILED$",
    ):
        await bootstrap_feishu_public_s1(
            _factory(session),
            now_factory=lambda: NOW,
        )
    assert calls == []
    assert session.transaction.rolled_back is True
    assert session.pending_rows == session.committed_rows == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error_code",
    ["FEISHU_ONBOARDING_TARGET_MISSING", "FEISHU_ONBOARDING_TARGET_AMBIGUOUS"],
)
async def test_global_zero_or_multiple_valid_s1_candidates_roll_back_all_new_rows(
    error_code: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = FeishuPublicS1BootstrapSpec()
    _install_target_proof(monkeypatch, spec, error_code=error_code)
    session = _Session()
    with pytest.raises(FeishuPublicS1BootstrapError):
        await bootstrap_feishu_public_s1(
            _factory(session),
            now_factory=lambda: NOW,
        )
    assert session.transaction.rolled_back is True
    assert session.pending_rows == session.committed_rows == []


@pytest.mark.asyncio
async def test_unrelated_existing_s2_principal_is_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = FeishuPublicS1BootstrapSpec()
    _install_target_proof(monkeypatch, spec)
    unrelated_scope = PermissionScopeRow(
        id=stable_local_id("scope", "local-mvp:default"),
        tenant_id=stable_local_id("tenant", "local-mvp"),
        name="Synthetic unrelated local scope",
        classification_clearance="S2",
        project_ids_json=["local-mvp"],
        scenario_ids_json=[],
        source_ids_json=[],
        document_ids_json=[],
        valid_from=NOW - timedelta(days=1),
        valid_to=None,
        status="active",
    )
    session = _Session()
    assert await bootstrap_feishu_public_s1(
        _factory(session),
        now_factory=lambda: NOW,
    ) is FeishuPublicS1BootstrapStatus.BOOTSTRAPPED
    assert unrelated_scope.classification_clearance == "S2"
    assert unrelated_scope.project_ids_json == ["local-mvp"]
    assert unrelated_scope not in session.committed_rows


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("database", "address", "endpoint_failure"),
    [
        ("wrong_database", "127.0.0.1", False),
        ("imaging_business_test", "192.0.2.8", False),
        ("imaging_business_test", "127.0.0.1/32", False),
        ("imaging_business_test", None, False),
        ("imaging_business_test", "127.0.0.1", True),
    ],
)
async def test_unsafe_actual_target_fails_before_lookup_or_mutation(
    database: object,
    address: object,
    endpoint_failure: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = FeishuPublicS1BootstrapSpec()
    calls: list[str] = []
    _install_target_proof(monkeypatch, spec, calls=calls)
    session = _Session(
        database=database,
        address=address,
        endpoint_failure=endpoint_failure,
    )
    with pytest.raises(FeishuPublicS1BootstrapError):
        await bootstrap_feishu_public_s1(
            _factory(session),
            now_factory=lambda: NOW,
        )
    assert calls == []
    assert session.scalar_entities == []
    assert session.pending_rows == session.committed_rows == []
    assert session.transaction.rolled_back is True


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_point", ["tenant", "dependent", "grant", "commit"])
async def test_write_or_commit_failure_rolls_back_without_partial_rows(
    failure_point: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = FeishuPublicS1BootstrapSpec()
    _install_target_proof(monkeypatch, spec)
    flush_failure_stage = {
        "tenant": 1,
        "dependent": 2,
        "grant": 3,
        "commit": None,
    }[failure_point]
    session = _Session(
        flush_failure_stage=flush_failure_stage,
        commit_failure=failure_point == "commit",
    )
    with pytest.raises(FeishuPublicS1BootstrapError):
        await bootstrap_feishu_public_s1(
            _factory(session),
            now_factory=lambda: NOW,
        )
    assert session.transaction.rolled_back is True
    assert session.pending_rows == session.committed_rows == []
    if flush_failure_stage is not None:
        assert len(session.flush_snapshots) == flush_failure_stage


@pytest.mark.asyncio
async def test_extra_role_authority_is_not_an_exact_public_viewer_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = FeishuPublicS1BootstrapSpec()
    _install_target_proof(
        monkeypatch,
        spec,
        target=_target(spec, roles=(spec.role_code, "synthetic_admin")),
    )
    session = _Session()
    with pytest.raises(FeishuPublicS1BootstrapError):
        await bootstrap_feishu_public_s1(
            _factory(session),
            now_factory=lambda: NOW,
        )
    assert session.transaction.rolled_back is True
    assert session.pending_rows == session.committed_rows == []


@pytest.mark.parametrize(
    "changes",
    [
        {"tenant_status": "disabled"},
        {"scope_classification": "S2"},
        {"scope_valid_to": NOW},
        {"user_role_status": "revoked"},
        {"user_role_valid_to": NOW},
        {"role_status": "disabled"},
    ],
)
def test_shared_authorization_evaluator_rejects_inactive_non_s1_or_expired_fact(
    changes: dict[str, object],
) -> None:
    spec = FeishuPublicS1BootstrapSpec()
    values: dict[str, Any] = {
        "tenant_status": "active",
        "user_id": spec.user_id,
        "user_status": "active",
        "display_name": spec.user_display_name,
        "scope_id": spec.scope_id,
        "scope_name": spec.scope_name,
        "scope_status": "active",
        "scope_classification": "S1",
        "scope_valid_from": spec.valid_from,
        "scope_valid_to": None,
        "user_role_status": "active",
        "user_role_valid_from": spec.valid_from,
        "user_role_valid_to": None,
        "role_status": "active",
        "role_code": spec.role_code,
    }
    values.update(changes)
    fact = FeishuAuthorizationGrantFact(**values)
    assert (
        authorize_s1_grant_facts(
            [fact],
            tenant_id=spec.tenant_id,
            user_id=spec.user_id,
            permission_scope_id=spec.scope_id,
            now=NOW,
        )
        is None
    )

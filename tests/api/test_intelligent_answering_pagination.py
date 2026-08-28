"""Adversarial collection paging regressions for TASK-011D."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.intelligent_answering import (
    AdvisoryTurnKind,
    IntelligentAnswerQuery,
    RetrievalStatus,
)
from contracts.scoring_slice import BaseTierMeasurementV1, BaseTierResultV1
from database.intelligent_answering_repository import (
    InMemoryConfirmedResultCollectionStore,
    SqlAlchemyConfirmedResultGateway,
    build_confirmed_result_candidate_select,
)
from database.scoring_repository import SqlAlchemyScoringRepository
from imaging_domain.intelligent_answering import (
    AdvisorySecurityContext,
    CollectionPageRejected,
    FakeAdvisorModel,
    FakeExternalSearchGateway,
    FakeKnowledgeGateway,
    GatewayResult,
    InMemoryAdvisoryTurnStore,
    IntelligentAnswerCoordinator,
)
from imaging_domain.persistence import RepositoryError
from imaging_domain.scoring_slice import (
    build_base_tier_result,
    result_content_fingerprint,
)

TENANT_ID = UUID("11111111-1111-4111-8111-111111111111")
USER_ID = UUID("22222222-2222-4222-8222-222222222222")
SCOPE_ID = UUID("33333333-3333-4333-8333-333333333333")
CONVERSATION_ID = UUID("44444444-4444-4444-8444-444444444444")
OTHER_USER_ID = UUID("55555555-5555-4555-8555-555555555555")
CURSOR_KEY = b"synthetic-task011d-cursor-key"


def test_confirmed_candidate_selector_is_exact_authority_bound_and_bounded() -> None:
    other_scope_id = UUID("66666666-6666-4666-8666-666666666666")
    statement = build_confirmed_result_candidate_select(
        tenant_id=TENANT_ID,
        owner_user_id=USER_ID,
        allowed_scope_ids=frozenset({SCOPE_ID}),
        classification="S1",
        max_collection_size=64,
    )

    compiled = statement.compile()

    assert compiled.params == {
        "tenant_id_1": TENANT_ID,
        "owner_user_id_1": USER_ID,
        "permission_scope_id_1": [SCOPE_ID],
        "classification_1": "S1",
        "param_1": 65,
    }
    assert other_scope_id not in compiled.params["permission_scope_id_1"]
    assert cast(Any, statement)._limit_clause.value == 65


class _ScalarRows:
    def __init__(self, rows: Sequence[SimpleNamespace]) -> None:
        self._rows = list(rows)

    def all(self) -> list[SimpleNamespace]:
        return self._rows


class _BoundedSession:
    """Small SQLAlchemy stand-in that exposes statement cardinality."""

    def __init__(
        self,
        rows: Sequence[SimpleNamespace],
        *,
        continued_rows: Sequence[SimpleNamespace] | None = None,
    ) -> None:
        self.rows = list(rows)
        self.continued_rows = list(continued_rows) if continued_rows is not None else self.rows
        self.scalar_calls = 0
        self.scalar_query_limits: list[int] = []
        self.scalars_calls = 0
        self.query_limits: list[int] = []

    async def scalar(self, statement: object) -> object:
        self.scalar_calls += 1
        limit_clause = cast(Any, statement)._limit_clause
        assert limit_clause is not None, "conversation authorization reads must be bounded"
        self.scalar_query_limits.append(int(limit_clause.value))
        return CONVERSATION_ID

    async def scalars(self, statement: object) -> _ScalarRows:
        self.scalars_calls += 1
        limit_clause = cast(Any, statement)._limit_clause
        assert limit_clause is not None, "confirmed-result collection reads must be bounded"
        self.query_limits.append(int(limit_clause.value))
        rows = self.rows if self.scalars_calls == 1 else self.continued_rows
        return _ScalarRows(rows)


def _result(
    *,
    subject: str,
    run_label: str,
    measurement_id: str,
    source_cell: str,
    dropped: int,
    at: datetime,
) -> BaseTierResultV1:
    return build_base_tier_result(
        tenant_id=TENANT_ID,
        owner_user_id=USER_ID,
        permission_scope_id=SCOPE_ID,
        classification="S1",
        query_kind="score",
        title=f"Synthetic {subject} {run_label}",
        measurements=[
            BaseTierMeasurementV1(
                measurement_id=measurement_id,
                subject=subject,
                run_label=run_label,
                maximum_dropped_frames=dropped,
                source_cell=source_cell,
                source_text_hash="a" * 64,
            )
        ],
        generated_at=at,
    )


def _stored_row(
    result: BaseTierResultV1,
    *,
    created_at: datetime,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=UUID(result.result_id),
        tenant_id=TENANT_ID,
        owner_user_id=USER_ID,
        permission_scope_id=SCOPE_ID,
        classification="S1",
        query_kind="score",
        request_fingerprint=result_content_fingerprint(result),
        calculation_hash=result.calculation_hash,
        result_json=result.model_dump(mode="json", by_alias=True),
        created_at=created_at,
    )


def _invalid_row(index: int, *, created_at: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        id=UUID(int=10_000 + index),
        tenant_id=TENANT_ID,
        owner_user_id=USER_ID,
        permission_scope_id=SCOPE_ID,
        classification="S1",
        query_kind="score",
        request_fingerprint=f"{index % 10}" * 64,
        calculation_hash="f" * 64,
        result_json={"syntheticInvalidCase": index},
        created_at=created_at,
    )


def _query(*, turn_ref: str = "turn:task011d:paging") -> IntelligentAnswerQuery:
    return IntelligentAnswerQuery(
        turn_ref=turn_ref,
        conversation_id=str(CONVERSATION_ID),
        user_query="What is the confirmed CN5C base-tier score?",
        subjects=["CN5C"],
        turn_kind=AdvisoryTurnKind.KNOWLEDGE,
    )


def _context(*, user_id: UUID = USER_ID) -> AdvisorySecurityContext:
    return AdvisorySecurityContext(
        tenant_id=TENANT_ID,
        user_id=user_id,
        allowed_scope_ids=frozenset({SCOPE_ID}),
    )


def _coordinator(
    gateway: SqlAlchemyConfirmedResultGateway,
) -> IntelligentAnswerCoordinator:
    return IntelligentAnswerCoordinator(
        confirmed_results=gateway,
        knowledge=FakeKnowledgeGateway(
            GatewayResult(
                status=RetrievalStatus.EMPTY,
                candidates=(),
                total_count=0,
                snapshot_version="synthetic-empty-knowledge",
            )
        ),
        external_search=FakeExternalSearchGateway(),
        model=FakeAdvisorModel(model_version="synthetic-advisor-v1"),
        turn_store=InMemoryAdvisoryTurnStore(),
    )


def _interleaved_collection(
    now: datetime,
) -> tuple[
    list[SimpleNamespace],
    dict[UUID, BaseTierResultV1],
    BaseTierResultV1,
    BaseTierResultV1,
]:
    newer = _result(
        subject="CN5C",
        run_label="第 2 轮",
        measurement_id="measurement-cn5c-run-2",
        source_cell="Y23",
        dropped=2,
        at=now,
    )
    unrelated = _result(
        subject="CN7C",
        run_label="第 1 轮",
        measurement_id="measurement-cn7c-run-1",
        source_cell="U23",
        dropped=3,
        at=now - timedelta(minutes=1),
    )
    older = _result(
        subject="CN5C",
        run_label="第 1 轮",
        measurement_id="measurement-cn5c-run-1",
        source_cell="X23",
        dropped=1,
        at=now - timedelta(days=1),
    )
    rows = [
        _stored_row(newer, created_at=now),
        _invalid_row(1, created_at=now - timedelta(seconds=1)),
        _stored_row(unrelated, created_at=now - timedelta(seconds=2)),
        *[
            _invalid_row(
                index,
                created_at=now - timedelta(seconds=index + 2),
            )
            for index in range(2, 8)
        ],
        _stored_row(older, created_at=now - timedelta(seconds=20)),
    ]
    authorized = {
        UUID(newer.result_id): newer,
        UUID(unrelated.result_id): unrelated,
        UUID(older.result_id): older,
    }
    return rows, authorized, newer, older


@pytest.mark.asyncio
async def test_collection_recovers_valid_rows_after_dense_filters_with_stable_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unrelated/invalid rows cannot alter totals or hide a later valid batch."""

    rows, authorized, newer, older = _interleaved_collection(datetime(2026, 8, 14, tzinfo=UTC))
    older_row = next(row for row in rows if row.id == UUID(older.result_id))
    session = _BoundedSession(rows, continued_rows=[older_row])
    validation_calls: list[tuple[UUID, UUID, frozenset[UUID], tuple[UUID, ...]]] = []

    async def _validated_rows(
        self: SqlAlchemyScoringRepository,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        rows: Sequence[SimpleNamespace],
        allowed_scope_ids: frozenset[UUID],
    ) -> dict[UUID, BaseTierResultV1]:
        del self
        validation_calls.append(
            (
                tenant_id,
                owner_user_id,
                allowed_scope_ids,
                tuple(row.id for row in rows),
            )
        )
        return {row.id: authorized[row.id] for row in rows if row.id in authorized}

    monkeypatch.setattr(
        SqlAlchemyScoringRepository,
        "validate_stored_result_rows",
        _validated_rows,
    )
    gateway = SqlAlchemyConfirmedResultGateway(
        cast(AsyncSession, session),
        cursor_signing_key=CURSOR_KEY,
        page_size=1,
        max_collection_size=64,
    )
    query = _query()
    context = _context()
    coordinator = _coordinator(gateway)

    turn = await coordinator.answer(query, context)
    first = turn.evidence.confirmed_results
    assert first.status is RetrievalStatus.SUCCEEDED
    assert (first.total_count, first.included_count, first.omitted_count) == (2, 1, 1)
    assert first.collection_ref and first.cursor
    assert first.items[0].locator.value == f"result:{newer.result_id}"

    second = await coordinator.page_confirmed_results(
        query=query,
        context=context,
        collection_ref=first.collection_ref,
        cursor=first.cursor,
    )

    assert second.collection_ref == first.collection_ref
    assert second.snapshot_version == first.snapshot_version
    assert (second.total_count, second.page_count, second.remaining_count) == (2, 1, 0)
    assert second.next_cursor is None
    assert second.items[0].locator.value == f"result:{older.result_id}"
    assert len(validation_calls) == 2
    assert all(
        (tenant_id, user_id, scopes) == (TENANT_ID, USER_ID, frozenset({SCOPE_ID}))
        for tenant_id, user_id, scopes, _ in validation_calls
    )
    assert validation_calls[0][3] == tuple(row.id for row in rows)
    assert validation_calls[1][3] == (UUID(older.result_id),)

    # One conversation check, one bounded collection read, and one batch authority
    # validation occur per page; there is no statement or validator call per row.
    assert (session.scalar_calls, session.scalars_calls) == (2, 2)
    assert session.scalar_query_limits == [1, 1]
    assert session.query_limits == [65, 1]

    calls_before_rejections = (
        session.scalar_calls,
        session.scalars_calls,
        len(validation_calls),
    )
    forged = first.cursor[:-1] + ("0" if first.cursor[-1] != "0" else "1")
    with pytest.raises(CollectionPageRejected):
        await gateway.retrieve(
            query,
            context,
            collection_ref=first.collection_ref,
            cursor=forged,
        )
    with pytest.raises(CollectionPageRejected):
        await gateway.retrieve(
            query,
            _context(user_id=OTHER_USER_ID),
            collection_ref=first.collection_ref,
            cursor=first.cursor,
        )
    assert (
        session.scalar_calls,
        session.scalars_calls,
        len(validation_calls),
    ) == calls_before_rejections


@pytest.mark.asyncio
async def test_next_page_reauthorizes_and_fails_closed_if_collection_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows, authorized, _, older = _interleaved_collection(datetime(2026, 8, 14, tzinfo=UTC))
    older_row = next(row for row in rows if row.id == UUID(older.result_id))
    session = _BoundedSession(rows, continued_rows=[older_row])
    validation_calls = 0

    async def _validated_rows(
        self: SqlAlchemyScoringRepository,
        *,
        rows: Sequence[SimpleNamespace],
        **_: object,
    ) -> dict[UUID, BaseTierResultV1]:
        nonlocal validation_calls
        del self
        validation_calls += 1
        return {row.id: authorized[row.id] for row in rows if row.id in authorized}

    monkeypatch.setattr(
        SqlAlchemyScoringRepository,
        "validate_stored_result_rows",
        _validated_rows,
    )
    gateway = SqlAlchemyConfirmedResultGateway(
        cast(AsyncSession, session),
        cursor_signing_key=CURSOR_KEY,
        page_size=1,
    )
    query = _query(turn_ref="turn:task011d:reauthorize")
    context = _context()
    first = await gateway.retrieve(query, context)
    assert first.collection_ref and first.next_cursor
    assert validation_calls == 1

    # Simulate revocation/invalidation after issuing the cursor. The physical rows
    # remain present, so only page-time authority validation can detect the change.
    authorized.pop(UUID(older.result_id))
    with pytest.raises(CollectionPageRejected):
        await gateway.retrieve(
            query,
            context,
            collection_ref=first.collection_ref,
            cursor=first.next_cursor,
        )
    assert validation_calls == 2
    assert (session.scalar_calls, session.scalars_calls) == (2, 2)


@pytest.mark.asyncio
async def test_gateway_statement_and_batch_counts_do_not_scale_with_row_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 8, 14, tzinfo=UTC)
    valid = _result(
        subject="CN5C",
        run_label="第 1 轮",
        measurement_id="measurement-cn5c-run-1",
        source_cell="X23",
        dropped=1,
        at=now,
    )
    valid_row = _stored_row(valid, created_at=now)
    validator_batch_sizes: list[int] = []

    async def _validated_rows(
        self: SqlAlchemyScoringRepository,
        *,
        rows: Sequence[SimpleNamespace],
        **_: object,
    ) -> dict[UUID, BaseTierResultV1]:
        del self
        validator_batch_sizes.append(len(rows))
        return {UUID(valid.result_id): valid}

    monkeypatch.setattr(
        SqlAlchemyScoringRepository,
        "validate_stored_result_rows",
        _validated_rows,
    )
    statement_counts: list[tuple[int, int]] = []
    for invalid_count in (0, 32):
        session = _BoundedSession(
            [
                valid_row,
                *[
                    _invalid_row(index, created_at=now - timedelta(seconds=index))
                    for index in range(1, invalid_count + 1)
                ],
            ]
        )
        page = await SqlAlchemyConfirmedResultGateway(
            cast(AsyncSession, session),
            cursor_signing_key=CURSOR_KEY,
            page_size=50,
            max_collection_size=64,
        ).retrieve(_query(turn_ref=f"turn:task011d:batch:{invalid_count}"), _context())
        assert page.total_count == 1
        assert session.scalar_query_limits == [1]
        assert session.query_limits == [65]
        statement_counts.append((session.scalar_calls, session.scalars_calls))

    assert statement_counts == [(1, 1), (1, 1)]
    assert validator_batch_sizes == [1, 33]


@pytest.mark.asyncio
async def test_expired_server_collection_fails_closed_before_page_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows, authorized, _, _ = _interleaved_collection(datetime(2026, 8, 14, tzinfo=UTC))
    session = _BoundedSession(rows)
    validator_calls = 0

    async def _validated_rows(
        self: SqlAlchemyScoringRepository,
        *,
        rows: Sequence[SimpleNamespace],
        **_: object,
    ) -> dict[UUID, BaseTierResultV1]:
        nonlocal validator_calls
        del self
        validator_calls += 1
        return {row.id: authorized[row.id] for row in rows if row.id in authorized}

    monkeypatch.setattr(
        SqlAlchemyScoringRepository,
        "validate_stored_result_rows",
        _validated_rows,
    )
    monotonic_time = [1_000.0]
    store = InMemoryConfirmedResultCollectionStore(
        ttl_seconds=30,
        monotonic_clock=lambda: monotonic_time[0],
    )
    gateway = SqlAlchemyConfirmedResultGateway(
        cast(AsyncSession, session),
        cursor_signing_key=CURSOR_KEY,
        page_size=1,
        max_collection_size=64,
        collection_store=store,
    )
    query = _query(turn_ref="turn:task011d:expired-collection")
    context = _context()
    first = await gateway.retrieve(query, context)
    assert first.collection_ref and first.next_cursor
    assert (session.scalar_calls, session.scalars_calls, validator_calls) == (1, 1, 1)

    monotonic_time[0] += 31
    with pytest.raises(CollectionPageRejected):
        await gateway.retrieve(
            query,
            context,
            collection_ref=first.collection_ref,
            cursor=first.next_cursor,
        )
    assert (session.scalar_calls, session.scalars_calls, validator_calls) == (2, 1, 1)
    assert session.scalar_query_limits == [1, 1]
    assert session.query_limits == [65]


@pytest.mark.asyncio
async def test_initial_collection_over_hard_bound_is_rejected_before_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 8, 14, tzinfo=UTC)
    session = _BoundedSession([_invalid_row(index, created_at=now) for index in range(1, 4)])
    validator_called = False

    async def _unexpected_validation(
        self: SqlAlchemyScoringRepository,
        **_: object,
    ) -> dict[UUID, BaseTierResultV1]:
        nonlocal validator_called
        del self
        validator_called = True
        return {}

    monkeypatch.setattr(
        SqlAlchemyScoringRepository,
        "validate_stored_result_rows",
        _unexpected_validation,
    )
    gateway = SqlAlchemyConfirmedResultGateway(
        cast(AsyncSession, session),
        cursor_signing_key=CURSOR_KEY,
        page_size=1,
        max_collection_size=2,
    )

    with pytest.raises(RepositoryError) as raised:
        await gateway.retrieve(_query(turn_ref="turn:task011d:hard-bound"), _context())

    assert raised.value.code == "CONFIRMED_RESULT_COLLECTION_TOO_LARGE"
    assert validator_called is False
    assert session.scalar_query_limits == [1]
    assert session.query_limits == [3]

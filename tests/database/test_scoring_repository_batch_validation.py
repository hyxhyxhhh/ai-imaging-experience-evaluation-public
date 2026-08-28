"""Offline statement-count and fail-closed tests for batch scoring validation."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from contracts.scoring_slice import (
    APPROVED_MEASUREMENT_BINDINGS,
    BaseTierMeasurementV1,
    BaseTierResultV1,
)
from database.models import (
    ScoringEvidenceRow,
    ScoringMeasurementRow,
    ScoringResultRow,
    ScoringRuleRow,
    ScoringSourceRow,
)
from database.scoring_repository import (
    BASE_RULE_KEY,
    SOURCE_KEY,
    SqlAlchemyScoringRepository,
    fact_id,
)
from imaging_domain.scoring_slice import (
    APPROVED_RULE,
    BASE_RULE_SOURCE_CELL,
    BASE_RULE_TEXT,
    RULE_VERSION,
    SOURCE_FILE_NAME,
    SOURCE_SHA256,
    SOURCE_SHEET,
    TEST_CASE_ID,
    approved_rule_hash,
    build_base_tier_result,
    result_content_fingerprint,
    scoring_result_title,
)

TENANT_ID = UUID("11111111-1111-4111-8111-111111111111")
USER_ID = UUID("22222222-2222-4222-8222-222222222222")
SCOPE_ID = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 8, 14, tzinfo=UTC)
MEASUREMENT_CASES = (
    ("measurement-cn5c-run-1", 1),
    ("measurement-cn7c-run-1", 2),
    ("measurement-vivo-v60-run-1", 3),
    ("measurement-reno15-run-1", 4),
)


class _ScalarRows:
    def __init__(self, rows: Sequence[object]) -> None:
        self._rows = list(rows)

    def all(self) -> list[object]:
        return self._rows


class _FakeAsyncSession:
    """Deterministic AsyncSession stand-in that records every SELECT bound."""

    def __init__(self, responses: Sequence[Sequence[object]]) -> None:
        self._responses = [list(response) for response in responses]
        self.scalars_calls = 0
        self.limit_values: list[int] = []

    async def scalars(self, statement: object) -> _ScalarRows:
        assert isinstance(statement, Select)
        limit_clause = cast(Any, statement)._limit_clause
        assert limit_clause is not None, "every batch-validation SELECT must be bounded"
        self.limit_values.append(int(limit_clause.value))
        try:
            response = self._responses[self.scalars_calls]
        except IndexError:
            raise AssertionError("batch validation issued an unexpected SELECT") from None
        self.scalars_calls += 1
        return _ScalarRows(response)

    def assert_drained(self) -> None:
        assert self.scalars_calls == len(self._responses)


def _authority_source() -> ScoringSourceRow:
    return ScoringSourceRow(
        id=fact_id(TENANT_ID, SOURCE_KEY),
        tenant_id=TENANT_ID,
        permission_scope_id=SCOPE_ID,
        source_key=SOURCE_KEY,
        file_name=SOURCE_FILE_NAME,
        sha256=SOURCE_SHA256,
        sheet_name=SOURCE_SHEET,
        test_case_id=TEST_CASE_ID,
        authority_status="department_approved",
        classification="S1",
        published_at=NOW,
        created_at=NOW,
    )


def _authority_rule() -> ScoringRuleRow:
    return ScoringRuleRow(
        id=fact_id(TENANT_ID, BASE_RULE_KEY),
        tenant_id=TENANT_ID,
        source_id=fact_id(TENANT_ID, SOURCE_KEY),
        rule_key=BASE_RULE_KEY,
        version=RULE_VERSION,
        source_cell=BASE_RULE_SOURCE_CELL,
        rule_hash=approved_rule_hash(),
        publication_status="published",
        executable=True,
        dsl_json=APPROVED_RULE.model_dump(mode="json", by_alias=True),
        source_text=BASE_RULE_TEXT,
        created_at=NOW,
    )


def _measurement(
    measurement_id: str,
    dropped_frames: int,
) -> tuple[ScoringMeasurementRow, BaseTierMeasurementV1]:
    subject, run_label, source_cell = APPROVED_MEASUREMENT_BINDINGS[measurement_id]
    source_text_hash = hashlib.sha256(measurement_id.encode()).hexdigest()
    row = ScoringMeasurementRow(
        id=fact_id(TENANT_ID, measurement_id),
        tenant_id=TENANT_ID,
        source_id=fact_id(TENANT_ID, SOURCE_KEY),
        measurement_key=measurement_id,
        subject=subject,
        run_label=run_label,
        maximum_dropped_frames=dropped_frames,
        generic_continuous_drop_count=None,
        source_cell=source_cell,
        source_text_hash=source_text_hash,
        created_at=NOW,
    )
    contract = BaseTierMeasurementV1(
        measurement_id=measurement_id,
        subject=subject,
        run_label=run_label,
        maximum_dropped_frames=dropped_frames,
        source_cell=source_cell,
        source_text_hash=source_text_hash,
    )
    return row, contract


def _result(
    measurements: Sequence[BaseTierMeasurementV1],
) -> tuple[ScoringResultRow, list[ScoringEvidenceRow]]:
    subjects = tuple(dict.fromkeys(item.subject for item in measurements))
    result = build_base_tier_result(
        tenant_id=TENANT_ID,
        owner_user_id=USER_ID,
        permission_scope_id=SCOPE_ID,
        classification="S1",
        query_kind="score",
        title=scoring_result_title("score", subjects),
        measurements=list(measurements),
        generated_at=NOW,
    )
    result_id = UUID(result.result_id)
    row = ScoringResultRow(
        id=result_id,
        tenant_id=TENANT_ID,
        owner_user_id=USER_ID,
        permission_scope_id=SCOPE_ID,
        classification="S1",
        query_kind="score",
        idempotency_key=f"synthetic-batch:{result.result_id}",
        request_fingerprint=result_content_fingerprint(result),
        calculation_hash=result.calculation_hash,
        result_json=result.model_dump(mode="json", by_alias=True),
        created_at=NOW,
    )
    evidence_rows = [
        ScoringEvidenceRow(
            id=fact_id(TENANT_ID, f"{result.result_id}:{evidence.evidence_id}"),
            tenant_id=TENANT_ID,
            result_id=result_id,
            evidence_key=evidence.evidence_id,
            source_id=fact_id(TENANT_ID, SOURCE_KEY),
            rule_id=fact_id(TENANT_ID, BASE_RULE_KEY),
            measurement_id=fact_id(TENANT_ID, evidence.measurement_id),
            locator=evidence.locator,
            created_at=NOW,
        )
        for evidence in result.evidence
    ]
    return row, evidence_rows


async def _validate(
    *,
    result_rows: Sequence[ScoringResultRow],
    measurement_rows: Sequence[ScoringMeasurementRow],
    evidence_rows: Sequence[ScoringEvidenceRow],
) -> tuple[dict[UUID, BaseTierResultV1], _FakeAsyncSession]:
    session = _FakeAsyncSession(
        [
            [_authority_source()],
            [_authority_rule()],
            measurement_rows,
            evidence_rows,
        ]
    )
    validated = await SqlAlchemyScoringRepository(
        cast(AsyncSession, session)
    ).validate_stored_result_rows(
        tenant_id=TENANT_ID,
        owner_user_id=USER_ID,
        rows=result_rows,
        allowed_scope_ids=frozenset({SCOPE_ID}),
    )
    session.assert_drained()
    return validated, session


@pytest.mark.asyncio
async def test_batch_validation_has_fixed_bounded_selects_for_one_and_many_rows() -> None:
    fixtures = [_measurement(*case) for case in MEASUREMENT_CASES]
    measurement_rows = [row for row, _ in fixtures]
    results = [_result([measurement]) for _, measurement in fixtures]
    result_rows = [row for row, _ in results]
    evidence_rows = [evidence for _, rows in results for evidence in rows]

    one, one_session = await _validate(
        result_rows=result_rows[:1],
        measurement_rows=measurement_rows[:1],
        evidence_rows=evidence_rows[:1],
    )
    many, many_session = await _validate(
        result_rows=result_rows,
        measurement_rows=measurement_rows,
        evidence_rows=evidence_rows,
    )

    expected = {row.id: BaseTierResultV1.model_validate(row.result_json) for row in result_rows}
    assert one == {result_rows[0].id: expected[result_rows[0].id]}
    assert many == expected
    assert many[result_rows[0].id] == one[result_rows[0].id]
    assert one_session.scalars_calls == many_session.scalars_calls == 4
    assert one_session.limit_values == [2, 2, 10_001, 21]
    assert many_session.limit_values == [2, 2, 10_001, 81]


@pytest.mark.asyncio
async def test_batch_validation_rejects_row_and_payload_identity_split_before_queries() -> None:
    _, measurement = _measurement(*MEASUREMENT_CASES[0])
    row, _ = _result([measurement])
    row.id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    session = _FakeAsyncSession([])

    validated = await SqlAlchemyScoringRepository(
        cast(AsyncSession, session)
    ).validate_stored_result_rows(
        tenant_id=TENANT_ID,
        owner_user_id=USER_ID,
        rows=[row],
        allowed_scope_ids=frozenset({SCOPE_ID}),
    )

    assert validated == {}
    assert session.scalars_calls == 0
    assert session.limit_values == []


@pytest.mark.asyncio
async def test_batch_validation_rejects_duplicate_evidence_key_with_missing_peer() -> None:
    first_fixture = _measurement("measurement-cn5c-run-1", 1)
    second_fixture = _measurement("measurement-cn5c-run-2", 2)
    measurement_rows = [first_fixture[0], second_fixture[0]]
    row, evidence_rows = _result([first_fixture[1], second_fixture[1]])
    first = evidence_rows[0]
    duplicate = ScoringEvidenceRow(
        id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
        tenant_id=first.tenant_id,
        result_id=first.result_id,
        evidence_key=first.evidence_key,
        source_id=first.source_id,
        rule_id=first.rule_id,
        measurement_id=first.measurement_id,
        locator=first.locator,
        created_at=NOW,
    )

    validated, session = await _validate(
        result_rows=[row],
        measurement_rows=measurement_rows,
        evidence_rows=[first, duplicate],
    )

    assert validated == {}
    assert session.scalars_calls == 4
    assert session.limit_values == [2, 2, 10_001, 21]


@pytest.mark.asyncio
async def test_batch_validation_keeps_current_result_when_peer_subject_is_stale() -> None:
    current_measurement = _measurement("measurement-cn5c-run-1", 1)
    stale_measurement = _measurement("measurement-cn7c-run-1", 2)
    current_row, current_evidence = _result([current_measurement[1]])
    stale_row, stale_evidence = _result([stale_measurement[1]])

    validated, session = await _validate(
        result_rows=[current_row, stale_row],
        measurement_rows=[current_measurement[0]],
        evidence_rows=[*current_evidence, *stale_evidence],
    )

    assert validated == {
        current_row.id: BaseTierResultV1.model_validate(current_row.result_json)
    }
    assert stale_row.id not in validated
    assert session.scalars_calls == 4
    assert session.limit_values == [2, 2, 10_001, 41]

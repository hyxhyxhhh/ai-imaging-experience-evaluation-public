"""PostgreSQL adapter for immutable approved scoring slice facts."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.scoring_slice import (
    BaseTierMeasurementV1,
    BaseTierResultV1,
    BaseTierRuleDslV1,
    SourceLocatorV1,
)
from database.models import (
    ScoringEvidenceRow,
    ScoringMeasurementRow,
    ScoringResultRow,
    ScoringRuleRow,
    ScoringSourceRow,
)
from imaging_domain.formal_persistence import ScoringAuthorityContext
from imaging_domain.persistence import EntityNotFoundError, RepositoryError
from imaging_domain.scoring_slice import (
    APPROVED_RULE,
    BASE_RULE_ID,
    BASE_RULE_SOURCE_CELL,
    BASE_RULE_TEXT,
    RULE_VERSION,
    SOURCE_CELLS,
    SOURCE_FILE_NAME,
    SOURCE_PUBLIC_ID,
    SOURCE_SHA256,
    SOURCE_SHEET,
    TEST_CASE_ID,
    approved_rule_hash,
    build_base_tier_result,
    canonical_sha256,
    result_content_fingerprint,
    rule_definition_hash,
    scoring_result_title,
)
from imaging_domain.scoring_source import (
    VerifiedScoringSource,
    generic_continuous_count,
    measurement_order_key,
)

FACT_NAMESPACE = UUID("e2058d3f-80bf-4a1e-a2d2-9124f03048e7")
SOURCE_KEY = "approved-workbook-2026-07-30-pre-04-kei-10"
BASE_RULE_KEY = BASE_RULE_ID
DEDUCTION_RULE_KEY = "rule-pre-04-kei-10-ai23"
DEDUCTION_RULE_TEXT = "单次操作连续丢帧33ms次数>2次扣40分，\n连续丢帧100ms次数>0扣40分"

_MAX_AUTHORITY_MEASUREMENTS = 10_000
_MAX_BATCH_RESULT_ROWS = 10_000
_MAX_EVIDENCE_PER_RESULT = 20


def fact_id(tenant_id: UUID, key: str) -> UUID:
    return uuid5(FACT_NAMESPACE, f"{tenant_id}:{key}")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _deduction_rule_hash() -> str:
    return canonical_sha256(
        {
            "sourceText": DEDUCTION_RULE_TEXT,
            "requiredVariables": ["continuous33MsCount", "continuous100MsCount"],
            "executable": False,
        }
    )


class SqlAlchemyScoringRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def seed_verified_source(
        self,
        *,
        tenant_id: UUID,
        permission_scope_id: UUID,
        classification: str,
        source: VerifiedScoringSource,
        published_at: datetime,
    ) -> None:
        if source.sha256 != SOURCE_SHA256:
            raise RepositoryError(
                "SCORING_SEED_SOURCE_MISMATCH",
                "Verified source SHA-256 does not match the approved constant.",
            )
        existing = await self._session.scalar(
            select(ScoringSourceRow).where(
                ScoringSourceRow.tenant_id == tenant_id,
                ScoringSourceRow.source_key == SOURCE_KEY,
            )
        )
        if existing is not None:
            await self._validate_existing_seed(
                tenant_id=tenant_id,
                permission_scope_id=permission_scope_id,
                classification=classification,
                source=source,
                published_at=published_at,
                existing=existing,
            )
            return
        source_id = fact_id(tenant_id, SOURCE_KEY)
        base_rule_id = fact_id(tenant_id, BASE_RULE_KEY)
        deduction_rule_id = fact_id(tenant_id, DEDUCTION_RULE_KEY)
        self._session.add(
            ScoringSourceRow(
                id=source_id,
                tenant_id=tenant_id,
                permission_scope_id=permission_scope_id,
                source_key=SOURCE_KEY,
                file_name=SOURCE_FILE_NAME,
                sha256=source.sha256,
                sheet_name=SOURCE_SHEET,
                test_case_id=TEST_CASE_ID,
                authority_status="department_approved",
                classification=classification,
                published_at=published_at,
            )
        )
        try:
            await self._session.flush()
        except SQLAlchemyError:
            raise RepositoryError(
                "SCORING_SEED_FAILED", "Approved scoring facts could not be registered."
            ) from None
        self._session.add_all(
            [
                ScoringRuleRow(
                    id=base_rule_id,
                    tenant_id=tenant_id,
                    source_id=source_id,
                    rule_key=BASE_RULE_KEY,
                    version=RULE_VERSION,
                    source_cell=BASE_RULE_SOURCE_CELL,
                    rule_hash=approved_rule_hash(),
                    publication_status="published",
                    executable=True,
                    dsl_json=APPROVED_RULE.model_dump(mode="json", by_alias=True),
                    source_text=BASE_RULE_TEXT,
                ),
                ScoringRuleRow(
                    id=deduction_rule_id,
                    tenant_id=tenant_id,
                    source_id=source_id,
                    rule_key=DEDUCTION_RULE_KEY,
                    version="AI23.v1",
                    source_cell="AI23",
                    rule_hash=_deduction_rule_hash(),
                    publication_status="registered_not_executable",
                    executable=False,
                    dsl_json={
                        "schemaVersion": "registered-deduction-rule.v1",
                        "requiredVariables": [
                            "continuous33MsCount",
                            "continuous100MsCount",
                        ],
                        "execution": "disabled",
                    },
                    source_text=DEDUCTION_RULE_TEXT,
                ),
            ]
        )
        self._session.add_all(
            [
                ScoringMeasurementRow(
                    id=fact_id(tenant_id, measurement.measurement_id),
                    tenant_id=tenant_id,
                    source_id=source_id,
                    measurement_key=measurement.measurement_id,
                    subject=measurement.subject,
                    run_label=measurement.run_label,
                    maximum_dropped_frames=measurement.maximum_dropped_frames,
                    generic_continuous_drop_count=generic_continuous_count(
                        measurement.measurement_id
                    ),
                    source_cell=measurement.source_cell,
                    source_text_hash=measurement.source_text_hash,
                )
                for measurement in source.measurements
            ]
        )
        try:
            await self._session.flush()
        except SQLAlchemyError:
            raise RepositoryError(
                "SCORING_SEED_FAILED", "Approved scoring facts could not be registered."
            ) from None

    async def load_authority_context(
        self,
        *,
        tenant_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        subjects: tuple[str, ...] | None = None,
    ) -> ScoringAuthorityContext | None:
        if not allowed_scope_ids:
            return None
        try:
            sources = list(
                (
                    await self._session.scalars(
                        select(ScoringSourceRow).where(
                            ScoringSourceRow.tenant_id == tenant_id,
                            ScoringSourceRow.source_key == SOURCE_KEY,
                            ScoringSourceRow.permission_scope_id.in_(allowed_scope_ids),
                            ScoringSourceRow.authority_status == "department_approved",
                        ).limit(2)
                    )
                ).all()
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "SCORING_QUERY_FAILED", "Scoring facts are unavailable."
            ) from None
        if not sources:
            return None
        if len(sources) != 1:
            raise RepositoryError(
                "SCORING_SOURCE_CONFLICT", "Approved scoring facts have conflicting sources."
            )
        source_row = sources[0]
        source_locator = _source_locator_from_row(source_row)
        try:
            rules = list(
                (
                    await self._session.scalars(
                        select(ScoringRuleRow).where(
                            ScoringRuleRow.tenant_id == tenant_id,
                            ScoringRuleRow.source_id == source_row.id,
                            ScoringRuleRow.rule_key == BASE_RULE_KEY,
                        ).limit(2)
                    )
                ).all()
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "SCORING_QUERY_FAILED", "Scoring facts are unavailable."
            ) from None
        if len(rules) != 1:
            raise RepositoryError(
                "SCORING_RULE_CONFLICT", "Approved scoring rule is unavailable or ambiguous."
            )
        rule_row = rules[0]
        rule_dsl = _validated_executable_rule(rule_row, source_locator, tenant_id)
        statement = select(ScoringMeasurementRow).where(
            ScoringMeasurementRow.tenant_id == tenant_id,
            ScoringMeasurementRow.source_id == source_row.id,
        )
        if subjects:
            statement = statement.where(ScoringMeasurementRow.subject.in_(subjects))
        statement = statement.limit(_MAX_AUTHORITY_MEASUREMENTS + 1)
        try:
            measurement_rows = list((await self._session.scalars(statement)).all())
        except SQLAlchemyError:
            raise RepositoryError(
                "SCORING_QUERY_FAILED", "Scoring facts are unavailable."
            ) from None
        if len(measurement_rows) > _MAX_AUTHORITY_MEASUREMENTS:
            raise RepositoryError(
                "SCORING_QUERY_LIMIT_EXCEEDED",
                "Approved scoring measurements exceed the safe query bound.",
            )
        measurements = tuple(
            sorted(
                (_measurement_contract(row, tenant_id, source_row.id) for row in measurement_rows),
                key=lambda measurement: measurement_order_key(measurement.measurement_id),
            )
        )
        if subjects and {item.subject for item in measurements} != set(subjects):
            return None
        return ScoringAuthorityContext(
            tenant_id=tenant_id,
            permission_scope_id=source_row.permission_scope_id,
            classification=source_row.classification,
            source=source_locator,
            rule_id=rule_row.rule_key,
            rule_version=rule_row.version,
            rule_hash=rule_row.rule_hash,
            rule_dsl=rule_dsl,
            rule_source_cell=rule_row.source_cell,
            rule_source_text=rule_row.source_text,
            measurements=measurements,
        )

    async def create_authoritative_result(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        query_kind: str,
        subjects: tuple[str, ...],
        generated_at: datetime | None = None,
    ) -> BaseTierResultV1:
        context = await self.load_authority_context(
            tenant_id=tenant_id,
            allowed_scope_ids=allowed_scope_ids,
            subjects=subjects or None,
        )
        if context is None or not context.measurements:
            raise EntityNotFoundError
        result = _build_from_context(
            context=context,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            query_kind=query_kind,
            subjects=subjects,
            generated_at=generated_at,
        )
        return await self._persist_authoritative_result(context=context, result=result)

    async def validate_and_save_result(
        self,
        *,
        result: BaseTierResultV1,
        tenant_id: UUID,
        owner_user_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> BaseTierResultV1:
        """Defensive boundary for callers holding a proposed result payload."""

        if result.tenant_id != str(tenant_id) or result.owner_user_id != str(owner_user_id):
            raise _idempotency_conflict()
        if UUID(result.permission_scope_id) not in allowed_scope_ids:
            raise _idempotency_conflict()
        subjects = tuple(dict.fromkeys(item.subject for item in result.items))
        context = await self.load_authority_context(
            tenant_id=tenant_id,
            allowed_scope_ids=allowed_scope_ids,
            subjects=subjects,
        )
        if context is None:
            raise _idempotency_conflict()
        expected = _build_from_context(
            context=context,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            query_kind=result.query_kind,
            subjects=subjects,
            generated_at=result.generated_at,
        )
        if expected.model_dump(mode="json", by_alias=True) != result.model_dump(
            mode="json", by_alias=True
        ):
            raise _idempotency_conflict()
        return await self._persist_authoritative_result(context=context, result=expected)

    async def get_result_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        result_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> BaseTierResultV1:
        try:
            row = await self._session.scalar(
                select(ScoringResultRow).where(
                    ScoringResultRow.tenant_id == tenant_id,
                    ScoringResultRow.owner_user_id == owner_user_id,
                    ScoringResultRow.id == result_id,
                    ScoringResultRow.permission_scope_id.in_(allowed_scope_ids),
                )
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "SCORING_QUERY_FAILED", "Scoring result is unavailable."
            ) from None
        if row is None:
            raise EntityNotFoundError
        return await self._validate_stored_result(row=row, allowed_scope_ids=allowed_scope_ids)

    async def validate_stored_result_rows(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        rows: Sequence[ScoringResultRow],
        allowed_scope_ids: frozenset[UUID],
    ) -> dict[UUID, BaseTierResultV1]:
        """Validate one bounded result collection with a constant number of SQL statements."""

        if not rows or not allowed_scope_ids:
            return {}
        if len(rows) > _MAX_BATCH_RESULT_ROWS:
            raise RepositoryError(
                "SCORING_QUERY_LIMIT_EXCEEDED",
                "Scoring result validation batch exceeds the safe query bound.",
            )
        parsed: dict[UUID, tuple[ScoringResultRow, BaseTierResultV1]] = {}
        for row in rows:
            if (
                row.tenant_id != tenant_id
                or row.owner_user_id != owner_user_id
                or row.permission_scope_id not in allowed_scope_ids
            ):
                continue
            try:
                result = _validated_result(row.result_json)
                if row.id != UUID(result.result_id):
                    continue
                parsed[row.id] = (row, result)
            except (RepositoryError, ValueError):
                continue
        if not parsed:
            return {}
        context = await self.load_authority_context(
            tenant_id=tenant_id,
            allowed_scope_ids=allowed_scope_ids,
            subjects=None,
        )
        if context is None:
            return {}
        max_evidence_rows = len(parsed) * _MAX_EVIDENCE_PER_RESULT
        try:
            evidence_rows = list(
                (
                    await self._session.scalars(
                        select(ScoringEvidenceRow).where(
                            ScoringEvidenceRow.tenant_id == tenant_id,
                            ScoringEvidenceRow.result_id.in_(parsed),
                        ).limit(max_evidence_rows + 1)
                    )
                ).all()
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "SCORING_QUERY_FAILED", "Scoring result evidence is unavailable."
            ) from None
        if len(evidence_rows) > max_evidence_rows:
            raise RepositoryError(
                "SCORING_QUERY_LIMIT_EXCEEDED",
                "Scoring result evidence exceeds the safe query bound.",
            )
        evidence_by_result: dict[UUID, list[ScoringEvidenceRow]] = defaultdict(list)
        for evidence_row in evidence_rows:
            evidence_by_result[evidence_row.result_id].append(evidence_row)

        valid: dict[UUID, BaseTierResultV1] = {}
        for row_id, (row, result) in parsed.items():
            subjects = tuple(dict.fromkeys(item.subject for item in result.items))
            subject_set = set(subjects)
            measurements = tuple(
                item for item in context.measurements if item.subject in subject_set
            )
            if not measurements or {item.subject for item in measurements} != subject_set:
                continue
            row_context = replace(context, measurements=measurements)
            try:
                expected = _build_from_context(
                    context=row_context,
                    tenant_id=row.tenant_id,
                    owner_user_id=row.owner_user_id,
                    query_kind=row.query_kind,
                    subjects=subjects,
                    generated_at=result.generated_at,
                )
            except (RepositoryError, RuntimeError, ValueError):
                continue
            if expected.model_dump(mode="json", by_alias=True) != result.model_dump(
                mode="json", by_alias=True
            ):
                continue
            fingerprint = result_content_fingerprint(result)
            if (
                row.permission_scope_id != row_context.permission_scope_id
                or row.classification != row_context.classification
                or row.calculation_hash != result.calculation_hash
                or row.request_fingerprint != fingerprint
            ):
                continue
            expected_evidence = {item.evidence_id: item for item in result.evidence}
            stored_evidence = evidence_by_result[row_id]
            stored_keys = [item.evidence_key for item in stored_evidence]
            if (
                len(stored_evidence) != len(expected_evidence)
                or len(set(stored_keys)) != len(stored_keys)
                or set(stored_keys) != set(expected_evidence)
            ):
                continue
            source_id = fact_id(row.tenant_id, SOURCE_KEY)
            rule_id = fact_id(row.tenant_id, BASE_RULE_KEY)
            if any(
                (evidence := expected_evidence.get(evidence_row.evidence_key)) is None
                or evidence_row.source_id != source_id
                or evidence_row.rule_id != rule_id
                or evidence_row.measurement_id
                != fact_id(row.tenant_id, evidence.measurement_id)
                or evidence_row.locator != evidence.locator
                for evidence_row in stored_evidence
            ):
                continue
            valid[row_id] = result
        return valid

    async def _persist_authoritative_result(
        self,
        *,
        context: ScoringAuthorityContext,
        result: BaseTierResultV1,
    ) -> BaseTierResultV1:
        tenant_id = context.tenant_id
        result_id = UUID(result.result_id)
        _require_result_binding(result, context)
        request_fingerprint = result_content_fingerprint(result)
        existing = await self._session.scalar(
            select(ScoringResultRow).where(
                ScoringResultRow.tenant_id == tenant_id,
                ScoringResultRow.id == result_id,
            )
        )
        if existing is not None:
            return await self._validate_idempotent_existing(
                context=context,
                existing=existing,
                request_fingerprint=request_fingerprint,
            )
        source_id = fact_id(tenant_id, SOURCE_KEY)
        rule_id = fact_id(tenant_id, BASE_RULE_KEY)
        try:
            async with self._session.begin_nested():
                self._session.add(
                    ScoringResultRow(
                        id=result_id,
                        tenant_id=tenant_id,
                        owner_user_id=UUID(result.owner_user_id),
                        permission_scope_id=context.permission_scope_id,
                        classification=context.classification,
                        query_kind=result.query_kind,
                        idempotency_key=f"base-tier:{result.result_id}",
                        request_fingerprint=request_fingerprint,
                        calculation_hash=result.calculation_hash,
                        result_json=result.model_dump(mode="json", by_alias=True),
                    )
                )
                await self._session.flush()
                measurement_keys = {item.measurement_id for item in context.measurements}
                for evidence in result.evidence:
                    if evidence.measurement_id not in measurement_keys:
                        raise RepositoryError(
                            "SCORING_RESULT_INVALID", "Scoring evidence is not authoritative."
                        )
                    self._session.add(
                        ScoringEvidenceRow(
                            id=fact_id(tenant_id, f"{result.result_id}:{evidence.evidence_id}"),
                            tenant_id=tenant_id,
                            result_id=result_id,
                            evidence_key=evidence.evidence_id,
                            source_id=source_id,
                            rule_id=rule_id,
                            measurement_id=fact_id(tenant_id, evidence.measurement_id),
                            locator=evidence.locator,
                        )
                    )
                await self._session.flush()
        except IntegrityError:
            winner = await self._session.scalar(
                select(ScoringResultRow).where(
                    ScoringResultRow.tenant_id == tenant_id,
                    ScoringResultRow.id == result_id,
                )
            )
            if winner is None:
                raise RepositoryError(
                    "SCORING_RESULT_WRITE_FAILED", "Scoring result could not be persisted."
                ) from None
            return await self._validate_idempotent_existing(
                context=context,
                existing=winner,
                request_fingerprint=request_fingerprint,
            )
        except SQLAlchemyError:
            raise RepositoryError(
                "SCORING_RESULT_WRITE_FAILED", "Scoring result could not be persisted."
            ) from None
        return result

    async def _validate_idempotent_existing(
        self,
        *,
        context: ScoringAuthorityContext,
        existing: ScoringResultRow,
        request_fingerprint: str,
    ) -> BaseTierResultV1:
        if existing.request_fingerprint != request_fingerprint:
            raise _idempotency_conflict()
        stored = await self._validate_stored_result(
            row=existing,
            allowed_scope_ids=frozenset({context.permission_scope_id}),
        )
        if result_content_fingerprint(stored) != request_fingerprint:
            raise _idempotency_conflict()
        return stored

    async def _validate_stored_result(
        self,
        *,
        row: ScoringResultRow,
        allowed_scope_ids: frozenset[UUID],
    ) -> BaseTierResultV1:
        result = _validated_result(row.result_json)
        if row.id != UUID(result.result_id):
            raise RepositoryError(
                "SCORING_RESULT_INVALID", "Stored scoring result identity is inconsistent."
            )
        subjects = tuple(dict.fromkeys(item.subject for item in result.items))
        context = await self.load_authority_context(
            tenant_id=row.tenant_id,
            allowed_scope_ids=allowed_scope_ids,
            subjects=subjects,
        )
        if context is None:
            raise RepositoryError(
                "SCORING_RESULT_INVALID", "Stored scoring result has no authoritative source."
            )
        expected = _build_from_context(
            context=context,
            tenant_id=row.tenant_id,
            owner_user_id=row.owner_user_id,
            query_kind=row.query_kind,
            subjects=subjects,
            generated_at=result.generated_at,
        )
        if expected.model_dump(mode="json", by_alias=True) != result.model_dump(
            mode="json", by_alias=True
        ):
            raise RepositoryError(
                "SCORING_RESULT_INVALID", "Stored scoring result is not authoritative."
            )
        fingerprint = result_content_fingerprint(result)
        if (
            row.permission_scope_id != context.permission_scope_id
            or row.classification != context.classification
            or row.calculation_hash != result.calculation_hash
            or row.request_fingerprint != fingerprint
        ):
            raise RepositoryError(
                "SCORING_RESULT_INVALID", "Stored scoring result binding is inconsistent."
            )
        evidence_rows = list(
            (
                await self._session.scalars(
                    select(ScoringEvidenceRow).where(
                        ScoringEvidenceRow.tenant_id == row.tenant_id,
                        ScoringEvidenceRow.result_id == row.id,
                    ).limit(_MAX_EVIDENCE_PER_RESULT + 1)
                )
            ).all()
        )
        expected_by_id = {item.evidence_id: item for item in result.evidence}
        stored_keys = [item.evidence_key for item in evidence_rows]
        if (
            len(evidence_rows) != len(expected_by_id)
            or len(set(stored_keys)) != len(stored_keys)
            or set(stored_keys) != set(expected_by_id)
        ):
            raise RepositoryError(
                "SCORING_RESULT_INVALID", "Stored scoring evidence is incomplete."
            )
        source_id = fact_id(row.tenant_id, SOURCE_KEY)
        rule_id = fact_id(row.tenant_id, BASE_RULE_KEY)
        for evidence_row in evidence_rows:
            evidence = expected_by_id.get(evidence_row.evidence_key)
            if evidence is None or (
                evidence_row.source_id != source_id
                or evidence_row.rule_id != rule_id
                or evidence_row.measurement_id
                != fact_id(row.tenant_id, evidence.measurement_id)
                or evidence_row.locator != evidence.locator
            ):
                raise RepositoryError(
                    "SCORING_RESULT_INVALID", "Stored scoring evidence binding is inconsistent."
                )
        return result

    async def _validate_existing_seed(
        self,
        *,
        tenant_id: UUID,
        permission_scope_id: UUID,
        classification: str,
        source: VerifiedScoringSource,
        published_at: datetime,
        existing: ScoringSourceRow,
    ) -> None:
        expected_source = (
            fact_id(tenant_id, SOURCE_KEY),
            tenant_id,
            permission_scope_id,
            SOURCE_KEY,
            SOURCE_FILE_NAME,
            source.sha256,
            SOURCE_SHEET,
            TEST_CASE_ID,
            "department_approved",
            classification,
            _as_utc(published_at),
        )
        actual_source = (
            existing.id,
            existing.tenant_id,
            existing.permission_scope_id,
            existing.source_key,
            existing.file_name,
            existing.sha256,
            existing.sheet_name,
            existing.test_case_id,
            existing.authority_status,
            existing.classification,
            _as_utc(existing.published_at),
        )
        if actual_source != expected_source:
            raise _seed_conflict()
        rules = list(
            (
                await self._session.scalars(
                    select(ScoringRuleRow).where(
                        ScoringRuleRow.tenant_id == tenant_id,
                        ScoringRuleRow.source_id == existing.id,
                    )
                )
            ).all()
        )
        expected_rules = {
            (
                fact_id(tenant_id, BASE_RULE_KEY),
                tenant_id,
                existing.id,
                BASE_RULE_KEY,
                RULE_VERSION,
                BASE_RULE_SOURCE_CELL,
                approved_rule_hash(),
                "published",
                True,
                canonical_sha256(APPROVED_RULE.model_dump(mode="json", by_alias=True)),
                BASE_RULE_TEXT,
            ),
            (
                fact_id(tenant_id, DEDUCTION_RULE_KEY),
                tenant_id,
                existing.id,
                DEDUCTION_RULE_KEY,
                "AI23.v1",
                "AI23",
                _deduction_rule_hash(),
                "registered_not_executable",
                False,
                canonical_sha256(
                    {
                        "schemaVersion": "registered-deduction-rule.v1",
                        "requiredVariables": [
                            "continuous33MsCount",
                            "continuous100MsCount",
                        ],
                        "execution": "disabled",
                    }
                ),
                DEDUCTION_RULE_TEXT,
            ),
        }
        actual_rules = {
            (
                row.id,
                row.tenant_id,
                row.source_id,
                row.rule_key,
                row.version,
                row.source_cell,
                row.rule_hash,
                row.publication_status,
                row.executable,
                canonical_sha256(row.dsl_json),
                row.source_text,
            )
            for row in rules
        }
        measurements = list(
            (
                await self._session.scalars(
                    select(ScoringMeasurementRow).where(
                        ScoringMeasurementRow.tenant_id == tenant_id,
                        ScoringMeasurementRow.source_id == existing.id,
                    )
                )
            ).all()
        )
        expected_measurements = {
            (
                fact_id(tenant_id, item.measurement_id),
                tenant_id,
                existing.id,
                item.measurement_id,
                item.subject,
                item.run_label,
                item.maximum_dropped_frames,
                generic_continuous_count(item.measurement_id),
                item.source_cell,
                item.source_text_hash,
            )
            for item in source.measurements
        }
        actual_measurements = {
            (
                row.id,
                row.tenant_id,
                row.source_id,
                row.measurement_key,
                row.subject,
                row.run_label,
                row.maximum_dropped_frames,
                row.generic_continuous_drop_count,
                row.source_cell,
                row.source_text_hash,
            )
            for row in measurements
        }
        if actual_rules != expected_rules or actual_measurements != expected_measurements:
            raise _seed_conflict()


def _source_locator_from_row(row: ScoringSourceRow) -> SourceLocatorV1:
    expected = (
        SOURCE_KEY,
        SOURCE_FILE_NAME,
        SOURCE_SHA256,
        SOURCE_SHEET,
        TEST_CASE_ID,
        "department_approved",
    )
    actual = (
        row.source_key,
        row.file_name,
        row.sha256,
        row.sheet_name,
        row.test_case_id,
        row.authority_status,
    )
    if actual != expected or row.id != fact_id(row.tenant_id, SOURCE_KEY):
        raise RepositoryError(
            "SCORING_SOURCE_CONFLICT", "Approved scoring source is inconsistent."
        )
    return SourceLocatorV1(
        source_id=SOURCE_PUBLIC_ID,
        file_name=row.file_name,
        sha256=row.sha256,
        sheet_name=row.sheet_name,
        test_case_id=row.test_case_id,
        cells=list(SOURCE_CELLS),
    )


def _validated_executable_rule(
    row: ScoringRuleRow,
    source: SourceLocatorV1,
    tenant_id: UUID,
) -> BaseTierRuleDslV1:
    try:
        dsl = BaseTierRuleDslV1.model_validate(row.dsl_json)
    except ValidationError:
        raise RepositoryError(
            "SCORING_RULE_CONFLICT", "Approved scoring rule failed validation."
        ) from None
    expected = (
        fact_id(tenant_id, BASE_RULE_KEY),
        tenant_id,
        fact_id(tenant_id, SOURCE_KEY),
        BASE_RULE_KEY,
        RULE_VERSION,
        BASE_RULE_SOURCE_CELL,
        rule_definition_hash(
            dsl=dsl,
            source=source,
            source_cell=row.source_cell,
            source_text=row.source_text,
            version=row.version,
        ),
        "published",
        True,
        APPROVED_RULE.model_dump(mode="json", by_alias=True),
        BASE_RULE_TEXT,
    )
    actual = (
        row.id,
        row.tenant_id,
        row.source_id,
        row.rule_key,
        row.version,
        row.source_cell,
        row.rule_hash,
        row.publication_status,
        row.executable,
        dsl.model_dump(mode="json", by_alias=True),
        row.source_text,
    )
    if actual != expected or source.source_id != SOURCE_PUBLIC_ID:
        raise RepositoryError(
            "SCORING_RULE_CONFLICT", "Approved scoring rule is inconsistent."
        )
    return dsl


def _measurement_contract(
    row: ScoringMeasurementRow,
    tenant_id: UUID,
    source_id: UUID,
) -> BaseTierMeasurementV1:
    if (
        row.tenant_id != tenant_id
        or row.source_id != source_id
        or row.id != fact_id(tenant_id, row.measurement_key)
    ):
        raise RepositoryError(
            "SCORING_SOURCE_CONFLICT", "Approved measurement binding is inconsistent."
        )
    return BaseTierMeasurementV1(
        measurement_id=row.measurement_key,
        subject=row.subject,
        run_label=row.run_label,
        maximum_dropped_frames=row.maximum_dropped_frames,
        source_cell=row.source_cell,
        source_text_hash=row.source_text_hash,
    )


def _build_from_context(
    *,
    context: ScoringAuthorityContext,
    tenant_id: UUID,
    owner_user_id: UUID,
    query_kind: str,
    subjects: tuple[str, ...],
    generated_at: datetime | None,
) -> BaseTierResultV1:
    return build_base_tier_result(
        tenant_id=tenant_id,
        owner_user_id=owner_user_id,
        permission_scope_id=context.permission_scope_id,
        classification=context.classification,
        query_kind=query_kind,
        title=scoring_result_title(query_kind, subjects),
        measurements=list(context.measurements),
        source=context.source,
        rule_id=context.rule_id,
        rule_version=context.rule_version,
        rule_hash=context.rule_hash,
        rule_dsl=context.rule_dsl,
        rule_source_cell=context.rule_source_cell,
        rule_source_text=context.rule_source_text,
        generated_at=generated_at,
    )


def _require_result_binding(
    result: BaseTierResultV1,
    context: ScoringAuthorityContext,
) -> None:
    if (
        result.tenant_id != str(context.tenant_id)
        or result.permission_scope_id != str(context.permission_scope_id)
        or result.classification != context.classification
        or result.source != context.source
        or result.rule_id != context.rule_id
        or result.rule_version != context.rule_version
        or result.rule_hash != context.rule_hash
    ):
        raise RepositoryError(
            "SCORING_RESULT_INVALID", "Scoring result is not bound to authoritative facts."
        )


def _validated_result(value: dict[str, object]) -> BaseTierResultV1:
    try:
        return BaseTierResultV1.model_validate(value)
    except ValidationError:
        raise RepositoryError(
            "SCORING_RESULT_INVALID", "Stored scoring result failed contract validation."
        ) from None


def _seed_conflict() -> RepositoryError:
    return RepositoryError(
        "IDEMPOTENCY_CONFLICT", "Approved scoring facts conflict with registered facts."
    )


def _idempotency_conflict() -> RepositoryError:
    return RepositoryError(
        "IDEMPOTENCY_CONFLICT", "Scoring result identity conflicts with existing facts."
    )

# ruff: noqa: E501
"""MySQL adapter for the current formal PostgreSQL scoring repository contract."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from contracts.scoring_slice import (
    BaseTierMeasurementV1,
    BaseTierResultV1,
    BaseTierRuleDslV1,
    SourceLocatorV1,
)
from database.scoring_repository import (
    BASE_RULE_KEY,
    DEDUCTION_RULE_KEY,
    DEDUCTION_RULE_TEXT,
    SOURCE_KEY,
    _deduction_rule_hash,
    fact_id,
)
from imaging_domain.formal_persistence import ScoringAuthorityContext
from imaging_domain.persistence import EntityNotFoundError, RepositoryError
from imaging_domain.scoring_slice import (
    APPROVED_RULE,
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
    scoring_result_title,
)
from imaging_domain.scoring_source import (
    VerifiedScoringSource,
    generic_continuous_count,
    measurement_order_key,
)


def _json_value(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        decoded = json.loads(value)
        if isinstance(decoded, dict):
            return decoded
    raise RepositoryError("SCORING_RESULT_INVALID", "Stored scoring JSON is invalid.")


def _source_locator(row: dict[str, Any]) -> SourceLocatorV1:
    expected = (
        SOURCE_KEY,
        SOURCE_FILE_NAME,
        SOURCE_SHA256,
        SOURCE_SHEET,
        TEST_CASE_ID,
        "department_approved",
    )
    actual = (
        row["source_key"],
        row["file_name"],
        row["sha256"],
        row["sheet_name"],
        row["test_case_id"],
        row["authority_status"],
    )
    if actual != expected or UUID(row["id"]) != fact_id(UUID(row["tenant_id"]), SOURCE_KEY):
        raise RepositoryError("SCORING_SOURCE_CONFLICT", "Approved scoring source is inconsistent.")
    return SourceLocatorV1(
        source_id=SOURCE_PUBLIC_ID,
        file_name=row["file_name"],
        sha256=row["sha256"],
        sheet_name=row["sheet_name"],
        test_case_id=row["test_case_id"],
        cells=list(SOURCE_CELLS),
    )


class MySQLRuntimeScoringRepository:
    """Transaction-bound write adapter; reads and writes share the formal UoW."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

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
        existing = await self._row(
            "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,BIN_TO_UUID(permission_scope_id,1) permission_scope_id,source_key,file_name,sha256,sheet_name,test_case_id,authority_status,classification,published_at FROM imaging_ai_scoring_sources WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND source_key=:key",
            {"tenant": str(tenant_id), "key": SOURCE_KEY},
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
        source_json = {
            "id": str(source_id),
            "sourceKey": SOURCE_KEY,
            "fileName": SOURCE_FILE_NAME,
            "sha256": source.sha256,
            "sheetName": SOURCE_SHEET,
            "testCaseId": TEST_CASE_ID,
            "publishedAt": published_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        }
        rules = [
            {
                "id": str(fact_id(tenant_id, BASE_RULE_KEY)),
                "ruleKey": BASE_RULE_KEY,
                "version": RULE_VERSION,
                "sourceCell": BASE_RULE_SOURCE_CELL,
                "ruleHash": approved_rule_hash(),
                "publicationStatus": "published",
                "executable": True,
                "dsl": APPROVED_RULE.model_dump(mode="json", by_alias=True),
                "sourceText": BASE_RULE_TEXT,
            },
            {
                "id": str(fact_id(tenant_id, DEDUCTION_RULE_KEY)),
                "ruleKey": DEDUCTION_RULE_KEY,
                "version": "AI23.v1",
                "sourceCell": "AI23",
                "ruleHash": _deduction_rule_hash(),
                "publicationStatus": "registered_not_executable",
                "executable": False,
                "dsl": {
                    "schemaVersion": "registered-deduction-rule.v1",
                    "requiredVariables": ["continuous33MsCount", "continuous100MsCount"],
                    "execution": "disabled",
                },
                "sourceText": DEDUCTION_RULE_TEXT,
            },
        ]
        measurements = [
            {
                "id": str(fact_id(tenant_id, item.measurement_id)),
                "measurementKey": item.measurement_id,
                "subject": item.subject,
                "runLabel": item.run_label,
                "maximumDroppedFrames": item.maximum_dropped_frames,
                "genericContinuousDropCount": generic_continuous_count(item.measurement_id),
                "sourceCell": item.source_cell,
                "sourceTextHash": item.source_text_hash,
            }
            for item in source.measurements
        ]
        try:
            scope = await self._connection.scalar(
                text(
                    "SELECT 1 FROM imaging_ai_scopes WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                    "AND id=UUID_TO_BIN(:scope,1) AND status='active' "
                    "AND FIELD(classification_clearance,'S1','S2','S3','S4')"
                    ">=FIELD(:classification,'S1','S2','S3','S4') FOR UPDATE"
                ),
                {
                    "tenant": str(tenant_id),
                    "scope": str(permission_scope_id),
                    "classification": classification,
                },
            )
            if scope is None:
                raise RepositoryError("SCORING_SEED_FAILED", "Scoring source scope is invalid.")
            await self._connection.execute(
                text(
                    "INSERT INTO imaging_ai_scoring_sources("
                    "id,tenant_id,permission_scope_id,source_key,file_name,sha256,sheet_name,"
                    "test_case_id,authority_status,classification,published_at) VALUES("
                    "UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:scope,1),:source_key,"
                    ":file_name,:sha256,:sheet_name,:test_case_id,'department_approved',"
                    ":classification,:published_at)"
                ),
                {
                    "id": source_json["id"],
                    "tenant": str(tenant_id),
                    "scope": str(permission_scope_id),
                    "source_key": source_json["sourceKey"],
                    "file_name": source_json["fileName"],
                    "sha256": source_json["sha256"],
                    "sheet_name": source_json["sheetName"],
                    "test_case_id": source_json["testCaseId"],
                    "classification": classification,
                    "published_at": published_at.astimezone(UTC).replace(tzinfo=None),
                },
            )
            for rule in rules:
                await self._connection.execute(
                    text(
                        "INSERT INTO imaging_ai_scoring_rules("
                        "id,tenant_id,source_id,rule_key,version,source_cell,rule_hash,"
                        "publication_status,executable,dsl_json,source_text) VALUES("
                        "UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:source,1),"
                        ":rule_key,:version,:source_cell,:rule_hash,:publication_status,"
                        ":executable,CAST(:dsl AS JSON),:source_text)"
                    ),
                    {
                        "id": rule["id"],
                        "tenant": str(tenant_id),
                        "source": source_json["id"],
                        "rule_key": rule["ruleKey"],
                        "version": rule["version"],
                        "source_cell": rule["sourceCell"],
                        "rule_hash": rule["ruleHash"],
                        "publication_status": rule["publicationStatus"],
                        "executable": rule["executable"],
                        "dsl": json.dumps(rule["dsl"]),
                        "source_text": rule["sourceText"],
                    },
                )
            for measurement in measurements:
                await self._connection.execute(
                    text(
                        "INSERT INTO imaging_ai_scoring_measurements("
                        "id,tenant_id,source_id,measurement_key,subject,run_label,maximum_dropped_frames,"
                        "generic_continuous_drop_count,source_cell,source_text_hash) VALUES("
                        "UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:source,1),"
                        ":measurement_key,:subject,:run_label,:maximum,:continuous,:source_cell,:source_hash)"
                    ),
                    {
                        "id": measurement["id"],
                        "tenant": str(tenant_id),
                        "source": source_json["id"],
                        "measurement_key": measurement["measurementKey"],
                        "subject": measurement["subject"],
                        "run_label": measurement["runLabel"],
                        "maximum": measurement["maximumDroppedFrames"],
                        "continuous": measurement["genericContinuousDropCount"],
                        "source_cell": measurement["sourceCell"],
                        "source_hash": measurement["sourceTextHash"],
                    },
                )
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
        scope_values = ",".join(
            f"UUID_TO_BIN(:scope_{index},1)" for index, _ in enumerate(allowed_scope_ids)
        )
        parameters: dict[str, object] = {"tenant": str(tenant_id), "key": SOURCE_KEY}
        parameters.update(
            {f"scope_{index}": str(scope) for index, scope in enumerate(allowed_scope_ids)}
        )
        rows = await self._rows(
            f"SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,BIN_TO_UUID(permission_scope_id,1) permission_scope_id,source_key,file_name,sha256,sheet_name,test_case_id,authority_status,classification,published_at FROM imaging_ai_scoring_sources WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND source_key=:key AND permission_scope_id IN ({scope_values}) AND authority_status='department_approved' LIMIT 2",
            parameters,
        )
        if not rows:
            return None
        if len(rows) != 1:
            raise RepositoryError(
                "SCORING_SOURCE_CONFLICT", "Approved scoring facts have conflicting sources."
            )
        source_row = rows[0]
        source = _source_locator(source_row)
        rules = await self._rows(
            "SELECT BIN_TO_UUID(id,1) id,rule_key,version,source_cell,rule_hash,publication_status,executable,dsl_json,source_text FROM imaging_ai_scoring_rules WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND source_id=UUID_TO_BIN(:source,1) AND rule_key=:key LIMIT 2",
            {"tenant": str(tenant_id), "source": source_row["id"], "key": BASE_RULE_KEY},
        )
        if len(rules) != 1:
            raise RepositoryError(
                "SCORING_RULE_CONFLICT", "Approved scoring rule is unavailable or ambiguous."
            )
        rule = rules[0]
        try:
            dsl = BaseTierRuleDslV1.model_validate(_json_value(rule["dsl_json"]))
        except ValidationError:
            raise RepositoryError(
                "SCORING_RULE_CONFLICT", "Approved scoring rule failed validation."
            ) from None
        if (
            rule["version"],
            rule["source_cell"],
            rule["rule_hash"],
            rule["publication_status"],
            bool(rule["executable"]),
            dsl.model_dump(mode="json", by_alias=True),
            rule["source_text"],
        ) != (
            RULE_VERSION,
            BASE_RULE_SOURCE_CELL,
            approved_rule_hash(),
            "published",
            True,
            APPROVED_RULE.model_dump(mode="json", by_alias=True),
            BASE_RULE_TEXT,
        ):
            raise RepositoryError("SCORING_RULE_CONFLICT", "Approved scoring rule is inconsistent.")
        parameters = {"tenant": str(tenant_id), "source": source_row["id"]}
        predicate = ""
        if subjects:
            names = ",".join(f":subject_{index}" for index, _ in enumerate(subjects))
            predicate = f" AND subject IN ({names})"
            parameters.update(
                {f"subject_{index}": subject for index, subject in enumerate(subjects)}
            )
        measurements = await self._rows(
            "SELECT BIN_TO_UUID(id,1) id,measurement_key,subject,run_label,maximum_dropped_frames,source_cell,source_text_hash FROM imaging_ai_scoring_measurements WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND source_id=UUID_TO_BIN(:source,1)"
            + predicate,
            parameters,
        )
        contracts = tuple(
            sorted(
                (
                    BaseTierMeasurementV1(
                        measurement_id=row["measurement_key"],
                        subject=row["subject"],
                        run_label=row["run_label"],
                        maximum_dropped_frames=row["maximum_dropped_frames"],
                        source_cell=row["source_cell"],
                        source_text_hash=row["source_text_hash"],
                    )
                    for row in measurements
                ),
                key=lambda item: measurement_order_key(item.measurement_id),
            )
        )
        if subjects and {item.subject for item in contracts} != set(subjects):
            return None
        return ScoringAuthorityContext(
            tenant_id=tenant_id,
            permission_scope_id=UUID(source_row["permission_scope_id"]),
            classification=source_row["classification"],
            source=source,
            rule_id=rule["rule_key"],
            rule_version=rule["version"],
            rule_hash=rule["rule_hash"],
            rule_dsl=dsl,
            rule_source_cell=rule["source_cell"],
            rule_source_text=rule["source_text"],
            measurements=contracts,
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
            tenant_id=tenant_id, allowed_scope_ids=allowed_scope_ids, subjects=subjects or None
        )
        if context is None or not context.measurements:
            raise EntityNotFoundError
        result = _build(context, tenant_id, owner_user_id, query_kind, subjects, generated_at)
        return await self._persist(context, result)

    async def validate_and_save_result(
        self,
        *,
        result: BaseTierResultV1,
        tenant_id: UUID,
        owner_user_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> BaseTierResultV1:
        if (
            result.tenant_id != str(tenant_id)
            or result.owner_user_id != str(owner_user_id)
            or UUID(result.permission_scope_id) not in allowed_scope_ids
        ):
            raise _idempotency_conflict()
        subjects = tuple(dict.fromkeys(item.subject for item in result.items))
        context = await self.load_authority_context(
            tenant_id=tenant_id, allowed_scope_ids=allowed_scope_ids, subjects=subjects
        )
        if context is None:
            raise _idempotency_conflict()
        expected = _build(
            context, tenant_id, owner_user_id, result.query_kind, subjects, result.generated_at
        )
        if expected.model_dump(mode="json", by_alias=True) != result.model_dump(
            mode="json", by_alias=True
        ):
            raise _idempotency_conflict()
        return await self._persist(context, expected)

    async def get_result_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        result_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> BaseTierResultV1:
        row = await self._row(
            "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,BIN_TO_UUID(owner_user_id,1) owner_user_id,BIN_TO_UUID(permission_scope_id,1) permission_scope_id,classification,query_kind,request_fingerprint,calculation_hash,result_json FROM imaging_ai_scoring_results WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:owner,1) AND id=UUID_TO_BIN(:id,1)",
            {"tenant": str(tenant_id), "owner": str(owner_user_id), "id": str(result_id)},
        )
        if row is None or UUID(row["permission_scope_id"]) not in allowed_scope_ids:
            raise EntityNotFoundError
        result = _parse_result(row["result_json"])
        if UUID(result.result_id) != result_id:
            raise RepositoryError(
                "SCORING_RESULT_INVALID", "Stored scoring result identity is inconsistent."
            )
        context = await self.load_authority_context(
            tenant_id=tenant_id,
            allowed_scope_ids=allowed_scope_ids,
            subjects=tuple(dict.fromkeys(item.subject for item in result.items)),
        )
        if context is None:
            raise RepositoryError(
                "SCORING_RESULT_INVALID", "Stored scoring result has no authoritative source."
            )
        expected = _build(
            context,
            tenant_id,
            owner_user_id,
            row["query_kind"],
            tuple(dict.fromkeys(item.subject for item in result.items)),
            result.generated_at,
        )
        if (
            expected.model_dump(mode="json", by_alias=True)
            != result.model_dump(mode="json", by_alias=True)
            or row["request_fingerprint"] != result_content_fingerprint(result)
            or row["calculation_hash"] != result.calculation_hash
        ):
            raise RepositoryError(
                "SCORING_RESULT_INVALID", "Stored scoring result is not authoritative."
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
        existing: dict[str, Any],
    ) -> None:
        expected_source = (
            str(fact_id(tenant_id, SOURCE_KEY)),
            str(tenant_id),
            str(permission_scope_id),
            SOURCE_KEY,
            SOURCE_FILE_NAME,
            source.sha256,
            SOURCE_SHEET,
            TEST_CASE_ID,
            "department_approved",
            classification,
            published_at.astimezone(UTC).replace(tzinfo=None),
        )
        actual_source = (
            existing["id"],
            existing["tenant_id"],
            existing["permission_scope_id"],
            existing["source_key"],
            existing["file_name"],
            existing["sha256"],
            existing["sheet_name"],
            existing["test_case_id"],
            existing["authority_status"],
            existing["classification"],
            existing["published_at"],
        )
        if actual_source != expected_source:
            raise _seed_conflict()
        rules = await self._rows(
            "SELECT BIN_TO_UUID(id,1) id,rule_key,version,source_cell,rule_hash,publication_status,executable,dsl_json,source_text FROM imaging_ai_scoring_rules WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND source_id=UUID_TO_BIN(:source,1)",
            {"tenant": str(tenant_id), "source": existing["id"]},
        )
        expected_rules = {
            (
                str(fact_id(tenant_id, BASE_RULE_KEY)),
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
                str(fact_id(tenant_id, DEDUCTION_RULE_KEY)),
                DEDUCTION_RULE_KEY,
                "AI23.v1",
                "AI23",
                _deduction_rule_hash(),
                "registered_not_executable",
                False,
                canonical_sha256(
                    {
                        "schemaVersion": "registered-deduction-rule.v1",
                        "requiredVariables": ["continuous33MsCount", "continuous100MsCount"],
                        "execution": "disabled",
                    }
                ),
                DEDUCTION_RULE_TEXT,
            ),
        }
        actual_rules = {
            (
                row["id"],
                row["rule_key"],
                row["version"],
                row["source_cell"],
                row["rule_hash"],
                row["publication_status"],
                bool(row["executable"]),
                canonical_sha256(_json_value(row["dsl_json"])),
                row["source_text"],
            )
            for row in rules
        }
        measurements = await self._rows(
            "SELECT BIN_TO_UUID(id,1) id,measurement_key,subject,run_label,maximum_dropped_frames,generic_continuous_drop_count,source_cell,source_text_hash FROM imaging_ai_scoring_measurements WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND source_id=UUID_TO_BIN(:source,1)",
            {"tenant": str(tenant_id), "source": existing["id"]},
        )
        expected_measurements = {
            (
                str(fact_id(tenant_id, item.measurement_id)),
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
                row["id"],
                row["measurement_key"],
                row["subject"],
                row["run_label"],
                row["maximum_dropped_frames"],
                row["generic_continuous_drop_count"],
                row["source_cell"],
                row["source_text_hash"],
            )
            for row in measurements
        }
        if actual_rules != expected_rules or actual_measurements != expected_measurements:
            raise _seed_conflict()

    async def _persist(
        self, context: ScoringAuthorityContext, result: BaseTierResultV1
    ) -> BaseTierResultV1:
        result_id = UUID(result.result_id)
        existing = await self._row(
            "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,BIN_TO_UUID(owner_user_id,1) owner_user_id,BIN_TO_UUID(permission_scope_id,1) permission_scope_id,classification,query_kind,request_fingerprint,calculation_hash,result_json FROM imaging_ai_scoring_results WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:id,1)",
            {"tenant": str(context.tenant_id), "id": str(result_id)},
        )
        if existing is not None:
            return await self.get_result_for_owner(
                tenant_id=context.tenant_id,
                owner_user_id=UUID(result.owner_user_id),
                result_id=result_id,
                allowed_scope_ids=frozenset({context.permission_scope_id}),
            )
        evidence = [
            {
                "id": str(fact_id(context.tenant_id, f"{result.result_id}:{item.evidence_id}")),
                "evidenceKey": item.evidence_id,
                "sourceId": str(fact_id(context.tenant_id, SOURCE_KEY)),
                "ruleId": str(fact_id(context.tenant_id, BASE_RULE_KEY)),
                "measurementId": str(fact_id(context.tenant_id, item.measurement_id)),
                "locator": item.locator,
            }
            for item in result.evidence
        ]
        try:
            parent = await self._connection.scalar(
                text(
                    "SELECT 1 FROM imaging_ai_users u JOIN imaging_ai_scopes s "
                    "ON s.tenant_id=u.tenant_id AND s.id=UUID_TO_BIN(:scope,1) "
                    "WHERE u.tenant_id=UUID_TO_BIN(:tenant,1) AND u.id=UUID_TO_BIN(:owner,1) "
                    "AND u.status='active' AND s.status='active' "
                    "AND FIELD(s.classification_clearance,'S1','S2','S3','S4')"
                    ">=FIELD(:classification,'S1','S2','S3','S4') FOR UPDATE"
                ),
                {
                    "tenant": str(context.tenant_id),
                    "owner": result.owner_user_id,
                    "scope": str(context.permission_scope_id),
                    "classification": context.classification,
                },
            )
            if parent is None:
                raise RepositoryError(
                    "SCORING_RESULT_WRITE_FAILED", "Scoring result parent is invalid."
                )
            payload = result.model_dump(mode="json", by_alias=True)
            if (
                payload.get("resultId") != str(result_id)
                or payload.get("tenantId") != str(context.tenant_id)
                or payload.get("ownerUserId") != result.owner_user_id
                or payload.get("permissionScopeId") != str(context.permission_scope_id)
                or payload.get("classification") != context.classification
                or payload.get("calculationHash") != result.calculation_hash
            ):
                raise RepositoryError(
                    "SCORING_RESULT_WRITE_FAILED", "Scoring result is inconsistent."
                )
            await self._connection.execute(
                text(
                    "INSERT INTO imaging_ai_scoring_results("
                    "id,tenant_id,owner_user_id,permission_scope_id,classification,query_kind,"
                    "idempotency_key,request_fingerprint,calculation_hash,result_json) VALUES("
                    "UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:owner,1),"
                    "UUID_TO_BIN(:scope,1),:classification,:query_kind,:idempotency_key,"
                    ":request_fingerprint,:calculation_hash,CAST(:result AS JSON))"
                ),
                {
                    "id": str(result_id),
                    "tenant": str(context.tenant_id),
                    "owner": result.owner_user_id,
                    "scope": str(context.permission_scope_id),
                    "classification": context.classification,
                    "query_kind": result.query_kind,
                    "idempotency_key": f"base-tier:{result.result_id}",
                    "request_fingerprint": result_content_fingerprint(result),
                    "calculation_hash": result.calculation_hash,
                    "result": json.dumps(payload),
                },
            )
            for item in evidence:
                await self._connection.execute(
                    text(
                        "INSERT INTO imaging_ai_scoring_evidence("
                        "id,tenant_id,result_id,evidence_key,source_id,rule_id,measurement_id,locator) VALUES("
                        "UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:result,1),"
                        ":evidence_key,UUID_TO_BIN(:source,1),UUID_TO_BIN(:rule,1),"
                        "UUID_TO_BIN(:measurement,1),:locator)"
                    ),
                    {
                        "id": item["id"],
                        "tenant": str(context.tenant_id),
                        "result": str(result_id),
                        "evidence_key": item["evidenceKey"],
                        "source": item["sourceId"],
                        "rule": item["ruleId"],
                        "measurement": item["measurementId"],
                        "locator": item["locator"],
                    },
                )
        except (IntegrityError, SQLAlchemyError):
            existing = await self._row(
                "SELECT BIN_TO_UUID(id,1) id FROM imaging_ai_scoring_results WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:id,1)",
                {"tenant": str(context.tenant_id), "id": str(result_id)},
            )
            if existing is None:
                raise RepositoryError(
                    "SCORING_RESULT_WRITE_FAILED", "Scoring result could not be persisted."
                ) from None
            return await self.get_result_for_owner(
                tenant_id=context.tenant_id,
                owner_user_id=UUID(result.owner_user_id),
                result_id=result_id,
                allowed_scope_ids=frozenset({context.permission_scope_id}),
            )
        return result

    async def _row(self, statement: str, parameters: dict[str, object]) -> dict[str, Any] | None:
        row = (await self._connection.execute(text(statement), parameters)).mappings().first()
        return None if row is None else dict(row)

    async def _rows(self, statement: str, parameters: dict[str, object]) -> list[dict[str, Any]]:
        rows = (await self._connection.execute(text(statement), parameters)).mappings().all()
        return [dict(row) for row in rows]


def _build(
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


def _parse_result(value: object) -> BaseTierResultV1:
    try:
        return BaseTierResultV1.model_validate(_json_value(value))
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

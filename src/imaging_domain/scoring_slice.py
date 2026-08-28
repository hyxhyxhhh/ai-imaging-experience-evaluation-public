"""Deterministic calculator for the approved AG23 base-tier slice."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid5

from contracts.scoring_slice import (
    BASE_TIER_LIMITATION,
    BaseTierEvidenceV1,
    BaseTierMeasurementV1,
    BaseTierResultV1,
    BaseTierRuleDslV1,
    BaseTierScoreItemV1,
    ScoreAvailability,
    ScoreUnavailableReason,
    SourceLocatorV1,
    TierBandV1,
)

SOURCE_SHA256 = "22428990EDB941761D5EFE41B7ED9FB52E1979EA537431BFAF2FC9D7750B627F"
SOURCE_FILE_NAME = "基础体验打分模型_测试用例_数据采集.xlsx"
SOURCE_SHEET = "数据采集（拍前+拍后图库用例）"
TEST_CASE_ID = "PreCapture_KEP_04_KEI_10"
RULE_VERSION = "AG23.v1"
SOURCE_PUBLIC_ID = "source-approved-workbook-2026-07-30"
BASE_RULE_ID = "rule-pre-04-kei-10-ag23"
BASE_RULE_SOURCE_CELL = "AG23"
BASE_RULE_TEXT = (
    "100分：最大丢帧数：1\n90分：最大丢帧数：2\n"
    "80分：最大丢帧数：3\n70分：最大丢帧数：4"
)
SOURCE_CELLS = (
    "B23",
    "C23",
    "S23",
    "T23",
    "U23",
    "V23",
    "X23",
    "Y23",
    "Z23",
    "AA23",
    "AG23",
    "AI23",
)
SCORING_NAMESPACE = UUID("9b52c4f3-538a-478a-abda-b0910b73a51a")


APPROVED_RULE = BaseTierRuleDslV1(
    bands=[
        TierBandV1(maximum_dropped_frames=0, base_tier_score=100),
        TierBandV1(maximum_dropped_frames=1, base_tier_score=100),
        TierBandV1(maximum_dropped_frames=2, base_tier_score=90),
        TierBandV1(maximum_dropped_frames=3, base_tier_score=80),
        TierBandV1(maximum_dropped_frames=4, base_tier_score=70),
    ]
)


@dataclass(frozen=True, slots=True)
class CalculatedTier:
    availability: ScoreAvailability
    score: int | None
    reason: ScoreUnavailableReason | None


def canonical_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def approved_rule_hash() -> str:
    return rule_definition_hash(
        dsl=APPROVED_RULE,
        source=approved_source_locator(),
        source_cell=BASE_RULE_SOURCE_CELL,
        source_text=BASE_RULE_TEXT,
        version=RULE_VERSION,
    )


def approved_source_locator() -> SourceLocatorV1:
    return SourceLocatorV1(
        source_id=SOURCE_PUBLIC_ID,
        file_name=SOURCE_FILE_NAME,
        sha256=SOURCE_SHA256,
        sheet_name=SOURCE_SHEET,
        test_case_id=TEST_CASE_ID,
        cells=list(SOURCE_CELLS),
    )


def rule_definition_hash(
    *,
    dsl: BaseTierRuleDslV1,
    source: SourceLocatorV1,
    source_cell: str,
    source_text: str,
    version: str,
) -> str:
    """Bind the executable DSL to its approved source, wording and version."""

    return canonical_sha256(
        {
            "dsl": dsl.model_dump(mode="json", by_alias=True),
            "source": source.model_dump(mode="json", by_alias=True),
            "sourceCell": source_cell,
            "sourceText": source_text,
            "version": version,
        }
    )


def _normalized_integer(value: object) -> tuple[int | None, CalculatedTier | None]:
    if value is None:
        return None, CalculatedTier(
            ScoreAvailability.SCORE_UNAVAILABLE,
            None,
            ScoreUnavailableReason.MISSING_MEASUREMENT,
        )
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return None, CalculatedTier(
            ScoreAvailability.SCORE_UNAVAILABLE,
            None,
            ScoreUnavailableReason.INVALID_MEASUREMENT,
        )
    decimal_value = Decimal(value)
    if decimal_value != decimal_value.to_integral_value() or decimal_value < 0:
        return None, CalculatedTier(
            ScoreAvailability.SCORE_UNAVAILABLE,
            None,
            ScoreUnavailableReason.INVALID_MEASUREMENT,
        )
    return int(decimal_value), None


def interpret_base_tier_rule(rule: BaseTierRuleDslV1, value: object) -> CalculatedTier:
    """Execute only the versioned, structurally validated lookup DSL."""

    integer_value, error = _normalized_integer(value)
    if error is not None:
        return error
    assert integer_value is not None
    lookup = {
        band.maximum_dropped_frames: band.base_tier_score for band in rule.bands
    }
    score = lookup.get(integer_value)
    if score is None:
        return CalculatedTier(
            ScoreAvailability.SCORE_UNAVAILABLE,
            None,
            ScoreUnavailableReason.OUTSIDE_APPROVED_TIER,
        )
    return CalculatedTier(ScoreAvailability.AVAILABLE, score, None)


def calculate_base_tier_reference(value: object) -> CalculatedTier:
    """Independent AG23 specification implementation used for double calculation."""

    # Keep input normalization independent from the DSL interpreter as well as
    # keeping a separate branch table. A shared helper would let one defect make
    # both calculations agree incorrectly.
    if value is None:
        return CalculatedTier(
            ScoreAvailability.SCORE_UNAVAILABLE,
            None,
            ScoreUnavailableReason.MISSING_MEASUREMENT,
        )
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return CalculatedTier(
            ScoreAvailability.SCORE_UNAVAILABLE,
            None,
            ScoreUnavailableReason.INVALID_MEASUREMENT,
        )
    decimal_value = Decimal(value)
    if decimal_value != decimal_value.to_integral_value() or decimal_value < 0:
        return CalculatedTier(
            ScoreAvailability.SCORE_UNAVAILABLE,
            None,
            ScoreUnavailableReason.INVALID_MEASUREMENT,
        )
    integer_value = int(decimal_value)
    if integer_value in (0, 1):
        return CalculatedTier(ScoreAvailability.AVAILABLE, 100, None)
    if integer_value == 2:
        return CalculatedTier(ScoreAvailability.AVAILABLE, 90, None)
    if integer_value == 3:
        return CalculatedTier(ScoreAvailability.AVAILABLE, 80, None)
    if integer_value == 4:
        return CalculatedTier(ScoreAvailability.AVAILABLE, 70, None)
    return CalculatedTier(
        ScoreAvailability.SCORE_UNAVAILABLE,
        None,
        ScoreUnavailableReason.OUTSIDE_APPROVED_TIER,
    )


def calculate_base_tier(value: object) -> CalculatedTier:
    return interpret_base_tier_rule(APPROVED_RULE, value)


def build_base_tier_result(
    *,
    tenant_id: UUID,
    owner_user_id: UUID,
    permission_scope_id: UUID,
    classification: str,
    query_kind: str,
    title: str,
    measurements: list[BaseTierMeasurementV1],
    source: SourceLocatorV1 | None = None,
    rule_id: str = BASE_RULE_ID,
    rule_version: str = RULE_VERSION,
    rule_hash: str | None = None,
    rule_dsl: BaseTierRuleDslV1 = APPROVED_RULE,
    rule_source_cell: str = BASE_RULE_SOURCE_CELL,
    rule_source_text: str = BASE_RULE_TEXT,
    reference_calculator: Callable[[object], CalculatedTier] | None = None,
    generated_at: datetime | None = None,
) -> BaseTierResultV1:
    if not measurements:
        raise ValueError("at least one measurement is required")
    bound_source = source or approved_source_locator()
    expected_rule_hash = rule_definition_hash(
        dsl=rule_dsl,
        source=bound_source,
        source_cell=rule_source_cell,
        source_text=rule_source_text,
        version=rule_version,
    )
    if rule_hash is not None and rule_hash != expected_rule_hash:
        raise ValueError("published rule hash does not match its approved definition")
    resolved_rule_hash = rule_hash or expected_rule_hash
    independent = reference_calculator or calculate_base_tier_reference
    evidence: list[BaseTierEvidenceV1] = []
    items: list[BaseTierScoreItemV1] = []
    for measurement in measurements:
        first = interpret_base_tier_rule(rule_dsl, measurement.maximum_dropped_frames)
        second = independent(measurement.maximum_dropped_frames)
        if first != second:
            raise RuntimeError("independent base-tier calculations disagree")
        evidence_id = f"evidence-{measurement.measurement_id}"
        evidence.append(
            BaseTierEvidenceV1(
                evidence_id=evidence_id,
                source_id=bound_source.source_id,
                rule_id=rule_id,
                measurement_id=measurement.measurement_id,
                locator=(
                    f"{bound_source.sheet_name}!{measurement.source_cell}; {rule_source_cell}"
                ),
            )
        )
        items.append(
            BaseTierScoreItemV1(
                subject=measurement.subject,
                run_label=measurement.run_label,
                measurement_id=measurement.measurement_id,
                evidence_id=evidence_id,
                maximum_dropped_frames=measurement.maximum_dropped_frames,
                availability=first.availability,
                base_tier_score=first.score,
                unavailable_reason=first.reason,
            )
        )
    calculation_payload = {
        "source": bound_source.model_dump(mode="json", by_alias=True),
        "rule": {
            "ruleId": rule_id,
            "ruleHash": resolved_rule_hash,
            "ruleVersion": rule_version,
            "sourceCell": rule_source_cell,
        },
        "measurements": [m.model_dump(mode="json", by_alias=True) for m in measurements],
        "result": {
            "queryKind": query_kind,
            "title": title,
            "items": [item.model_dump(mode="json", by_alias=True) for item in items],
            "evidence": [item.model_dump(mode="json", by_alias=True) for item in evidence],
            "limitation": BASE_TIER_LIMITATION,
        },
    }
    calculation_hash = canonical_sha256(calculation_payload)
    deterministic_key = canonical_sha256(
        {
            "tenantId": str(tenant_id),
            "ownerUserId": str(owner_user_id),
            "permissionScopeId": str(permission_scope_id),
            "classification": classification,
            "queryKind": query_kind,
            "title": title,
            "calculationHash": calculation_hash,
        }
    )
    return BaseTierResultV1(
        result_id=str(uuid5(SCORING_NAMESPACE, deterministic_key)),
        tenant_id=str(tenant_id),
        owner_user_id=str(owner_user_id),
        permission_scope_id=str(permission_scope_id),
        classification=classification,
        query_kind=query_kind,
        title=title,
        items=items,
        source=bound_source,
        rule_id=rule_id,
        rule_version=rule_version,
        rule_hash=resolved_rule_hash,
        calculation_hash=calculation_hash,
        evidence=evidence,
        limitation=BASE_TIER_LIMITATION,
        generated_at=generated_at or datetime.now(UTC),
    )


def result_content_fingerprint(result: BaseTierResultV1) -> str:
    """Fingerprint every authoritative result field except its audit timestamp."""

    payload = result.model_dump(mode="json", by_alias=True)
    payload.pop("generatedAt", None)
    return canonical_sha256(payload)


def scoring_result_title(query_kind: str, subjects: tuple[str, ...]) -> str:
    scope = "、".join(subjects) if subjects else "已批准机型"
    suffix = {
        "score": "基础档位",
        "comparison": "基础档位对比",
        "explanation": "基础档位计算说明",
        "quality": "评分数据质量",
    }[query_kind]
    return f"{scope} · {suffix}"

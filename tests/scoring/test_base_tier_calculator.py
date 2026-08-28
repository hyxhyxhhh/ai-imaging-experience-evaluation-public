from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from contracts.scoring_slice import (
    BaseTierMeasurementV1,
    BaseTierResultV1,
    BaseTierRuleDslV1,
    ScoreUnavailableReason,
    SourceLocatorV1,
)
from imaging_domain.scoring_slice import (
    APPROVED_RULE,
    BASE_RULE_SOURCE_CELL,
    BASE_RULE_TEXT,
    RULE_VERSION,
    CalculatedTier,
    approved_rule_hash,
    approved_source_locator,
    build_base_tier_result,
    calculate_base_tier,
    calculate_base_tier_reference,
    rule_definition_hash,
)


@pytest.mark.parametrize(("value", "score"), [(0, 100), (1, 100), (2, 90), (3, 80), (4, 70)])
def test_approved_boundaries(value: int, score: int) -> None:
    assert calculate_base_tier(value).score == score


@pytest.mark.parametrize("value", [None, -1, Decimal("1.5"), "3", True, 5, 12, 37])
def test_unapproved_or_invalid_values_fail_closed(value: object) -> None:
    assert calculate_base_tier(value).score is None


def test_outside_approved_tier_is_distinct_from_invalid() -> None:
    assert calculate_base_tier(12).reason is ScoreUnavailableReason.OUTSIDE_APPROVED_TIER
    assert calculate_base_tier(-1).reason is ScoreUnavailableReason.INVALID_MEASUREMENT


def test_result_is_deterministic_and_never_final_score() -> None:
    measurement = BaseTierMeasurementV1(
        measurement_id="measurement-cn5c-run-1",
        subject="CN5C",
        run_label="第 1 轮",
        maximum_dropped_frames=1,
        source_cell="X23",
        source_text_hash="0" * 64,
    )
    def build_result() -> BaseTierResultV1:
        return build_base_tier_result(
            tenant_id=UUID("11111111-1111-4111-8111-111111111111"),
            owner_user_id=UUID("22222222-2222-4222-8222-222222222222"),
            permission_scope_id=UUID("33333333-3333-4333-8333-333333333333"),
            classification="S1",
            query_kind="score",
            title="CN5C 基础档位",
            measurements=[measurement],
            generated_at=datetime(2026, 8, 6, tzinfo=UTC),
        )

    first = build_result()
    second = build_result()
    assert first.result_id == second.result_id
    assert first.calculation_hash == second.calculation_hash
    assert first.items[0].base_tier_score == 100
    assert first.score_semantics == "base_tier_only"
    assert "最终" not in first.title
    assert len(approved_rule_hash()) == 64


def test_dsl_encodes_the_complete_zero_through_four_domain() -> None:
    assert {
        band.maximum_dropped_frames: band.base_tier_score for band in APPROVED_RULE.bands
    } == {0: 100, 1: 100, 2: 90, 3: 80, 4: 70}
    dumped = APPROVED_RULE.model_dump(mode="json", by_alias=True)
    assert {item["maximumDroppedFrames"] for item in dumped["bands"]} == {0, 1, 2, 3, 4}
    drifted_bands = [dict(item) for item in dumped["bands"]]
    drifted_bands[-1] = {**drifted_bands[-1], "baseTierScore": 80}
    with pytest.raises(ValueError, match="approved AG23"):
        BaseTierRuleDslV1.model_validate({**dumped, "bands": drifted_bands})


def test_rule_hash_binds_dsl_source_wording_cell_and_version() -> None:
    source = approved_source_locator()
    baseline = approved_rule_hash()
    drifted_source = SourceLocatorV1.model_validate(
        {**source.model_dump(mode="json", by_alias=True), "sha256": "A" * 64}
    )
    variants = (
        rule_definition_hash(
            dsl=APPROVED_RULE,
            source=drifted_source,
            source_cell=BASE_RULE_SOURCE_CELL,
            source_text=BASE_RULE_TEXT,
            version=RULE_VERSION,
        ),
        rule_definition_hash(
            dsl=APPROVED_RULE,
            source=source,
            source_cell="AH23",
            source_text=BASE_RULE_TEXT,
            version=RULE_VERSION,
        ),
        rule_definition_hash(
            dsl=APPROVED_RULE,
            source=source,
            source_cell=BASE_RULE_SOURCE_CELL,
            source_text=f"{BASE_RULE_TEXT} drift",
            version=RULE_VERSION,
        ),
        rule_definition_hash(
            dsl=APPROVED_RULE,
            source=source,
            source_cell=BASE_RULE_SOURCE_CELL,
            source_text=BASE_RULE_TEXT,
            version="AG23.v2",
        ),
    )
    assert all(value != baseline for value in variants)


def test_independent_calculation_disagreement_fails_closed() -> None:
    measurement = BaseTierMeasurementV1(
        measurement_id="measurement-cn5c-run-1",
        subject="CN5C",
        run_label="第 1 轮",
        maximum_dropped_frames=1,
        source_cell="X23",
        source_text_hash="0" * 64,
    )

    def broken_reference(_: object) -> CalculatedTier:
        return CalculatedTier(calculate_base_tier(1).availability, 99, None)

    with pytest.raises(RuntimeError, match="calculations disagree"):
        build_base_tier_result(
            tenant_id=UUID("11111111-1111-4111-8111-111111111111"),
            owner_user_id=UUID("22222222-2222-4222-8222-222222222222"),
            permission_scope_id=UUID("33333333-3333-4333-8333-333333333333"),
            classification="S1",
            query_kind="score",
            title="CN5C 基础档位",
            measurements=[measurement],
            reference_calculator=broken_reference,
        )


def test_reference_calculation_does_not_share_dsl_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_normalizer(_: object) -> tuple[None, None]:
        raise AssertionError("reference calculation reused DSL normalization")

    monkeypatch.setattr(
        "imaging_domain.scoring_slice._normalized_integer",
        broken_normalizer,
    )

    result = calculate_base_tier_reference(2)

    assert result.score == 90


@pytest.mark.parametrize(
    "attack",
    ["swap", "source", "rule", "locator", "cross_locator", "identity", "extra"],
)
def test_result_evidence_requires_exact_one_to_one_bindings(attack: str) -> None:
    measurements = [
        BaseTierMeasurementV1(
            measurement_id=f"measurement-cn5c-run-{run}",
            subject="CN5C",
            run_label=f"第 {run} 轮",
            maximum_dropped_frames=1,
            source_cell=cell,
            source_text_hash="0" * 64,
        )
        for run, cell in ((1, "X23"), (2, "Y23"))
    ]
    result = build_base_tier_result(
        tenant_id=UUID("11111111-1111-4111-8111-111111111111"),
        owner_user_id=UUID("22222222-2222-4222-8222-222222222222"),
        permission_scope_id=UUID("33333333-3333-4333-8333-333333333333"),
        classification="S1",
        query_kind="score",
        title="CN5C 基础档位",
        measurements=measurements,
        generated_at=datetime(2026, 8, 6, tzinfo=UTC),
    ).model_dump(mode="json", by_alias=True)
    evidence = result["evidence"]
    if attack == "swap":
        evidence[0]["measurementId"], evidence[1]["measurementId"] = (
            evidence[1]["measurementId"],
            evidence[0]["measurementId"],
        )
    elif attack == "source":
        evidence[0]["sourceId"] = "forged-source"
    elif attack == "rule":
        evidence[0]["ruleId"] = "forged-rule"
    elif attack == "locator":
        evidence[0]["locator"] = "forged-sheet!X23; AG23"
    elif attack == "cross_locator":
        evidence[0]["locator"] = evidence[1]["locator"]
    elif attack == "identity":
        result["items"][0]["runLabel"] = result["items"][1]["runLabel"]
    else:
        evidence.append({**evidence[0], "evidenceId": "extra-evidence"})
    with pytest.raises(ValueError):
        BaseTierResultV1.model_validate(result)

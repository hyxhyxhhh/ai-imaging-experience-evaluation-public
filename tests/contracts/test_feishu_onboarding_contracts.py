"""Offline contract tests for TASK-011A controlled identity discovery."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from pydantic import ValidationError

from imaging_domain.feishu_onboarding import (
    DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE,
    FeishuChallengeKind,
    FeishuDiscoveryCandidate,
    FeishuDiscoveryObservation,
    FeishuOnboardingError,
    FeishuOnboardingEvidence,
    FeishuOnboardingMode,
    FeishuOnboardingOutcome,
    FeishuOnboardingRejectionReason,
    FeishuOnboardingState,
    FeishuOnboardingStatusCode,
    FeishuOnboardingTransition,
    capture_onboarding_candidate,
    capture_onboarding_observation,
    expire_onboarding_session,
    finalize_onboarding_session,
    onboarding_evidence,
    prepare_onboarding_session,
)

NOW = datetime(2026, 8, 12, 8, 0, tzinfo=UTC)
APP_ID = "cli_synthetic_app"
BOT_OPEN_ID = "ou_synthetic_bot"
USER_OPEN_ID = "ou_synthetic_user"
TENANT_KEY = "tenant_synthetic"


def _prepared() -> FeishuOnboardingTransition:
    return prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id=APP_ID,
        expected_bot_open_id=BOT_OPEN_ID,
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )


def _observation(
    kind: FeishuChallengeKind,
    *,
    event_hash: str | None = None,
    message_hash: str | None = None,
    app_id: str = APP_ID,
    header_tenant: str = TENANT_KEY,
    sender_tenant: str = TENANT_KEY,
    sender_open_id: str = USER_OPEN_ID,
    challenge_text: str | None = None,
    bot_mentions: tuple[str, ...] | None = None,
    observed_at: datetime = NOW + timedelta(seconds=5),
) -> FeishuDiscoveryObservation:
    direct = kind is FeishuChallengeKind.DIRECT
    return FeishuDiscoveryObservation(
        kind=kind,
        event_id_sha256=event_hash or ("2" if direct else "3") * 64,
        message_id_sha256=message_hash or ("4" if direct else "5") * 64,
        app_id=app_id,
        header_tenant_key=header_tenant,
        sender_tenant_key=sender_tenant,
        sender_open_id=sender_open_id,
        chat_type="p2p" if direct else "group",
        group_chat_id=None if direct else "oc_synthetic_group",
        bot_mention_open_ids=() if direct else (bot_mentions or (BOT_OPEN_ID,)),
        challenge_text=challenge_text
        or (
            f"TASK011A-DISCOVERY-DIRECT:{'a' * 32}"
            if direct
            else f"TASK011A-DISCOVERY-GROUP:{'b' * 32}"
        ),
        observed_at=observed_at,
    )


def _candidate(
    kind: FeishuChallengeKind = FeishuChallengeKind.DIRECT,
    **updates: object,
) -> FeishuDiscoveryCandidate:
    direct = kind is FeishuChallengeKind.DIRECT
    candidate = FeishuDiscoveryCandidate(
        kind=kind,
        event_id_sha256=("2" if direct else "3") * 64,
        message_id_sha256=("4" if direct else "5") * 64,
        app_id=APP_ID,
        header_tenant_key=TENANT_KEY,
        sender_tenant_key=TENANT_KEY,
        sender_open_id=USER_OPEN_ID,
        sender_type="user",
        chat_type="p2p" if direct else "group",
        header_created_at=NOW + timedelta(seconds=5),
        message_created_at=NOW + timedelta(seconds=5),
        group_chat_id=None if direct else "oc_synthetic_group",
        bot_mention_open_ids=() if direct else (BOT_OPEN_ID,),
        mention_tenant_keys=() if direct else (TENANT_KEY,),
        challenge_text=(
            f"TASK011A-DISCOVERY-DIRECT:{'a' * 32}"
            if direct
            else f"TASK011A-DISCOVERY-GROUP:{'b' * 32}"
        ),
    )
    return replace(candidate, **cast(dict[str, Any], updates))


def test_prepare_freezes_distinct_short_lived_challenges_and_redacted_evidence() -> None:
    transition = _prepared()
    session = transition.session
    assert transition.status_code is FeishuOnboardingStatusCode.DISCOVERY_READY
    assert session.state is FeishuOnboardingState.PREPARED
    assert session.direct_challenge != session.group_challenge
    assert session.expires_at - session.issued_at == timedelta(seconds=300)

    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    payload = evidence.model_dump_json()
    for forbidden in (
        APP_ID,
        BOT_OPEN_ID,
        "a" * 32,
        "b" * 32,
        TENANT_KEY,
    ):
        assert forbidden not in payload
    assert evidence.hashes.session_sha256 == session.session_sha256
    assert evidence.rejection_reason is None


@pytest.mark.parametrize(
    ("reason", "kind", "updates"),
    [
        (
            FeishuOnboardingRejectionReason.SENDER_TYPE,
            FeishuChallengeKind.DIRECT,
            {"sender_type": "bot"},
        ),
        (
            FeishuOnboardingRejectionReason.HEADER_SENDER_TENANT_MISMATCH,
            FeishuChallengeKind.DIRECT,
            {"sender_tenant_key": "tenant_synthetic_other"},
        ),
        (
            FeishuOnboardingRejectionReason.HEADER_TIMESTAMP_BEFORE_ISSUED,
            FeishuChallengeKind.DIRECT,
            {
                "header_created_at": NOW
                - DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE
                - timedelta(microseconds=1)
            },
        ),
        (
            FeishuOnboardingRejectionReason.MESSAGE_TIMESTAMP_BEFORE_ISSUED,
            FeishuChallengeKind.DIRECT,
            {
                "message_created_at": NOW
                - DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE
                - timedelta(microseconds=1)
            },
        ),
        (
            FeishuOnboardingRejectionReason.HEADER_TIMESTAMP_AFTER_CALLBACK_NOW,
            FeishuChallengeKind.DIRECT,
            {"header_created_at": NOW + timedelta(seconds=11, microseconds=1)},
        ),
        (
            FeishuOnboardingRejectionReason.MESSAGE_TIMESTAMP_AFTER_CALLBACK_NOW,
            FeishuChallengeKind.DIRECT,
            {"message_created_at": NOW + timedelta(seconds=11, microseconds=1)},
        ),
        (
            FeishuOnboardingRejectionReason.MENTION_TENANT_MISMATCH,
            FeishuChallengeKind.DIRECT,
            {
                "bot_mention_open_ids": (BOT_OPEN_ID,),
                "mention_tenant_keys": ("tenant_synthetic_other",),
            },
        ),
        (
            FeishuOnboardingRejectionReason.APP_MISMATCH,
            FeishuChallengeKind.DIRECT,
            {"app_id": "cli_synthetic_other"},
        ),
        (
            FeishuOnboardingRejectionReason.DIRECT_CHAT_TYPE,
            FeishuChallengeKind.DIRECT,
            {"chat_type": "group"},
        ),
        (
            FeishuOnboardingRejectionReason.DIRECT_GROUP_CHAT_ID_PRESENT,
            FeishuChallengeKind.DIRECT,
            {"group_chat_id": "oc_synthetic_group"},
        ),
        (
            FeishuOnboardingRejectionReason.DIRECT_UNEXPECTED_MENTIONS,
            FeishuChallengeKind.DIRECT,
            {
                "bot_mention_open_ids": (BOT_OPEN_ID,),
                "mention_tenant_keys": (TENANT_KEY,),
            },
        ),
        (
            FeishuOnboardingRejectionReason.GROUP_CHAT_TYPE,
            FeishuChallengeKind.GROUP,
            {"chat_type": "p2p"},
        ),
        (
            FeishuOnboardingRejectionReason.GROUP_CHAT_ID_MISSING,
            FeishuChallengeKind.GROUP,
            {"group_chat_id": None},
        ),
        (
            FeishuOnboardingRejectionReason.GROUP_BOT_MENTION_SET_MISMATCH,
            FeishuChallengeKind.GROUP,
            {"bot_mention_open_ids": ("ou_synthetic_other_bot",)},
        ),
        (
            FeishuOnboardingRejectionReason.CHALLENGE_MISMATCH,
            FeishuChallengeKind.DIRECT,
            {"challenge_text": "synthetic mismatch"},
        ),
        (
            FeishuOnboardingRejectionReason.UNKNOWN_OR_NORMALIZATION,
            FeishuChallengeKind.DIRECT,
            {"event_id_sha256": "invalid"},
        ),
    ],
)
def test_matched_candidate_reason_matrix_is_deterministic_and_redacted(
    reason: FeishuOnboardingRejectionReason,
    kind: FeishuChallengeKind,
    updates: dict[str, object],
) -> None:
    transition = capture_onboarding_candidate(
        _prepared().session,
        _candidate(kind, **updates),
        now=NOW + timedelta(seconds=6),
    )
    assert transition.status_code is FeishuOnboardingStatusCode.DISCOVERY_CONFLICT
    assert transition.rejection_reason is reason
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_CAPTURE,
    )
    assert evidence.rejection_reason is reason
    payload = evidence.model_dump_json()
    assert reason.value in payload
    for forbidden in (
        APP_ID,
        BOT_OPEN_ID,
        USER_OPEN_ID,
        TENANT_KEY,
        "synthetic mismatch",
    ):
        assert forbidden not in payload


@pytest.mark.parametrize(
    ("field_name", "before_reason", "after_reason"),
    [
        (
            "header_created_at",
            FeishuOnboardingRejectionReason.HEADER_TIMESTAMP_BEFORE_ISSUED,
            FeishuOnboardingRejectionReason.HEADER_TIMESTAMP_AFTER_CALLBACK_NOW,
        ),
        (
            "message_created_at",
            FeishuOnboardingRejectionReason.MESSAGE_TIMESTAMP_BEFORE_ISSUED,
            FeishuOnboardingRejectionReason.MESSAGE_TIMESTAMP_AFTER_CALLBACK_NOW,
        ),
    ],
)
@pytest.mark.parametrize(
    ("timestamp", "reason_side"),
    [
        (
            NOW
            - DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE
            - timedelta(microseconds=1),
            "before",
        ),
        (NOW - DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE, None),
        (
            NOW
            - DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE
            + timedelta(microseconds=1),
            None,
        ),
        (NOW + timedelta(seconds=10, microseconds=999999), None),
        (NOW + timedelta(seconds=11), None),
        (NOW + timedelta(seconds=11, microseconds=1), "after"),
    ],
)
def test_event_timestamp_clock_skew_boundaries_are_inclusive_and_fixed(
    field_name: str,
    before_reason: FeishuOnboardingRejectionReason,
    after_reason: FeishuOnboardingRejectionReason,
    timestamp: datetime,
    reason_side: str | None,
) -> None:
    assert timedelta(seconds=5) == DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE
    transition = capture_onboarding_candidate(
        _prepared().session,
        replace(_candidate(), **cast(dict[str, Any], {field_name: timestamp})),
        now=NOW + timedelta(seconds=6),
    )
    expected_reason = {
        "before": before_reason,
        "after": after_reason,
        None: None,
    }[reason_side]
    if expected_reason is None:
        assert transition.status_code is FeishuOnboardingStatusCode.DISCOVERY_PARTIAL
        assert transition.rejection_reason is None
    else:
        assert transition.status_code is FeishuOnboardingStatusCode.DISCOVERY_CONFLICT
        assert transition.rejection_reason is expected_reason


@pytest.mark.parametrize(
    ("callback_now", "expected_status"),
    [
        (
            NOW - timedelta(microseconds=1),
            FeishuOnboardingStatusCode.DISCOVERY_EXPIRED,
        ),
        (NOW, FeishuOnboardingStatusCode.DISCOVERY_PARTIAL),
        (NOW + timedelta(seconds=300), FeishuOnboardingStatusCode.DISCOVERY_PARTIAL),
        (
            NOW + timedelta(seconds=300, microseconds=1),
            FeishuOnboardingStatusCode.DISCOVERY_EXPIRED,
        ),
    ],
)
def test_event_skew_tolerance_does_not_extend_local_session_window(
    callback_now: datetime,
    expected_status: FeishuOnboardingStatusCode,
) -> None:
    transition = capture_onboarding_candidate(
        _prepared().session,
        _candidate(),
        now=callback_now,
    )
    assert transition.status_code is expected_status


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        (
            {
                "header_tenant_key": "tenant_synthetic_other",
                "sender_tenant_key": "tenant_synthetic_other",
                "mention_tenant_keys": ("tenant_synthetic_other",),
            },
            FeishuOnboardingRejectionReason.CROSS_MESSAGE_TENANT_CONFLICT,
        ),
        (
            {"sender_open_id": "ou_synthetic_other_user"},
            FeishuOnboardingRejectionReason.CROSS_MESSAGE_SENDER_CONFLICT,
        ),
        (
            {"event_id_sha256": "2" * 64},
            FeishuOnboardingRejectionReason.CROSS_MESSAGE_FINGERPRINT_CONFLICT,
        ),
    ],
)
def test_second_message_cross_candidate_conflict_reason_is_exact(
    updates: dict[str, object],
    reason: FeishuOnboardingRejectionReason,
) -> None:
    partial = capture_onboarding_candidate(
        _prepared().session,
        _candidate(),
        now=NOW + timedelta(seconds=6),
    )
    conflict = capture_onboarding_candidate(
        partial.session,
        _candidate(FeishuChallengeKind.GROUP, **updates),
        now=NOW + timedelta(seconds=7),
    )
    assert conflict.rejection_reason is reason


def test_existing_kind_exact_replay_and_different_observation_reason() -> None:
    partial = capture_onboarding_candidate(
        _prepared().session,
        _candidate(),
        now=NOW + timedelta(seconds=6),
    )
    replay = capture_onboarding_candidate(
        partial.session,
        _candidate(),
        now=NOW + timedelta(seconds=7),
    )
    conflict = capture_onboarding_candidate(
        replay.session,
        _candidate(event_id_sha256="6" * 64),
        now=NOW + timedelta(seconds=8),
    )
    assert replay.rejection_reason is None
    assert conflict.rejection_reason is (
        FeishuOnboardingRejectionReason.EXISTING_KIND_DIFFERENT_OBSERVATION
    )


def test_optional_rejection_reason_is_backward_compatible_but_conflict_only() -> None:
    transition = capture_onboarding_candidate(
        _prepared().session,
        _candidate(app_id="cli_synthetic_other"),
        now=NOW + timedelta(seconds=6),
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_CAPTURE,
    )
    legacy = evidence.model_dump(exclude={"rejection_reason"})
    assert FeishuOnboardingEvidence.model_validate(legacy).rejection_reason is None
    with pytest.raises(ValidationError, match="EVIDENCE_INVALID"):
        FeishuOnboardingEvidence(
            **{
                **onboarding_evidence(
                    _prepared(),
                    mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
                ).model_dump(),
                "rejection_reason": FeishuOnboardingRejectionReason.APP_MISMATCH,
            }
        )


@pytest.mark.parametrize(
    ("group_nonce", "ttl_seconds"),
    [("a" * 32, 300), ("b" * 32, 29), ("b" * 32, 901)],
)
def test_prepare_rejects_reused_nonce_and_out_of_bounds_ttl(
    group_nonce: str, ttl_seconds: int
) -> None:
    with pytest.raises(FeishuOnboardingError, match="DISCOVERY_PREPARE_INVALID") as caught:
        prepare_onboarding_session(
            session_id="1" * 32,
            expected_app_id=APP_ID,
            expected_bot_open_id=BOT_OPEN_ID,
            direct_nonce="a" * 32,
            group_nonce=group_nonce,
            issued_at=NOW,
            ttl_seconds=ttl_seconds,
        )
    assert group_nonce not in str(caught.value)


def test_direct_and_group_capture_require_same_sender_tenant_and_explicit_bot_mention() -> None:
    prepared = _prepared()
    direct = capture_onboarding_observation(
        prepared.session,
        _observation(FeishuChallengeKind.DIRECT),
        now=NOW + timedelta(seconds=6),
    )
    assert direct.status_code is FeishuOnboardingStatusCode.DISCOVERY_PARTIAL
    assert direct.session.state is FeishuOnboardingState.CAPTURING
    assert direct.rejection_reason is None

    captured = capture_onboarding_observation(
        direct.session,
        _observation(FeishuChallengeKind.GROUP),
        now=NOW + timedelta(seconds=7),
    )
    assert captured.status_code is FeishuOnboardingStatusCode.DISCOVERY_CAPTURED
    assert captured.session.state is FeishuOnboardingState.CAPTURED
    assert captured.session.candidate_sha256 is not None
    assert captured.rejection_reason is None


def test_exact_retry_is_idempotent_but_different_message_for_same_challenge_conflicts() -> None:
    prepared = _prepared()
    observation = _observation(FeishuChallengeKind.DIRECT)
    partial = capture_onboarding_observation(
        prepared.session,
        observation,
        now=NOW + timedelta(seconds=6),
    )
    replay = capture_onboarding_observation(
        partial.session,
        observation,
        now=NOW + timedelta(seconds=7),
    )
    assert replay.status_code is FeishuOnboardingStatusCode.DISCOVERY_REPLAYED
    assert replay.session.replay_count == 1
    assert replay.rejection_reason is None

    conflict = capture_onboarding_observation(
        replay.session,
        _observation(FeishuChallengeKind.DIRECT, event_hash="6" * 64),
        now=NOW + timedelta(seconds=8),
    )
    assert conflict.status_code is FeishuOnboardingStatusCode.DISCOVERY_CONFLICT
    assert conflict.session.state is FeishuOnboardingState.CONFLICT
    assert conflict.session.conflict_count == 1


@pytest.mark.parametrize(
    "observation",
    [
        _observation(FeishuChallengeKind.DIRECT, app_id="cli_synthetic_different_app"),
        _observation(FeishuChallengeKind.DIRECT, sender_tenant="other_tenant"),
        _observation(FeishuChallengeKind.DIRECT, challenge_text="wrong"),
        _observation(FeishuChallengeKind.GROUP, bot_mentions=("ou_synthetic_other_bot",)),
        _observation(
            FeishuChallengeKind.GROUP,
            bot_mentions=(BOT_OPEN_ID, "ou_synthetic_other_bot"),
        ),
    ],
)
def test_wrong_app_tenant_challenge_or_group_mention_fails_closed(
    observation: FeishuDiscoveryObservation,
) -> None:
    result = capture_onboarding_observation(
        _prepared().session,
        observation,
        now=NOW + timedelta(seconds=6),
    )
    assert result.status_code is FeishuOnboardingStatusCode.DISCOVERY_CONFLICT
    assert result.session.state is FeishuOnboardingState.CONFLICT


def test_second_challenge_from_another_sender_or_reusing_transport_identity_conflicts() -> None:
    partial = capture_onboarding_observation(
        _prepared().session,
        _observation(FeishuChallengeKind.DIRECT),
        now=NOW + timedelta(seconds=6),
    )
    for group in (
        _observation(
            FeishuChallengeKind.GROUP,
            sender_open_id="ou_synthetic_other_user",
        ),
        _observation(FeishuChallengeKind.GROUP, event_hash="2" * 64),
        _observation(FeishuChallengeKind.GROUP, message_hash="4" * 64),
    ):
        result = capture_onboarding_observation(
            partial.session,
            group,
            now=NOW + timedelta(seconds=7),
        )
        assert result.status_code is FeishuOnboardingStatusCode.DISCOVERY_CONFLICT


def test_expired_session_is_terminal_and_cannot_finalize() -> None:
    result = capture_onboarding_observation(
        _prepared().session,
        _observation(
            FeishuChallengeKind.DIRECT,
            observed_at=NOW + timedelta(seconds=301),
        ),
        now=NOW + timedelta(seconds=301),
    )
    assert result.status_code is FeishuOnboardingStatusCode.DISCOVERY_EXPIRED
    assert result.session.state is FeishuOnboardingState.EXPIRED
    finalized = finalize_onboarding_session(
        result.session,
        profile_sha256="f" * 64,
        now=NOW + timedelta(seconds=302),
    )
    assert finalized.status_code is FeishuOnboardingStatusCode.DISCOVERY_EXPIRED

    future_observation = capture_onboarding_observation(
        _prepared().session,
        _observation(
            FeishuChallengeKind.DIRECT,
            observed_at=NOW + timedelta(seconds=14, microseconds=1),
        ),
        now=NOW + timedelta(seconds=9),
    )
    assert future_observation.status_code is FeishuOnboardingStatusCode.DISCOVERY_CONFLICT
    assert future_observation.rejection_reason is (
        FeishuOnboardingRejectionReason.HEADER_TIMESTAMP_AFTER_CALLBACK_NOW
    )


def test_clock_expiry_is_deterministic_without_manufacturing_an_observation() -> None:
    before = expire_onboarding_session(
        _prepared().session,
        now=NOW + timedelta(seconds=299),
    )
    expired = expire_onboarding_session(
        _prepared().session,
        now=NOW + timedelta(seconds=300),
    )
    assert before.status_code is FeishuOnboardingStatusCode.STATE_INVALID
    assert before.session.state is FeishuOnboardingState.PREPARED
    assert expired.status_code is FeishuOnboardingStatusCode.DISCOVERY_EXPIRED
    assert expired.session.state is FeishuOnboardingState.EXPIRED

    partial = capture_onboarding_observation(
        _prepared().session,
        _observation(FeishuChallengeKind.DIRECT),
        now=NOW + timedelta(seconds=6),
    )
    captured = capture_onboarding_observation(
        partial.session,
        _observation(FeishuChallengeKind.GROUP),
        now=NOW + timedelta(seconds=7),
    )
    protected = expire_onboarding_session(
        captured.session,
        now=NOW + timedelta(seconds=301),
    )
    assert protected.status_code is FeishuOnboardingStatusCode.STATE_INVALID
    assert protected.session.state is FeishuOnboardingState.CAPTURED


def test_finalize_requires_captured_state_and_is_exact_idempotent() -> None:
    prepared = _prepared()
    invalid = finalize_onboarding_session(
        prepared.session,
        profile_sha256="f" * 64,
        now=NOW + timedelta(seconds=1),
    )
    assert invalid.status_code is FeishuOnboardingStatusCode.STATE_INVALID

    direct = capture_onboarding_observation(
        prepared.session,
        _observation(FeishuChallengeKind.DIRECT),
        now=NOW + timedelta(seconds=6),
    )
    captured = capture_onboarding_observation(
        direct.session,
        _observation(FeishuChallengeKind.GROUP),
        now=NOW + timedelta(seconds=7),
    )
    finalized = finalize_onboarding_session(
        captured.session,
        profile_sha256="f" * 64,
        now=NOW + timedelta(seconds=8),
    )
    replay = finalize_onboarding_session(
        finalized.session,
        profile_sha256="f" * 64,
        now=NOW + timedelta(seconds=9),
    )
    mismatch = finalize_onboarding_session(
        finalized.session,
        profile_sha256="e" * 64,
        now=NOW + timedelta(seconds=9),
    )
    assert finalized.session.state is FeishuOnboardingState.FINALIZED
    assert finalized.rejection_reason is None
    assert replay.status_code is FeishuOnboardingStatusCode.FINALIZE_REPLAYED
    assert replay.rejection_reason is None
    assert mismatch.status_code is FeishuOnboardingStatusCode.STATE_INVALID


def test_private_models_redact_identifiers_and_challenge_plaintext_from_repr() -> None:
    session = _prepared().session
    observation = _observation(FeishuChallengeKind.GROUP)
    rendered = repr(session) + repr(observation)
    for forbidden in (APP_ID, BOT_OPEN_ID, USER_OPEN_ID, TENANT_KEY, "a" * 32, "b" * 32):
        assert forbidden not in rendered


def test_persisted_session_and_public_evidence_revalidate_state_invariants() -> None:
    direct = capture_onboarding_observation(
        _prepared().session,
        _observation(FeishuChallengeKind.DIRECT),
        now=NOW + timedelta(seconds=6),
    )
    captured = capture_onboarding_observation(
        direct.session,
        _observation(FeishuChallengeKind.GROUP),
        now=NOW + timedelta(seconds=7),
    )
    tampered = captured.session.model_dump()
    tampered["group_capture"]["sender_open_id"] = "ou_synthetic_different_user"
    with pytest.raises(ValidationError, match="CAPTURE_INVALID"):
        type(captured.session).model_validate(tampered)

    valid_evidence = onboarding_evidence(
        captured,
        mode=FeishuOnboardingMode.DISCOVERY_CAPTURE,
    )
    with pytest.raises(ValidationError, match="EVIDENCE_INVALID"):
        FeishuOnboardingEvidence(
            **{
                **valid_evidence.model_dump(),
                "outcome": FeishuOnboardingOutcome.FAILED,
            }
        )

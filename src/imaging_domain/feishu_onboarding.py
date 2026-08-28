"""Credential-free state machine for controlled Feishu identity discovery."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_APP_ID_PATTERN = r"^cli_[A-Za-z0-9_-]{3,120}$"
_OPEN_ID_PATTERN = r"^ou_[A-Za-z0-9_-]{3,120}$"
_CHAT_ID_PATTERN = r"^oc_[A-Za-z0-9_-]{3,120}$"
_TENANT_KEY_PATTERN = r"^[A-Za-z0-9_-]{3,128}$"
_SHA256_PATTERN = r"^[0-9a-f]{64}$"
_NONCE_PATTERN = r"^[0-9a-f]{32,64}$"
_SESSION_ID_PATTERN = r"^[0-9a-f]{32,64}$"
MIN_CHALLENGE_TTL_SECONDS = 30
MAX_CHALLENGE_TTL_SECONDS = 900
DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE = timedelta(seconds=5)


class FeishuOnboardingMode(StrEnum):
    DISCOVERY_PREPARE = "discovery-prepare"
    DISCOVERY_CAPTURE = "discovery-capture"
    ONBOARDING_FINALIZE = "onboarding-finalize"


class FeishuOnboardingState(StrEnum):
    PREPARED = "prepared"
    CAPTURING = "capturing"
    CAPTURED = "captured"
    FINALIZED = "finalized"
    EXPIRED = "expired"
    CONFLICT = "conflict"


class FeishuChallengeKind(StrEnum):
    DIRECT = "direct"
    GROUP = "group"


class FeishuOnboardingOutcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"


class FeishuOnboardingStatusCode(StrEnum):
    DISCOVERY_READY = "FEISHU_DISCOVERY_READY"
    DISCOVERY_PARTIAL = "FEISHU_DISCOVERY_PARTIAL"
    DISCOVERY_REPLAYED = "FEISHU_DISCOVERY_REPLAYED"
    DISCOVERY_CAPTURED = "FEISHU_DISCOVERY_CAPTURED"
    DISCOVERY_EXPIRED = "FEISHU_DISCOVERY_EXPIRED"
    DISCOVERY_CONFLICT = "FEISHU_DISCOVERY_CONFLICT"
    FINALIZED = "FEISHU_ONBOARDING_FINALIZED"
    FINALIZE_REPLAYED = "FEISHU_ONBOARDING_FINALIZE_REPLAYED"
    STATE_INVALID = "FEISHU_ONBOARDING_STATE_INVALID"


class FeishuOnboardingRejectionReason(StrEnum):
    """Fixed public reasons for a matched discovery challenge rejection."""

    SENDER_TYPE = "sender_type"
    HEADER_SENDER_TENANT_MISMATCH = "header_sender_tenant_mismatch"
    HEADER_TIMESTAMP_BEFORE_ISSUED = "header_timestamp_before_issued"
    MESSAGE_TIMESTAMP_BEFORE_ISSUED = "message_timestamp_before_issued"
    HEADER_TIMESTAMP_AFTER_CALLBACK_NOW = "header_timestamp_after_callback_now"
    MESSAGE_TIMESTAMP_AFTER_CALLBACK_NOW = "message_timestamp_after_callback_now"
    MENTION_TENANT_MISMATCH = "mention_tenant_mismatch"
    APP_MISMATCH = "app_mismatch"
    DIRECT_CHAT_TYPE = "direct_chat_type"
    DIRECT_GROUP_CHAT_ID_PRESENT = "direct_group_context_present"
    DIRECT_UNEXPECTED_MENTIONS = "direct_unexpected_mentions"
    GROUP_CHAT_TYPE = "group_chat_type"
    GROUP_CHAT_ID_MISSING = "group_chat_context_missing"
    GROUP_BOT_MENTION_SET_MISMATCH = "group_bot_mention_set_mismatch"
    CROSS_MESSAGE_TENANT_CONFLICT = "cross_message_tenant_conflict"
    CROSS_MESSAGE_SENDER_CONFLICT = "cross_message_sender_conflict"
    CROSS_MESSAGE_FINGERPRINT_CONFLICT = "cross_message_fingerprint_conflict"
    EXISTING_KIND_DIFFERENT_OBSERVATION = "existing_kind_different_observation"
    CHALLENGE_MISMATCH = "challenge_mismatch"
    UNKNOWN_OR_NORMALIZATION = "unknown_or_normalization"


class FeishuOnboardingError(RuntimeError):
    """A fixed-code domain failure that never renders private state."""


class FeishuOnboardingTargetError(RuntimeError):
    """A fixed-code S1 target-resolution failure without database values."""


@dataclass(frozen=True, slots=True, repr=False)
class FeishuOnboardingInternalTarget:
    tenant_id: UUID = field(repr=False)
    user_id: UUID = field(repr=False)
    permission_scope_id: UUID = field(repr=False)
    roles: tuple[str, ...] = field(repr=False)

    def __repr__(self) -> str:
        return "FeishuOnboardingInternalTarget(values='[REDACTED]')"


def _sha256(*values: str) -> str:
    payload = json.dumps(values, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("FEISHU_ONBOARDING_TIME_INVALID")
    return value.astimezone(UTC)


class FeishuDiscoveryObservation(BaseModel):
    """Normalized discovery facts; raw SDK payloads never enter this model."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: FeishuChallengeKind
    event_id_sha256: str = Field(pattern=_SHA256_PATTERN, repr=False)
    message_id_sha256: str = Field(pattern=_SHA256_PATTERN, repr=False)
    app_id: str = Field(pattern=_APP_ID_PATTERN, repr=False)
    header_tenant_key: str = Field(pattern=_TENANT_KEY_PATTERN, repr=False)
    sender_tenant_key: str = Field(pattern=_TENANT_KEY_PATTERN, repr=False)
    sender_open_id: str = Field(pattern=_OPEN_ID_PATTERN, repr=False)
    sender_type: Literal["user"] = "user"
    chat_type: Literal["p2p", "group"]
    group_chat_id: str | None = Field(default=None, pattern=_CHAT_ID_PATTERN, repr=False)
    bot_mention_open_ids: tuple[str, ...] = Field(default=(), repr=False)
    challenge_text: str = Field(min_length=1, max_length=160, repr=False)
    observed_at: datetime

    @field_validator("observed_at")
    @classmethod
    def validate_observed_at(cls, value: datetime) -> datetime:
        return _aware_utc(value)


@dataclass(frozen=True, slots=True, repr=False)
class FeishuDiscoveryCandidate:
    """Normalized callback facts evaluated by the domain before persistence."""

    kind: FeishuChallengeKind
    event_id_sha256: str = field(repr=False)
    message_id_sha256: str = field(repr=False)
    app_id: str = field(repr=False)
    header_tenant_key: str = field(repr=False)
    sender_tenant_key: str = field(repr=False)
    sender_open_id: str = field(repr=False)
    sender_type: str
    chat_type: str
    header_created_at: datetime = field(repr=False)
    message_created_at: datetime = field(repr=False)
    group_chat_id: str | None = field(default=None, repr=False)
    bot_mention_open_ids: tuple[str, ...] = field(default=(), repr=False)
    mention_tenant_keys: tuple[str, ...] = field(default=(), repr=False)
    challenge_text: str = field(default="", repr=False)

    def __repr__(self) -> str:
        return (
            "FeishuDiscoveryCandidate("
            f"kind={self.kind!r}, sender_type={self.sender_type!r}, "
            f"chat_type={self.chat_type!r}, values='[REDACTED]')"
        )


class FeishuOnboardingSession(BaseModel):
    """Private local session; never persist this model as public evidence."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["task011a.feishu-onboarding-session.v1"] = (
        "task011a.feishu-onboarding-session.v1"
    )
    session_id: str = Field(pattern=_SESSION_ID_PATTERN, repr=False)
    state: FeishuOnboardingState
    expected_app_id: str = Field(pattern=_APP_ID_PATTERN, repr=False)
    expected_bot_open_id: str = Field(pattern=_OPEN_ID_PATTERN, repr=False)
    direct_nonce: str = Field(pattern=_NONCE_PATTERN, repr=False)
    group_nonce: str = Field(pattern=_NONCE_PATTERN, repr=False)
    issued_at: datetime
    expires_at: datetime
    direct_capture: FeishuDiscoveryObservation | None = Field(default=None, repr=False)
    group_capture: FeishuDiscoveryObservation | None = Field(default=None, repr=False)
    replay_count: int = Field(default=0, ge=0)
    conflict_count: int = Field(default=0, ge=0)
    profile_sha256: str | None = Field(default=None, pattern=_SHA256_PATTERN, repr=False)

    @field_validator("issued_at", "expires_at")
    @classmethod
    def validate_timestamp(cls, value: datetime) -> datetime:
        return _aware_utc(value)

    @model_validator(mode="after")
    def validate_session(self) -> FeishuOnboardingSession:
        if self.direct_nonce == self.group_nonce:
            raise ValueError("FEISHU_CHALLENGE_NONCE_REUSED")
        ttl = (self.expires_at - self.issued_at).total_seconds()
        if not MIN_CHALLENGE_TTL_SECONDS <= ttl <= MAX_CHALLENGE_TTL_SECONDS:
            raise ValueError("FEISHU_CHALLENGE_TTL_INVALID")
        captures = (self.direct_capture is not None, self.group_capture is not None)
        if self.profile_sha256 is not None and self.state is not FeishuOnboardingState.FINALIZED:
            raise ValueError("FEISHU_ONBOARDING_STATE_INVALID")
        if self.direct_capture is not None and (
            self.direct_capture.kind is not FeishuChallengeKind.DIRECT
            or not _observation_matches_session(self, self.direct_capture)
        ):
            raise ValueError("FEISHU_ONBOARDING_CAPTURE_INVALID")
        if self.group_capture is not None and (
            self.group_capture.kind is not FeishuChallengeKind.GROUP
            or not _observation_matches_session(self, self.group_capture)
        ):
            raise ValueError("FEISHU_ONBOARDING_CAPTURE_INVALID")
        if (
            self.direct_capture is not None
            and self.group_capture is not None
            and (
                self.direct_capture.header_tenant_key
                != self.group_capture.header_tenant_key
                or self.direct_capture.sender_open_id
                != self.group_capture.sender_open_id
                or self.direct_capture.event_id_sha256
                == self.group_capture.event_id_sha256
                or self.direct_capture.message_id_sha256
                == self.group_capture.message_id_sha256
            )
        ):
            raise ValueError("FEISHU_ONBOARDING_CAPTURE_INVALID")
        expected_state = {
            (False, False): FeishuOnboardingState.PREPARED,
            (True, False): FeishuOnboardingState.CAPTURING,
            (False, True): FeishuOnboardingState.CAPTURING,
            (True, True): FeishuOnboardingState.CAPTURED,
        }[captures]
        if self.state in {
            FeishuOnboardingState.PREPARED,
            FeishuOnboardingState.CAPTURING,
            FeishuOnboardingState.CAPTURED,
        } and self.state is not expected_state:
            raise ValueError("FEISHU_ONBOARDING_STATE_INVALID")
        if self.state is FeishuOnboardingState.FINALIZED and (
            not all(captures) or self.profile_sha256 is None
        ):
            raise ValueError("FEISHU_ONBOARDING_STATE_INVALID")
        return self

    @property
    def direct_challenge(self) -> str:
        return f"TASK011A-DISCOVERY-DIRECT:{self.direct_nonce}"

    @property
    def group_challenge(self) -> str:
        return f"TASK011A-DISCOVERY-GROUP:{self.group_nonce}"

    @property
    def session_sha256(self) -> str:
        return _sha256(self.session_id, self.expected_app_id, self.issued_at.isoformat())

    @property
    def candidate_sha256(self) -> str | None:
        if self.direct_capture is None or self.group_capture is None:
            return None
        return _sha256(
            self.expected_app_id,
            self.expected_bot_open_id,
            self.direct_capture.header_tenant_key,
            self.direct_capture.sender_open_id,
            self.group_capture.group_chat_id or "",
        )


class FeishuOnboardingTransition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    session: FeishuOnboardingSession = Field(repr=False)
    status_code: FeishuOnboardingStatusCode
    rejection_reason: FeishuOnboardingRejectionReason | None = None

    @model_validator(mode="after")
    def validate_transition(self) -> FeishuOnboardingTransition:
        expected_states = {
            FeishuOnboardingStatusCode.DISCOVERY_READY: {
                FeishuOnboardingState.PREPARED
            },
            FeishuOnboardingStatusCode.DISCOVERY_PARTIAL: {
                FeishuOnboardingState.CAPTURING
            },
            FeishuOnboardingStatusCode.DISCOVERY_CAPTURED: {
                FeishuOnboardingState.CAPTURED
            },
            FeishuOnboardingStatusCode.DISCOVERY_EXPIRED: {
                FeishuOnboardingState.EXPIRED
            },
            FeishuOnboardingStatusCode.DISCOVERY_CONFLICT: {
                FeishuOnboardingState.CONFLICT
            },
            FeishuOnboardingStatusCode.FINALIZED: {
                FeishuOnboardingState.FINALIZED
            },
            FeishuOnboardingStatusCode.FINALIZE_REPLAYED: {
                FeishuOnboardingState.FINALIZED
            },
            FeishuOnboardingStatusCode.DISCOVERY_REPLAYED: {
                FeishuOnboardingState.CAPTURING,
                FeishuOnboardingState.CAPTURED,
            },
        }
        allowed = expected_states.get(self.status_code)
        if allowed is not None and self.session.state not in allowed:
            raise ValueError("FEISHU_ONBOARDING_TRANSITION_INVALID")
        if (
            self.rejection_reason is not None
            and self.status_code is not FeishuOnboardingStatusCode.DISCOVERY_CONFLICT
        ):
            raise ValueError("FEISHU_ONBOARDING_TRANSITION_INVALID")
        return self


class FeishuOnboardingEvidenceCounts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    direct_captures: int = Field(default=0, ge=0, le=1)
    group_captures: int = Field(default=0, ge=0, le=1)
    replays: int = Field(default=0, ge=0)
    conflicts: int = Field(default=0, ge=0)


class FeishuOnboardingEvidenceHashes(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    session_sha256: str = Field(pattern=_SHA256_PATTERN)
    direct_challenge_sha256: str = Field(pattern=_SHA256_PATTERN)
    group_challenge_sha256: str = Field(pattern=_SHA256_PATTERN)
    candidate_sha256: str | None = Field(default=None, pattern=_SHA256_PATTERN)
    profile_sha256: str | None = Field(default=None, pattern=_SHA256_PATTERN)


class FeishuOnboardingEvidence(BaseModel):
    """Public redacted evidence; identifiers and challenge plaintext are forbidden."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["task011a.feishu-onboarding.v1"] = (
        "task011a.feishu-onboarding.v1"
    )
    mode: FeishuOnboardingMode
    outcome: FeishuOnboardingOutcome
    status_code: FeishuOnboardingStatusCode
    rejection_reason: FeishuOnboardingRejectionReason | None = None
    counts: FeishuOnboardingEvidenceCounts
    hashes: FeishuOnboardingEvidenceHashes

    @model_validator(mode="after")
    def validate_mode_status(self) -> FeishuOnboardingEvidence:
        allowed = {
            FeishuOnboardingMode.DISCOVERY_PREPARE: {
                FeishuOnboardingStatusCode.DISCOVERY_READY
            },
            FeishuOnboardingMode.DISCOVERY_CAPTURE: {
                FeishuOnboardingStatusCode.DISCOVERY_PARTIAL,
                FeishuOnboardingStatusCode.DISCOVERY_REPLAYED,
                FeishuOnboardingStatusCode.DISCOVERY_CAPTURED,
                FeishuOnboardingStatusCode.DISCOVERY_EXPIRED,
                FeishuOnboardingStatusCode.DISCOVERY_CONFLICT,
                FeishuOnboardingStatusCode.STATE_INVALID,
            },
            FeishuOnboardingMode.ONBOARDING_FINALIZE: {
                FeishuOnboardingStatusCode.FINALIZED,
                FeishuOnboardingStatusCode.FINALIZE_REPLAYED,
                FeishuOnboardingStatusCode.DISCOVERY_EXPIRED,
                FeishuOnboardingStatusCode.STATE_INVALID,
            },
        }[self.mode]
        expected_outcome = _outcome_for_status(self.status_code)
        if (
            self.status_code not in allowed
            or self.outcome is not expected_outcome
            or (
                self.rejection_reason is not None
                and self.status_code
                is not FeishuOnboardingStatusCode.DISCOVERY_CONFLICT
            )
        ):
            raise ValueError("FEISHU_ONBOARDING_EVIDENCE_INVALID")
        return self


def prepare_onboarding_session(
    *,
    session_id: str,
    expected_app_id: str,
    expected_bot_open_id: str,
    direct_nonce: str,
    group_nonce: str,
    issued_at: datetime,
    ttl_seconds: int,
) -> FeishuOnboardingTransition:
    try:
        issued = _aware_utc(issued_at)
        session = FeishuOnboardingSession(
            session_id=session_id,
            state=FeishuOnboardingState.PREPARED,
            expected_app_id=expected_app_id,
            expected_bot_open_id=expected_bot_open_id,
            direct_nonce=direct_nonce,
            group_nonce=group_nonce,
            issued_at=issued,
            expires_at=issued + timedelta(seconds=ttl_seconds),
        )
    except ValueError:
        raise FeishuOnboardingError("FEISHU_DISCOVERY_PREPARE_INVALID") from None
    return FeishuOnboardingTransition(
        session=session,
        status_code=FeishuOnboardingStatusCode.DISCOVERY_READY,
    )


def capture_onboarding_observation(
    session: FeishuOnboardingSession,
    observation: FeishuDiscoveryObservation,
    *,
    now: datetime,
) -> FeishuOnboardingTransition:
    return capture_onboarding_candidate(
        session,
        FeishuDiscoveryCandidate(
            kind=observation.kind,
            event_id_sha256=observation.event_id_sha256,
            message_id_sha256=observation.message_id_sha256,
            app_id=observation.app_id,
            header_tenant_key=observation.header_tenant_key,
            sender_tenant_key=observation.sender_tenant_key,
            sender_open_id=observation.sender_open_id,
            sender_type=observation.sender_type,
            chat_type=observation.chat_type,
            group_chat_id=observation.group_chat_id,
            bot_mention_open_ids=observation.bot_mention_open_ids,
            mention_tenant_keys=tuple(
                observation.header_tenant_key
                for _mention in observation.bot_mention_open_ids
            ),
            challenge_text=observation.challenge_text,
            header_created_at=observation.observed_at,
            message_created_at=observation.observed_at,
        ),
        now=now,
    )


def capture_onboarding_candidate(
    session: FeishuOnboardingSession,
    candidate: FeishuDiscoveryCandidate,
    *,
    now: datetime,
) -> FeishuOnboardingTransition:
    """Evaluate one matched challenge and return one deterministic reason."""

    observed_now = _aware_utc(now)
    if session.state in {
        FeishuOnboardingState.FINALIZED,
        FeishuOnboardingState.EXPIRED,
        FeishuOnboardingState.CONFLICT,
    }:
        return FeishuOnboardingTransition(
            session=session,
            status_code=FeishuOnboardingStatusCode.STATE_INVALID,
        )
    if not session.issued_at <= observed_now <= session.expires_at:
        return FeishuOnboardingTransition(
            session=session.model_copy(update={"state": FeishuOnboardingState.EXPIRED}),
            status_code=FeishuOnboardingStatusCode.DISCOVERY_EXPIRED,
        )
    if candidate.sender_type != "user":
        return _conflict(session, FeishuOnboardingRejectionReason.SENDER_TYPE)
    if candidate.app_id != session.expected_app_id:
        return _conflict(session, FeishuOnboardingRejectionReason.APP_MISMATCH)
    if candidate.header_tenant_key != candidate.sender_tenant_key:
        return _conflict(
            session,
            FeishuOnboardingRejectionReason.HEADER_SENDER_TENANT_MISMATCH,
        )
    try:
        header_created_at = _aware_utc(candidate.header_created_at)
        message_created_at = _aware_utc(candidate.message_created_at)
    except ValueError:
        return _conflict(
            session, FeishuOnboardingRejectionReason.UNKNOWN_OR_NORMALIZATION
        )
    event_lower_bound = session.issued_at - DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE
    event_upper_bound = observed_now + DISCOVERY_EVENT_CLOCK_SKEW_TOLERANCE
    if header_created_at < event_lower_bound:
        return _conflict(
            session,
            FeishuOnboardingRejectionReason.HEADER_TIMESTAMP_BEFORE_ISSUED,
        )
    if message_created_at < event_lower_bound:
        return _conflict(
            session,
            FeishuOnboardingRejectionReason.MESSAGE_TIMESTAMP_BEFORE_ISSUED,
        )
    if header_created_at > event_upper_bound:
        return _conflict(
            session,
            FeishuOnboardingRejectionReason.HEADER_TIMESTAMP_AFTER_CALLBACK_NOW,
        )
    if message_created_at > event_upper_bound:
        return _conflict(
            session,
            FeishuOnboardingRejectionReason.MESSAGE_TIMESTAMP_AFTER_CALLBACK_NOW,
        )
    if any(
        tenant_key != candidate.header_tenant_key
        for tenant_key in candidate.mention_tenant_keys
    ):
        return _conflict(
            session, FeishuOnboardingRejectionReason.MENTION_TENANT_MISMATCH
        )
    structure_reason = _candidate_structure_rejection_reason(session, candidate)
    if structure_reason is not None:
        return _conflict(session, structure_reason)
    try:
        observation = FeishuDiscoveryObservation(
            kind=candidate.kind,
            event_id_sha256=candidate.event_id_sha256,
            message_id_sha256=candidate.message_id_sha256,
            app_id=candidate.app_id,
            header_tenant_key=candidate.header_tenant_key,
            sender_tenant_key=candidate.sender_tenant_key,
            sender_open_id=candidate.sender_open_id,
            sender_type="user",
            chat_type=cast(Literal["p2p", "group"], candidate.chat_type),
            group_chat_id=candidate.group_chat_id,
            bot_mention_open_ids=candidate.bot_mention_open_ids,
            challenge_text=candidate.challenge_text,
            observed_at=max(header_created_at, message_created_at),
        )
    except ValueError:
        return _conflict(
            session, FeishuOnboardingRejectionReason.UNKNOWN_OR_NORMALIZATION
        )

    existing = (
        session.direct_capture
        if observation.kind is FeishuChallengeKind.DIRECT
        else session.group_capture
    )
    if existing is not None:
        if existing == observation:
            return FeishuOnboardingTransition(
                session=session.model_copy(
                    update={"replay_count": session.replay_count + 1}
                ),
                status_code=FeishuOnboardingStatusCode.DISCOVERY_REPLAYED,
            )
        return _conflict(
            session,
            FeishuOnboardingRejectionReason.EXISTING_KIND_DIFFERENT_OBSERVATION,
        )
    other = (
        session.group_capture
        if observation.kind is FeishuChallengeKind.DIRECT
        else session.direct_capture
    )
    if other is not None:
        if other.header_tenant_key != observation.header_tenant_key:
            return _conflict(
                session,
                FeishuOnboardingRejectionReason.CROSS_MESSAGE_TENANT_CONFLICT,
            )
        if other.sender_open_id != observation.sender_open_id:
            return _conflict(
                session,
                FeishuOnboardingRejectionReason.CROSS_MESSAGE_SENDER_CONFLICT,
            )
        if (
            other.event_id_sha256 == observation.event_id_sha256
            or other.message_id_sha256 == observation.message_id_sha256
        ):
            return _conflict(
                session,
                FeishuOnboardingRejectionReason.CROSS_MESSAGE_FINGERPRINT_CONFLICT,
            )

    update: dict[str, object] = {
        "direct_capture"
        if observation.kind is FeishuChallengeKind.DIRECT
        else "group_capture": observation
    }
    both_captured = other is not None
    update["state"] = (
        FeishuOnboardingState.CAPTURED
        if both_captured
        else FeishuOnboardingState.CAPTURING
    )
    updated = session.model_copy(update=update)
    return FeishuOnboardingTransition(
        session=updated,
        status_code=(
            FeishuOnboardingStatusCode.DISCOVERY_CAPTURED
            if both_captured
            else FeishuOnboardingStatusCode.DISCOVERY_PARTIAL
        ),
    )


def reject_onboarding_challenge(
    session: FeishuOnboardingSession,
    reason: FeishuOnboardingRejectionReason,
) -> FeishuOnboardingTransition:
    """Persist a matched-but-invalid challenge as a terminal conflict."""

    if session.state in {
        FeishuOnboardingState.FINALIZED,
        FeishuOnboardingState.EXPIRED,
        FeishuOnboardingState.CONFLICT,
    }:
        return FeishuOnboardingTransition(
            session=session,
            status_code=FeishuOnboardingStatusCode.STATE_INVALID,
        )
    return _conflict(session, reason)


def expire_onboarding_session(
    session: FeishuOnboardingSession,
    *,
    now: datetime,
) -> FeishuOnboardingTransition:
    """Deterministically persist expiry without manufacturing an observation."""

    current = _aware_utc(now)
    if session.state is FeishuOnboardingState.EXPIRED:
        return FeishuOnboardingTransition(
            session=session,
            status_code=FeishuOnboardingStatusCode.DISCOVERY_EXPIRED,
        )
    if (
        session.state
        in {FeishuOnboardingState.PREPARED, FeishuOnboardingState.CAPTURING}
        and current >= session.expires_at
    ):
        return FeishuOnboardingTransition(
            session=session.model_copy(update={"state": FeishuOnboardingState.EXPIRED}),
            status_code=FeishuOnboardingStatusCode.DISCOVERY_EXPIRED,
        )
    return FeishuOnboardingTransition(
        session=session,
        status_code=FeishuOnboardingStatusCode.STATE_INVALID,
    )


def finalize_onboarding_session(
    session: FeishuOnboardingSession,
    *,
    profile_sha256: str,
    now: datetime,
) -> FeishuOnboardingTransition:
    current = _aware_utc(now)
    if session.state is FeishuOnboardingState.FINALIZED:
        status = (
            FeishuOnboardingStatusCode.FINALIZE_REPLAYED
            if session.profile_sha256 == profile_sha256
            else FeishuOnboardingStatusCode.STATE_INVALID
        )
        return FeishuOnboardingTransition(session=session, status_code=status)
    if current >= session.expires_at:
        return FeishuOnboardingTransition(
            session=session.model_copy(update={"state": FeishuOnboardingState.EXPIRED}),
            status_code=FeishuOnboardingStatusCode.DISCOVERY_EXPIRED,
        )
    if current < session.issued_at or session.state is not FeishuOnboardingState.CAPTURED:
        return FeishuOnboardingTransition(
            session=session,
            status_code=FeishuOnboardingStatusCode.STATE_INVALID,
        )
    if not re_fullmatch_sha256(profile_sha256):
        raise FeishuOnboardingError("FEISHU_PROFILE_HASH_INVALID")
    return FeishuOnboardingTransition(
        session=session.model_copy(
            update={
                "state": FeishuOnboardingState.FINALIZED,
                "profile_sha256": profile_sha256,
            }
        ),
        status_code=FeishuOnboardingStatusCode.FINALIZED,
    )


def onboarding_evidence(
    transition: FeishuOnboardingTransition,
    *,
    mode: FeishuOnboardingMode,
) -> FeishuOnboardingEvidence:
    session = transition.session
    status = transition.status_code
    outcome = _outcome_for_status(status)
    return FeishuOnboardingEvidence(
        mode=mode,
        outcome=outcome,
        status_code=status,
        rejection_reason=transition.rejection_reason,
        counts=FeishuOnboardingEvidenceCounts(
            direct_captures=int(session.direct_capture is not None),
            group_captures=int(session.group_capture is not None),
            replays=session.replay_count,
            conflicts=session.conflict_count,
        ),
        hashes=FeishuOnboardingEvidenceHashes(
            session_sha256=session.session_sha256,
            direct_challenge_sha256=_sha256(session.direct_challenge),
            group_challenge_sha256=_sha256(session.group_challenge),
            candidate_sha256=session.candidate_sha256,
            profile_sha256=session.profile_sha256,
        ),
    )


def _outcome_for_status(
    status: FeishuOnboardingStatusCode,
) -> FeishuOnboardingOutcome:
    if status in {
        FeishuOnboardingStatusCode.DISCOVERY_EXPIRED,
        FeishuOnboardingStatusCode.DISCOVERY_CONFLICT,
        FeishuOnboardingStatusCode.STATE_INVALID,
    }:
        return FeishuOnboardingOutcome.FAILED
    if status is FeishuOnboardingStatusCode.DISCOVERY_PARTIAL:
        return FeishuOnboardingOutcome.INCONCLUSIVE
    return FeishuOnboardingOutcome.PASSED


def _observation_matches_session(
    session: FeishuOnboardingSession,
    observation: FeishuDiscoveryObservation,
) -> bool:
    return _observation_rejection_reason(session, observation) is None


def _observation_rejection_reason(
    session: FeishuOnboardingSession,
    observation: FeishuDiscoveryObservation,
) -> FeishuOnboardingRejectionReason | None:
    if observation.app_id != session.expected_app_id:
        return FeishuOnboardingRejectionReason.APP_MISMATCH
    if observation.header_tenant_key != observation.sender_tenant_key:
        return FeishuOnboardingRejectionReason.HEADER_SENDER_TENANT_MISMATCH
    if observation.kind is FeishuChallengeKind.DIRECT:
        if observation.challenge_text != session.direct_challenge:
            return FeishuOnboardingRejectionReason.CHALLENGE_MISMATCH
        if observation.chat_type != "p2p":
            return FeishuOnboardingRejectionReason.DIRECT_CHAT_TYPE
        if observation.group_chat_id is not None:
            return FeishuOnboardingRejectionReason.DIRECT_GROUP_CHAT_ID_PRESENT
        if observation.bot_mention_open_ids:
            return FeishuOnboardingRejectionReason.DIRECT_UNEXPECTED_MENTIONS
        return None
    if observation.challenge_text != session.group_challenge:
        return FeishuOnboardingRejectionReason.CHALLENGE_MISMATCH
    if observation.chat_type != "group":
        return FeishuOnboardingRejectionReason.GROUP_CHAT_TYPE
    if observation.group_chat_id is None:
        return FeishuOnboardingRejectionReason.GROUP_CHAT_ID_MISSING
    if observation.bot_mention_open_ids != (session.expected_bot_open_id,):
        return FeishuOnboardingRejectionReason.GROUP_BOT_MENTION_SET_MISMATCH
    return None


def _candidate_structure_rejection_reason(
    session: FeishuOnboardingSession,
    candidate: FeishuDiscoveryCandidate,
) -> FeishuOnboardingRejectionReason | None:
    if candidate.kind is FeishuChallengeKind.DIRECT:
        if candidate.challenge_text != session.direct_challenge:
            return FeishuOnboardingRejectionReason.CHALLENGE_MISMATCH
        if candidate.chat_type != "p2p":
            return FeishuOnboardingRejectionReason.DIRECT_CHAT_TYPE
        if candidate.group_chat_id is not None:
            return FeishuOnboardingRejectionReason.DIRECT_GROUP_CHAT_ID_PRESENT
        if candidate.bot_mention_open_ids:
            return FeishuOnboardingRejectionReason.DIRECT_UNEXPECTED_MENTIONS
        return None
    if candidate.challenge_text != session.group_challenge:
        return FeishuOnboardingRejectionReason.CHALLENGE_MISMATCH
    if candidate.chat_type != "group":
        return FeishuOnboardingRejectionReason.GROUP_CHAT_TYPE
    if candidate.group_chat_id is None:
        return FeishuOnboardingRejectionReason.GROUP_CHAT_ID_MISSING
    if candidate.bot_mention_open_ids != (session.expected_bot_open_id,):
        return FeishuOnboardingRejectionReason.GROUP_BOT_MENTION_SET_MISMATCH
    return None


def _conflict(
    session: FeishuOnboardingSession,
    reason: FeishuOnboardingRejectionReason,
) -> FeishuOnboardingTransition:
    return FeishuOnboardingTransition(
        session=session.model_copy(
            update={
                "state": FeishuOnboardingState.CONFLICT,
                "conflict_count": session.conflict_count + 1,
            }
        ),
        status_code=FeishuOnboardingStatusCode.DISCOVERY_CONFLICT,
        rejection_reason=reason,
    )


def re_fullmatch_sha256(value: str) -> bool:
    return len(value) == 64 and all(character in "0123456789abcdef" for character in value)

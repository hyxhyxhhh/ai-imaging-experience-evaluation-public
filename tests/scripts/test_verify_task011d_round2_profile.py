"""Offline safety tests for the opt-in TASK-011D Round-2 verifier."""

import hashlib
import json

import pytest
from pydantic import ValidationError

from contracts.intelligent_answering_providers import (
    Task011dRound2VerificationArtifact,
)
from scripts.verify_task011d_round2_profile import (
    _contains_limit,
    _emit_failure,
    _idempotent_replay_valid,
    _source_states_connected,
    main,
)


def test_verifier_is_fail_closed_and_redacted_without_explicit_profile(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("TASK011D_DIFY_API_KEY", "must-not-appear")

    exit_code = main()
    output = capsys.readouterr().out
    payload = json.loads(output)

    assert exit_code == 2
    assert payload == {
        "schemaVersion": "task011d-round2-verification.v1",
        "caseId": "task011d-round2-controlled-profile",
        "status": "failed",
        "errorCode": "LOCAL_MVP_PROFILE_REQUIRED",
        "externalIdentifiersInArtifact": False,
        "rawMessagesInArtifact": False,
    }
    assert "must-not-appear" not in output


def test_query_plan_gate_requires_an_actual_limit_node() -> None:
    assert _contains_limit([{"Plan": {"Node Type": "Limit", "Plans": []}}])
    assert not _contains_limit([{"Plan": {"Node Type": "Index Scan"}}])


@pytest.mark.parametrize("status", ["failed", "timed_out", "not_configured"])
def test_success_verifier_rejects_unconnected_source_status(status: str) -> None:
    states = [
        {"status": "succeeded"},
        {"status": "empty"},
        {"status": status},
    ]

    assert _source_states_connected(states) is False


def test_success_verifier_accepts_connected_success_or_empty_sources() -> None:
    assert _source_states_connected(
        [{"status": "succeeded"}, {"status": "empty"}, {"status": "succeeded"}]
    )


def test_idempotency_replay_gate_requires_same_command_and_no_second_work() -> None:
    initial = {
        "commandId": "command-1",
        "jobId": "job-1",
        "statusUrl": "/status/1",
        "eventsUrl": "/events/1",
        "idempotentReplay": False,
    }
    replayed = {**initial, "idempotentReplay": True}

    assert _idempotent_replay_valid(
        initial,
        replayed,
        dispatcher_had_work=False,
        assistant_message_count=1,
        completion_event_count=1,
    )
    assert not _idempotent_replay_valid(
        initial,
        replayed,
        dispatcher_had_work=True,
        assistant_message_count=1,
        completion_event_count=1,
    )
    assert not _idempotent_replay_valid(
        initial,
        {**replayed, "jobId": "job-2"},
        dispatcher_had_work=False,
        assistant_message_count=1,
        completion_event_count=1,
    )


def test_failure_output_replaces_untrusted_error_text(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _emit_failure("secret=https://private.invalid")

    payload = json.loads(capsys.readouterr().out)
    assert payload["errorCode"] == "TASK011D_ROUND2_VERIFICATION_FAILED"
    assert "private.invalid" not in json.dumps(payload)


def test_redacted_verification_artifact_digest_detects_tampering() -> None:
    payload = {
        "schemaVersion": "task011d-round2-verification.v1",
        "caseId": "task011d-round2-controlled-profile",
        "syntheticQuerySha256": "1" * 64,
        "profileStatus": "configured",
        "queryPlan": {
            "status": "succeeded",
            "boundedLimitPresent": True,
            "planSha256": "2" * 64,
        },
        "responseMode": "streaming",
        "sourceStates": [
            {
                "sourceType": source,
                "attempted": True,
                "status": "empty",
                "matchCount": 0,
                "includedCount": 0,
                "latencyMs": 1,
            }
            for source in ("confirmed_result", "approved_knowledge", "public_web")
        ],
        "citationCount": 0,
        "resultRefCount": 0,
        "externalLinkCount": 0,
        "formalProjectionStatus": "validated",
        "formalApiLifecycleStatus": "validated",
        "idempotencyReplayStatus": "validated",
        "providerTraceExposed": False,
        "externalIdentifiersInArtifact": False,
        "rawMessagesInArtifact": False,
    }
    payload["artifactSha256"] = hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    validated = Task011dRound2VerificationArtifact.model_validate(payload)

    assert validated.citation_count == 0
    payload["citationCount"] = 1
    with pytest.raises(ValidationError, match="digest"):
        Task011dRound2VerificationArtifact.model_validate(payload)


@pytest.mark.parametrize("status", ["failed", "timed_out", "not_configured"])
def test_success_artifact_rejects_unconnected_source_even_with_valid_digest(
    status: str,
) -> None:
    payload = _verification_artifact_payload()
    payload["sourceStates"][2]["status"] = status
    payload["artifactSha256"] = _artifact_digest(payload)

    with pytest.raises(ValidationError, match="status"):
        Task011dRound2VerificationArtifact.model_validate(payload)


def _verification_artifact_payload() -> dict[str, object]:
    payload: dict[str, object] = {
        "schemaVersion": "task011d-round2-verification.v1",
        "caseId": "task011d-round2-controlled-profile",
        "syntheticQuerySha256": "1" * 64,
        "profileStatus": "configured",
        "queryPlan": {
            "status": "succeeded",
            "boundedLimitPresent": True,
            "planSha256": "2" * 64,
        },
        "responseMode": "streaming",
        "sourceStates": [
            {
                "sourceType": source,
                "attempted": True,
                "status": "empty",
                "matchCount": 0,
                "includedCount": 0,
                "latencyMs": 1,
            }
            for source in ("confirmed_result", "approved_knowledge", "public_web")
        ],
        "citationCount": 0,
        "resultRefCount": 0,
        "externalLinkCount": 0,
        "formalProjectionStatus": "validated",
        "formalApiLifecycleStatus": "validated",
        "idempotencyReplayStatus": "validated",
        "providerTraceExposed": False,
        "externalIdentifiersInArtifact": False,
        "rawMessagesInArtifact": False,
    }
    payload["artifactSha256"] = _artifact_digest(payload)
    return payload


def _artifact_digest(payload: dict[str, object]) -> str:
    digest_payload = {key: value for key, value in payload.items() if key != "artifactSha256"}
    return hashlib.sha256(
        json.dumps(
            digest_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()

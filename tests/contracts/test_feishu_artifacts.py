"""Checked-in Feishu JSON Schema remains deterministic and credential-free."""

import json
from pathlib import Path

from scripts.export_feishu_contracts import render_contracts

ROOT = Path("docs/feishu/contracts")


def test_feishu_json_schema_matches_generator() -> None:
    generated = render_contracts()
    tracked = {
        path.name: path.read_bytes()
        for path in sorted(ROOT.glob("*.schema.json"))
    }
    assert tracked == generated
    assert len(tracked) == 9


def test_feishu_json_schema_contains_no_credentials_or_webhook_contract() -> None:
    combined = b"\n".join(render_contracts().values()).lower()
    assert b'"token"' not in combined
    assert b"app_secret" not in combined
    assert b"verification_token" not in combined
    assert b"encrypt_key" not in combined
    assert b"authorization" not in combined
    live_evidence = render_contracts()["live-evidence.schema.json"].lower()
    assert b"tenant_key" not in live_evidence
    assert b"open_id" not in live_evidence
    assert b"chat_id" not in live_evidence
    assert b"message_id" not in live_evidence
    onboarding_evidence = render_contracts()["onboarding-evidence.schema.json"].lower()
    for forbidden in (
        b"app_id",
        b"app_secret",
        b"tenant_key",
        b"open_id",
        b"chat_id",
        b"message_id",
        b"challenge_text",
    ):
        assert forbidden not in onboarding_evidence


def test_onboarding_rejection_reason_schema_is_optional_and_allowlisted() -> None:
    schema = json.loads(
        render_contracts()["onboarding-evidence.schema.json"].decode("utf-8")
    )
    assert "rejection_reason" not in schema["required"]
    reason = schema["$defs"]["FeishuOnboardingRejectionReason"]
    assert set(reason["enum"]) == {
        "sender_type",
        "header_sender_tenant_mismatch",
        "header_timestamp_before_issued",
        "message_timestamp_before_issued",
        "header_timestamp_after_callback_now",
        "message_timestamp_after_callback_now",
        "mention_tenant_mismatch",
        "app_mismatch",
        "direct_chat_type",
        "direct_group_context_present",
        "direct_unexpected_mentions",
        "group_chat_type",
        "group_chat_context_missing",
        "group_bot_mention_set_mismatch",
        "cross_message_tenant_conflict",
        "cross_message_sender_conflict",
        "cross_message_fingerprint_conflict",
        "existing_kind_different_observation",
        "challenge_mismatch",
        "unknown_or_normalization",
    }

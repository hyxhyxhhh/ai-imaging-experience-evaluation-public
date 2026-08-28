"""Dify node 12: deterministic formal knowledge output wrapper."""

import json
import re

MAX_BYTES = 12_000
MAX_ANSWER = 8_000
FAILED = "知识解释输出未通过正式契约校验，请稍后重试。"
INSUFFICIENT = "当前资料未检索到足够依据，暂不形成结论。"
CONFLICT = "当前检索依据不足以确认资料冲突，暂不形成唯一结论。"
SCOPE_INSUFFICIENT = "当前资料未找到与所问目标范围明确匹配的内部依据，暂不形成该范围的正式结论。"

_OK_VIEW_BY_INTENT = {
    "general_qa": "text",
    "rule_query": "rule_answer",
}
_MINIMAL_HANDOFF = re.compile(
    r"\A\[KNOWLEDGE_HANDOFF_V1:(supported|insufficient|conflict)\]\n([\s\S]+)\Z"
)
_TAGGED_OUTPUT = re.compile(
    r"\A\[KNOWLEDGE_STATUS\](supported|insufficient|conflict)\[/KNOWLEDGE_STATUS\]\n"
    r"\[PUBLIC_ANSWER\]\n([\s\S]+)\n\[/PUBLIC_ANSWER\]\Z"
)
_EOF_TAGGED_OUTPUT = re.compile(
    r"\A\[KNOWLEDGE_STATUS\](supported|insufficient|conflict)\[/KNOWLEDGE_STATUS\]\n"
    r"\[PUBLIC_ANSWER\]\n([\s\S]+)\Z"
)
_RESERVED_OUTPUT_MARKERS = (
    "[KNOWLEDGE_HANDOFF_V1:",
    "[KNOWLEDGE_STATUS]",
    "[/KNOWLEDGE_STATUS]",
    "[PUBLIC_ANSWER]",
    "[/PUBLIC_ANSWER]",
)


def _fail(reason):
    raise ValueError("knowledge output wrapper invalid: " + reason)


def _result(turn_ref, intent, status, answer):
    if intent not in _OK_VIEW_BY_INTENT:
        _fail("intent invalid")
    ui_view = _OK_VIEW_BY_INTENT[intent] if status == "ok" else "text"
    payload = {
        "schemaVersion": "assistant-payload.v1",
        "turnRef": turn_ref,
        "intent": intent,
        "status": status,
        "uiView": ui_view,
        "resultRef": None,
        "contextUpdates": {},
    }
    formal = {
        "schemaVersion": "formal-chat-output.v1",
        "assistantPayload": payload,
        "publicAnswer": answer,
    }
    encoded = json.dumps(formal, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_BYTES:
        formal["assistantPayload"]["status"] = "failed"
        formal["assistantPayload"]["uiView"] = "text"
        formal["publicAnswer"] = FAILED
        encoded = json.dumps(formal, ensure_ascii=False, separators=(",", ":"))
    return {"result": encoded}


def _distinct_evidence_count(resources):
    """Count evidence identities that can survive the formal citation boundary."""

    if not isinstance(resources, list):
        return 0
    identities = set()
    for resource in resources:
        if not isinstance(resource, dict):
            continue
        metadata = resource.get("metadata")
        if not isinstance(metadata, dict):
            continue
        identity = tuple(metadata.get(key) for key in ("dataset_id", "document_id", "segment_id"))
        if all(isinstance(value, str) and value for value in identity):
            identities.add(identity)
    return len(identities)


def _parse_knowledge_output(text):
    """Parse the private Node11 hand-off without weakening the public contract.

    JSON and the former double-marker form remain accepted for rollback
    compatibility.  The preferred V1 hand-off is one exact machine header plus
    a user-readable Markdown body that runs to EOF.  It has no model-generated
    closing delimiter, so answer length and Markdown structure cannot make the
    private protocol incomplete.  The header is exact and reserved inside the
    answer, so preambles, private reasoning and malformed status still fail
    closed before the formal envelope is created.
    """

    parsed = None
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        if text.startswith(r"{\"") and text.endswith("}"):
            try:
                parsed = json.loads(json.loads('"' + text + '"'))
            except (json.JSONDecodeError, TypeError):
                parsed = None
    if isinstance(parsed, dict) and set(parsed) == {"knowledgeStatus", "publicAnswer"}:
        return parsed
    minimal = _MINIMAL_HANDOFF.fullmatch(text)
    if minimal is not None:
        public_answer = minimal.group(2).strip()
        if any(marker in public_answer for marker in _RESERVED_OUTPUT_MARKERS):
            return None
        return {"knowledgeStatus": minimal.group(1), "publicAnswer": public_answer}
    tagged = _TAGGED_OUTPUT.fullmatch(text)
    if tagged is None:
        # The enterprise model gateway can terminate a complete answer at the
        # response EOF without echoing the final private hand-off delimiter.
        # Treat EOF as that private delimiter while retaining the exact status
        # prefix, non-empty answer, reserved-marker rejection and all public
        # formal-envelope/evidence gates below.
        tagged = _EOF_TAGGED_OUTPUT.fullmatch(text)
    if tagged is None:
        return None
    public_answer = tagged.group(2).strip()
    if any(marker in public_answer for marker in _RESERVED_OUTPUT_MARKERS):
        return None
    return {"knowledgeStatus": tagged.group(1), "publicAnswer": public_answer}


def main(answer, resources, turn_ref, intent, evidence_scope="not_applicable"):
    text = re.sub(r"(?is)<think>.*?</think>", "", answer or "").strip()
    fence = chr(96) * 3
    if text.startswith(fence) and text.endswith(fence):
        text = text[3:-3].strip()
        if text.lower().startswith("json"):
            text = text[4:].lstrip()
    parsed = _parse_knowledge_output(text)
    valid = isinstance(parsed, dict) and set(parsed) == {
        "knowledgeStatus",
        "publicAnswer",
    }
    if valid:
        knowledge_status = parsed["knowledgeStatus"]
        public_answer = parsed["publicAnswer"]
        valid = (
            knowledge_status in {"supported", "insufficient", "conflict"}
            and isinstance(public_answer, str)
            and 0 < len(public_answer.strip()) <= MAX_ANSWER
        )
    if not valid:
        return _result(turn_ref, intent, "failed", FAILED)
    if evidence_scope not in {"not_applicable", "target_verified", "target_unverified"}:
        _fail("evidence_scope invalid")
    if evidence_scope == "target_unverified":
        return _result(turn_ref, intent, "insufficient", SCOPE_INSUFFICIENT)
    source_count = len(resources) if isinstance(resources, list) else 0
    if knowledge_status == "supported" and source_count > 0:
        return _result(turn_ref, intent, "ok", public_answer.strip())
    if knowledge_status == "conflict":
        if _distinct_evidence_count(resources) >= 2:
            return _result(turn_ref, intent, "conflict", public_answer.strip() or CONFLICT)
        return _result(turn_ref, intent, "insufficient", CONFLICT)
    return _result(
        turn_ref,
        intent,
        "insufficient",
        public_answer.strip() or INSUFFICIENT,
    )

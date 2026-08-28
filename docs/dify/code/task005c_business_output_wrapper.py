"""Dify node 22: deterministic wrapper for controlled business-tool results.

This artifact intentionally uses only the Python standard library so it can be
pasted into the enterprise Dify Code node. It never accepts model-generated
business facts: the authoritative references and context updates are copied
only from node 20's validated tool response. Node 21 text is checked for size,
then discarded in favor of a deterministic placeholder
that FastAPI replaces from the authorized PostgreSQL snapshot.
"""

import json
import math
import re

_MAX_TOOL_RESPONSE_BYTES = 64_000
_MAX_FORMAL_OUTPUT_BYTES = 12_000
_MAX_MODEL_ANSWER_CHARS = 8_000
_MAX_MODEL_ANSWER_BYTES = 12_000
_SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
_CAPABILITY_INTENTS = {
    "context_read": {"general_qa", "rule_query", "run_status"},
    "run_analyze": {"run_analyze"},
    "score_query": {"score_overview", "score_detail"},
    "comparison_query": {"comparison"},
    "score_explain": {"score_explain"},
    "quality_query": {"data_quality"},
    "report_facts": {"report_draft"},
}
_SUCCESS_VIEWS = {
    "general_qa": {"text"},
    "rule_query": {"text", "rule_answer"},
    "run_analyze": {"run_status", "quality_summary"},
    "run_status": {"run_status"},
    "score_overview": {"score_overview"},
    "score_detail": {"score_detail"},
    "comparison": {"comparison_chart"},
    "score_explain": {"score_overview", "score_detail"},
    "data_quality": {"quality_summary"},
    "report_draft": {"report_draft"},
}
_ALL_VIEWS = set().union(*_SUCCESS_VIEWS.values())
_CONTEXT_KEYS = {
    "activeRunRef",
    "selectedSubjectRef",
    "selectedComparisonId",
    "selectedScoreResultId",
    "selectedView",
    "pendingUploadRef",
    "ruleVersionRef",
}
_RESULT_KEYS = {
    "schemaVersion",
    "turnRef",
    "sourceCapability",
    "queryIntent",
    "status",
    "resultRef",
    "summaryFacts",
    "previewRows",
    "evidenceRefs",
    "contextUpdates",
    "uiView",
}
_PRIVATE_MARKERS = (
    "<think",
    "</think",
    "agent_thought",
    "chain_of_thought",
    "hidden_prompt",
    "provider_raw",
    "providerraw",
    "private_reasoning",
    "privatereasoning",
)
_PUBLIC_ANSWERS = {
    "ok": "业务结果已生成；公开内容将由服务端从已授权 PostgreSQL 结果快照重建。",
    "insufficient": "当前受控业务事实不足，未生成可展示结果。",
    "failed": "受控业务处理失败，未生成可展示结果。",
}


def _fail(reason):
    raise ValueError("business output wrapper invalid: " + reason)


def _exact_dict(value, keys, name):
    if not isinstance(value, dict) or set(value) != set(keys):
        _fail(name + " fields invalid")
    return value


def _safe_ref(value, name, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or _SAFE_REF.fullmatch(value) is None:
        _fail(name + " invalid")
    return value


def _json_bytes(value, name):
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        _fail(name + " JSON invalid")


def _reject_private_material(value):
    if isinstance(value, dict):
        for key, item in value.items():
            _reject_private_material(key)
            _reject_private_material(item)
        return
    if isinstance(value, list):
        for item in value:
            _reject_private_material(item)
        return
    if isinstance(value, str):
        folded = value.casefold()
        if any(marker in folded for marker in _PRIVATE_MARKERS):
            _fail("private material forbidden")


def _tool_payload(tool_response):
    if isinstance(tool_response, str):
        if len(tool_response.encode("utf-8")) > _MAX_TOOL_RESPONSE_BYTES:
            _fail("tool response size invalid")
        try:
            payload = json.loads(tool_response)
        except (json.JSONDecodeError, UnicodeError):
            _fail("tool response JSON invalid")
    else:
        payload = tool_response
    encoded = _json_bytes(payload, "tool response")
    if len(encoded) > _MAX_TOOL_RESPONSE_BYTES:
        _fail("tool response size invalid")
    _reject_private_material(payload)
    return _exact_dict(payload, {"requestId", "result"}, "tool response")


def _validate_scalar(value, name):
    if value is None or isinstance(value, (str, bool, int)):
        if isinstance(value, str) and len(value) > 300:
            _fail(name + " string invalid")
        return
    if isinstance(value, float) and math.isfinite(value):
        return
    _fail(name + " scalar invalid")


def _validate_summary_facts(value):
    if not isinstance(value, dict) or len(value) > 20:
        _fail("summaryFacts invalid")
    for key, item in value.items():
        if not isinstance(key, str) or not 1 <= len(key) <= 80:
            _fail("summaryFacts key invalid")
        _validate_scalar(item, "summaryFacts")


def _validate_preview_rows(value):
    if not isinstance(value, list) or len(value) > 20:
        _fail("previewRows invalid")
    for row in value:
        row = _exact_dict(row, {"values"}, "preview row")
        values = row["values"]
        if not isinstance(values, dict) or len(values) > 20:
            _fail("preview row values invalid")
        for key, item in values.items():
            if not isinstance(key, str) or not 1 <= len(key) <= 80:
                _fail("preview row key invalid")
            _validate_scalar(item, "preview row")


def _validate_evidence_refs(value):
    if not isinstance(value, list) or len(value) > 20:
        _fail("evidenceRefs invalid")
    for evidence in value:
        evidence = _exact_dict(
            evidence,
            {"evidenceId", "kind", "sourceRef", "locator"},
            "evidence",
        )
        _safe_ref(evidence["evidenceId"], "evidenceId")
        _safe_ref(evidence["sourceRef"], "sourceRef")
        if evidence["kind"] not in {
            "workbook_source",
            "rule_atom",
            "result_snapshot",
        }:
            _fail("evidence kind invalid")
        locator = evidence["locator"]
        if locator is not None and (
            not isinstance(locator, str) or not 1 <= len(locator) <= 300
        ):
            _fail("evidence locator invalid")


def _validate_context_updates(value):
    context = _exact_dict(value, _CONTEXT_KEYS, "contextUpdates")
    for key in _CONTEXT_KEYS - {"selectedView"}:
        _safe_ref(context[key], key, nullable=True)
    selected_view = context["selectedView"]
    if selected_view is not None and selected_view not in _ALL_VIEWS:
        _fail("selectedView invalid")
    return dict(context)


def _context_is_empty(context):
    return all(value is None for value in context.values())


def _validate_result(payload, turn_ref, intent):
    result = _exact_dict(payload["result"], _RESULT_KEYS, "tool result")
    if result["schemaVersion"] != "business-capability-result.v1":
        _fail("tool result schema invalid")
    if result["turnRef"] != turn_ref:
        _fail("turnRef mismatch")
    if result["queryIntent"] != intent:
        _fail("queryIntent mismatch")
    capability = result["sourceCapability"]
    if capability not in _CAPABILITY_INTENTS or intent not in _CAPABILITY_INTENTS[capability]:
        _fail("capability intent invalid")

    _validate_summary_facts(result["summaryFacts"])
    _validate_preview_rows(result["previewRows"])
    _validate_evidence_refs(result["evidenceRefs"])
    context = _validate_context_updates(result["contextUpdates"])
    status = result["status"]
    ui_view = result["uiView"]
    result_ref = result["resultRef"]

    if status == "ok":
        _safe_ref(result_ref, "resultRef")
        if ui_view not in _SUCCESS_VIEWS[intent]:
            _fail("ok uiView invalid")
    elif status in {"insufficient", "failed"}:
        if result_ref is not None or ui_view != "text":
            _fail("terminal result shape invalid")
        if (
            result["summaryFacts"]
            or result["previewRows"]
            or result["evidenceRefs"]
            or not _context_is_empty(context)
        ):
            _fail("terminal result facts invalid")
    else:
        _fail("status invalid")
    return status, ui_view, result_ref, context


def main(body, public_answer, turn_ref, intent, status_code):
    """Return node 22's single ``result`` output for Direct Reply 99B."""

    _safe_ref(turn_ref, "turnRef")
    if not isinstance(intent, str) or intent not in _SUCCESS_VIEWS:
        _fail("intent invalid")
    if isinstance(status_code, bool) or status_code != 200:
        _fail("status_code invalid")
    if not isinstance(public_answer, str) or not public_answer:
        _fail("public_answer invalid")
    if (
        len(public_answer) > _MAX_MODEL_ANSWER_CHARS
        or len(public_answer.encode("utf-8")) > _MAX_MODEL_ANSWER_BYTES
    ):
        _fail("public_answer size invalid")
    payload = _tool_payload(body)
    request_id = payload["requestId"]
    if not isinstance(request_id, str) or not request_id or len(request_id) > 256:
        _fail("requestId invalid")
    status, ui_view, result_ref, context = _validate_result(payload, turn_ref, intent)
    envelope = {
        "schemaVersion": "formal-chat-output.v1",
        "assistantPayload": {
            "schemaVersion": "assistant-payload.v1",
            "turnRef": turn_ref,
            "intent": intent,
            "status": status,
            "uiView": ui_view,
            "resultRef": result_ref,
            "contextUpdates": context,
        },
        "publicAnswer": _PUBLIC_ANSWERS[status],
    }
    answer = _json_bytes(envelope, "formal output").decode("utf-8")
    if len(answer.encode("utf-8")) > _MAX_FORMAL_OUTPUT_BYTES:
        _fail("formal output size invalid")
    return {"result": answer}

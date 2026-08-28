"""Dify node 02: fail-closed query envelope and query-plan.v1 validator.

This artifact uses only the Python standard library so it can be pasted into the
enterprise Dify Code node. It must stay behaviorally aligned with the Pydantic
contracts in ``src/contracts/orchestration.py``.
"""

import json
import math
import re
import unicodedata

_TOP_KEYS = {
    "schemaVersion",
    "intent",
    "runRef",
    "subjects",
    "scope",
    "filters",
    "presentation",
    "ambiguities",
    "missingFields",
}
_INTENTS = {
    "general_qa",
    "rule_query",
    "run_analyze",
    "run_status",
    "score_overview",
    "score_detail",
    "comparison",
    "score_explain",
    "data_quality",
    "report_draft",
}
_KNOWLEDGE_INTENTS = {"general_qa", "rule_query"}
_VIEWS = {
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
_CAPABILITY = {
    "run_analyze": ("run_analyze", "/api/v1/dify-tools/run_analyze"),
    "run_status": ("context_read", "/api/v1/dify-tools/context_read"),
    "score_overview": ("score_query", "/api/v1/dify-tools/score_query"),
    "score_detail": ("score_query", "/api/v1/dify-tools/score_query"),
    "comparison": ("comparison_query", "/api/v1/dify-tools/comparison_query"),
    "score_explain": ("score_explain", "/api/v1/dify-tools/score_explain"),
    "data_quality": ("quality_query", "/api/v1/dify-tools/quality_query"),
    "report_draft": ("report_facts", "/api/v1/dify-tools/report_facts"),
}
_FULL_COMPARISON_PHRASES = ("全部机型", "所有机型", "全部对象", "所有对象")
_BATCH_QUALITY_PHRASES = ("这批", "全部数据", "所有数据", "整体数据", "当前数据")
_META_HELP_QUERIES = {
    "帮助",
    "使用说明",
    "你是谁",
    "你叫什么",
    "你叫什么名字",
    "你是什么",
    "你是什么助手",
    "你是什么机器人",
    "介绍一下你自己",
    "请介绍一下你自己",
    "自我介绍一下",
    "你能做什么",
    "你可以做什么",
    "你会做什么",
    "你能帮我做什么",
    "你能帮我什么",
    "这个助手能做什么",
    "影像体验评测助手能做什么",
    "你可以回答什么问题",
    "你可以回答哪些问题",
    "你能回答什么问题",
    "你能回答哪些问题",
    "怎么使用这个助手",
    "如何使用这个助手",
    "这个助手怎么用",
    "怎么用你",
    "如何用你",
    "怎么使用你",
    "如何使用你",
}
_SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
_ENVELOPE = re.compile(
    r"\A\[CONTROLLED_CONTEXT\]\n"
    r"contractVersion=assistant-payload\.v1\n"
    r"turnRef=([^\n]+)\n"
    r"pageContext=([^\n]+)\n"
    r"\[/CONTROLLED_CONTEXT\]\n"
    r"\[USER_QUERY\]\n(.+)\n\[/USER_QUERY\]\Z",
    re.DOTALL,
)


def _fail(reason):
    raise ValueError("query plan invalid: " + reason)


def _exact_dict(value, keys, name):
    if not isinstance(value, dict) or set(value) != set(keys):
        _fail(name + " fields invalid")
    return value


def _text(value, name, minimum, maximum):
    if not isinstance(value, str):
        _fail(name + " must be a string")
    normalized = value.strip()
    if len(normalized) < minimum or len(normalized) > maximum:
        _fail(name + " length invalid")
    return normalized


def _text_list(value, name, maximum_items, maximum_length):
    if not isinstance(value, list) or len(value) > maximum_items:
        _fail(name + " list invalid")
    return [_text(item, name + " item", 1, maximum_length) for item in value]


def _parse_envelope(sys_query):
    if not isinstance(sys_query, str) or len(sys_query.encode("utf-8")) > 12000:
        _fail("query envelope size invalid")
    for marker in (
        "[CONTROLLED_CONTEXT]",
        "[/CONTROLLED_CONTEXT]",
        "[USER_QUERY]",
        "[/USER_QUERY]",
    ):
        if sys_query.count(marker) != 1:
            _fail("query envelope markers invalid")
    match = _ENVELOPE.fullmatch(sys_query)
    if match is None:
        _fail("query envelope shape invalid")
    turn_ref = _text(match.group(1), "turnRef", 3, 128)
    if _SAFE_REF.fullmatch(turn_ref) is None:
        _fail("turnRef format invalid")
    try:
        page_context = json.loads(match.group(2))
    except (TypeError, ValueError):
        _fail("pageContext JSON invalid")
    page_context = _exact_dict(
        page_context,
        {
            "schemaVersion",
            "activeRunRef",
            "selectedSubjectRefs",
            "selectedComparisonRef",
            "selectedScoreResultRef",
            "selectedView",
        },
        "pageContext",
    )
    if page_context["schemaVersion"] != "page-context.v1":
        _fail("pageContext version invalid")
    for field in (
        "activeRunRef",
        "selectedComparisonRef",
        "selectedScoreResultRef",
    ):
        value = page_context[field]
        if value is not None and (not isinstance(value, str) or _SAFE_REF.fullmatch(value) is None):
            _fail("pageContext " + field + " invalid")
    subjects = page_context["selectedSubjectRefs"]
    if not isinstance(subjects, list) or len(subjects) > 8:
        _fail("pageContext selectedSubjectRefs invalid")
    if any(not isinstance(item, str) or _SAFE_REF.fullmatch(item) is None for item in subjects):
        _fail("pageContext selectedSubjectRefs invalid")
    if page_context["selectedView"] is not None and page_context["selectedView"] not in {
        "text",
        "rule_answer",
        "run_status",
        "score_overview",
        "score_detail",
        "comparison_chart",
        "quality_summary",
        "report_draft",
    }:
        _fail("pageContext selectedView invalid")
    user_query = _text(match.group(3), "userQuery", 1, 4000)
    if any(marker in user_query for marker in ("[CONTROLLED_CONTEXT]", "[/USER_QUERY]")):
        _fail("userQuery contains reserved marker")
    return turn_ref, page_context, user_query


def _parse_plan(query_plan):
    if isinstance(query_plan, str):
        if len(query_plan.encode("utf-8")) > 32000:
            _fail("query plan size invalid")
        query_plan = query_plan.lstrip("\ufeff \t\r\n")
        if query_plan.startswith("<think>"):
            reasoning_end = query_plan.find("</think>")
            if reasoning_end < 0:
                _fail("query plan private reasoning invalid")
            query_plan = query_plan[reasoning_end + len("</think>") :].strip()
        if "<think>" in query_plan or "</think>" in query_plan:
            _fail("query plan private reasoning invalid")
        try:
            query_plan = json.loads(query_plan)
        except (TypeError, ValueError):
            _fail("query plan JSON invalid")
    plan = _exact_dict(query_plan, _TOP_KEYS, "query plan")
    if plan["schemaVersion"] != "query-plan.v1" or plan["intent"] not in _INTENTS:
        _fail("query plan version or intent invalid")

    run_ref = plan["runRef"]
    if run_ref is not None:
        run_ref = _exact_dict(run_ref, {"mode", "rawMention"}, "runRef")
        if run_ref["mode"] not in {"active", "explicit"}:
            _fail("runRef mode invalid")
        if run_ref["rawMention"] is not None:
            run_ref["rawMention"] = _text(run_ref["rawMention"], "runRef rawMention", 1, 200)

    subjects = plan["subjects"]
    if not isinstance(subjects, list) or len(subjects) > 8:
        _fail("subjects invalid")
    normalized_subjects = []
    for item in subjects:
        item = _exact_dict(item, {"rawMention", "role"}, "subject")
        if item["role"] not in {"subject", "competitor"}:
            _fail("subject role invalid")
        normalized_subjects.append(
            {
                "rawMention": _text(item["rawMention"], "subject rawMention", 1, 200),
                "role": item["role"],
            }
        )
    plan["subjects"] = normalized_subjects

    scope = _exact_dict(
        plan["scope"],
        {"phases", "loadStates", "kepMentions", "keiMentions", "metricMentions"},
        "scope",
    )
    scope["phases"] = _text_list(scope["phases"], "phases", 8, 80)
    scope["loadStates"] = _text_list(scope["loadStates"], "loadStates", 8, 80)
    scope["kepMentions"] = _text_list(scope["kepMentions"], "kepMentions", 20, 120)
    scope["keiMentions"] = _text_list(scope["keiMentions"], "keiMentions", 20, 120)
    scope["metricMentions"] = _text_list(scope["metricMentions"], "metricMentions", 30, 160)

    filters = _exact_dict(
        plan["filters"], {"scoreMin", "scoreMax", "topN", "sortBy", "sortOrder"}, "filters"
    )
    for field in ("scoreMin", "scoreMax"):
        value = filters[field]
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < -100000
            or value > 100000
        ):
            _fail("filters " + field + " invalid")
    if (
        filters["scoreMin"] is not None
        and filters["scoreMax"] is not None
        and filters["scoreMin"] > filters["scoreMax"]
    ):
        _fail("filters score range invalid")
    if (
        isinstance(filters["topN"], bool)
        or not isinstance(filters["topN"], int)
        or not 1 <= filters["topN"] <= 100
    ):
        _fail("filters topN invalid")
    if filters["sortBy"] not in {"score", "score_gap", "name", "quality_severity"}:
        _fail("filters sortBy invalid")
    if filters["sortOrder"] not in {"asc", "desc"}:
        _fail("filters sortOrder invalid")

    presentation = _exact_dict(
        plan["presentation"],
        {"view", "detailLevel", "includeExplanation", "includeEvidence"},
        "presentation",
    )
    if presentation["view"] not in _VIEWS[plan["intent"]]:
        _fail("presentation view incompatible with intent")
    if presentation["detailLevel"] not in {"compact", "normal", "detailed"}:
        _fail("presentation detailLevel invalid")
    if not isinstance(presentation["includeExplanation"], bool) or not isinstance(
        presentation["includeEvidence"], bool
    ):
        _fail("presentation boolean invalid")

    plan["ambiguities"] = _text_list(plan["ambiguities"], "ambiguities", 12, 300)
    plan["missingFields"] = _text_list(plan["missingFields"], "missingFields", 20, 120)
    return plan


def _is_meta_help_query(user_query):
    normalized = unicodedata.normalize("NFKC", user_query).casefold().strip()
    normalized = re.sub(
        r"[\s\uFF0C\u3002\uFF01\uFF1F\u3001,.!?\uFF1B;\uFF1A:]+",
        "",
        normalized,
    )
    return normalized in _META_HELP_QUERIES


def main(sys_query, query_plan):
    """Return canonical values consumed by the Dify condition and HTTP nodes."""

    turn_ref, page_context, user_query = _parse_envelope(sys_query)
    plan = _parse_plan(query_plan)
    intent = plan["intent"]

    # Assistant identity, capability and usage questions are a controlled
    # product-help surface.  They never enter RAG and never depend on model
    # intent stability.  Keep the public formal intent compatible with the
    # existing Runtime contract while using an internal-only route marker.
    meta_help = _is_meta_help_query(user_query)
    if meta_help:
        plan["intent"] = "general_qa"
        plan["runRef"] = None
        plan["subjects"] = []
        plan["scope"] = {
            "phases": [],
            "loadStates": [],
            "kepMentions": [],
            "keiMentions": [],
            "metricMentions": [],
        }
        plan["presentation"] = {
            "view": "text",
            "detailLevel": "compact",
            "includeExplanation": False,
            "includeEvidence": False,
        }
        plan["ambiguities"] = []
        plan["missingFields"] = []
        intent = "general_qa"

    # Model output cannot override these deterministic collection semantics.
    comparison_all = intent == "comparison" and any(
        phrase in user_query for phrase in _FULL_COMPARISON_PHRASES
    )
    quality_batch = intent == "data_quality" and any(
        phrase in user_query for phrase in _BATCH_QUALITY_PHRASES
    )
    if intent == "run_status":
        active_run_ref = page_context["activeRunRef"]
        if active_run_ref is not None:
            plan["runRef"] = {"mode": "active", "rawMention": active_run_ref}
            plan["missingFields"] = [
                item for item in plan["missingFields"] if item not in {"runRef", "activeRunRef"}
            ]
        else:
            # The MVP does not accept an LLM-selected explicit UUID. The only
            # authoritative run reference is the page context emitted by the
            # server; otherwise the user must first establish that context.
            plan["runRef"] = None
            if "runRef" not in plan["missingFields"]:
                plan["missingFields"].append("runRef")
    if intent in _KNOWLEDGE_INTENTS or comparison_all or quality_batch:
        plan["missingFields"] = []
    elif not plan["missingFields"] and (
        (intent == "comparison" and len(plan["subjects"]) < 2)
        or (intent == "data_quality" and not plan["subjects"])
    ):
        plan["missingFields"] = ["subjects"]

    route = (
        "meta_help"
        if meta_help
        else (
            "clarification"
            if plan["missingFields"]
            else ("knowledge" if intent in _KNOWLEDGE_INTENTS else "tool")
        )
    )
    capability, tool_path = _CAPABILITY.get(intent, (None, None))
    return {
        "turn_ref": turn_ref,
        "page_context_json": json.dumps(
            page_context, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ),
        "user_query": user_query,
        "query_plan_json": json.dumps(
            plan, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ),
        "intent": intent,
        "capability": capability or "",
        "tool_path": tool_path or "",
        "route": route,
        "missing_fields_json": json.dumps(
            plan["missingFields"], ensure_ascii=False, separators=(",", ":")
        ),
    }

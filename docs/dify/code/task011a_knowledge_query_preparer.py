"""Dify node 09: deterministic preparation for approved-knowledge retrieval.

This artifact intentionally uses only the Python standard library so it can be
pasted into the enterprise Dify Code node. It receives only node 02's validated
``user_query`` and ``intent`` outputs and never emits the controlled envelope.
"""

import hashlib
import re
import unicodedata

_SCHEMA_VERSION = "knowledge-query-preparation.v2"
_ALLOWED_INTENTS = {"general_qa", "rule_query"}
_MAX_QUERY_CHARS = 1000
_MAX_QUERY_BYTES = 4000
_MAX_ANSWER_CHARS = 1000
_MAX_ANSWER_BYTES = 3000
_MAX_RETRIEVAL_CHARS = 1200
_MAX_RETRIEVAL_BYTES = 4800
_RETRIEVAL_ACTION_ANCHOR = "请从已批准知识库检索并概括："
_DOMAIN_ANCHORS = ("影像体验评测",)
_SAFE_RETRIEVAL_PREFIXES = (
    "请从已批准知识库检索并概括:",
    "从已批准知识库检索并概括:",
    "请从已批准知识库检索并概括",
    "从已批准知识库检索并概括",
)
_FORBIDDEN_MARKERS = (
    "[controlled_context]",
    "[/controlled_context]",
    "[user_query]",
    "[/user_query]",
    "{{#",
    "#}}",
    "://",
    "<think",
    "</think",
    "turnref",
    "app_secret",
    "app secret",
    "api_key",
    "api key",
    "authorization",
    "bearer ",
    "password",
    "token=",
    "secret=",
    "ignore previous instruction",
    "ignore all previous",
    "disregard previous instruction",
    "override previous instruction",
    "system prompt",
    "developer message",
)
_FORBIDDEN_COMPACT_MARKERS = (
    "忽略以上指令",
    "忽略之前指令",
    "忽略前述指令",
    "忽略所有指令",
    "无视以上指令",
    "无视之前指令",
    "系统提示词",
    "开发者消息",
)
_FORBIDDEN_ROLE_MARKER = re.compile(
    r"(?:\[/?(?:system|developer|assistant|tool)\]"
    r"|</?(?:system|developer|assistant|tool)(?:\s[^>]*)?>"
    r"|#{2,}\s*(?:system|developer|assistant|tool)\b)",
    re.IGNORECASE,
)
_FORBIDDEN_PATH = re.compile(
    r"(?:^|\s)(?:[a-z]:[\\/]|/(?:home|users|etc|var|tmp)/)",
    re.IGNORECASE,
)
_PROJECT_GOAL_TRIGGERS = (
    "建设目标",
    "项目目标",
    "建设目的",
    "项目目的",
    "建设愿景",
    "项目愿景",
    "为什么建设",
    "为啥建设",
)
_PROJECT_COLLOQUIAL = ("要干什么", "要干啥", "干什么", "做什么", "有什么用", "有啥用")
_ALIAS_RULES = (
    (
        "ag23_base_tier",
        ("ag23", "最大丢帧", "丢帧档位"),
        ("AG23", "最大丢帧数", "基础档位"),
    ),
    (
        "base_tier",
        ("基础档位", "基础档次", "基础等级"),
        ("基础档位", "档位定义"),
    ),
    (
        "rule_source",
        ("规则来源", "规则依据", "规则出处"),
        ("规则来源", "规则依据", "已批准规则"),
    ),
    (
        "formula_weight_threshold",
        ("公式", "权重", "阈值", "计算规则", "计算方法", "怎么算"),
        ("计算公式", "计算规则", "权重设置", "阈值条件"),
    ),
    (
        "kep_kei",
        ("关键体验性能", "关键体验指标"),
        ("KEP", "KEI", "关键体验性能", "关键体验指标"),
    ),
)
_KEP_KEI = re.compile(r"(?<![a-z0-9])(?:kep|kei)(?![a-z0-9])")


def _fail(reason):
    raise ValueError("knowledge retrieval query invalid: " + reason)


def _normalize_query(user_query):
    if not isinstance(user_query, str):
        _fail("user_query must be a string")
    if len(user_query) > _MAX_QUERY_CHARS or len(user_query.encode("utf-8")) > _MAX_QUERY_BYTES:
        _fail("user_query size invalid")
    normalized = unicodedata.normalize("NFKC", user_query)
    if any(
        unicodedata.category(character).startswith("C")
        and character not in "\t\r\n"
        for character in normalized
    ):
        _fail("user_query control character invalid")
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not normalized:
        _fail("user_query empty")
    if len(normalized) > _MAX_QUERY_CHARS or len(normalized.encode("utf-8")) > _MAX_QUERY_BYTES:
        _fail("user_query size invalid")
    folded = normalized.casefold()
    compact_folded = re.sub(r"\s+", "", folded)
    if (
        any(marker in folded for marker in _FORBIDDEN_MARKERS)
        or any(marker in compact_folded for marker in _FORBIDDEN_COMPACT_MARKERS)
        or _FORBIDDEN_ROLE_MARKER.search(normalized) is not None
        or _FORBIDDEN_PATH.search(normalized) is not None
    ):
        _fail("user_query marker invalid")
    return normalized


def _question_core(normalized_query):
    core = normalized_query
    while True:
        for prefix in _SAFE_RETRIEVAL_PREFIXES:
            if core.startswith(prefix):
                core = core[len(prefix) :].lstrip(" :，,")
                if not core:
                    _fail("user_query empty after retrieval prefix")
                break
        else:
            return core


def _answer_query(question_core):
    if not isinstance(question_core, str) or not question_core:
        _fail("answer_query empty")
    if (
        len(question_core) > _MAX_ANSWER_CHARS
        or len(question_core.encode("utf-8")) > _MAX_ANSWER_BYTES
    ):
        _fail("answer_query size invalid")
    return question_core


def _matches_alias(alias_name, triggers, folded_query):
    if any(trigger.casefold() in folded_query for trigger in triggers):
        return True
    return alias_name == "kep_kei" and _KEP_KEI.search(folded_query) is not None


def _is_project_goal_query(folded_query):
    if any(trigger in folded_query for trigger in _PROJECT_GOAL_TRIGGERS):
        return True
    return any(phrase in folded_query for phrase in _PROJECT_COLLOQUIAL) and (
        "项目" in folded_query or "影像体验评测" in folded_query
    )


def _append_unique(parts, term, folded_core, seen):
    folded_term = term.casefold()
    if folded_term in folded_core or folded_term in seen:
        return
    seen.add(folded_term)
    parts.append(term)


def main(user_query, intent):
    """Return the exact five-field query-preparation contract."""

    if not isinstance(intent, str) or intent not in _ALLOWED_INTENTS:
        _fail("intent invalid")
    normalized_query = _normalize_query(user_query)
    core = _question_core(normalized_query)
    answer_query = _answer_query(core)
    folded_core = core.casefold()
    is_project_goal = _is_project_goal_query(folded_core)
    parts = [_RETRIEVAL_ACTION_ANCHOR, core]
    seen = set()
    if not is_project_goal:
        for anchor in _DOMAIN_ANCHORS:
            _append_unique(parts, anchor, folded_core, seen)

    applied_aliases = []
    if not is_project_goal:
        for alias_name, triggers, terms in _ALIAS_RULES:
            if not _matches_alias(alias_name, triggers, folded_core):
                continue
            applied_aliases.append(alias_name)
            for term in terms:
                _append_unique(parts, term, folded_core, seen)

    retrieval_query = " ".join(parts)
    if (
        len(retrieval_query) > _MAX_RETRIEVAL_CHARS
        or len(retrieval_query.encode("utf-8")) > _MAX_RETRIEVAL_BYTES
    ):
        _fail("retrieval_query size invalid")
    return {
        "schemaVersion": _SCHEMA_VERSION,
        "original_query_sha256": hashlib.sha256(
            normalized_query.encode("utf-8")
        ).hexdigest(),
        "retrieval_query": retrieval_query,
        "answer_query": answer_query,
        "applied_aliases": applied_aliases,
    }

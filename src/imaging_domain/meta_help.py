"""Deterministic assistant identity/help contract shared by the formal runtime."""

from __future__ import annotations

import re
import unicodedata

from contracts.domain_v1.meta_help import META_HELP_ANSWER as META_HELP_ANSWER

_META_HELP_QUERIES = frozenset(
    {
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
)

_IGNORED_SEPARATORS = re.compile(r"[\s\uFF0C\u3002\uFF01\uFF1F\u3001,.!?\uFF1B;\uFF1A:]+")


def is_meta_help_question(question: str) -> bool:
    """Match only the explicitly approved identity/capability/help questions."""

    normalized = unicodedata.normalize("NFKC", question).casefold().strip()
    normalized = _IGNORED_SEPARATORS.sub("", normalized)
    return normalized in _META_HELP_QUERIES

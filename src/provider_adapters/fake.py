"""Deterministic, zero-network Demo providers."""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import TypeAdapter

from contracts.models import AgentKey, AssistantAnswer, Citation, Intent, ParsedQuery

_RECORDS_ADAPTER = TypeAdapter(dict[str, dict[str, Any]])


def _load_records(fixture_path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = fixture_path or Path(__file__).with_name("fixtures") / "demo_knowledge.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return _RECORDS_ADAPTER.validate_python(raw)


class FakeCitationRegistry:
    """Versioned allow-list built from the controlled Demo knowledge fixture."""

    def __init__(self, fixture_path: Path | None = None) -> None:
        self._citations: dict[tuple[str, str], Citation] = {}
        for record in _load_records(fixture_path).values():
            answer = AssistantAnswer.model_validate(record)
            for citation in answer.citations:
                key = (answer.knowledge_version, citation.knowledge_id)
                existing = self._citations.get(key)
                if existing is not None and existing != citation:
                    raise ValueError("Demo fixture contains conflicting citation metadata")
                self._citations[key] = citation.model_copy(deep=True)

    def resolve(self, *, knowledge_version: str, knowledge_id: str) -> Citation | None:
        citation = self._citations.get((knowledge_version, knowledge_id))
        return citation.model_copy(deep=True) if citation is not None else None

    def validate(self, *, knowledge_version: str, citation: Citation) -> bool:
        registered = self.resolve(
            knowledge_version=knowledge_version,
            knowledge_id=citation.knowledge_id,
        )
        return registered == citation


class FakeModelGateway:
    provider_name = "FakeProvider"
    configured = True

    async def extract_intent(
        self,
        *,
        question: str,
        knowledge_version: str,
        conversation_id: str,
    ) -> ParsedQuery:
        normalized = question.casefold()
        unsupported_terms = ("发布正式报告", "直接发布", "修改规则", "批准规则", "改阈值")
        if any(term in normalized for term in unsupported_terms):
            intent = Intent.UNSUPPORTED
        elif "进度" in normalized or "状态" in normalized:
            intent = Intent.PROGRESS_QUESTION
        elif any(term in normalized for term in ("规则", "阈值", "得分", "分数", "公式", "来源")):
            intent = Intent.RULE_QUESTION
        else:
            intent = Intent.KNOWLEDGE_QUESTION

        entities: dict[str, str | bool] = {
            "mentionsPreCapture": "pre" in normalized or "拍前" in normalized,
            "mentionsCapture": "capture" in normalized or "拍中" in normalized,
            "demoOnly": True,
        }
        return ParsedQuery(
            agent_key=AgentKey.BASIC_QA,
            intent=intent,
            query=question,
            entities=entities,
            knowledge_version=knowledge_version,
            conversation_id=conversation_id,
        )


class FakeDifyGateway:
    provider_name = "FakeProvider"
    configured = True

    def __init__(self, fixture_path: Path | None = None) -> None:
        self._records = _load_records(fixture_path)

    async def answer(
        self,
        *,
        parsed_query: ParsedQuery,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
    ) -> AssistantAnswer:
        del provider_user
        record_key = self._select_record(parsed_query)
        record = dict(self._records[record_key])
        record["traceId"] = trace_id
        record["providerConversationId"] = provider_conversation_id or (
            f"fake-provider-{parsed_query.conversation_id or uuid4().hex}"
        )
        record["providerMessageId"] = f"fake-message-{uuid4().hex}"
        return AssistantAnswer.model_validate(record)

    async def check_ready(self) -> bool:
        return True

    @staticmethod
    def _select_record(parsed_query: ParsedQuery) -> str:
        query = parsed_query.query.casefold()
        if parsed_query.intent is Intent.UNSUPPORTED:
            return "unsupported"
        if "冲突" in query or "两个版本" in query:
            return "conflict"
        if any(term in query for term in ("正式阈值", "具体阈值", "正式分数", "得分", "多少分")):
            return "insufficient"
        if parsed_query.intent is Intent.PROGRESS_QUESTION:
            return "progress"
        if any(term in query for term in ("来源", "规则依据", "规则从哪")):
            return "rule_source"
        if any(term in query for term in ("首期", "覆盖", "pre", "capture", "拍前", "拍中")):
            return "scope"
        return "insufficient"

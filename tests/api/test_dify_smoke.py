"""Regression tests for conclusive, sanitized real-Dify smoke evidence."""

import json
from pathlib import Path

import pytest

from contracts.models import (
    AnswerStatus,
    AssistantAnswer,
    Citation,
    CitationDataStatus,
    ParsedQuery,
)
from provider_adapters import DIFY_CHATFLOW_API_BASE_URL, DIFY_TEST_PROVIDER_NAME
from scripts import dify_smoke

EXPECTED_DATASET = "dataset-allowed"
EXPECTED_KNOWLEDGE_VERSION = "DIFY-UNCLEANED-TEST"


class StubDifyAdapter:
    configured = True
    answer_result: AssistantAnswer
    last_query: str | None = None

    def __init__(self, **_: object) -> None:
        pass

    async def check_ready(self) -> bool:
        return True

    async def answer(
        self,
        *,
        parsed_query: ParsedQuery,
        trace_id: str,
        provider_conversation_id: str | None,
        provider_user: str,
    ) -> AssistantAnswer:
        self.last_query = parsed_query.query
        type(self).last_query = parsed_query.query
        del trace_id, provider_conversation_id, provider_user
        return self.answer_result


def _enable_smoke(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {
        "DIFY_SMOKE_ENABLED": "true",
        "APP_ENV": "dify_test",
        "DIFY_PROVIDER": "dify_test",
        "DIFY_API_BASE_URL": DIFY_CHATFLOW_API_BASE_URL,
        "DIFY_API_KEY": "synthetic-dify-key-for-tests",
        "DIFY_EXPECTED_DATASET_ID": EXPECTED_DATASET,
        "DIFY_KNOWLEDGE_STATUS": "uncleaned_test",
        "KNOWLEDGE_VERSION": EXPECTED_KNOWLEDGE_VERSION,
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def _inconclusive_answer() -> AssistantAnswer:
    return AssistantAnswer(
        status=AnswerStatus.INSUFFICIENT,
        answer="资料不足。",
        citations=[],
        knowledge_version=EXPECTED_KNOWLEDGE_VERSION,
        provider=DIFY_TEST_PROVIDER_NAME,
        provider_conversation_id=None,
        provider_message_id=None,
        limitations=["未证明检索链路。"],
        trace_id="smoke-inconclusive",
        demo_mode=True,
    )


def _conclusive_answer() -> AssistantAnswer:
    citation = Citation(
        knowledge_id="dify:dataset-allowed:document-1:segment-1",
        title="测试命中（未清洗）：测试文档.md",
        source_file="测试文档.md",
        source_locator=(
            "document_id=document-1; segment_id=segment-1；"
            "平台检索定位，不是原始文档正式定位"
        ),
        rule_version=None,
        data_status=CitationDataStatus.UNVERIFIED,
        source_hash=None,
        provider_dataset_id=EXPECTED_DATASET,
        provider_document_id="document-1",
        provider_segment_id="segment-1",
    )
    return AssistantAnswer(
        status=AnswerStatus.UNVERIFIED,
        answer="未清洗测试命中。",
        citations=[citation],
        knowledge_version=EXPECTED_KNOWLEDGE_VERSION,
        provider=DIFY_TEST_PROVIDER_NAME,
        provider_conversation_id="provider-conversation-present",
        provider_message_id="provider-message-present",
        limitations=["非正式结论。"],
        trace_id="smoke-conclusive",
        demo_mode=True,
    )


@pytest.mark.asyncio
async def test_smoke_returns_inconclusive_for_zero_citation_insufficient_answer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _enable_smoke(monkeypatch)
    StubDifyAdapter.answer_result = _inconclusive_answer()
    artifact_path = tmp_path / "smoke-result.json"
    monkeypatch.setattr(dify_smoke, "DifyApiAdapter", StubDifyAdapter)
    monkeypatch.setattr(dify_smoke, "ARTIFACT_PATH", artifact_path)

    assert await dify_smoke.main() == 6

    result = json.loads(artifact_path.read_text(encoding="utf-8"))
    assert result["outcome"] == "inconclusive"
    assert result["answerStatus"] == "insufficient"
    assert result["citationCount"] == 0
    assert result["providerConversationIdPresent"] is False
    assert result["providerMessageIdPresent"] is False
    assert result["allCitationsUseExpectedDataset"] is False


@pytest.mark.asyncio
async def test_smoke_passes_only_with_expected_unverified_retrieval_evidence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _enable_smoke(monkeypatch)
    StubDifyAdapter.answer_result = _conclusive_answer()
    artifact_path = tmp_path / "smoke-result.json"
    monkeypatch.setattr(dify_smoke, "DifyApiAdapter", StubDifyAdapter)
    monkeypatch.setattr(dify_smoke, "ARTIFACT_PATH", artifact_path)

    assert await dify_smoke.main() == 0

    serialized = artifact_path.read_text(encoding="utf-8")
    result = json.loads(serialized)
    assert result["outcome"] == "passed"
    assert result["answerStatus"] == "unverified"
    assert result["citationCount"] == 1
    assert result["providerConversationIdPresent"] is True
    assert result["providerMessageIdPresent"] is True
    assert result["allCitationsUseExpectedDataset"] is True
    assert StubDifyAdapter.last_query == "影像体验打分模型包含哪些核心模块或指标层级？"
    assert "未清洗测试命中" not in serialized
    assert "provider-conversation-present" not in serialized
    assert "provider-message-present" not in serialized

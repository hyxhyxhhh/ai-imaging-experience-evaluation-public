"""Explicit, sanitized real-Dify smoke test for the local dify_test profile."""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.config import Settings  # noqa: E402
from contracts.models import (  # noqa: E402
    AgentKey,
    AnswerStatus,
    AssistantAnswer,
    CitationDataStatus,
    Intent,
    ParsedQuery,
)
from imaging_domain.errors import DomainError  # noqa: E402
from provider_adapters import (  # noqa: E402
    DIFY_TEST_PROVIDER_NAME,
    DIFY_TEST_USER,
    DifyApiAdapter,
)

ARTIFACT_PATH = ROOT / "tests" / "artifacts" / "dify-test" / "smoke-result.json"
SMOKE_QUERY = "影像体验打分模型包含哪些核心模块或指标层级？"


def _enabled(name: str) -> bool:
    return os.getenv(name, "").casefold() in {"1", "true", "yes", "on"}


def _is_conclusive_smoke_answer(
    answer: AssistantAnswer,
    *,
    expected_dataset_id: str,
    expected_knowledge_version: str,
) -> bool:
    return bool(
        answer.status is AnswerStatus.UNVERIFIED
        and answer.provider == DIFY_TEST_PROVIDER_NAME
        and answer.demo_mode is True
        and answer.knowledge_version == expected_knowledge_version
        and answer.provider_conversation_id
        and answer.provider_message_id
        and answer.citations
        and all(
            citation.data_status is CitationDataStatus.UNVERIFIED
            and citation.provider_dataset_id == expected_dataset_id
            for citation in answer.citations
        )
    )


def _write_sanitized_result(
    answer: AssistantAnswer,
    *,
    expected_dataset_id: str,
    outcome: str,
) -> None:
    has_citations = bool(answer.citations)
    result = {
        "recordedAt": datetime.now(UTC).isoformat(),
        "outcome": outcome,
        "provider": answer.provider,
        "readiness": True,
        "answerStatus": answer.status.value,
        "citationCount": len(answer.citations),
        "providerConversationIdPresent": bool(answer.provider_conversation_id),
        "providerMessageIdPresent": bool(answer.provider_message_id),
        "allCitationsUseExpectedDataset": has_citations
        and all(
            citation.provider_dataset_id == expected_dataset_id
            for citation in answer.citations
        ),
        "rawAnswerOrRetrieverContentRecorded": False,
    }
    ARTIFACT_PATH.parent.mkdir(parents=True, exist_ok=True)
    ARTIFACT_PATH.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


async def main() -> int:
    if not _enabled("DIFY_SMOKE_ENABLED"):
        print("Dify smoke disabled; set DIFY_SMOKE_ENABLED=true in the ignored local .env.")
        return 2

    settings = Settings.from_env()
    if not settings.dify_test_profile_enabled:
        print("Dify smoke blocked: the explicit dify_test profile is not enabled.")
        return 2

    adapter = DifyApiAdapter(
        api_base_url=settings.dify_api_base_url,
        api_key=settings.dify_api_key,
        expected_dataset_id=settings.dify_expected_dataset_id,
        knowledge_status=settings.dify_knowledge_status,
    )
    if not adapter.configured:
        print("Dify smoke blocked: local Dify configuration is incomplete or outside the contract.")
        return 2
    if not await adapter.check_ready():
        print("Dify smoke failed: readiness contract was not satisfied.")
        return 3

    query = ParsedQuery(
        agent_key=AgentKey.BASIC_QA,
        intent=Intent.KNOWLEDGE_QUESTION,
        query=SMOKE_QUERY,
        entities={"smokeTest": True},
        knowledge_version=settings.knowledge_version,
        conversation_id="local-dify-smoke",
    )
    try:
        answer = await adapter.answer(
            parsed_query=query,
            trace_id=f"smoke-{uuid4().hex}",
            provider_conversation_id=None,
            provider_user=DIFY_TEST_USER,
        )
    except DomainError as exc:
        print(f"Dify smoke failed with sanitized code: {exc.code}")
        return 4
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        print(f"Dify smoke failed with exception type: {type(exc).__name__}")
        return 5

    conclusive = _is_conclusive_smoke_answer(
        answer,
        expected_dataset_id=settings.dify_expected_dataset_id,
        expected_knowledge_version=settings.knowledge_version,
    )
    _write_sanitized_result(
        answer,
        expected_dataset_id=settings.dify_expected_dataset_id,
        outcome="passed" if conclusive else "inconclusive",
    )
    if not conclusive:
        print("Dify smoke inconclusive: response did not prove the retrieval contract.")
        return 6
    print(f"Dify smoke passed; sanitized evidence written to {ARTIFACT_PATH.name}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

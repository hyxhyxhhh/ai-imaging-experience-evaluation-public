"""Pydantic contract hard gates."""

import pytest
from pydantic import ValidationError

from contracts.business import (
    BusinessCapabilityResult,
    BusinessResultSnapshot,
    BusinessResultStatus,
    ClarificationData,
    ScoreOverviewData,
)
from contracts.models import AssistantAnswer, Citation, ParsedQuery
from contracts.orchestration import (
    AssistantPayload,
    AssistantPayloadStatus,
    ControlledPageContext,
    QueryPlan,
)


def test_parsed_query_rejects_unknown_agent_key() -> None:
    with pytest.raises(ValidationError):
        ParsedQuery.model_validate(
            {
                "agentKey": "unknown_agent",
                "intent": "knowledge_question",
                "query": "测试",
                "entities": {},
                "knowledgeVersion": "DEMO",
                "conversationId": None,
            }
        )


def test_parsed_query_accepts_planned_agent_keys_without_changing_basic_qa() -> None:
    assert (
        ParsedQuery.model_validate(
            {
                "agentKey": "basic_qa",
                "intent": "knowledge_question",
                "query": "测试",
                "entities": {},
                "knowledgeVersion": "DEMO",
                "conversationId": None,
            }
        ).agent_key.value
        == "basic_qa"
    )
    assert (
        ParsedQuery.model_validate(
            {
                "agentKey": "report_draft",
                "intent": "knowledge_question",
                "query": "测试",
                "entities": {},
                "knowledgeVersion": "DEMO",
                "conversationId": None,
            }
        ).agent_key.value
        == "report_draft"
    )


def test_success_answer_requires_citation() -> None:
    with pytest.raises(ValidationError, match="successful answer"):
        AssistantAnswer.model_validate(
            {
                "status": "success",
                "answer": "没有引用的答案不得成功。",
                "citations": [],
                "knowledgeVersion": "DEMO",
                "provider": "FakeProvider",
                "providerConversationId": "fake-conv",
                "providerMessageId": "fake-message",
                "limitations": [],
                "traceId": "req-test",
                "demoMode": True,
            }
        )


def test_contract_serializes_public_json_as_camel_case() -> None:
    query = ParsedQuery.model_validate(
        {
            "agentKey": "basic_qa",
            "intent": "knowledge_question",
            "query": "首期覆盖什么？",
            "entities": {},
            "knowledgeVersion": "DEMO",
            "conversationId": None,
        }
    )
    payload = query.model_dump(mode="json", by_alias=True)
    assert payload["agentKey"] == "basic_qa"
    assert "agent_key" not in payload


def test_unverified_citation_requires_provider_provenance_and_no_rule_version() -> None:
    citation = Citation.model_validate(
        {
            "knowledgeId": "dify-segment-stable",
            "title": "测试命中（未清洗）：文档",
            "sourceFile": "文档.md",
            "sourceLocator": "document_id=doc; segment_id=segment；平台检索定位",
            "ruleVersion": None,
            "dataStatus": "unverified",
            "sourceHash": None,
            "providerDatasetId": "dataset",
            "providerDocumentId": "doc",
            "providerSegmentId": "segment",
        }
    )
    assert citation.rule_version is None

    with pytest.raises(ValidationError, match="cannot claim a rule version"):
        Citation.model_validate(
            {
                **citation.model_dump(mode="json", by_alias=True),
                "ruleVersion": "fabricated-version",
            }
        )


def test_query_plan_v1_rejects_unknown_fields_and_oversized_mentions() -> None:
    query_plan = QueryPlan.model_validate(
        {
            "schemaVersion": "query-plan.v1",
            "intent": "comparison",
            "runRef": {"mode": "active", "rawMention": "这次"},
            "subjects": [
                {"rawMention": "Synthetic-A", "role": "subject"},
                {"rawMention": "Synthetic-B", "role": "competitor"},
            ],
            "scope": {
                "phases": [],
                "loadStates": [],
                "kepMentions": [],
                "keiMentions": [],
                "metricMentions": [],
            },
            "filters": {
                "scoreMin": None,
                "scoreMax": None,
                "topN": 10,
                "sortBy": "score",
                "sortOrder": "desc",
            },
            "presentation": {
                "view": "comparison_chart",
                "detailLevel": "normal",
                "includeExplanation": True,
                "includeEvidence": True,
            },
            "ambiguities": [],
            "missingFields": [],
        }
    )
    assert query_plan.schema_version == "query-plan.v1"

    with pytest.raises(ValidationError):
        QueryPlan.model_validate(
            {
                **query_plan.model_dump(mode="json", by_alias=True),
                "providerRawOutput": {"not": "allowed"},
            }
        )
    with pytest.raises(ValidationError):
        QueryPlan.model_validate(
            {
                **query_plan.model_dump(mode="json", by_alias=True),
                "ambiguities": ["x" * 301],
            }
        )


def test_assistant_payload_requires_versioned_typed_result_reference() -> None:
    payload = AssistantPayload.model_validate(
        {
            "schemaVersion": "assistant-payload.v1",
            "turnRef": "turn-synthetic-contract-001",
            "intent": "score_overview",
            "status": "ok",
            "uiView": "score_overview",
            "resultRef": "score-synthetic-001",
            "contextUpdates": {"selectedScoreResultId": "score-synthetic-001"},
        }
    )
    assert payload.result_ref == "score-synthetic-001"

    with pytest.raises(ValidationError):
        AssistantPayload.model_validate(
            {
                "schemaVersion": "assistant-payload.v0",
                "turnRef": "turn-synthetic-contract-001",
                "intent": "score_overview",
                "status": "ok",
                "uiView": "score_overview",
                "resultRef": "score-synthetic-001",
            }
        )
    with pytest.raises(ValidationError, match="requires resultRef"):
        AssistantPayload.model_validate(
            {
                "schemaVersion": "assistant-payload.v1",
                "turnRef": "turn-synthetic-contract-001",
                "intent": "comparison",
                "status": "ok",
                "uiView": "comparison_chart",
            }
        )
    with pytest.raises(ValidationError, match="intent and uiView"):
        AssistantPayload.model_validate(
            {
                "schemaVersion": "assistant-payload.v1",
                "turnRef": "turn-synthetic-contract-001",
                "intent": "score_overview",
                "status": "ok",
                "uiView": "text",
            }
        )
    with pytest.raises(ValidationError, match="knowledge intent"):
        AssistantPayload.model_validate(
            {
                "schemaVersion": "assistant-payload.v1",
                "turnRef": "turn-synthetic-contract-001",
                "intent": "rule_query",
                "status": "ok",
                "uiView": "rule_answer",
                "resultRef": "score-synthetic-001",
            }
        )


@pytest.mark.parametrize("status", ["insufficient", "failed"])
def test_non_display_payload_statuses_reject_business_results(status: str) -> None:
    with pytest.raises(ValidationError, match="cannot bind a resultRef"):
        AssistantPayload.model_validate(
            {
                "schemaVersion": "assistant-payload.v1",
                "turnRef": "turn-non-display-contract-001",
                "intent": "score_overview",
                "status": status,
                "uiView": "score_overview",
                "resultRef": "score-must-not-display-001",
            }
        )


def test_formal_conflict_is_knowledge_only_and_cannot_bind_result_state() -> None:
    valid = AssistantPayload.model_validate(
        {
            "schemaVersion": "assistant-payload.v1",
            "turnRef": "turn-knowledge-conflict-001",
            "intent": "rule_query",
            "status": "conflict",
            "uiView": "text",
            "resultRef": None,
            "contextUpdates": {},
        }
    )
    assert valid.status is AssistantPayloadStatus.CONFLICT
    with pytest.raises(ValidationError, match="only valid for a knowledge intent"):
        AssistantPayload.model_validate(
            {
                "schemaVersion": "assistant-payload.v1",
                "turnRef": "turn-business-conflict-001",
                "intent": "score_overview",
                "status": "conflict",
                "uiView": "text",
                "resultRef": None,
                "contextUpdates": {},
            }
        )
    with pytest.raises(ValidationError, match="conflict cannot bind"):
        AssistantPayload.model_validate(
            {
                "schemaVersion": "assistant-payload.v1",
                "turnRef": "turn-knowledge-conflict-002",
                "intent": "general_qa",
                "status": "conflict",
                "uiView": "text",
                "resultRef": "score-forbidden-conflict-001",
                "contextUpdates": {},
            }
        )


def test_clarification_payload_only_allows_text_result() -> None:
    with pytest.raises(ValidationError, match="clarification_required requires text"):
        AssistantPayload.model_validate(
            {
                "schemaVersion": "assistant-payload.v1",
                "turnRef": "turn-clarification-contract-001",
                "intent": "score_overview",
                "status": "clarification_required",
                "uiView": "score_overview",
                "resultRef": "score-must-not-display-001",
            }
        )

    with pytest.raises(ValidationError, match="clarification_required cannot bind"):
        AssistantPayload.model_validate(
            {
                "schemaVersion": "assistant-payload.v1",
                "turnRef": "turn-clarification-contract-002",
                "intent": "score_overview",
                "status": "clarification_required",
                "uiView": "text",
                "resultRef": "score-must-not-display-002",
                "contextUpdates": {},
            }
        )


def test_non_ok_business_contracts_cannot_carry_displayable_score_data() -> None:
    with pytest.raises(ValidationError, match="ClarificationData"):
        BusinessResultSnapshot(
            result_ref="score-must-not-display-001",
            turn_ref="turn-clarification-contract-001",
            source_capability="score_query",
            query_intent="score_overview",
            status=BusinessResultStatus.CLARIFICATION_REQUIRED,
            ui_view="score_overview",
            title="Synthetic invalid clarification",
            synthetic=True,
            data=ScoreOverviewData(
                label="Synthetic invalid score",
                value=99,
                scale=100,
                summary="Must never be displayed",
            ),
            generated_at="2026-08-06T00:00:00Z",
        )


def test_clarification_snapshot_cannot_carry_evidence_refs() -> None:
    with pytest.raises(ValidationError, match="cannot carry evidenceRefs"):
        BusinessResultSnapshot.model_validate(
            {
                "resultRef": "clarification-with-evidence-001",
                "turnRef": "turn-clarification-evidence-001",
                "sourceCapability": "context_read",
                "queryIntent": "general_qa",
                "status": "clarification_required",
                "uiView": "text",
                "title": "Synthetic clarification",
                "synthetic": True,
                "data": {
                    "kind": "clarification",
                    "prompt": "Synthetic prompt",
                    "missingFields": ["subject"],
                },
                "evidenceRefs": [
                    {
                        "evidenceId": "evidence-must-not-pass",
                        "kind": "workbook_source",
                        "sourceRef": "workbook-source-must-not-pass",
                        "locator": "sheet=raw;row=99",
                    }
                ],
                "generatedAt": "2026-08-06T00:00:00Z",
            }
        )

    with pytest.raises(ValidationError, match="cannot create a result snapshot"):
        BusinessResultSnapshot(
            result_ref="score-insufficient-001",
            turn_ref="turn-insufficient-contract-001",
            source_capability="score_query",
            query_intent="score_overview",
            status=BusinessResultStatus.INSUFFICIENT,
            ui_view="text",
            title="Synthetic invalid insufficient result",
            synthetic=True,
            data=ClarificationData(prompt="Synthetic", missing_fields=["subject"]),
            generated_at="2026-08-06T00:00:00Z",
        )

    with pytest.raises(ValidationError, match="clarification_required requires text"):
        BusinessCapabilityResult(
            turn_ref="turn-tool-clarification-001",
            source_capability="score_query",
            query_intent="score_overview",
            status="clarification_required",
            result_ref="score-must-not-display-001",
            ui_view="score_overview",
        )

    with pytest.raises(ValidationError, match="cannot bind a resultRef"):
        BusinessCapabilityResult(
            turn_ref="turn-tool-insufficient-001",
            source_capability="score_query",
            query_intent="score_overview",
            status="insufficient",
            result_ref="score-must-not-display-001",
            ui_view="text",
        )


def test_controlled_page_context_rejects_arbitrary_frontend_objects() -> None:
    context = ControlledPageContext.model_validate(
        {
            "schemaVersion": "page-context.v1",
            "activeRunRef": "run-synthetic-001",
            "selectedSubjectRefs": ["subject-synthetic-a"],
        }
    )
    assert context.active_run_ref == "run-synthetic-001"
    with pytest.raises(ValidationError):
        ControlledPageContext.model_validate(
            {
                **context.model_dump(mode="json", by_alias=True),
                "workbookRows": [{"private": "must-not-pass"}],
            }
        )


def test_business_result_contracts_limit_rows_and_bind_view_to_typed_data() -> None:
    result = BusinessCapabilityResult.model_validate(
        {
            "turnRef": "turn-synthetic-business-001",
            "sourceCapability": "quality_query",
            "queryIntent": "data_quality",
            "status": "ok",
            "resultRef": "quality-synthetic-001",
            "summaryFacts": {"fixture": "synthetic"},
            "previewRows": [],
            "evidenceRefs": [],
            "contextUpdates": {"selectedView": "quality_summary"},
            "uiView": "quality_summary",
        }
    )
    assert result.schema_version == "business-capability-result.v1"
    with pytest.raises(ValidationError):
        BusinessCapabilityResult.model_validate(
            {
                **result.model_dump(mode="json", by_alias=True),
                "previewRows": [{"values": {"row": index}} for index in range(21)],
            }
        )

    with pytest.raises(ValidationError, match="does not match uiView"):
        BusinessResultSnapshot.model_validate(
            {
                "resultRef": "comparison-synthetic-001",
                "turnRef": "turn-synthetic-business-001",
                "sourceCapability": "comparison_query",
                "queryIntent": "comparison",
                "status": "ok",
                "uiView": "score_overview",
                "title": "Synthetic comparison",
                "synthetic": True,
                "data": {
                    "kind": "comparison_chart",
                    "metricLabel": "Synthetic metric",
                    "unit": "synthetic-unit",
                    "series": [{"subject": "Synthetic-A", "value": 1}],
                },
                "generatedAt": "2026-08-05T00:00:00Z",
            }
        )

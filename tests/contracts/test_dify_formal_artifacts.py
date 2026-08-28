"""Formal Dify handoff schemas are deterministic and contain no deployment secrets."""

import json
import runpy
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

from contracts.orchestration import QueryPlan
from scripts.export_dify_formal_contracts import OUTPUT_DIR, render_artifacts

ROOT = Path(__file__).resolve().parents[2]
VALIDATOR = ROOT / "docs" / "dify" / "code" / "task005c_query_plan_validator.py"
BUSINESS_WRAPPER = ROOT / "docs" / "dify" / "code" / "task005c_business_output_wrapper.py"


def _validator() -> Callable[[str, object], dict[str, object]]:
    return cast(
        Callable[[str, object], dict[str, object]],
        runpy.run_path(str(VALIDATOR))["main"],
    )


def _complete_plan(*, intent: str = "general_qa") -> dict[str, object]:
    view = {
        "general_qa": "text",
        "rule_query": "rule_answer",
        "comparison": "comparison_chart",
        "data_quality": "quality_summary",
        "run_status": "run_status",
    }.get(intent, "score_overview")
    return {
        "schemaVersion": "query-plan.v1",
        "intent": intent,
        "runRef": None,
        "subjects": [],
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
            "view": view,
            "detailLevel": "normal",
            "includeExplanation": True,
            "includeEvidence": True,
        },
        "ambiguities": [],
        "missingFields": [],
    }


def _envelope(
    question: str,
    *,
    active_run_ref: str | None = None,
    turn_ref: str = "turn-artifact-001",
) -> str:
    context: dict[str, object] = {
        "schemaVersion": "page-context.v1",
        "activeRunRef": active_run_ref,
        "selectedSubjectRefs": [],
        "selectedComparisonRef": None,
        "selectedScoreResultRef": None,
        "selectedView": None,
    }
    return (
        "[CONTROLLED_CONTEXT]\n"
        "contractVersion=assistant-payload.v1\n"
        f"turnRef={turn_ref}\n"
        f"pageContext={json.dumps(context, separators=(',', ':'))}\n"
        "[/CONTROLLED_CONTEXT]\n"
        "[USER_QUERY]\n"
        f"{question}\n"
        "[/USER_QUERY]"
    )


def test_query_plan_does_not_delegate_authoritative_turn_reference_to_llm() -> None:
    schema = json.loads(render_artifacts()["query-plan.schema.json"])
    properties = schema["properties"]
    assert "turnRef" not in properties
    assert schema["required"] == ["intent"]


def test_shared_query_plan_v1_preserves_defaults_while_formal_node_requires_full_shape() -> None:
    complete: dict[str, object] = {
        "schemaVersion": "query-plan.v1",
        "intent": "general_qa",
        "runRef": None,
        "subjects": [],
        "scope": {
            "phases": [],
            "loadStates": [],
            "kepMentions": ["KEP"],
            "keiMentions": ["KEI"],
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
            "view": "text",
            "detailLevel": "normal",
            "includeExplanation": True,
            "includeEvidence": True,
        },
        "ambiguities": [],
        "missingFields": [],
    }
    assert QueryPlan.model_validate(complete).missing_fields == []
    historical = QueryPlan.model_validate({"intent": "general_qa"})
    assert historical.schema_version == "query-plan.v1"
    assert historical.scope.phases == []
    assert historical.filters.top_n == 10
    assert historical.presentation.view.value == "text"
    incomplete = dict(complete)
    incomplete.pop("filters")
    assert QueryPlan.model_validate(incomplete).filters.top_n == 10
    with pytest.raises(ValueError, match="query plan invalid"):
        _validator()(_envelope("KEP 和 KEI 是什么？"), incomplete)


def test_node02_discards_provider_private_reasoning_before_query_plan_validation() -> None:
    plan = _complete_plan()
    provider_text = (
        "<think>private provider reasoning that must never cross the node boundary</think>\n"
        + json.dumps(plan, ensure_ascii=False)
    )

    result = _validator()(_envelope("KEP 和 KEI 分别是什么？"), provider_text)

    assert result["route"] == "knowledge"
    assert "private provider reasoning" not in json.dumps(result)


@pytest.mark.parametrize(
    "provider_text",
    [
        "<think>unterminated private reasoning",
        json.dumps(_complete_plan()) + "<think>trailing private reasoning</think>",
    ],
)
def test_node02_rejects_malformed_or_trailing_private_reasoning(provider_text: str) -> None:
    with pytest.raises(ValueError, match="query plan private reasoning invalid"):
        _validator()(_envelope("KEP 和 KEI 分别是什么？"), provider_text)


def test_formal_output_schema_is_exact_direct_reply_contract() -> None:
    schema = json.loads(render_artifacts()["formal-chat-output.schema.json"])
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"assistantPayload", "publicAnswer"}
    assert set(schema["properties"]) == {
        "schemaVersion",
        "assistantPayload",
        "publicAnswer",
    }


def test_formal_dify_artifacts_are_deterministic_and_current() -> None:
    first = render_artifacts()
    assert first == render_artifacts()
    assert {path.name: path.read_bytes() for path in OUTPUT_DIR.glob("*.json")} == first


def test_formal_dify_artifacts_have_no_server_or_secret_material() -> None:
    forbidden = (
        b"server",
        b"Authorization",
        b"Bearer ",
        b"DIFY_API_KEY",
        b"DIFY_TOOL_API_TOKEN",
        b"trycloudflare.com",
    )
    for content in render_artifacts().values():
        assert all(value not in content for value in forbidden)
    business_wrapper = BUSINESS_WRAPPER.read_bytes()
    assert all(value not in business_wrapper for value in forbidden)


def test_chatflow_blueprint_matches_performance_v2_target_graph_exactly() -> None:
    blueprint = json.loads(render_artifacts()["task005c-chatflow-blueprint.json"])
    assert blueprint["schemaVersion"] == "task005c-chatflow-blueprint.v6"
    assert blueprint["nodeCount"] == 16
    assert blueprint["edgeCount"] == 15
    assert blueprint["datasetId"] == "afdc4fa9-818c-44d2-a481-f0ec9ed05442"
    assert [node["id"] for node in blueprint["nodes"]] == [
        "5000000000001",
        "5000000000002",
        "5000000000003",
        "5000000000004",
        "5000000000009",
        "5000000000010",
        "5000000000014",
        "5000000000011",
        "5000000000012",
        "5000000000013",
        "5000000000020",
        "5000000000021",
        "5000000000022",
        "5000000000023",
        "5000000000080",
        "5000000000081",
    ]
    assert [node["title"] for node in blueprint["nodes"]] == [
        "00_开始",
        "01_问题理解",
        "02_契约校验与路由准备",
        "03_意图路由",
        "09_知识检索查询准备",
        "10_正式知识检索",
        "10A_知识上下文裁剪",
        "11_知识解释",
        "12_知识输出封装",
        "99A_知识回答",
        "20_业务能力调用",
        "21_业务事实解释",
        "22_业务输出封装",
        "99B_业务回答",
        "80_受控澄清",
        "99C_澄清回答",
    ]
    assert blueprint["model"] == "Deepseek-v4-flash"
    assert [node["type"] for node in blueprint["nodes"]] == [
        "start",
        "llm",
        "code",
        "if-else",
        "code",
        "knowledge-retrieval",
        "code",
        "llm",
        "code",
        "answer",
        "http-request",
        "llm",
        "code",
        "answer",
        "code",
        "answer",
    ]
    assert blueprint["edges"] == [
        {"source": "5000000000001", "target": "5000000000002", "sourceHandle": "source"},
        {"source": "5000000000002", "target": "5000000000003", "sourceHandle": "source"},
        {"source": "5000000000003", "target": "5000000000004", "sourceHandle": "source"},
        {"source": "5000000000004", "target": "5000000000009", "sourceHandle": "true"},
        {"source": "5000000000009", "target": "5000000000010", "sourceHandle": "source"},
        {"source": "5000000000010", "target": "5000000000014", "sourceHandle": "source"},
        {"source": "5000000000014", "target": "5000000000011", "sourceHandle": "source"},
        {"source": "5000000000011", "target": "5000000000012", "sourceHandle": "source"},
        {"source": "5000000000012", "target": "5000000000013", "sourceHandle": "source"},
        {"source": "5000000000004", "target": "5000000000020", "sourceHandle": "tool"},
        {"source": "5000000000020", "target": "5000000000021", "sourceHandle": "source"},
        {"source": "5000000000021", "target": "5000000000022", "sourceHandle": "source"},
        {"source": "5000000000022", "target": "5000000000023", "sourceHandle": "source"},
        {"source": "5000000000004", "target": "5000000000080", "sourceHandle": "false"},
        {"source": "5000000000080", "target": "5000000000081", "sourceHandle": "source"},
    ]
    assert blueprint["systemTemplateVariables"] == ["{{#sys.query#}}", "{{#sys.user_id#}}"]
    assert blueprint["selectorVariables"] == [
        ["5000000000001", "sys.query"],
        ["5000000000001", "sys.user_id"],
        ["5000000000003", "user_query"],
        ["5000000000003", "intent"],
        ["5000000000009", "retrieval_query"],
        ["5000000000009", "answer_query"],
        ["5000000000014", "context_text"],
        ["5000000000014", "response_mode"],
        ["5000000000014", "answer_plan_json"],
        ["5000000000020", "body"],
        ["5000000000020", "status_code"],
        ["5000000000021", "text"],
        ["5000000000022", "result"],
    ]
    assert blueprint["workflowOutput"] == "workflow_finished.data.outputs.answer"
    assert blueprint["routeConditions"] == {
        "knowledge": "route == knowledge",
        "tool": "route == tool",
        "metaHelp": "route == meta_help -> ELSE",
        "clarification": "route == clarification -> ELSE",
    }
    assert blueprint["publicResponseModes"] == [
        "exact_fact",
        "definition",
        "relation",
        "formula_rule",
        "list",
        "comparison",
        "explanation",
        "summary",
        "analysis",
    ]
    assert blueprint["publicReasoningPolicy"] == {
        "forbidden": ["chain_of_thought", "agent_thought", "hidden_prompt", "provider_raw"],
        "knowledgeFacts": "retrieval_only",
        "knowledgeInferenceLabel": "模型归纳",
        "toolFacts": "immutable",
        "businessNumbers": "postgresql_snapshot_only",
    }
    assert blueprint["queryPlanner"] == {
        "nodeId": "5000000000002",
        "promptArtifact": "docs/dify/prompts/task005c-query-plan-v2.md",
        "outputContract": "query-plan.v1",
        "inputSelector": ["5000000000001", "sys.query"],
    }
    assert blueprint["knowledgeQueryPreparation"] == {
        "schemaVersion": "knowledge-query-preparation.v3",
        "nodeId": "5000000000009",
        "artifact": "docs/dify/code/task011a_knowledge_query_preparer.py",
        "contractArtifact": ("docs/dify/contracts/knowledge-query-preparation.schema.json"),
        "inputSelectors": {
            "user_query": ["5000000000003", "user_query"],
            "intent": ["5000000000003", "intent"],
        },
        "outputFields": [
            "schemaVersion",
            "original_query_sha256",
            "retrieval_query",
            "answer_query",
            "applied_aliases",
        ],
        "allowedIntents": ["general_qa", "rule_query"],
        "retrievalPolicy": "normalized_original_query_unless_ab_proven",
        "retrievalQuerySelector": ["5000000000009", "retrieval_query"],
        "answerQuestionSelector": ["5000000000009", "answer_query"],
    }
    assert blueprint["businessOutputWrapper"] == {
        "schemaVersion": "business-output-wrapper.v1",
        "nodeId": "5000000000022",
        "artifact": "docs/dify/code/task005c_business_output_wrapper.py",
        "formalOutputContractArtifact": ("docs/dify/contracts/formal-chat-output.schema.json"),
        "inputSelectors": {
            "body": ["5000000000020", "body"],
            "public_answer": ["5000000000021", "text"],
            "turn_ref": ["5000000000003", "turn_ref"],
            "intent": ["5000000000003", "intent"],
            "status_code": ["5000000000020", "status_code"],
        },
        "outputFields": ["result"],
        "directReplySelector": ["5000000000022", "result"],
        "acceptedToolStatuses": ["ok", "insufficient", "failed"],
        "modelPublicAnswerPolicy": "validated_then_discarded",
        "businessFacts": "tool_response_only",
    }
    assert blueprint["knowledgeOutputWrapper"] == {
        "schemaVersion": "knowledge-output-wrapper.v1",
        "nodeId": "5000000000012",
        "artifact": "docs/dify/code/task005c_knowledge_output_wrapper.py",
        "inputSelectors": {
            "answer": ["5000000000011", "text"],
            "resources": ["5000000000010", "result"],
            "turn_ref": ["5000000000003", "turn_ref"],
            "intent": ["5000000000003", "intent"],
            "evidence_scope": ["5000000000014", "evidence_scope"],
        },
        "successViewByIntent": {
            "general_qa": "text",
            "rule_query": "rule_answer",
        },
        "outputFields": ["result"],
    }
    assert blueprint["knowledgeContextCompaction"] == {
        "schemaVersion": "knowledge-context-compaction.v1",
        "nodeId": "5000000000014",
        "artifact": "docs/dify/code/task_dify_knowledge_context_compactor.py",
        "inputSelectors": {
            "resources": ["5000000000010", "result"],
            "answer_query": ["5000000000009", "answer_query"],
            "intent": ["5000000000003", "intent"],
        },
        "outputFields": [
            "context_text",
            "response_mode",
            "question_type",
            "answer_intent",
            "answer_depth",
            "answer_plan_json",
            "input_count",
            "output_count",
            "duplicate_count",
            "truncated_count",
            "context_chars",
            "evidence_scope",
            "target_stage",
            "matching_stage_count",
            "target_mode",
            "matching_mode_count",
            "matching_target_count",
        ],
        "responseModes": [
            "exact_fact",
            "definition",
            "relation",
            "formula_rule",
            "list",
            "comparison",
            "explanation",
            "summary",
            "analysis",
        ],
        "maxResources": 4,
        "maxContextChars": 24000,
    }
    assert blueprint["knowledgeExplainer"] == {
        "nodeId": "5000000000011",
        "promptArtifact": "docs/dify/prompts/task-dify-knowledge-explainer-v2.md",
        "handoffProtocol": "knowledge-handoff.v1-single-header-eof-body",
        "reasoningMode": "disabled",
        "promptContextSelector": ["5000000000014", "context_text"],
        "citationContextSelector": ["5000000000010", "result"],
        "responseModeSelector": ["5000000000014", "response_mode"],
        "answerPlanSelector": ["5000000000014", "answer_plan_json"],
        "questionSelector": ["5000000000009", "answer_query"],
    }
    assert blueprint["clarificationOrMetaHelp"] == {
        "schemaVersion": "clarification-meta-help.v1",
        "nodeId": "5000000000080",
        "artifact": "docs/dify/code/task005c_clarification_or_meta_help.py",
        "metaHelpRoute": "route == meta_help -> ELSE",
        "formalIntent": "general_qa",
        "retrievalPolicy": "bypass",
        "outputFields": ["result"],
    }
    knowledge = _validator()(_envelope("KEP 和 KEI 分别是什么？"), _complete_plan())
    assert knowledge["route"] == "knowledge"


@pytest.mark.parametrize(
    "question",
    [
        "你是谁",
        "你能做什么？",
        "怎么使用这个助手",
        "你可以回答哪些问题？",
        "请介绍一下你自己。",
    ],
)
def test_node02_routes_controlled_meta_help_without_rag(question: str) -> None:
    forged_plan = _complete_plan(intent="rule_query")
    forged_plan["subjects"] = [{"rawMention": "forged", "role": "subject"}]
    forged_plan["scope"] = {
        "phases": ["forged"],
        "loadStates": [],
        "kepMentions": [],
        "keiMentions": [],
        "metricMentions": [],
    }
    result = _validator()(_envelope(question), forged_plan)
    normalized = json.loads(cast(str, result["query_plan_json"]))

    assert result["route"] == "meta_help"
    assert result["intent"] == "general_qa"
    assert result["capability"] == ""
    assert result["tool_path"] == ""
    assert normalized["intent"] == "general_qa"
    assert normalized["subjects"] == []
    assert normalized["scope"] == {
        "phases": [],
        "loadStates": [],
        "kepMentions": [],
        "keiMentions": [],
        "metricMentions": [],
    }
    assert normalized["presentation"] == {
        "view": "text",
        "detailLevel": "compact",
        "includeExplanation": False,
        "includeEvidence": False,
    }


@pytest.mark.parametrize(
    "question",
    [
        "请简要说明影像体验评测项目的核心目标",
        "人像大师拍后预览帧率的标准是多少？",
        "为什么拍后预览流畅度会影响影像体验？",
    ],
)
def test_node02_keeps_business_knowledge_questions_on_rag(question: str) -> None:
    result = _validator()(_envelope(question), _complete_plan())
    assert result["route"] == "knowledge"


@pytest.mark.parametrize(
    ("question", "intent", "forged_missing", "expected_route"),
    [
        ("对比全部机型的最大丢帧数基础档位", "comparison", ["subjects"], "tool"),
        ("所有对象按同一指标对比", "comparison", ["至少两个对象"], "tool"),
        ("检查这批基础档位数据有哪些质量问题", "data_quality", ["subjects"], "tool"),
        ("检查当前数据的质量", "data_quality", ["数据对象"], "tool"),
        ("帮我对比一下", "comparison", [], "clarification"),
        ("检查质量", "data_quality", [], "clarification"),
    ],
)
def test_node02_deterministically_normalizes_collection_semantics(
    question: str,
    intent: str,
    forged_missing: list[str],
    expected_route: str,
) -> None:
    plan = _complete_plan(intent=intent)
    plan["missingFields"] = forged_missing
    result = _validator()(_envelope(question), plan)
    assert result["route"] == expected_route
    normalized = json.loads(cast(str, result["query_plan_json"]))
    if expected_route == "tool":
        assert normalized["missingFields"] == []
    else:
        assert normalized["missingFields"] == ["subjects"]


def test_node02_uses_only_controlled_active_run_reference_for_run_status() -> None:
    active_run_ref = "11111111-1111-4111-8111-111111111111"
    plan = _complete_plan(intent="run_status")
    plan["runRef"] = {"mode": "active", "rawMention": "forged-model-run"}
    plan["missingFields"] = ["activeRunRef"]
    result = _validator()(
        _envelope("查看当前评测任务状态", active_run_ref=active_run_ref),
        plan,
    )
    normalized = json.loads(cast(str, result["query_plan_json"]))
    assert result["route"] == "tool"
    assert normalized["runRef"] == {"mode": "active", "rawMention": active_run_ref}
    assert normalized["missingFields"] == []

    missing_context = _validator()(
        _envelope("查看当前任务状态"),
        _complete_plan(intent="run_status"),
    )
    missing_plan = json.loads(cast(str, missing_context["query_plan_json"]))
    assert missing_context["route"] == "clarification"
    assert missing_plan["missingFields"] == ["runRef"]


@pytest.mark.parametrize(
    ("raw_mention", "turn_ref"),
    [
        (
            "22222222-2222-4222-8222-222222222222",
            "turn-artifact-explicit-001",
        ),
        (
            "33333333-3333-4333-8333-333333333333",
            "turn-33333333333343338333333333333333",
        ),
    ],
)
def test_node02_rejects_model_selected_run_uuid_without_controlled_context(
    raw_mention: str,
    turn_ref: str,
) -> None:
    plan = _complete_plan(intent="run_status")
    plan["runRef"] = {"mode": "explicit", "rawMention": raw_mention}
    result = _validator()(
        _envelope(
            f"查看任务 {raw_mention} 的状态",
            turn_ref=turn_ref,
        ),
        plan,
    )
    normalized = json.loads(cast(str, result["query_plan_json"]))
    assert result["route"] == "clarification"
    assert normalized["runRef"] is None
    assert normalized["missingFields"] == ["runRef"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda plan: plan.update(scope=None),
        lambda plan: plan.update(filters={"scoreMin": None}),
        lambda plan: plan["filters"].update(topN=101),
        lambda plan: plan["filters"].update(scoreMin=10, scoreMax=1),
        lambda plan: plan["filters"].update(scoreMin=float("nan")),
        lambda plan: plan["filters"].update(scoreMax=float("inf")),
        lambda plan: plan["filters"].update(scoreMin=float("-inf")),
        lambda plan: plan["presentation"].update(view="report_draft"),
        lambda plan: plan["presentation"].update(includeEvidence="yes"),
        lambda plan: plan.update(subjects=[{"rawMention": "A", "role": "owner"}]),
        lambda plan: plan.update(runRef={"mode": "other", "rawMention": None}),
        lambda plan: plan.update(ambiguities=[""]),
        lambda plan: plan.update(missingFields=["x" * 121]),
    ],
)
def test_node02_rejects_malformed_nested_query_plan_for_every_branch(
    mutate: Callable[[dict[str, object]], object],
) -> None:
    plan = _complete_plan()
    mutate(plan)
    with pytest.raises(ValueError, match="query plan invalid"):
        _validator()(_envelope("KEP 和 KEI 是什么？"), plan)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_shared_query_plan_rejects_non_finite_score_filters(value: float) -> None:
    with pytest.raises(ValidationError):
        QueryPlan.model_validate({"intent": "general_qa", "filters": {"scoreMin": value}})

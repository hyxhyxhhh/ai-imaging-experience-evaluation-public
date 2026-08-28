"""Deterministically export the formal Dify orchestration contract artifacts."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from contracts.business import BusinessCapabilityRequest, BusinessCapabilityResult  # noqa: E402
from contracts.orchestration import (  # noqa: E402
    AssistantPayload,
    DifyFormalAnswerEnvelope,
    KnowledgeRetrievalQueryPreparation,
    QueryPlan,
)

OUTPUT_DIR = ROOT / "docs" / "dify" / "contracts"
MODELS: dict[str, type[BaseModel]] = {
    "assistant-payload.schema.json": AssistantPayload,
    "business-capability-request.schema.json": BusinessCapabilityRequest,
    "business-capability-result.schema.json": BusinessCapabilityResult,
    "formal-chat-output.schema.json": DifyFormalAnswerEnvelope,
    "knowledge-query-preparation.schema.json": KnowledgeRetrievalQueryPreparation,
    "query-plan.schema.json": QueryPlan,
}


def _chatflow_blueprint() -> dict[str, object]:
    nodes = [
        ("5000000000001", "00_开始", "start"),
        ("5000000000002", "01_问题理解", "llm"),
        ("5000000000003", "02_契约校验与路由准备", "code"),
        ("5000000000004", "03_意图路由", "if-else"),
        ("5000000000009", "09_知识检索查询准备", "code"),
        ("5000000000010", "10_正式知识检索", "knowledge-retrieval"),
        ("5000000000014", "10A_知识上下文裁剪", "code"),
        ("5000000000011", "11_知识解释", "llm"),
        ("5000000000012", "12_知识输出封装", "code"),
        ("5000000000013", "99A_知识回答", "answer"),
        ("5000000000020", "20_业务能力调用", "http-request"),
        ("5000000000021", "21_业务事实解释", "llm"),
        ("5000000000022", "22_业务输出封装", "code"),
        ("5000000000023", "99B_业务回答", "answer"),
        ("5000000000080", "80_受控澄清", "code"),
        ("5000000000081", "99C_澄清回答", "answer"),
    ]
    edges = [
        ("5000000000001", "5000000000002", "source"),
        ("5000000000002", "5000000000003", "source"),
        ("5000000000003", "5000000000004", "source"),
        ("5000000000004", "5000000000009", "true"),
        ("5000000000009", "5000000000010", "source"),
        ("5000000000010", "5000000000014", "source"),
        ("5000000000014", "5000000000011", "source"),
        ("5000000000011", "5000000000012", "source"),
        ("5000000000012", "5000000000013", "source"),
        ("5000000000004", "5000000000020", "tool"),
        ("5000000000020", "5000000000021", "source"),
        ("5000000000021", "5000000000022", "source"),
        ("5000000000022", "5000000000023", "source"),
        ("5000000000004", "5000000000080", "false"),
        ("5000000000080", "5000000000081", "source"),
    ]
    return {
        "schemaVersion": "task005c-chatflow-blueprint.v6",
        "model": "Deepseek-v4-flash",
        "datasetId": "afdc4fa9-818c-44d2-a481-f0ec9ed05442",
        "nodeCount": len(nodes),
        "edgeCount": len(edges),
        "nodes": [
            {"id": node_id, "title": title, "type": node_type}
            for node_id, title, node_type in nodes
        ],
        "edges": [
            {"source": source, "target": target, "sourceHandle": source_handle}
            for source, target, source_handle in edges
        ],
        "directReplyOutputs": [
            "5000000000013",
            "5000000000023",
            "5000000000081",
        ],
        "workflowOutput": "workflow_finished.data.outputs.answer",
        "systemTemplateVariables": ["{{#sys.query#}}", "{{#sys.user_id#}}"],
        "selectorVariables": [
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
        ],
        "validatorArtifact": "docs/dify/code/task005c_query_plan_validator.py",
        "queryPlanner": {
            "nodeId": "5000000000002",
            "promptArtifact": "docs/dify/prompts/task005c-query-plan-v2.md",
            "outputContract": "query-plan.v1",
            "inputSelector": ["5000000000001", "sys.query"],
        },
        "knowledgeOutputWrapper": {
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
        },
        "knowledgeContextCompaction": {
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
        },
        "knowledgeExplainer": {
            "nodeId": "5000000000011",
            "promptArtifact": "docs/dify/prompts/task-dify-knowledge-explainer-v2.md",
            "handoffProtocol": "knowledge-handoff.v1-single-header-eof-body",
            "reasoningMode": "disabled",
            "promptContextSelector": ["5000000000014", "context_text"],
            "citationContextSelector": ["5000000000010", "result"],
            "responseModeSelector": ["5000000000014", "response_mode"],
            "answerPlanSelector": ["5000000000014", "answer_plan_json"],
            "questionSelector": ["5000000000009", "answer_query"],
        },
        "clarificationOrMetaHelp": {
            "schemaVersion": "clarification-meta-help.v1",
            "nodeId": "5000000000080",
            "artifact": "docs/dify/code/task005c_clarification_or_meta_help.py",
            "metaHelpRoute": "route == meta_help -> ELSE",
            "formalIntent": "general_qa",
            "retrievalPolicy": "bypass",
            "outputFields": ["result"],
        },
        "knowledgeQueryPreparation": {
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
        },
        "businessOutputWrapper": {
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
        },
        "routeConditions": {
            "knowledge": "route == knowledge",
            "tool": "route == tool",
            "metaHelp": "route == meta_help -> ELSE",
            "clarification": "route == clarification -> ELSE",
        },
        "collectionNormalization": {
            "comparison": ["全部机型", "所有机型", "全部对象", "所有对象"],
            "dataQuality": ["这批", "全部数据", "所有数据", "整体数据", "当前数据"],
        },
        "publicResponseModes": [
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
        "publicReasoningPolicy": {
            "forbidden": [
                "chain_of_thought",
                "agent_thought",
                "hidden_prompt",
                "provider_raw",
            ],
            "knowledgeFacts": "retrieval_only",
            "knowledgeInferenceLabel": "模型归纳",
            "toolFacts": "immutable",
            "businessNumbers": "postgresql_snapshot_only",
        },
    }


def render_artifacts() -> dict[str, bytes]:
    artifacts = {
        name: (
            json.dumps(
                model.model_json_schema(by_alias=True),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n"
        ).encode()
        for name, model in MODELS.items()
    }
    artifacts["task005c-chatflow-blueprint.json"] = (
        json.dumps(_chatflow_blueprint(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()
    return artifacts


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, content in render_artifacts().items():
        (OUTPUT_DIR / name).write_bytes(content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

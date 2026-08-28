"""Deterministically export TASK-011D schemas and the unpublished Round-2 blueprint."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from contracts.intelligent_answering import (  # noqa: E402
    DEFAULT_SYNTHETIC_DATASET_ID,
    MAX_ADVISOR_CITATIONS,
    MAX_ADVISOR_CONFLICTS,
    MAX_TRI_SOURCE_CONFLICTS,
    AdvisorConflictTruncationReason,
    AdvisorDraft,
    AdvisorModelInput,
    EvidenceCollectionPage,
    ExternalSearchRequest,
    IntelligentAdvisorAnswer,
    IntelligentAdvisorProjection,
    IntelligentAdvisorTurn,
    IntelligentAnswerQuery,
    SourceRetrievalResult,
)
from contracts.intelligent_answering_providers import (  # noqa: E402
    ControlledKnowledgeRequest,
    ControlledKnowledgeResponse,
    ControlledPublicSearchRequest,
    ControlledPublicSearchResponse,
    Task011dRound2VerificationArtifact,
)

CONTRACT_DIR = ROOT / "docs" / "dify" / "contracts" / "task011d"
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "intelligent_answering"
MODELS: dict[str, type[BaseModel]] = {
    "intelligent-answer-query.schema.json": IntelligentAnswerQuery,
    "source-retrieval-result.schema.json": SourceRetrievalResult,
    "intelligent-advisor-answer.schema.json": IntelligentAdvisorAnswer,
    "intelligent-advisor-turn.schema.json": IntelligentAdvisorTurn,
    "intelligent-advisor-projection.schema.json": IntelligentAdvisorProjection,
    "external-search-request.schema.json": ExternalSearchRequest,
    "advisor-model-input.schema.json": AdvisorModelInput,
    "advisor-draft.schema.json": AdvisorDraft,
    "evidence-collection-page.schema.json": EvidenceCollectionPage,
    "controlled-approved-knowledge-request.schema.json": ControlledKnowledgeRequest,
    "controlled-approved-knowledge-response.schema.json": ControlledKnowledgeResponse,
    "controlled-public-search-request.schema.json": ControlledPublicSearchRequest,
    "controlled-public-search-response.schema.json": ControlledPublicSearchResponse,
    "task011d-round2-verification.schema.json": Task011dRound2VerificationArtifact,
}


def _blueprint() -> dict[str, object]:
    nodes = [
        ("server-00", "Formal API message command", "server-api", "server"),
        ("server-01", "Trusted conversation and turn binding", "server-code", "server"),
        ("server-02", "Three-source concurrent prepare", "server-fan-out", "server"),
        ("server-10", "PostgreSQL confirmed-result selector", "server-read-only", "server"),
        ("server-11", "Controlled approved-knowledge adapter", "server-http", "server"),
        ("server-12", "Controlled public-search adapter", "server-http", "server"),
        ("server-20", "Normalize, budget, deduplicate, conflict", "server-code", "server"),
        ("server-21", "Bounded preparation store", "server-store", "server"),
        ("dify-00", "Validate advisor_model_input_json", "start", "dify-unpublished"),
        ("dify-10", "Intelligent advisor LLM", "llm", "dify-unpublished"),
        ("dify-20", "Emit advisor-draft.v1", "structured-output", "dify-unpublished"),
        ("server-30", "Exact-bind evidence and rebuild locators", "server-code", "server"),
        ("server-40", "Persist versioned advisor projection", "server-store", "server"),
        ("server-50", "Formal status, message JSON, lifecycle SSE", "server-api", "server"),
    ]
    edges = [
        ("server-00", "server-01"),
        ("server-01", "server-02"),
        ("server-02", "server-10"),
        ("server-02", "server-11"),
        ("server-02", "server-12"),
        ("server-10", "server-20"),
        ("server-11", "server-20"),
        ("server-12", "server-20"),
        ("server-20", "server-21"),
        ("server-21", "dify-00"),
        ("dify-00", "dify-10"),
        ("dify-10", "dify-20"),
        ("dify-20", "server-30"),
        ("server-30", "server-40"),
        ("server-40", "server-50"),
    ]
    return {
        "schemaVersion": "task011d-intelligent-answering-blueprint.v1",
        "round": 2,
        "deploymentStatus": "controlled_profile_unpublished",
        "rollbackProfile": "task011a-formal-chatflow",
        "datasetBinding": {
            "policy": "single_existing_formal_dataset",
            "round1OfflineConfigurationKey": "expected_dataset_id",
            "round2ConfigurationKey": "TASK011D_DATASET_ID",
            "defaultDatasetId": DEFAULT_SYNTHETIC_DATASET_ID,
            "round2RequiresInjectedSingleDataset": True,
            "realValueStored": False,
            "mutationAllowed": False,
        },
        "contractArtifacts": {
            "intelligent-answer-query.v1": "intelligent-answer-query.schema.json",
            "source-retrieval-result.v1": "source-retrieval-result.schema.json",
            "external-search-request.v1": "external-search-request.schema.json",
            "advisor-model-input.v1": "advisor-model-input.schema.json",
            "advisor-draft.v1": "advisor-draft.schema.json",
            "evidence-collection-page.v1": "evidence-collection-page.schema.json",
            "intelligent-advisor-answer.v1": "intelligent-advisor-answer.schema.json",
            "intelligent-advisor-turn.v1": "intelligent-advisor-turn.schema.json",
            "intelligent-advisor-projection.v1": "intelligent-advisor-projection.schema.json",
            "controlled-approved-knowledge-request.v1": (
                "controlled-approved-knowledge-request.schema.json"
            ),
            "controlled-approved-knowledge-response.v1": (
                "controlled-approved-knowledge-response.schema.json"
            ),
            "controlled-public-search-request.v1": ("controlled-public-search-request.schema.json"),
            "controlled-public-search-response.v1": (
                "controlled-public-search-response.schema.json"
            ),
            "task011d-round2-verification.v1": ("task011d-round2-verification.schema.json"),
        },
        "controlledProviderCollections": {
            "responseSchemas": [
                "controlled-approved-knowledge-response.v1",
                "controlled-public-search-response.v1",
            ],
            "semantics": "complete_bounded_top_n",
            "totalCountEqualsItemsLength": True,
            "maxItemsPerSource": 20,
            "continuationCursor": False,
        },
        "nodes": [
            {
                "id": node_id,
                "title": title,
                "type": node_type,
                "executionOwner": execution_owner,
            }
            for node_id, title, node_type, execution_owner in nodes
        ],
        "edges": [{"source": source, "target": target} for source, target in edges],
        "mandatoryParallelGroup": {
            "executionOwner": "server",
            "fanOutNode": "server-02",
            "branches": ["server-10", "server-11", "server-12"],
            "alwaysAttempted": True,
            "independentTimeouts": True,
            "failureCancelsSiblings": False,
            "joinNode": "server-20",
        },
        "optionalFormalTool": {
            "enabled": False,
            "reason": "outside_task011d_round2_runtime",
        },
        "externalSearch": {
            "sanitizedInternalRequestSchema": "external-search-request.v1",
            "providerRequestSchema": "controlled-public-search-request.v1",
            "defaultProvider": "fake_offline",
            "conditionalNetworkDecision": False,
            "rawConversationAllowed": False,
            "serverSanitizerRequired": True,
            "round2Adapter": "controlled_public_search_http",
            "retryAllowed": False,
        },
        "round2FormalAdapter": {
            "profile": "explicit_opt_in_only",
            "advisorInput": "advisor-model-input.v1",
            "advisorOutput": "advisor-draft.v1",
            "responseModes": ["streaming", "blocking"],
            "blockingRequiresControlledConfirmation": True,
            "conversationMemory": False,
            "implicitRetry": False,
            "serverExactBinding": True,
            "collectionStore": "memory_single_worker",
            "crossProcessGate": "postgresql_advisory_lock",
            "publishAllowed": False,
        },
        "streamingTerminal": {
            "workflowFinishedCount": 1,
            "requiredStatus": "succeeded",
            "acceptedEmptyErrorShapes": ["missing", "null", "empty_string"],
            "messageEndIdAliases": ["id", "message_id"],
            "messageEndIdRequired": True,
            "aliasesMustMatch": True,
            "traceBinding": "all_events",
            "messageReplaceAllowed": False,
            "retryAllowed": False,
            "fallbackAllowed": False,
        },
        "conflictBudget": {
            "fullEvidenceMaxItems": MAX_TRI_SOURCE_CONFLICTS,
            "modelDraftAnswerProjectionMaxItems": MAX_ADVISOR_CONFLICTS,
            "citationMaxItems": MAX_ADVISOR_CITATIONS,
            "selection": "canonical_context_eligible_prefix",
            "totalSemantics": "retained_full_conflicts",
            "omittedSemantics": "full_minus_included",
            "metadata": [
                "total",
                "included",
                "omitted",
                "truncated",
                "reason",
            ],
            "truncationReason": AdvisorConflictTruncationReason.BUDGET.value,
            "serverExactBinding": True,
            "canonicalConflictRebuild": "retained_evidence_claims",
        },
        "formalApi": {
            "version": "v1",
            "submit": "POST /api/v1/conversations/{conversation_id}/messages",
            "acceptedContract": "MessageCommandAcceptedResponse",
            "statusContract": "MessageCommandStatusResponse",
            "resultRead": "GET /api/v1/conversations/{conversation_id}/messages",
            "resultContract": "message.v1/assistant_answer/advisorProjection",
            "stream": "FormalPublicEvent lifecycle SSE",
            "streamCarriesProjection": False,
            "projectionSource": "persisted assistant message after succeeded terminal status",
        },
        "difySubgraph": {
            "nodes": ["dify-00", "dify-10", "dify-20"],
            "input": "advisor-model-input.v1",
            "output": "advisor-draft.v1",
            "mayAccessPostgresql": False,
            "mayCallKnowledgeRetrieval": False,
            "mayCallPublicWeb": False,
        },
        "evidenceBoundary": {
            "providerContentTrusted": False,
            "promptInjectionFiltering": "server_deterministic",
            "modelMayReturn": ["current_turn_evidence_ids"],
            "serverRebuilds": [
                "citations",
                "urls",
                "resultRefs",
                "collectionRefs",
            ],
        },
        "advisorPrompt": "docs/dify/prompts/task011d-intelligent-advisor.md",
        "answerContract": "intelligent-advisor-answer.v1",
        "fixedFiveSectionTemplate": False,
        "publishAllowed": False,
    }


_SYNTHETIC_QUERIES: dict[str, tuple[str, ...]] = {
    "professional": (
        "合成验收 P01：CN5C 基础档位是多少？",
        "合成验收 P02：CN5C 基础评分标准是什么？",
        "合成验收 P03：CN5C 指标的合成样例分数是多少？",
        "合成验收 P04：CN5C 丢帧指标的读取标准是什么？",
        "合成验收 P05：CN5C 基础档位评分定义是什么？",
        "合成验收 P06：CN5C 分数指标的单位是什么？",
        "合成验收 P07：CN5C 指标值多少才进入基础档位？",
        "合成验收 P08：CN5C 评分结果中的基础档位是多少？",
        "合成验收 P09：CN5C 标准里分数一百代表什么？",
        "合成验收 P10：CN5C 指标和档位的对应标准是什么？",
    ),
    "analysis": (
        "合成验收 A01：为什么 CN5C 基础档位在不同场景有差异？",
        "合成验收 A02：怎么看 CN5C 分数变化与主观体验的关系？",
        "合成验收 A03：如何区分 CN5C 指标波动和真实退化？",
        "合成验收 A04：CN5C 基础档位偏低时怎么改进？",
        "合成验收 A05：为什么 CN5C 两轮合成测量结果不一致？",
        "合成验收 A06：怎么看不同光照下 CN5C 指标的差异？",
        "合成验收 A07：如何判断 CN5C 评分差异是策略还是测量造成的？",
        "合成验收 A08：CN5C 丢帧指标异常应怎么改进？",
        "合成验收 A09：为什么 CN5C 确定结果和知识解释重点不同？",
        "合成验收 A10：怎么看 CN5C 指标提升但整体体验未改善？",
    ),
    "macro": (
        "合成验收 G01：影像体验可以从哪些方向梳理？",
        "合成验收 G02：评测工作通常分哪些层次？",
        "合成验收 G03：我想了解画质体验的全景框架",
        "合成验收 G04：从用户体验看影像问题有哪些类别？",
        "合成验收 G05：建立评测问题地图时应覆盖什么？",
        "合成验收 G06：拍照体验研究可以有哪些切入点？",
        "合成验收 G07：视频体验研究可以有哪些切入点？",
        "合成验收 G08：影像改进优先级通常考虑哪些维度？",
        "合成验收 G09：竞品体验比较可以先看哪些方面？",
        "合成验收 G10：从测量到建议的分析路径有哪些？",
    ),
    "multi_result": (
        "合成验收 M01：比较 CN5C 两个合成批次的基础档位差异",
        "合成验收 M02：对照 CN5C 前后两轮合成结果的评分变化",
        "合成验收 M03：分析 CN5C 两个合成批次的指标趋势",
        "合成验收 M04：梳理 CN5C 两组合成测量的差异点",
        "合成验收 M05：判断 CN5C 两次合成评分变化是否显著",
    ),
    "conflict": (
        "合成验收 C01：CN5C 知识解释与公开资料的合成分数冲突，应怎样判断？",
        "合成验收 C02：CN5C 确定结果与公开参考的合成档位不一致，采用哪一个？",
        "合成验收 C03：知识解释和公开资料对 CN5C 指标口径不同，怎样核对？",
        "合成验收 C04：CN5C 三路合成证据给出不同分数，差异可能来自哪里？",
        "合成验收 C05：CN5C 合成规则值和网络参考值冲突，结论应怎样表达？",
    ),
    "knowledge_zero_web": (
        "合成验收 K01：公开资料中的 CN5C 基础档位是多少？",
        "合成验收 K02：缺少知识命中时，CN5C 指标分数可以怎样解释？",
        "合成验收 K03：仅有公开参考时，CN5C 合成评分是多少？",
        "合成验收 K04：CN5C 档位的公开解释是什么？",
        "合成验收 K05：没有知识命中时，CN5C 分数应怎样说明？",
    ),
    "web_failure": (
        "合成验收 W01：外部搜索不可用时，CN5C 基础分数是多少？",
        "合成验收 W02：公开网络超时时，CN5C 档位结论是什么？",
        "合成验收 W03：网络结果为空时，CN5C 指标应怎样回答？",
        "合成验收 W04：只有确定结果与知识时，CN5C 评分是多少？",
        "合成验收 W05：联网失败后，CN5C 基础档位还能直接回答吗？",
    ),
}


def _case_matrix() -> dict[str, object]:
    categories = (
        ("professional", "professional_direct", "auto", ("succeeded",) * 3),
        ("analysis", "deep_analysis", "auto", ("succeeded",) * 3),
        ("macro", "macro_guide", "guide", ("empty", "empty", "empty")),
        (
            "multi_result",
            "deep_analysis",
            "detailed",
            ("succeeded", "empty", "succeeded"),
        ),
        (
            "conflict",
            "deep_analysis",
            "detailed",
            ("succeeded", "succeeded", "succeeded"),
        ),
        (
            "knowledge_zero_web",
            "professional_direct",
            "direct",
            ("empty", "empty", "succeeded"),
        ),
        (
            "web_failure",
            "professional_direct",
            "direct",
            ("succeeded", "succeeded", "failed"),
        ),
    )
    all_queries = [query for queries in _SYNTHETIC_QUERIES.values() for query in queries]
    if len(all_queries) != 50 or len(set(all_queries)) != 50:
        raise AssertionError("TASK-011D requires 50 unique synthetic behavioral inputs")
    cases: list[dict[str, object]] = []
    for category, mode, preference, statuses in categories:
        for index, synthetic_query in enumerate(_SYNTHETIC_QUERIES[category], start=1):
            case_id = f"task011d-{category}-{index:02d}"
            item_counts = {
                "confirmedResult": (
                    2 if category == "multi_result" else int(statuses[0] == "succeeded")
                ),
                "approvedKnowledge": int(statuses[1] == "succeeded"),
                "publicWeb": int(statuses[2] == "succeeded"),
            }
            fixture = {
                "syntheticQuery": synthetic_query,
                "preference": preference,
                "turnKind": "analysis" if category in {"analysis", "conflict"} else "knowledge",
                "sources": {
                    "confirmedResult": {
                        "status": statuses[0],
                        "itemCount": item_counts["confirmedResult"],
                        "claimValue": "100",
                    },
                    "approvedKnowledge": {
                        "status": statuses[1],
                        "itemCount": item_counts["approvedKnowledge"],
                        "claimValue": "90" if category == "conflict" else "100",
                    },
                    "publicWeb": {
                        "status": statuses[2],
                        "itemCount": item_counts["publicWeb"],
                        "claimValue": "90" if category == "conflict" else "100",
                    },
                },
                "maxContextItems": 12,
            }
            fixture_hash = hashlib.sha256(
                json.dumps(
                    fixture,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            cases.append(
                {
                    "caseId": case_id,
                    "fixtureSha256": fixture_hash,
                    "fixture": fixture,
                    "expected": {
                        "answerMode": mode,
                        "sourceStatuses": {
                            "confirmedResult": statuses[0],
                            "approvedKnowledge": statuses[1],
                            "publicWeb": statuses[2],
                        },
                        "citationCount": sum(item_counts.values()),
                        "citationCountBySource": item_counts,
                        "maxSourceLatencyMs": 500,
                        "result": "answered",
                        "externalAttempted": True,
                    },
                    "rawMessageStored": False,
                }
            )
    return {
        "schemaVersion": "task011d-round1-case-matrix.v1",
        "syntheticOnly": True,
        "caseCount": len(cases),
        "cases": cases,
    }


def render_contract_artifacts() -> dict[str, bytes]:
    rendered = {
        name: (
            json.dumps(
                model.model_json_schema(by_alias=True),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n"
        ).encode("utf-8")
        for name, model in MODELS.items()
    }
    rendered["task011d-intelligent-answering-blueprint.json"] = (
        json.dumps(_blueprint(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    return rendered


def render_case_matrix() -> bytes:
    return (json.dumps(_case_matrix(), ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def main() -> int:
    CONTRACT_DIR.mkdir(parents=True, exist_ok=True)
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    for name, content in render_contract_artifacts().items():
        (CONTRACT_DIR / name).write_bytes(content)
    (FIXTURE_DIR / "task011d-round1-cases.json").write_bytes(render_case_matrix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

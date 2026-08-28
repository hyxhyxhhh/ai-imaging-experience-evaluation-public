"""TASK-011D schemas, target blueprint, prompt, and case matrix are deterministic."""

import hashlib
import json
from pathlib import Path

from contracts.intelligent_answering import (
    DEFAULT_SYNTHETIC_DATASET_ID,
    MAX_ADVISOR_CITATIONS,
    MAX_ADVISOR_CONFLICTS,
    MAX_TRI_SOURCE_CONFLICTS,
    AdvisorConflictTruncationReason,
)
from scripts.export_intelligent_answering_contracts import (
    CONTRACT_DIR,
    FIXTURE_DIR,
    render_case_matrix,
    render_contract_artifacts,
)

ROOT = Path(__file__).resolve().parents[2]
PROMPT = ROOT / "docs" / "dify" / "prompts" / "task011d-intelligent-advisor.md"


def _all_mapping_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return {
            *(str(key).casefold() for key in value),
            *(key for item in value.values() for key in _all_mapping_keys(item)),
        }
    if isinstance(value, list):
        return {key for item in value for key in _all_mapping_keys(item)}
    return set()


def test_task011d_contract_artifacts_are_deterministic_and_current() -> None:
    rendered = render_contract_artifacts()
    assert rendered == render_contract_artifacts()
    assert {path.name: path.read_bytes() for path in CONTRACT_DIR.glob("*011d*")} == {
        name: content for name, content in rendered.items() if "011d" in name
    }
    for name, content in rendered.items():
        if "011d" not in name:
            assert (CONTRACT_DIR / name).read_bytes() == content
    assert (FIXTURE_DIR / "task011d-round1-cases.json").read_bytes() == (render_case_matrix())


def test_blueprint_freezes_parallel_and_untrusted_evidence_boundaries() -> None:
    blueprint = json.loads(
        render_contract_artifacts()["task011d-intelligent-answering-blueprint.json"]
    )
    parallel = blueprint["mandatoryParallelGroup"]
    assert blueprint["round"] == 2
    assert blueprint["deploymentStatus"] == "controlled_profile_unpublished"
    assert parallel["executionOwner"] == "server"
    assert parallel["branches"] == ["server-10", "server-11", "server-12"]
    assert parallel["alwaysAttempted"] is True
    assert parallel["independentTimeouts"] is True
    assert parallel["failureCancelsSiblings"] is False
    assert blueprint["externalSearch"]["conditionalNetworkDecision"] is False
    assert blueprint["externalSearch"]["defaultProvider"] == "fake_offline"
    assert blueprint["datasetBinding"]["defaultDatasetId"] == DEFAULT_SYNTHETIC_DATASET_ID
    assert blueprint["datasetBinding"]["round1OfflineConfigurationKey"] == ("expected_dataset_id")
    assert blueprint["datasetBinding"]["round2ConfigurationKey"] == "TASK011D_DATASET_ID"
    assert blueprint["datasetBinding"]["round2RequiresInjectedSingleDataset"] is True
    assert blueprint["evidenceBoundary"]["providerContentTrusted"] is False
    assert blueprint["evidenceBoundary"]["modelMayReturn"] == ["current_turn_evidence_ids"]
    assert blueprint["fixedFiveSectionTemplate"] is False
    assert blueprint["publishAllowed"] is False
    assert blueprint["round2FormalAdapter"] == {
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
    }
    assert blueprint["streamingTerminal"] == {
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
    }
    assert blueprint["conflictBudget"] == {
        "fullEvidenceMaxItems": MAX_TRI_SOURCE_CONFLICTS,
        "modelDraftAnswerProjectionMaxItems": MAX_ADVISOR_CONFLICTS,
        "citationMaxItems": MAX_ADVISOR_CITATIONS,
        "selection": "canonical_context_eligible_prefix",
        "totalSemantics": "retained_full_conflicts",
        "omittedSemantics": "full_minus_included",
        "metadata": ["total", "included", "omitted", "truncated", "reason"],
        "truncationReason": AdvisorConflictTruncationReason.BUDGET.value,
        "serverExactBinding": True,
        "canonicalConflictRebuild": "retained_evidence_claims",
    }
    optional = blueprint["optionalFormalTool"]
    assert optional == {
        "enabled": False,
        "reason": "outside_task011d_round2_runtime",
    }
    edges = {(edge["source"], edge["target"]) for edge in blueprint["edges"]}
    assert ("server-21", "dify-00") in edges
    assert ("dify-20", "server-30") in edges
    assert blueprint["difySubgraph"] == {
        "nodes": ["dify-00", "dify-10", "dify-20"],
        "input": "advisor-model-input.v1",
        "output": "advisor-draft.v1",
        "mayAccessPostgresql": False,
        "mayCallKnowledgeRetrieval": False,
        "mayCallPublicWeb": False,
    }
    assert blueprint["formalApi"]["streamCarriesProjection"] is False
    assert blueprint["formalApi"]["resultContract"] == (
        "message.v1/assistant_answer/advisorProjection"
    )
    assert blueprint["controlledProviderCollections"] == {
        "responseSchemas": [
            "controlled-approved-knowledge-response.v1",
            "controlled-public-search-response.v1",
        ],
        "semantics": "complete_bounded_top_n",
        "totalCountEqualsItemsLength": True,
        "maxItemsPerSource": 20,
        "continuationCursor": False,
    }
    owners = {node["id"]: node["executionOwner"] for node in blueprint["nodes"]}
    assert all(owners[node] == "dify-unpublished" for node in blueprint["difySubgraph"]["nodes"])
    assert all(
        owners[node] == "server"
        for node in ("server-10", "server-11", "server-12", "server-20", "server-30")
    )


def test_blueprint_contract_references_resolve_to_exported_schema() -> None:
    rendered = render_contract_artifacts()
    blueprint = json.loads(rendered["task011d-intelligent-answering-blueprint.json"])
    for schema_version, filename in blueprint["contractArtifacts"].items():
        assert filename in rendered
        schema = json.loads(rendered[filename])
        assert schema_version in json.dumps(schema)


def test_prompt_forbids_source_fabrication_and_fixed_five_section_answer() -> None:
    prompt = PROMPT.read_text(encoding="utf-8")
    for marker in (
        "不可信数据",
        "零命中",
        "不要套用固定五段式",
        "只允许引用",
        "不要输出 URL",
        "基础档位，不含未具备变量的扣分项",
        "禁止直接发布",
    ):
        assert marker in prompt


def test_case_matrix_contains_only_synthetic_ids_hashes_and_expected_metadata() -> None:
    matrix = json.loads(render_case_matrix())
    assert matrix["syntheticOnly"] is True
    assert matrix["caseCount"] == 50
    assert len(matrix["cases"]) == 50
    categories: dict[str, int] = {}
    synthetic_queries: list[str] = []
    for case in matrix["cases"]:
        category = case["caseId"].removeprefix("task011d-").rsplit("-", 1)[0]
        categories[category] = categories.get(category, 0) + 1
        assert set(case) == {
            "caseId",
            "fixtureSha256",
            "fixture",
            "expected",
            "rawMessageStored",
        }
        assert len(case["fixtureSha256"]) == 64
        encoded_fixture = json.dumps(
            case["fixture"],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        assert hashlib.sha256(encoded_fixture).hexdigest() == case["fixtureSha256"]
        assert case["expected"]["externalAttempted"] is True
        assert case["expected"]["citationCount"] >= 0
        assert case["expected"]["citationCount"] == sum(
            case["expected"]["citationCountBySource"].values()
        )
        assert case["expected"]["maxSourceLatencyMs"] == 500
        assert case["expected"]["result"] == "answered"
        assert case["rawMessageStored"] is False
        assert set(case["fixture"]) == {
            "syntheticQuery",
            "preference",
            "turnKind",
            "sources",
            "maxContextItems",
        }
        synthetic_query = case["fixture"]["syntheticQuery"]
        assert synthetic_query.startswith("合成验收 ")
        assert 1 <= len(synthetic_query) <= 300
        synthetic_queries.append(synthetic_query)
        fixture_keys = _all_mapping_keys(case["fixture"])
        assert fixture_keys.isdisjoint(
            {
                "message",
                "userquery",
                "user_query",
                "text",
                "query",
                "querytemplate",
                "variant",
            }
        )
    assert len(synthetic_queries) == len(set(synthetic_queries)) == 50
    assert categories == {
        "professional": 10,
        "analysis": 10,
        "macro": 10,
        "multi_result": 5,
        "conflict": 5,
        "knowledge_zero_web": 5,
        "web_failure": 5,
    }


def test_artifacts_contain_no_deployment_credentials_or_profile_values() -> None:
    forbidden = (
        b"Authorization",
        b"Bearer ",
        b"DIFY_API_KEY",
        b"FEISHU_APP_SECRET",
        b"DATABASE_URL",
        b"trycloudflare.com",
    )
    for content in (*render_contract_artifacts().values(), render_case_matrix()):
        assert all(marker not in content for marker in forbidden)

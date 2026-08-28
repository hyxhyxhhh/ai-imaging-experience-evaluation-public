from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from scripts.generate_knowledge_reference_baseline import (
    PINNED_COMMIT,
    build_baseline,
    source_identity,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "knowledge_reference"
REFERENCE_DIR = FIXTURE_DIR / "reference"
EXPECTED_TREE = "f0985f9cc36b20c398345965dcb69017a7168048"


def _fixture(name: str) -> dict[str, Any]:
    value = json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def _contains_kind(schema: dict[str, Any], kind: str) -> bool:
    if schema.get("kind") == kind:
        return True
    return any(
        _contains_kind(item, kind)
        for item in schema.get("anyOf", [])
        if isinstance(item, dict)
    )


def test_manifest_is_ci_self_contained_and_branch_independent() -> None:
    manifest = _fixture("manifest.json")
    source = manifest["source"]
    assert manifest["schemaVersion"] == "knowledge-reference-manifest.v2"
    assert source["commit"] == PINNED_COMMIT
    assert source["tree"] == EXPECTED_TREE
    assert source["trackedFileCount"] == 91
    assert source["readMethod"] == "git-object-database"
    assert source["remoteUrlRecorded"] is False
    assert "branchAtFreeze" not in source
    assert manifest["generation"] == {
        "branchIndependent": True,
        "ciSelfContained": True,
        "contractInput": "reference/contract-schema.json",
        "runtimeInput": "reference/reference-runtime.mjs",
    }
    assert {package["name"] for package in manifest["packages"]} == {
        "@knowledge/cli",
        "@knowledge/core",
        "@knowledge/mcp",
        "@knowledge/skill",
        "knowledge-retrieval",
    }
    assert manifest["knownMissingInputs"] == [
        "fixtures/files",
        "fixtures/regression/mvp-query-suite.json",
        "scripts/eval_regression.py",
    ]
    assert set(source["sourceHashes"]).isdisjoint(
        {
            "docs/CLI命令说明.md",
            "docs/feishu-wiki-数据构建检索测试报告.md",
        }
    )


def test_complete_public_contract_schema_is_compiler_generated() -> None:
    contracts = _fixture("contracts.json")
    assert contracts["schemaVersion"] == "knowledge-reference-contracts.v2"
    assert contracts["sourceCommit"] == PINNED_COMMIT
    assert contracts["generatedBy"] == "typescript-compiler-api"
    types = contracts["types"]
    assert set(types) == {
        "ContentType",
        "DomainDecision",
        "EntryLayer",
        "ExecutionMode",
        "KnowledgeStatus",
        "PlanHints",
        "QuestionType",
        "RetrievalCandidate",
        "RetrievalEvidence",
        "RetrievalMeta",
        "RetrievalPlan",
        "RetrievalResult",
        "RetrievalStrategy",
        "SearchInput",
        "SourceSpec",
    }

    plan = types["RetrievalPlan"]
    intent = plan["properties"]["intent"]
    assert intent["required"] == ["mode"]
    assert intent["properties"]["questionType"]["enum"] == [
        "comparison",
        "definition",
        "fact",
        "howto",
        "open",
    ]
    assert plan["properties"]["meta"]["properties"]["plannedBy"]["enum"] == [
        "cli",
        "default_planner",
        "mcp",
        "skill",
    ]

    hints = types["PlanHints"]
    assert set(hints["properties"]) == {
        "budget",
        "domain",
        "execution",
        "filters",
        "hints",
        "intent",
        "meta",
        "queryAliases",
        "rewrittenQuery",
        "scope",
    }
    candidate = types["RetrievalCandidate"]
    evidence = types["RetrievalEvidence"]
    assert "source" in candidate["properties"] and "source" not in candidate["required"]
    assert "source" in evidence["properties"] and "source" not in evidence["required"]
    assert _contains_kind(candidate["properties"]["section"], "null")
    assert _contains_kind(evidence["properties"]["startLine"], "null")
    assert len(types["SourceSpec"]["anyOf"]) == 5
    assert all(name in contracts["declarations"] for name in types)


def test_snapshots_are_outputs_of_the_pinned_typescript_apis() -> None:
    snapshots = _fixture("snapshots.json")
    assert snapshots["schemaVersion"] == "knowledge-reference-runtime.v2"
    assert snapshots["sourceCommit"] == PINNED_COMMIT
    assert snapshots["implementation"] == {
        "functions": ["buildRetrievalPlan", "getKnowledgeStatus", "search"],
        "runtime": "bundled-from-pinned-typescript",
    }
    plans = snapshots["retrievalPlans"]
    assert plans["map"]["execution"] == {
        "entryLayer": "L0",
        "strategy": "structure_first",
        "targetLayers": ["L0", "L1", "L3"],
    }
    assert plans["lookup"]["execution"]["entryLayer"] == "L3"
    assert plans["read"]["budget"] == {
        "maxCandidates": 6,
        "maxEvidenceChunks": 12,
    }
    assert plans["hinted"]["meta"]["plannedBy"] == "skill"
    assert snapshots["knowledgeStatusIdle"]["lastBuildStatus"] == "idle"
    assert snapshots["knowledgeStatusSuccess"]["lastBuildStatus"] == "success"
    result = snapshots["retrievalResult"]
    assert result["candidates"][0]["id"] == "synthetic-evidence-1"
    assert result["candidates"][0]["source"] == "fts"
    assert result["evidence"][0]["documentId"] == "synthetic-document-1"
    assert result["meta"] == {
        "degraded": False,
        "entryLayer": "L3",
        "scopeApplied": False,
        "strategy": "evidence_first",
    }
    assert snapshots["outOfDomainResult"]["candidates"] == []


def test_tracked_runtime_contains_the_actual_reference_sources() -> None:
    source_map = json.loads(
        (REFERENCE_DIR / "reference-runtime.mjs.map").read_text(encoding="utf-8")
    )
    sources = source_map["sources"]
    contents = source_map["sourcesContent"]
    source_by_name = dict(zip(sources, contents, strict=True))
    retrieval_name = next(name for name in sources if name.endswith("retrieval/retrieval.ts"))
    status_name = next(name for name in sources if name.endswith("status/status.ts"))
    retrieval = source_by_name[retrieval_name]
    status = source_by_name[status_name]
    assert "export function buildRetrievalPlan" in retrieval
    assert "export async function search(" in retrieval
    assert "export function getKnowledgeStatus" in status
    assert PINNED_COMMIT in retrieval_name
    assert PINNED_COMMIT in status_name
    assert all(not re.search(r"[A-Za-z]:[\\/]Users[\\/]", name) for name in sources)


def test_generator_is_self_contained_and_byte_deterministic(tmp_path: Path) -> None:
    assert not (tmp_path / "knowledge_research").exists()
    first = build_baseline(REFERENCE_DIR)
    second = build_baseline(REFERENCE_DIR)
    assert first.keys() == second.keys()
    for name in first:
        assert first[name] == second[name]
        assert hashlib.sha256(first[name]).hexdigest() == hashlib.sha256(
            second[name]
        ).hexdigest()
        assert first[name] == (FIXTURE_DIR / name).read_bytes()


def test_source_identity_is_equal_on_branch_and_detached_head(tmp_path: Path) -> None:
    repo = tmp_path / "reference-source"
    repo.mkdir()
    commands = (
        ("init", "--initial-branch=main"),
        ("config", "user.name", "TASK-001 Test"),
        ("config", "user.email", "task-001@local.invalid"),
    )
    for command in commands:
        subprocess.run(["git", "-C", str(repo), *command], check=True, capture_output=True)
    (repo / "source.txt").write_text("synthetic\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "source.txt"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "synthetic source"],
        check=True,
        capture_output=True,
    )
    on_branch = source_identity(repo, "HEAD")
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "--detach"],
        check=True,
        capture_output=True,
    )
    detached = source_identity(repo, "HEAD")
    assert on_branch == detached
    assert set(detached) == {"commit", "tree", "trackedFileCount"}


def test_fixtures_are_synthetic_and_contain_no_credentials_or_personal_paths() -> None:
    paths = sorted(FIXTURE_DIR.glob("*.json")) + sorted(REFERENCE_DIR.glob("*"))
    text = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in paths
        if path.is_file()
    )
    assert "synthetic" in text.lower()
    forbidden = (
        r"app-[A-Za-z0-9]{20,}",
        r"sk-[A-Za-z0-9]{20,}",
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        r"[A-Za-z]:[\\/]Users[\\/]",
        r"/Users/[^/]+/",
    )
    for pattern in forbidden:
        assert re.search(pattern, text) is None


def test_python_production_code_does_not_import_knowledge_research() -> None:
    production_files = sorted((ROOT / "apps").rglob("*.py")) + sorted(
        (ROOT / "src").rglob("*.py")
    )
    violations: list[str] = []
    for path in production_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(
                name == "knowledge_research" or name.startswith("knowledge_research.")
                for name in names
            ):
                violations.append(path.relative_to(ROOT).as_posix())
    assert violations == []

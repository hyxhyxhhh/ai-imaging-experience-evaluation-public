from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = ROOT / "tests" / "fixtures" / "knowledge_reference"
DEFAULT_REFERENCE_DIR = DEFAULT_OUTPUT_DIR / "reference"
PINNED_COMMIT = "59b8b513bb40909e214b2f47758d99336dcaca7b"
MAX_RUNTIME_OUTPUT_BYTES = 1_000_000


def _json_bytes(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"reference artifact must contain a JSON object: {path.name}")
    return value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(repo: Path, *args: str) -> bytes:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
    )
    return completed.stdout


def _git_text(repo: Path, *args: str) -> str:
    return _git(repo, *args).decode("utf-8").strip()


def source_identity(repo: Path, source_ref: str) -> dict[str, str | int]:
    """Return only immutable Git-object identity; checkout branch is intentionally excluded."""
    commit = _git_text(repo, "rev-parse", f"{source_ref}^{{commit}}")
    tree = _git_text(repo, "rev-parse", f"{commit}^{{tree}}")
    tracked = _git_text(repo, "ls-tree", "-r", "--name-only", commit).splitlines()
    return {"commit": commit, "tree": tree, "trackedFileCount": len(tracked)}


def _validate_reference_artifacts(reference_dir: Path) -> dict[str, Any]:
    provenance = _load_json(reference_dir / "provenance.json")
    if provenance.get("schemaVersion") != "knowledge-reference-provenance.v2":
        raise RuntimeError("unsupported reference provenance version")
    source = provenance.get("source")
    artifacts = provenance.get("artifacts")
    if not isinstance(source, dict) or not isinstance(artifacts, dict):
        raise RuntimeError("reference provenance is incomplete")
    if source.get("commit") != PINNED_COMMIT:
        raise RuntimeError("reference provenance does not use the pinned commit")
    expected = {
        "runtimeSha256": reference_dir / "reference-runtime.mjs",
        "runtimeSourceMapSha256": reference_dir / "reference-runtime.mjs.map",
        "contractSchemaSha256": reference_dir / "contract-schema.json",
        "harnessSha256": ROOT / "tests" / "knowledge_reference" / "reference_harness.ts",
    }
    for field, path in expected.items():
        if artifacts.get(field) != _sha256(path):
            raise RuntimeError(f"reference artifact hash mismatch: {field}")
    return provenance


def verify_source_repo(
    source_repo: Path,
    source_ref: str,
    provenance: dict[str, Any],
) -> None:
    """Optionally audit the pinned local repository without making it a CI dependency."""
    identity = source_identity(source_repo, source_ref)
    source = provenance["source"]
    for field in ("commit", "tree", "trackedFileCount"):
        if identity[field] != source[field]:
            raise RuntimeError(f"reference source identity mismatch: {field}")
    source_hashes = source.get("sourceHashes")
    if not isinstance(source_hashes, dict):
        raise RuntimeError("reference source hashes are missing")
    commit = str(identity["commit"])
    for path, expected_hash in source_hashes.items():
        content = _git(source_repo, "show", f"{commit}:{path}")
        if hashlib.sha256(content).hexdigest() != expected_hash:
            raise RuntimeError(f"reference source hash mismatch: {path}")


def _run_reference_runtime(reference_dir: Path) -> dict[str, Any]:
    completed = subprocess.run(
        ["node", str(reference_dir / "reference-runtime.mjs")],
        check=True,
        capture_output=True,
    )
    if completed.stderr:
        raise RuntimeError("reference runtime wrote unexpected stderr output")
    if len(completed.stdout) > MAX_RUNTIME_OUTPUT_BYTES:
        raise RuntimeError("reference runtime output exceeds the allowed size")
    output = json.loads(completed.stdout.decode("utf-8"))
    if not isinstance(output, dict):
        raise RuntimeError("reference runtime output must be a JSON object")
    if output.get("schemaVersion") != "knowledge-reference-runtime.v2":
        raise RuntimeError("unsupported reference runtime output version")
    if output.get("sourceCommit") != PINNED_COMMIT:
        raise RuntimeError("reference runtime output is not bound to the pinned commit")
    implementation = output.get("implementation")
    expected_functions = ["buildRetrievalPlan", "getKnowledgeStatus", "search"]
    if not isinstance(implementation, dict) or implementation.get(
        "functions"
    ) != expected_functions:
        raise RuntimeError("reference runtime did not execute the required APIs")
    if implementation.get("runtime") != "bundled-from-pinned-typescript":
        raise RuntimeError("reference runtime provenance is invalid")
    return output


def build_baseline(
    reference_dir: Path = DEFAULT_REFERENCE_DIR,
    source_repo: Path | None = None,
    source_ref: str = PINNED_COMMIT,
) -> dict[str, bytes]:
    reference_dir = reference_dir.resolve()
    provenance = _validate_reference_artifacts(reference_dir)
    if source_repo is not None:
        verify_source_repo(source_repo.resolve(), source_ref, provenance)

    contracts = _load_json(reference_dir / "contract-schema.json")
    if contracts.get("schemaVersion") != "knowledge-reference-contracts.v2":
        raise RuntimeError("unsupported reference contract version")
    snapshots = _run_reference_runtime(reference_dir)
    manifest = deepcopy(provenance)
    manifest["schemaVersion"] = "knowledge-reference-manifest.v2"
    manifest["generation"] = {
        "branchIndependent": True,
        "ciSelfContained": True,
        "runtimeInput": "reference/reference-runtime.mjs",
        "contractInput": "reference/contract-schema.json",
    }
    return {
        "contracts.json": _json_bytes(contracts),
        "manifest.json": _json_bytes(manifest),
        "snapshots.json": _json_bytes(snapshots),
    }


def write_baseline(
    output_dir: Path,
    reference_dir: Path = DEFAULT_REFERENCE_DIR,
    source_repo: Path | None = None,
    source_ref: str = PINNED_COMMIT,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    files = build_baseline(reference_dir, source_repo, source_ref)
    for name, content in files.items():
        (output_dir / name).write_bytes(content)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Generate deterministic fixtures from the tracked, pinned TypeScript "
            "reference runtime. A local source repository is optional verification only."
        )
    )
    parser.add_argument("--reference-dir", type=Path, default=DEFAULT_REFERENCE_DIR)
    parser.add_argument("--source-repo", type=Path)
    parser.add_argument("--source-ref", default=PINNED_COMMIT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()
    write_baseline(
        args.output_dir.resolve(),
        args.reference_dir.resolve(),
        args.source_repo.resolve() if args.source_repo is not None else None,
        args.source_ref,
    )


if __name__ == "__main__":
    main()

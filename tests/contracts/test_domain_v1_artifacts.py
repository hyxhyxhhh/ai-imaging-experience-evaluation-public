"""Byte-stable fixture/Schema generation and safety assertions."""

import re
from pathlib import Path

from scripts.generate_contract_v1_artifacts import render_artifacts

FIXTURE_ROOT = Path("tests/fixtures/contracts/v1")


def _tracked_artifacts() -> dict[str, bytes]:
    return {
        path.relative_to(FIXTURE_ROOT).as_posix(): path.read_bytes()
        for path in sorted(FIXTURE_ROOT.rglob("*"))
        if path.is_file()
    }


def test_generator_is_byte_deterministic_and_matches_tracked_artifacts() -> None:
    first = render_artifacts()
    second = render_artifacts()
    assert first == second
    assert first == _tracked_artifacts()
    assert sum(name.endswith(".schema.json") for name in first) == 13


def test_artifacts_use_lf_and_contain_only_synthetic_safe_content() -> None:
    artifacts = _tracked_artifacts()
    combined = b"\n".join(artifacts.values())
    assert all(b"\r" not in content for content in artifacts.values())
    assert b"DIFY_API_KEY" not in combined
    assert b"TRANAI_API_KEY" not in combined
    assert b"BEGIN PRIVATE KEY" not in combined
    assert b"knowledge_research" not in combined
    assert b"SYNTHETIC" in combined
    decoded = combined.decode("utf-8")
    assert re.search(r"[A-Za-z]:[/\\]Users[/\\]", decoded, re.IGNORECASE) is None
    assert "CN7c" not in decoded
    assert "Reno" not in decoded


def test_production_python_never_imports_knowledge_research() -> None:
    for path in Path("src").rglob("*.py"):
        content = path.read_text(encoding="utf-8")
        assert "import knowledge_research" not in content
        assert "from knowledge_research" not in content

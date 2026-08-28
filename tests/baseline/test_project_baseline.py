from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_python_and_package_discovery_are_frozen() -> None:
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip() == "3.12"

    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert config["project"]["requires-python"] == "==3.12.*"
    assert config["tool"]["ruff"]["target-version"] == "py312"
    assert config["tool"]["mypy"]["python_version"] == "3.12"
    assert config["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == [
        "src/contracts",
        "src/database",
        "src/imaging_domain",
        "src/provider_adapters",
        "src/observability",
    ]

    declared = "\n".join(
        [
            *config["project"]["dependencies"],
            *config["dependency-groups"]["dev"],
        ]
    ).lower()
    for required in (
        "alembic",
        "fastapi",
        "mypy",
        "psycopg",
        "pydantic",
        "pytest",
        "ruff",
        "sqlalchemy",
    ):
        assert required in declared


def test_mypy_excludes_non_source_roots_without_narrowing_python_sources() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    exclude_patterns = [
        re.compile(pattern) for pattern in config["tool"]["mypy"]["exclude"]
    ]

    def is_excluded(path: str) -> bool:
        return any(pattern.search(path) for pattern in exclude_patterns)

    assert is_excluded("tmp/task011a-history/test_generated.py")
    assert is_excluded(r"tmp\task011a-history\test_generated.py")
    assert is_excluded(".pytest-tmp-r6a/test_generated.py")
    assert is_excluded(r".pytest-tmp-r6a\test_generated.py")
    assert is_excluded("knowledge_research/src/reference.ts")
    assert is_excluded("apps/web/src/main.tsx")
    assert is_excluded("docs/dify/code/task005c_query_plan_validator.py")

    for source_path in (
        "src/tmp/domain.py",
        "apps/api/tmp/worker.py",
        "scripts/tmp/verify.py",
        "tests/tmp/test_fixture.py",
        "tests/.pytest-tmp-r6a/test_fixture.py",
        "src/contracts/example.py",
        "apps/api/main.py",
        "scripts/verify.py",
        "tests/test_example.py",
        "docs/examples/typed_sample.py",
    ):
        assert not is_excluded(source_path)


def test_task011a_private_directory_ignore_is_root_anchored() -> None:
    rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert rules.count("/.task011a-local/") == 1

    def ignored(path: str) -> bool:
        completed = subprocess.run(
            ["git", "check-ignore", "--quiet", "--no-index", "--", path],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )
        assert completed.stdout == b""
        assert completed.stderr == b""
        return completed.returncode == 0

    assert ignored(".task011a-local/synthetic-private-state.json")
    assert not ignored("src/.task011a-local/synthetic-source.py")


def test_ci_runs_all_backend_gates_without_failure_bypass() -> None:
    workflow = (ROOT / ".github" / "workflows" / "backend-quality.yml").read_text(
        encoding="utf-8"
    )
    for command in (
        "uv sync --frozen",
        "uv run ruff check .",
        "uv run pytest",
        "uv run mypy apps src tests scripts",
    ):
        assert command in workflow
    assert "python-version-file: .python-version" in workflow
    assert 'node-version: "22"' in workflow
    assert 'version: "0.11.32"' in workflow
    assert "image: postgres:16.14" in workflow
    assert 'TASK003_POSTGRES_REQUIRED: "true"' in workflow
    assert "TEST_DATABASE_URL: postgresql+psycopg://imaging_app_test@127.0.0.1" in workflow
    assert "POSTGRES_HOST_AUTH_METHOD: trust" in workflow
    assert "POSTGRES_PASSWORD" not in workflow
    assert "continue-on-error" not in workflow
    assert "DIFY_API_KEY" not in workflow
    assert "TRANAI_API_KEY" not in workflow


def test_migrations_is_an_explicit_versioned_alembic_environment() -> None:
    files = sorted(
        path.relative_to(ROOT / "migrations").as_posix()
        for path in (ROOT / "migrations").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    )
    assert files == [
        "README.md",
        "env.py",
        "script.py.mako",
        "versions/.gitkeep",
        "versions/0001_m0_postgresql_baseline.py",
        "versions/0002_task004_public_event_replay.py",
        "versions/0003_task005b_scoring_slice.py",
        "versions/0004_task005b_scoring_hardening.py",
        "versions/0005_task005c_dify_turn_binding.py",
        "versions/0006_task005c_run_status_and_provider_task.py",
        "versions/0007_task011a_feishu_inbound.py",
        "versions/0008_task011a_feishu_outbound.py",
        "versions/0009_task011a_delivery_app_idx.py",
        "versions/0010_task011a_public_s1_audience.py",
    ]
    text = (ROOT / "migrations" / "README.md").read_text(encoding="utf-8")
    assert "TASK-003" in text
    migration_source = "\n".join(
        (ROOT / "migrations" / relative).read_text(encoding="utf-8")
        for relative in (
            "env.py",
            "versions/0001_m0_postgresql_baseline.py",
            "versions/0002_task004_public_event_replay.py",
            "versions/0003_task005b_scoring_slice.py",
            "versions/0004_task005b_scoring_hardening.py",
            "versions/0005_task005c_dify_turn_binding.py",
            "versions/0006_task005c_run_status_and_provider_task.py",
            "versions/0007_task011a_feishu_inbound.py",
            "versions/0008_task011a_feishu_outbound.py",
            "versions/0009_task011a_delivery_app_idx.py",
            "versions/0010_task011a_public_s1_audience.py",
        )
    )
    assert "create_all" not in migration_source
    assert "DB_MIGRATION_URL" in migration_source

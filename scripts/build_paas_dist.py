"""Build a deterministic, secret-free PaaS source bundle."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "dist" / "paas"
FILES = (
    ".dockerignore",
    ".env.paas.example",
    "Dockerfile",
    "README.md",
    "main.py",
    "pyproject.toml",
    "uv.lock",
)
DIRECTORIES = ("apps", "mysql_runtime", "scripts", "src")
BLOCKED_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}


def build(output: Path) -> tuple[int, int]:
    resolved = output.resolve()
    dist_root = (ROOT / "dist").resolve()
    if resolved == ROOT.resolve():
        raise ValueError("PAAS_DIST_OUTPUT_INVALID")
    if resolved.exists():
        if dist_root not in resolved.parents:
            raise ValueError("PAAS_DIST_OUTPUT_EXISTS_OUTSIDE_DIST")
        shutil.rmtree(resolved)
    resolved.mkdir(parents=True)
    file_count = 0
    for name in FILES:
        shutil.copy2(ROOT / name, resolved / name)
        file_count += 1
    for name in DIRECTORIES:
        destination = resolved / name
        shutil.copytree(
            ROOT / name,
            destination,
            ignore=shutil.ignore_patterns(*BLOCKED_NAMES, "*.pyc", "*.pyo"),
        )
        file_count += sum(1 for path in destination.rglob("*") if path.is_file())
    blocked = [
        path
        for path in resolved.rglob("*")
        if path.is_file()
        and (
            path.name == ".env"
            or (path.name.startswith(".env.") and path.name != ".env.paas.example")
        )
    ]
    if blocked:
        raise RuntimeError("PAAS_DIST_SECRET_FILE_DETECTED")
    total_bytes = sum(path.stat().st_size for path in resolved.rglob("*") if path.is_file())
    return file_count, total_bytes


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    try:
        files, total_bytes = build(args.output)
    except Exception:
        print("PAAS_DIST_BUILD_FAILED")
        return 2
    print(f"PAAS_DIST_BUILD_PASSED files={files} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

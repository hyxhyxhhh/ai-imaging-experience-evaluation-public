"""Exact-profile launcher for the controlled TASK-011A live verifier."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from imaging_domain.feishu_live import FeishuLiveMode

ROOT = Path(__file__).resolve().parents[2]
PROFILE_NAME = ".env.task011a.local"
PROFILE_PATH = ROOT / PROFILE_NAME
_STATUS = re.compile(r"^FEISHU_[A-Z0-9_]+$")
_AMBIENT_BLOCKED_EXACT = frozenset(
    {
        "DEMO_MODE",
        "ENV_FILE",
        "KNOWLEDGE_VERSION",
        "MODEL_PROVIDER",
        "PYTHONHOME",
        "PYTHONINSPECT",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "TASK011A_FINALIZE_IMPORT_PROBE",
        "TASK011A_DB_SSL_RECONCILE_IMPORT_PROBE",
        "VIRTUAL_ENV",
    }
)
_AMBIENT_BLOCKED_PREFIXES = (
    "ALEMBIC_",
    "APP_",
    "DATABASE_",
    "DB_",
    "DIFY_",
    "DOTENV_",
    "FEISHU_",
    "LOCAL_MVP_",
    "PG",
    "POSTGRES_",
    "PROFILE_",
    "SQLALCHEMY_",
    "TASK003_",
    "TEST_DATABASE_",
    "TRANAI_",
    "UV_",
)
_COMMON_STATUSES = {
    "FEISHU_LIVE_VERIFY_DISABLED": 0,
    "FEISHU_LIVE_CONFIGURATION_INVALID": 2,
    "FEISHU_LIVE_OPERATION_FAILED": 2,
}
_MODE_STATUSES: dict[FeishuLiveMode, dict[str, int]] = {
    FeishuLiveMode.PROVISION: {
        "FEISHU_PROVISIONED": 0,
        "FEISHU_PROVISION_REPLAYED": 0,
        "FEISHU_PROVISION_FAILED": 2,
    },
    FeishuLiveMode.DISABLE: {
        "FEISHU_MAPPING_DISABLED": 0,
        "FEISHU_DISABLE_FAILED": 2,
    },
    FeishuLiveMode.PREFLIGHT: {
        "FEISHU_PREFLIGHT_PASSED": 0,
        "FEISHU_PREFLIGHT_FAILED": 2,
    },
    FeishuLiveMode.CONNECTION_SMOKE: {
        "FEISHU_PREFLIGHT_FAILED": 2,
        "FEISHU_CONNECTION_FAILED": 2,
        "FEISHU_CONNECTION_INCONCLUSIVE": 3,
    },
    FeishuLiveMode.MESSAGE_EVIDENCE: {
        "FEISHU_MESSAGE_EVIDENCE_PASSED": 0,
        "FEISHU_MESSAGE_EVIDENCE_FAILED": 2,
    },
}


@dataclass(frozen=True, slots=True)
class LaunchResult:
    exit_code: int
    status_code: str


def launch_live_verifier(
    mode_value: str,
    *,
    profile_exists: Callable[[Path], bool] | None = None,
    profile_is_ignored: Callable[[Path], bool] | None = None,
    runner: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] | None = None,
) -> LaunchResult:
    """Check one exact path without reading it, then pass it only to ``uv --env-file``."""

    try:
        mode = FeishuLiveMode(mode_value)
    except ValueError:
        return LaunchResult(2, "FEISHU_LIVE_MODE_INVALID")
    exists = profile_exists or _profile_is_regular_file
    ignored = profile_is_ignored or _profile_is_git_ignored
    execute = runner or run_inner_verifier
    try:
        if not exists(PROFILE_PATH):
            return LaunchResult(2, "FEISHU_PROFILE_NOT_PROVISIONED")
        if not ignored(PROFILE_PATH):
            return LaunchResult(2, "FEISHU_PROFILE_NOT_IGNORED")
        completed = execute(_inner_command(mode))
    except Exception:
        return LaunchResult(2, "FEISHU_LIVE_OPERATION_FAILED")
    stdout = completed.stdout.strip()
    allowed_statuses = {**_COMMON_STATUSES, **_MODE_STATUSES[mode]}
    if (
        completed.stderr
        or "\n" in stdout
        or not _STATUS.fullmatch(stdout)
        or allowed_statuses.get(stdout) != completed.returncode
    ):
        return LaunchResult(2, "FEISHU_LIVE_OPERATION_FAILED")
    return LaunchResult(completed.returncode, stdout)


def _inner_command(mode: FeishuLiveMode) -> tuple[str, ...]:
    return (
        "uv",
        "run",
        "--no-sync",
        "--env-file",
        PROFILE_NAME,
        "python",
        "scripts/verify_feishu_live.py",
        mode.value,
    )


def _profile_is_git_ignored(path: Path) -> bool:
    del path
    completed = subprocess.run(
        ["git", "check-ignore", "--quiet", "--", PROFILE_NAME],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )
    return completed.returncode == 0


def _profile_is_regular_file(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def sanitize_live_subprocess_environment(
    environ: Mapping[str, str],
) -> dict[str, str]:
    """Remove every repo/profile override before ``uv --env-file`` loads one profile."""

    sanitized: dict[str, str] = {}
    for name, value in environ.items():
        normalized = name.upper()
        if normalized in _AMBIENT_BLOCKED_EXACT or normalized.startswith(
            _AMBIENT_BLOCKED_PREFIXES
        ):
            continue
        sanitized[name] = value
    return sanitized


def run_inner_verifier(
    command: Sequence[str],
    *,
    environ: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
        env=sanitize_live_subprocess_environment(
            os.environ if environ is None else environ
        ),
    )

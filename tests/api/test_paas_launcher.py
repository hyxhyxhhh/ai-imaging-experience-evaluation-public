from __future__ import annotations

from pathlib import Path

from apps.api.paas_config import PaaSSettings
from apps.runtime.launcher import RuntimeLauncher


def _settings(tmp_path: Path) -> PaaSSettings:
    return PaaSSettings(
        host="0.0.0.0",
        port=8080,
        shutdown_grace_seconds=20,
        supervisor_state_path=tmp_path / "runtime-state.json",
    )


def test_launcher_uses_python_entries_and_separate_mysql_profiles(tmp_path: Path) -> None:
    launcher = RuntimeLauncher(
        _settings(tmp_path),
        environ={
            "DB_URL": "postgresql+psycopg://must-not-survive",
            "MYSQL_RUNTIME_URL": "mysql+aiomysql://runtime",
        },
    )

    api_command = launcher._api_command()
    worker_command = launcher._worker_command()
    api_environment = launcher._api_environment()
    worker_environment = launcher._worker_environment()

    assert api_command[0] == worker_command[0]
    assert api_command[1:4] == ("-m", "uvicorn", "apps.api.paas_main:app")
    assert worker_command[1:] == ("scripts/run_feishu_worker.py",)
    assert api_environment["APP_ENV"] == "paas_mysql_dify"
    assert worker_environment["APP_ENV"] == "feishu_worker_mysql_runtime"
    assert "DB_URL" not in api_environment
    assert "DB_URL" not in worker_environment
    assert api_environment["MYSQL_RUNTIME_URL"].startswith("mysql+aiomysql://")


def test_dockerfile_is_non_root_python_entrypoint() -> None:
    dockerfile = Path("Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in dockerfile
    assert "USER 10001:10001" in dockerfile
    assert 'CMD ["python", "main.py"]' in dockerfile
    assert "EXPOSE 8080" in dockerfile
    assert "/actuator/health/readiness" in dockerfile
    assert "/bin/bash" not in dockerfile

"""Supervise the Formal API/Dispatcher and Feishu worker in one PaaS container."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path

from apps.api.paas_config import PaaSConfigurationError, PaaSSettings

ROOT = Path(__file__).resolve().parents[2]


class RuntimeLauncher:
    def __init__(self, settings: PaaSSettings, *, environ: Mapping[str, str] | None = None) -> None:
        self.settings = settings
        self._source_environment = dict(os.environ if environ is None else environ)
        self._children: list[subprocess.Popen[bytes]] = []
        self._stop_requested = False

    def run(self) -> int:
        self._install_signal_handlers()
        try:
            self.settings.supervisor_state_path.parent.mkdir(parents=True, exist_ok=True)
            self._children = [
                self._spawn(self._api_command(), self._api_environment()),
                self._spawn(self._worker_command(), self._worker_environment()),
            ]
            self._write_state(api="running", worker="running")
            while not self._stop_requested:
                failed = next((child for child in self._children if child.poll() is not None), None)
                if failed is not None:
                    self._write_state(api="failed", worker="failed")
                    return 2
                self._write_state(api="running", worker="running")
                time.sleep(1.0)
            self._write_state(api="stopping", worker="stopping")
            return 0
        finally:
            self._terminate_children()

    def request_stop(self, *_: object) -> None:
        self._stop_requested = True

    def _install_signal_handlers(self) -> None:
        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGINT, self.request_stop)

    def _spawn(
        self,
        command: Sequence[str],
        environment: Mapping[str, str],
    ) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            command,
            cwd=ROOT,
            env=dict(environment),
            stdin=subprocess.DEVNULL,
        )

    def _api_command(self) -> tuple[str, ...]:
        return (
            sys.executable,
            "-m",
            "uvicorn",
            "apps.api.paas_main:app",
            "--host",
            self.settings.host,
            "--port",
            str(self.settings.port),
            "--no-access-log",
        )

    @staticmethod
    def _worker_command() -> tuple[str, ...]:
        return (sys.executable, "scripts/run_feishu_worker.py")

    def _api_environment(self) -> dict[str, str]:
        environment = dict(self._source_environment)
        environment.update(
            {
                "APP_ENV": self.settings.formal_profile,
                "LOCAL_MVP_BIND_HOST": self.settings.host,
                "LOCAL_MVP_PORT": str(self.settings.port),
                "PAAS_LAUNCHER_PID": str(os.getpid()),
                "PAAS_SUPERVISOR_STATE_PATH": str(self.settings.supervisor_state_path),
            }
        )
        environment.pop("DB_URL", None)
        return environment

    def _worker_environment(self) -> dict[str, str]:
        environment = dict(self._source_environment)
        environment["APP_ENV"] = self.settings.feishu_profile
        environment.pop("DB_URL", None)
        return environment

    def _write_state(self, *, api: str, worker: str) -> None:
        path = self.settings.supervisor_state_path
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        payload = {
            "schemaVersion": "paas-runtime-state.v1",
            "launcherPid": os.getpid(),
            "api": api,
            "worker": worker,
            "updatedAt": time.time(),
        }
        temporary.write_text(
            json.dumps(payload, separators=(",", ":"), sort_keys=True),
            encoding="utf-8",
        )
        os.replace(temporary, path)

    def _terminate_children(self) -> None:
        deadline = time.monotonic() + self.settings.shutdown_grace_seconds
        for child in self._children:
            if child.poll() is None:
                child.terminate()
        for child in self._children:
            remaining = max(0.0, deadline - time.monotonic())
            if child.poll() is None:
                try:
                    child.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
        with suppress(OSError):
            self.settings.supervisor_state_path.unlink(missing_ok=True)


def main() -> int:
    try:
        settings = PaaSSettings.from_environment()
    except PaaSConfigurationError as exc:
        print(str(exc))
        return 2
    try:
        return RuntimeLauncher(settings).run()
    except Exception:
        print("PAAS_RUNTIME_FAILED")
        return 2


__all__ = ["RuntimeLauncher", "main"]

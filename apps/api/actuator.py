"""Company PaaS health aliases backed by the formal runtime readiness contract."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Response, status

from apps.api.formal_runtime import FormalRuntime

_SUPERVISOR_MAX_AGE_SECONDS = 5.0


def install_actuator_routes(api: FastAPI, *, supervisor_state_path: Path) -> None:
    @api.get("/actuator/health/liveness")
    async def actuator_liveness() -> dict[str, str]:
        return {"status": "UP"}

    async def readiness(response: Response) -> dict[str, Any]:
        runtime = api.state.formal_runtime
        if not isinstance(runtime, FormalRuntime):
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "DOWN", "components": {"runtime": "not_configured"}}
        runtime_ready, components = await runtime.readiness()
        supervisor_ready = _supervisor_ready(supervisor_state_path)
        if not runtime_ready or not supervisor_ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "UP" if runtime_ready and supervisor_ready else "DOWN",
            "components": {
                **{name: component.code for name, component in components.items()},
                "supervisor": "api_worker_running" if supervisor_ready else "worker_unavailable",
            },
        }

    api.add_api_route(
        "/actuator/health",
        readiness,
        methods=["GET"],
        name="actuator_health",
    )
    api.add_api_route(
        "/actuator/health/readiness",
        readiness,
        methods=["GET"],
        name="actuator_readiness",
    )


def _supervisor_ready(path: Path, *, now: float | None = None) -> bool:
    try:
        if path.is_symlink() or not path.is_file():
            return False
        payload = json.loads(path.read_text(encoding="utf-8"))
        updated_at = float(payload["updatedAt"])
        age = (time.time() if now is None else now) - updated_at
        expected_launcher_pid = int(os.environ.get("PAAS_LAUNCHER_PID", str(os.getppid())))
        return (
            0 <= age <= _SUPERVISOR_MAX_AGE_SECONDS
            and payload.get("api") == "running"
            and payload.get("worker") == "running"
            and payload.get("launcherPid") == expected_launcher_pid
        )
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError):
        return False


__all__ = ["install_actuator_routes"]

"""Fail-closed process configuration for the company non-production PaaS runtime."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from apps.api.formal_config import PAAS_MYSQL_DIFY_PROFILE
from apps.feishu_worker.config import FEISHU_WORKER_MYSQL_RUNTIME_PROFILE


class PaaSConfigurationError(ValueError):
    """A fixed configuration error that never contains environment values."""


@dataclass(frozen=True, slots=True)
class PaaSSettings:
    host: str
    port: int
    shutdown_grace_seconds: float
    supervisor_state_path: Path
    formal_profile: str = PAAS_MYSQL_DIFY_PROFILE
    feishu_profile: str = FEISHU_WORKER_MYSQL_RUNTIME_PROFILE

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> PaaSSettings:
        source = os.environ if environ is None else environ
        if source.get("PAAS_RUNTIME_ENABLED", "").casefold() not in {"1", "true", "yes"}:
            raise PaaSConfigurationError("PAAS_RUNTIME_DISABLED")
        host = source.get("PAAS_BIND_HOST", "0.0.0.0")
        if host != "0.0.0.0":
            raise PaaSConfigurationError("PAAS_BIND_HOST_INVALID")
        try:
            port = int(source.get("PORT", "8080"))
            grace = float(source.get("PAAS_SHUTDOWN_GRACE_SECONDS", "20"))
        except ValueError:
            raise PaaSConfigurationError("PAAS_RUNTIME_CONFIG_INVALID") from None
        if not 8080 <= port <= 8089:
            raise PaaSConfigurationError("PAAS_PORT_INVALID")
        if not 5 <= grace <= 60:
            raise PaaSConfigurationError("PAAS_SHUTDOWN_GRACE_INVALID")
        state_path = Path(
            source.get("PAAS_SUPERVISOR_STATE_PATH", "/tmp/imaging-ai-runtime-state.json")
        )
        if not state_path.is_absolute():
            raise PaaSConfigurationError("PAAS_SUPERVISOR_STATE_PATH_INVALID")
        if source.get("MYSQL_COMPANY_TEST_APPROVED") != "YES":
            raise PaaSConfigurationError("PAAS_COMPANY_MYSQL_NOT_APPROVED")
        if source.get("FEISHU_WORKER_ENABLED", "").casefold() not in {"1", "true", "yes"}:
            raise PaaSConfigurationError("PAAS_FEISHU_WORKER_REQUIRED")
        if source.get("FEISHU_OUTBOUND_ENABLED", "").casefold() not in {"1", "true", "yes"}:
            raise PaaSConfigurationError("PAAS_FEISHU_OUTBOUND_REQUIRED")
        return cls(
            host=host,
            port=port,
            shutdown_grace_seconds=grace,
            supervisor_state_path=state_path,
        )


__all__ = ["PaaSConfigurationError", "PaaSSettings"]

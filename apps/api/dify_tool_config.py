"""Fail-closed configuration for the dedicated Dify Tool ingress."""

import os
from dataclasses import dataclass, field

DIFY_TOOL_INGRESS_PROFILE = "dify_tool_ingress"
DIFY_TOOL_SCORING_INGRESS_PROFILE = "dify_tool_ingress_scoring"
DIFY_TOOL_FORMAL_INGRESS_PROFILE = "dify_tool_ingress_formal"


@dataclass(frozen=True, slots=True)
class DifyToolIngressSettings:
    profile: str
    enabled: bool
    bind_host: str
    port: int
    token: str = field(repr=False)
    max_body_bytes: int = 32 * 1024
    max_concurrency: int = 4
    rate_limit_requests: int = 30
    rate_limit_window_seconds: float = 60.0
    timeout_seconds: float = 10.0
    configuration_error: str | None = None

    @property
    def configured(self) -> bool:
        allowed_profile = self.profile in {
            DIFY_TOOL_INGRESS_PROFILE,
            DIFY_TOOL_SCORING_INGRESS_PROFILE,
            DIFY_TOOL_FORMAL_INGRESS_PROFILE,
            "openapi",
        }
        return bool(
            self.configuration_error is None
            and allowed_profile
            and self.enabled
            and self.bind_host == "127.0.0.1"
            and 1 <= self.port <= 65_535
            and len(self.token.encode("utf-8")) >= 32
            and 1 <= self.max_concurrency <= 64
            and 1 <= self.rate_limit_requests <= 10_000
            and 1.0 <= self.rate_limit_window_seconds <= 3600.0
            and 0.1 <= self.timeout_seconds <= 120.0
        )

    @classmethod
    def unconfigured(
        cls, error: str = "DIFY_TOOL_INGRESS_PROFILE_REQUIRED"
    ) -> "DifyToolIngressSettings":
        return cls(
            profile="unconfigured",
            enabled=False,
            bind_host="127.0.0.1",
            port=8040,
            token="",
            configuration_error=error,
        )

    @classmethod
    def for_openapi(cls) -> "DifyToolIngressSettings":
        return cls(
            profile="openapi",
            enabled=True,
            bind_host="127.0.0.1",
            port=8040,
            token="offline-contract-token-not-used-at-runtime",
        )

    @classmethod
    def from_environment(cls) -> "DifyToolIngressSettings":
        profile = os.environ.get("APP_ENV", "")
        if profile not in {
            DIFY_TOOL_INGRESS_PROFILE,
            DIFY_TOOL_SCORING_INGRESS_PROFILE,
            DIFY_TOOL_FORMAL_INGRESS_PROFILE,
        }:
            return cls.unconfigured()

        enabled = _read_bool("DIFY_TOOL_INGRESS_ENABLED", False)
        bind_host = os.environ.get("DIFY_TOOL_INGRESS_BIND_HOST", "127.0.0.1")
        token = os.environ.get("DIFY_TOOL_API_TOKEN", "")
        local_mvp_token = os.environ.get("LOCAL_MVP_AUTH_TOKEN", "")
        dify_api_key = os.environ.get("DIFY_API_KEY", "")
        port = _read_int("DIFY_TOOL_INGRESS_PORT", 8040)
        max_concurrency = _read_int("DIFY_TOOL_MAX_CONCURRENCY", 4)
        rate_requests = _read_int("DIFY_TOOL_RATE_LIMIT_REQUESTS", 30)
        rate_window = _read_float("DIFY_TOOL_RATE_LIMIT_WINDOW_SECONDS", 60.0)
        timeout = _read_float("DIFY_TOOL_TIMEOUT_SECONDS", 10.0)

        error: str | None = None
        if not enabled:
            error = "DIFY_TOOL_INGRESS_NOT_ENABLED"
        elif bind_host != "127.0.0.1":
            error = "DIFY_TOOL_INGRESS_LOOPBACK_REQUIRED"
        elif not 1 <= port <= 65_535:
            error = "DIFY_TOOL_INGRESS_PORT_INVALID"
        elif len(token.encode("utf-8")) < 32:
            error = "DIFY_TOOL_AUTH_REQUIRED"
        elif (local_mvp_token and secrets_equal(token, local_mvp_token)) or (
            dify_api_key and secrets_equal(token, dify_api_key)
        ):
            error = "DIFY_TOOL_AUTH_REUSE_FORBIDDEN"
        elif not 1 <= max_concurrency <= 64:
            error = "DIFY_TOOL_CONCURRENCY_INVALID"
        elif not 1 <= rate_requests <= 10_000 or not 1.0 <= rate_window <= 3600.0:
            error = "DIFY_TOOL_RATE_LIMIT_INVALID"
        elif not 0.1 <= timeout <= 120.0:
            error = "DIFY_TOOL_TIMEOUT_INVALID"

        return cls(
            profile=profile,
            enabled=enabled,
            bind_host=bind_host,
            port=port,
            token=token,
            max_concurrency=max_concurrency,
            rate_limit_requests=rate_requests,
            rate_limit_window_seconds=rate_window,
            timeout_seconds=timeout,
            configuration_error=error,
        )


def secrets_equal(left: str, right: str) -> bool:
    import secrets

    return secrets.compare_digest(left, right)


def _read_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    return default if raw is None else raw.casefold() in {"1", "true", "yes", "on"}


def _read_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return 0


def _read_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return 0.0

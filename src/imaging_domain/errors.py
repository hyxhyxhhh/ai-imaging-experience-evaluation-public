"""Sanitized domain errors safe for API mapping."""

from typing import Any


class DomainError(Exception):
    def __init__(
        self,
        *,
        code: str,
        message: str,
        status_code: int,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
        diagnostic_exception_type: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.details = details or {}
        self.diagnostic_exception_type = diagnostic_exception_type


class ProviderNotConfiguredError(DomainError):
    def __init__(self, provider: str) -> None:
        super().__init__(
            code="PROVIDER_NOT_CONFIGURED",
            message=f"{provider} 尚未配置，本地演示请使用 FakeProvider。",
            status_code=503,
            retryable=False,
            details={"provider": provider},
        )

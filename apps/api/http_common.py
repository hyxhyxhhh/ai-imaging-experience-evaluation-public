"""Shared sanitized HTTP boundaries for the formal API target."""

import json
import logging
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from contracts.formal_api import FormalErrorBody, FormalErrorResponse
from imaging_domain.errors import DomainError
from imaging_domain.persistence import RepositoryError
from observability import new_request_id

LOGGER = logging.getLogger("imaging.formal.api")
_SAFE_VALUE = re.compile(r"[^\w .()|/-]", flags=re.UNICODE)


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = new_request_id()
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


def request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else new_request_id()


def error_response(
    *,
    request_id_value: str,
    code: str,
    message: str,
    status_code: int,
    retryable: bool = False,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    payload = FormalErrorResponse(
        error=FormalErrorBody(
            code=code,
            message=message,
            details=details or {},
            retryable=retryable,
            request_id=request_id_value,
        )
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json", by_alias=True),
    )


def install_error_handlers(api: FastAPI) -> None:
    @api.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
        _log_failure(request, exc.code, type(exc).__name__)
        return error_response(
            request_id_value=request_id(request),
            code=exc.code,
            message=exc.message,
            status_code=exc.status_code,
            retryable=exc.retryable,
            # The formal boundary never forwards provider/domain diagnostic
            # payloads. Typed validation errors have their own safe shape.
            details={},
        )

    @api.exception_handler(RepositoryError)
    async def handle_repository_error(request: Request, exc: RepositoryError) -> JSONResponse:
        status_code, public_code, message = _repository_error_mapping(exc)
        _log_failure(request, public_code, type(exc).__name__)
        return error_response(
            request_id_value=request_id(request),
            code=public_code,
            message=message,
            status_code=status_code,
            retryable=exc.retryable,
        )

    @api.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        _log_failure(request, "VALIDATION_FAILED", type(exc).__name__)
        errors = [
            {"location": [str(part) for part in item["loc"]], "type": item["type"]}
            for item in exc.errors()
        ]
        return error_response(
            request_id_value=request_id(request),
            code="VALIDATION_FAILED",
            message="请求格式或字段校验失败。",
            status_code=422,
            details={"errors": errors},
        )

    @api.exception_handler(ValidationError)
    async def handle_output_validation(request: Request, exc: ValidationError) -> JSONResponse:
        _log_failure(request, "OUTPUT_VALIDATION_FAILED", type(exc).__name__)
        return error_response(
            request_id_value=request_id(request),
            code="OUTPUT_VALIDATION_FAILED",
            message="服务输出未通过正式契约校验。",
            status_code=500,
        )

    @api.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        _log_failure(request, "INTERNAL_ERROR", type(exc).__name__)
        return error_response(
            request_id_value=request_id(request),
            code="INTERNAL_ERROR",
            message="服务发生未预期错误，请使用 requestId 联系维护人员。",
            status_code=500,
        )


def _repository_error_mapping(exc: RepositoryError) -> tuple[int, str, str]:
    if exc.code in {"ENTITY_NOT_FOUND"}:
        return 404, "RESOURCE_NOT_FOUND", "资源不存在或不可访问。"
    if exc.code in {"CONCURRENT_UPDATE"}:
        return 409, "VERSION_CONFLICT", "资源已发生变化，请刷新后重试。"
    if exc.code in {"IDEMPOTENCY_CONFLICT"}:
        return 409, exc.code, "Idempotency-Key 已用于不同请求。"
    if exc.code in {"INVALID_STATE_TRANSITION"}:
        return 409, exc.code, "当前资源状态不允许该操作。"
    if exc.code.startswith("INVALID_"):
        return 400, exc.code, "请求参数无效。"
    if exc.code in {"REPOSITORY_UNAVAILABLE"}:
        return 503, "DATABASE_UNAVAILABLE", "持久化服务暂不可用。"
    return 500, "PERSISTENCE_OPERATION_FAILED", "持久化操作失败。"


def _log_failure(request: Request, code: str, exception_type: str) -> None:
    payload = {
        "event": "request.failed",
        "requestId": _sanitize(request_id(request)),
        "errorCode": _sanitize(code),
        "exceptionType": _sanitize(exception_type),
    }
    LOGGER.warning(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def _sanitize(value: str) -> str:
    return _SAFE_VALUE.sub("_", value)[:160] or "unknown"

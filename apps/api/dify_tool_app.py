"""Dedicated loopback-only FastAPI composition for seven Dify tools."""

import asyncio
import hashlib
import json
import logging
import re
from asyncio import wait_for as wait_for_request
from collections import deque
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from time import monotonic

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from apps.api.dify_tool_config import DifyToolIngressSettings
from apps.api.dify_tool_routes import DIFY_TOOL_PATHS, DifyToolService, create_dify_tool_router
from contracts.api import ErrorBody, ErrorResponse
from imaging_domain.business import BusinessCapabilityGateway, UnavailableBusinessCapabilityGateway
from imaging_domain.errors import DomainError
from observability import new_request_id

LOGGER = logging.getLogger("imaging.dify_tool.ingress")
_SAFE_CODE = re.compile(r"[^A-Z0-9_]", flags=re.ASCII)


class SlidingWindowRateLimiter:
    """Small in-process limiter; the key is a token digest plus endpoint."""

    def __init__(
        self,
        *,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._limit = limit
        self._window_seconds = window_seconds
        self._clock = clock
        self._entries: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def try_acquire(self, key: str) -> bool:
        now = self._clock()
        cutoff = now - self._window_seconds
        async with self._lock:
            entries = self._entries.setdefault(key, deque())
            while entries and entries[0] <= cutoff:
                entries.popleft()
            if len(entries) >= self._limit:
                return False
            entries.append(now)
            return True


class ConcurrencyGate:
    """Immediate bounded admission without queueing untrusted requests."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._active = 0
        self._lock = asyncio.Lock()

    async def try_acquire(self) -> bool:
        async with self._lock:
            if self._active >= self._limit:
                return False
            self._active += 1
            return True

    async def release(self) -> None:
        async with self._lock:
            self._active = max(0, self._active - 1)


class BoundaryRejection(Exception):
    def __init__(self, *, status_code: int, code: str, message: str, retryable: bool = False):
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable


class DifyToolIngressBoundary:
    """Pure ASGI boundary that validates headers before consuming a body."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings: DifyToolIngressSettings,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.app = app
        self.settings = settings
        self._clock = clock
        self._rate_limiter = SlidingWindowRateLimiter(
            limit=settings.rate_limit_requests,
            window_seconds=settings.rate_limit_window_seconds,
            clock=clock,
        )
        self._concurrency = ConcurrencyGate(settings.max_concurrency)
        self._token_digest = hashlib.sha256(settings.token.encode("utf-8")).hexdigest()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = new_request_id()
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        path = str(scope.get("path", ""))
        method = str(scope.get("method", ""))
        capability = DIFY_TOOL_PATHS.get(path)
        tool_name = capability.value if capability is not None else "unmatched"
        started_at = self._clock()
        status_code = 500
        direct_error_code: str | None = None

        async def guarded_send(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if not name.lower().startswith(b"access-control-")
                    and name.lower() not in {b"cache-control", b"x-request-id"}
                ]
                headers.extend(
                    [
                        (b"cache-control", b"no-store"),
                        (b"x-request-id", request_id.encode("ascii")),
                    ]
                )
                message = {**message, "headers": headers}
            await send(message)

        acquired = False
        try:
            if capability is None or method != "POST":
                await self.app(scope, receive, guarded_send)
                return
            try:
                token = self._validate_headers(scope)
                rate_key = f"{self._token_digest}:{path}"
                if not await self._rate_limiter.try_acquire(rate_key):
                    raise BoundaryRejection(
                        status_code=429,
                        code="DIFY_TOOL_RATE_LIMITED",
                        message="业务工具调用频率超过限制。",
                        retryable=True,
                    )
                acquired = await self._concurrency.try_acquire()
                if not acquired:
                    raise BoundaryRejection(
                        status_code=503,
                        code="DIFY_TOOL_CONCURRENCY_LIMITED",
                        message="业务工具入口当前繁忙。",
                        retryable=True,
                    )
                buffered_messages: list[Message] = []

                async def buffer_send(message: Message) -> None:
                    # Do not expose a partial downstream response before the hard timeout
                    # has completed. This lets the boundary return one controlled 504 even
                    # if request parsing or the route started producing a response.
                    buffered_messages.append(message)

                async def process_request() -> None:
                    body = await self._read_validated_body(scope, receive)
                    replayed = False

                    async def replay_receive() -> Message:
                        nonlocal replayed
                        if replayed:
                            return {"type": "http.disconnect"}
                        replayed = True
                        return {"type": "http.request", "body": body, "more_body": False}

                    await self.app(scope, replay_receive, buffer_send)

                del token
                try:
                    await wait_for_request(
                        process_request(), timeout=self.settings.timeout_seconds
                    )
                except TimeoutError as exc:
                    raise BoundaryRejection(
                        status_code=504,
                        code="DIFY_TOOL_REQUEST_TIMEOUT",
                        message="业务工具调用超时。",
                        retryable=True,
                    ) from exc

                for message in buffered_messages:
                    await guarded_send(message)
            except BoundaryRejection as exc:
                direct_error_code = exc.code
                await _send_error(
                    scope=scope,
                    receive=receive,
                    send=guarded_send,
                    request_id=request_id,
                    status_code=exc.status_code,
                    code=exc.code,
                    message=exc.message,
                    retryable=exc.retryable,
                )
        finally:
            if acquired:
                await self._concurrency.release()
            error_code = direct_error_code or state.get("error_code")
            if not isinstance(error_code, str):
                error_code = "NONE" if status_code < 400 else f"HTTP_{status_code}"
            duration_ms = max(0, int((self._clock() - started_at) * 1000))
            LOGGER.info(
                json.dumps(
                    {
                        "durationMs": duration_ms,
                        "errorCode": _sanitize_code(error_code),
                        "requestId": request_id,
                        "statusCode": status_code,
                        "toolName": tool_name,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )

    def _validate_headers(self, scope: Scope) -> str:
        if not self.settings.configured:
            raise BoundaryRejection(
                status_code=503,
                code=self.settings.configuration_error or "DIFY_TOOL_INGRESS_NOT_READY",
                message="Dify 业务工具入口未就绪。",
                retryable=False,
            )
        if _header_values(scope, b"origin"):
            raise BoundaryRejection(
                status_code=403,
                code="TOOL_BROWSER_ORIGIN_FORBIDDEN",
                message="业务工具入口不接受浏览器 Origin。",
            )
        if _header_values(scope, b"transfer-encoding"):
            raise BoundaryRejection(
                status_code=400,
                code="TOOL_TRANSFER_ENCODING_FORBIDDEN",
                message="业务工具请求不接受 Transfer-Encoding。",
            )

        encodings = _header_values(scope, b"content-encoding")
        if len(encodings) > 1 or (encodings and encodings[0].strip().casefold() != "identity"):
            raise BoundaryRejection(
                status_code=415,
                code="TOOL_CONTENT_ENCODING_UNSUPPORTED",
                message="业务工具请求只接受 identity 编码。",
            )
        content_types = _header_values(scope, b"content-type")
        media_type = content_types[0].split(";", 1)[0].strip().casefold() if content_types else ""
        if len(content_types) != 1 or media_type != "application/json":
            raise BoundaryRejection(
                status_code=415,
                code="TOOL_CONTENT_TYPE_UNSUPPORTED",
                message="业务工具请求只接受 application/json。",
            )

        lengths = _header_values(scope, b"content-length")
        if not lengths:
            raise BoundaryRejection(
                status_code=411,
                code="TOOL_CONTENT_LENGTH_REQUIRED",
                message="业务工具请求必须提供 Content-Length。",
            )
        if (
            len(lengths) != 1
            or len(lengths[0]) > 10
            or not lengths[0].isascii()
            or not lengths[0].isdigit()
        ):
            raise BoundaryRejection(
                status_code=400,
                code="TOOL_CONTENT_LENGTH_INVALID",
                message="业务工具请求长度无效。",
            )
        content_length = int(lengths[0])
        if content_length <= 0:
            raise BoundaryRejection(
                status_code=400,
                code="TOOL_CONTENT_LENGTH_INVALID",
                message="业务工具请求长度无效。",
            )
        if content_length > self.settings.max_body_bytes:
            raise BoundaryRejection(
                status_code=413,
                code="TOOL_REQUEST_TOO_LARGE",
                message="业务工具请求超过安全限制。",
            )

        authorization = _header_values(scope, b"authorization")
        if len(authorization) != 1:
            raise BoundaryRejection(
                status_code=401,
                code="DIFY_TOOL_UNAUTHORIZED",
                message="Dify 业务工具鉴权失败。",
            )
        scheme, separator, token = authorization[0].partition(" ")
        if (
            not separator
            or scheme.casefold() != "bearer"
            or not token
            or not secrets_compare(token, self.settings.token)
        ):
            raise BoundaryRejection(
                status_code=401,
                code="DIFY_TOOL_UNAUTHORIZED",
                message="Dify 业务工具鉴权失败。",
            )
        return token

    async def _read_validated_body(self, scope: Scope, receive: Receive) -> bytes:
        expected = int(_header_values(scope, b"content-length")[0])
        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                raise BoundaryRejection(
                    status_code=400,
                    code="TOOL_BODY_INCOMPLETE",
                    message="业务工具请求正文不完整。",
                )
            if message["type"] != "http.request":
                continue
            chunk = bytes(message.get("body", b""))
            next_total = total + len(chunk)
            if next_total > self.settings.max_body_bytes:
                raise BoundaryRejection(
                    status_code=413,
                    code="TOOL_REQUEST_TOO_LARGE",
                    message="业务工具请求超过安全限制。",
                )
            if next_total > expected:
                raise BoundaryRejection(
                    status_code=400,
                    code="TOOL_CONTENT_LENGTH_MISMATCH",
                    message="业务工具请求长度不一致。",
                )
            chunks.append(chunk)
            total = next_total
            if not message.get("more_body", False):
                break
        if total != expected:
            raise BoundaryRejection(
                status_code=400,
                code="TOOL_CONTENT_LENGTH_MISMATCH",
                message="业务工具请求长度不一致。",
            )
        body = b"".join(chunks)
        try:
            decoded = body.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise BoundaryRejection(
                status_code=400,
                code="TOOL_BODY_ENCODING_INVALID",
                message="业务工具请求正文编码无效。",
            ) from exc
        if len(decoded.encode("utf-8")) > self.settings.max_body_bytes:
            raise BoundaryRejection(
                status_code=413,
                code="TOOL_REQUEST_TOO_LARGE",
                message="业务工具请求超过安全限制。",
            )
        return body


def create_dify_tool_app(
    *,
    settings: DifyToolIngressSettings | None = None,
    gateway: BusinessCapabilityGateway | None = None,
    clock: Callable[[], float] = monotonic,
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
) -> FastAPI:
    """Compose the isolated app without loading environment or dependencies."""

    resolved_settings = settings or DifyToolIngressSettings.unconfigured()
    resolved_gateway = gateway or UnavailableBusinessCapabilityGateway()
    service = DifyToolService(
        gateway=resolved_gateway,
        enabled=resolved_settings.configured,
        token=resolved_settings.token,
        max_payload_bytes=resolved_settings.max_body_bytes,
        timeout_seconds=resolved_settings.timeout_seconds,
    )
    api = FastAPI(
        title="Imaging Experience Dify Tool API",
        version="1.0.0",
        description="Seven server-to-server business tools. Runtime schema endpoints are disabled.",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    api.state.dify_tool_settings = resolved_settings
    api.state.dify_tool_gateway = resolved_gateway
    tool_router = create_dify_tool_router(service=service, document_ingress_boundary=True)
    api.router.routes.extend(tool_router.routes)
    _install_exception_handlers(api)
    api.add_middleware(DifyToolIngressBoundary, settings=resolved_settings, clock=clock)
    return api


def create_dify_tool_openapi_app() -> FastAPI:
    return create_dify_tool_app(settings=DifyToolIngressSettings.for_openapi())


def _install_exception_handlers(api: FastAPI) -> None:
    @api.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
        code = _sanitize_code(exc.code)
        if exc.status_code >= 500 and code not in {
            "BUSINESS_CAPABILITY_OUTPUT_INVALID",
            "DIFY_TOOL_TIMEOUT",
        }:
            code = "DIFY_TOOL_OPERATION_FAILED"
        request.state.error_code = code
        return _json_error(
            request_id=_request_id(request),
            status_code=exc.status_code,
            code=code,
            message=_public_message(exc.status_code),
            retryable=exc.retryable,
        )

    @api.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        del exc
        request.state.error_code = "VALIDATION_FAILED"
        return _json_error(
            request_id=_request_id(request),
            status_code=422,
            code="VALIDATION_FAILED",
            message="业务工具请求未通过契约校验。",
        )

    @api.exception_handler(ValidationError)
    async def handle_output_validation(request: Request, exc: ValidationError) -> JSONResponse:
        del exc
        request.state.error_code = "BUSINESS_CAPABILITY_OUTPUT_INVALID"
        return _json_error(
            request_id=_request_id(request),
            status_code=502,
            code="BUSINESS_CAPABILITY_OUTPUT_INVALID",
            message="业务能力输出未通过契约校验。",
        )

    @api.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "RESOURCE_NOT_FOUND" if exc.status_code == 404 else "METHOD_NOT_ALLOWED"
        request.state.error_code = code
        return _json_error(
            request_id=_request_id(request),
            status_code=exc.status_code,
            code=code,
            message="资源不存在。" if exc.status_code == 404 else "请求方法不受支持。",
        )

    @api.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        del exc
        request.state.error_code = "INTERNAL_ERROR"
        return _json_error(
            request_id=_request_id(request),
            status_code=500,
            code="INTERNAL_ERROR",
            message="业务工具入口发生未预期错误。",
        )


async def _send_error(
    *,
    scope: Scope,
    receive: Receive,
    send: Send,
    request_id: str,
    status_code: int,
    code: str,
    message: str,
    retryable: bool,
) -> None:
    response = _json_error(
        request_id=request_id,
        status_code=status_code,
        code=code,
        message=message,
        retryable=retryable,
    )
    await response(scope, receive, send)


def _json_error(
    *,
    request_id: str,
    status_code: int,
    code: str,
    message: str,
    retryable: bool = False,
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorBody(
            code=code,
            message=message,
            details={},
            retryable=retryable,
            request_id=request_id,
        )
    )
    headers = {"WWW-Authenticate": "Bearer"} if status_code == 401 else None
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json", by_alias=True),
        headers=headers,
    )


def _header_values(scope: Scope, name: bytes) -> list[str]:
    return [
        value.decode("latin-1")
        for header_name, value in scope.get("headers", [])
        if header_name.lower() == name
    ]


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else new_request_id()


def _public_message(status_code: int) -> str:
    if status_code == 401:
        return "Dify 业务工具鉴权失败。"
    if status_code == 404:
        return "业务工具入口未启用。"
    if status_code == 504:
        return "业务能力执行超时。"
    if status_code == 502:
        return "业务能力输出未通过契约校验。"
    if status_code == 503:
        return "业务工具入口暂不可用。"
    if 400 <= status_code < 500:
        return "业务工具请求无效。"
    return "业务工具入口发生未预期错误。"


def _sanitize_code(value: str) -> str:
    return _SAFE_CODE.sub("_", value.upper())[:120] or "UNKNOWN_ERROR"


def secrets_compare(left: str, right: str) -> bool:
    import secrets

    return secrets.compare_digest(left, right)

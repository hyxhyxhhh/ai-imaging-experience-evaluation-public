"""Reusable seven-tool router and capability trust boundary."""

import asyncio
import secrets
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import APIRouter, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from contracts.api import ErrorResponse
from contracts.business import (
    BusinessCapability,
    BusinessCapabilityRequest,
    BusinessCapabilityResponse,
    BusinessCapabilityResult,
    capability_accepts_intent,
)
from imaging_domain.business import BusinessCapabilityGateway
from imaging_domain.errors import DomainError

DIFY_TOOL_PATH_PREFIX = "/api/v1/dify-tools"
DIFY_TOOL_PATHS: dict[str, BusinessCapability] = {
    f"{DIFY_TOOL_PATH_PREFIX}/{capability.value}": capability
    for capability in BusinessCapability
}

_DIFY_TOOL_BEARER = HTTPBearer(
    auto_error=False,
    scheme_name="DifyToolBearer",
    description="独立于 Dify App Key 和浏览器凭据的服务端工具 Bearer token。",
)
DifyToolCredentials = Annotated[
    HTTPAuthorizationCredentials | None,
    Security(_DIFY_TOOL_BEARER),
]

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorResponse, "description": "请求边界校验失败"},
    401: {"model": ErrorResponse, "description": "工具鉴权失败"},
    403: {"model": ErrorResponse, "description": "浏览器 Origin 被拒绝"},
    411: {"model": ErrorResponse, "description": "缺少 Content-Length"},
    413: {"model": ErrorResponse, "description": "请求超过 32 KiB"},
    415: {"model": ErrorResponse, "description": "媒体类型或编码不受支持"},
    422: {"model": ErrorResponse, "description": "请求契约校验失败"},
    429: {"model": ErrorResponse, "description": "调用频率超过限制"},
    500: {"model": ErrorResponse, "description": "脱敏后的内部错误"},
    502: {"model": ErrorResponse, "description": "业务能力输出契约无效"},
    503: {"model": ErrorResponse, "description": "入口或业务能力未就绪"},
    504: {"model": ErrorResponse, "description": "业务能力执行超时"},
}

_COMPATIBILITY_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse, "description": "资源不存在或不可访问"},
    422: {"model": ErrorResponse, "description": "请求或领域校验失败"},
    500: {"model": ErrorResponse, "description": "脱敏后的服务错误"},
    502: {"model": ErrorResponse, "description": "Provider 输出校验失败"},
    503: {"model": ErrorResponse, "description": "Provider 未配置或服务未就绪"},
}


@dataclass(slots=True)
class DifyToolService:
    """Authenticates, executes and revalidates one approved capability."""

    gateway: BusinessCapabilityGateway
    enabled: bool
    token: str = field(repr=False)
    max_payload_bytes: int = 32 * 1024
    timeout_seconds: float | None = None

    async def invoke(
        self,
        *,
        request: Request,
        payload: BusinessCapabilityRequest,
        capability: BusinessCapability,
        credentials: HTTPAuthorizationCredentials | None,
    ) -> BusinessCapabilityResponse:
        if not self.enabled:
            raise DomainError(
                code="DIFY_TOOL_API_DISABLED",
                message="Dify 业务工具入口未启用。",
                status_code=404,
            )
        if not self._authorized(credentials):
            raise DomainError(
                code="DIFY_TOOL_UNAUTHORIZED",
                message="Dify 业务工具鉴权失败。",
                status_code=401,
            )
        if len(payload.model_dump_json(by_alias=True).encode("utf-8")) > self.max_payload_bytes:
            raise DomainError(
                code="TOOL_REQUEST_TOO_LARGE",
                message="业务工具请求超过安全限制。",
                status_code=413,
            )
        if not capability_accepts_intent(
            capability=capability, intent=payload.query_plan.intent
        ):
            raise DomainError(
                code="BUSINESS_CAPABILITY_INTENT_MISMATCH",
                message="当前业务工具不接受该查询意图。",
                status_code=422,
            )

        execution = self.gateway.execute(
            capability=capability,
            query_plan=payload.query_plan,
            conversation_ref=payload.conversation_ref,
            turn_ref=payload.turn_ref,
        )
        try:
            if self.timeout_seconds is None:
                raw_result = await execution
            else:
                raw_result = await asyncio.wait_for(execution, timeout=self.timeout_seconds)
        except TimeoutError as exc:
            raise DomainError(
                code="DIFY_TOOL_TIMEOUT",
                message="业务能力执行超时。",
                status_code=504,
                retryable=True,
                diagnostic_exception_type="BusinessCapabilityTimeoutError",
            ) from exc

        try:
            raw_payload = raw_result.model_dump(mode="python")
            result = BusinessCapabilityResult.model_validate(raw_payload)
        except (AttributeError, TypeError) as exc:
            raise DomainError(
                code="BUSINESS_CAPABILITY_OUTPUT_INVALID",
                message="业务工具输出未通过契约校验。",
                status_code=502,
                diagnostic_exception_type="BusinessCapabilityOutputValidationError",
            ) from exc
        if (
            result.source_capability is not capability
            or result.query_intent is not payload.query_plan.intent
            or result.turn_ref != payload.turn_ref
        ):
            raise DomainError(
                code="BUSINESS_CAPABILITY_OUTPUT_INVALID",
                message="业务工具输出未绑定当前请求。",
                status_code=502,
                diagnostic_exception_type="BusinessCapabilityOutputBindingError",
            )
        request_id = getattr(request.state, "request_id", None)
        if not isinstance(request_id, str):
            raise DomainError(
                code="REQUEST_CONTEXT_INVALID",
                message="请求追踪上下文无效。",
                status_code=500,
            )
        return BusinessCapabilityResponse(request_id=request_id, result=result)

    def _authorized(self, credentials: HTTPAuthorizationCredentials | None) -> bool:
        return bool(
            credentials is not None
            and credentials.scheme.casefold() == "bearer"
            and credentials.credentials
            and secrets.compare_digest(credentials.credentials, self.token)
        )


def create_dify_tool_router(
    *, service: DifyToolService, document_ingress_boundary: bool = False
) -> APIRouter:
    """Create exactly the seven approved POST operations."""

    router = APIRouter()

    def add_route(path: str, capability: BusinessCapability) -> None:
        async def endpoint(
            request: Request,
            payload: BusinessCapabilityRequest,
            credentials: DifyToolCredentials,
        ) -> BusinessCapabilityResponse:
            return await service.invoke(
                request=request,
                payload=payload,
                capability=capability,
                credentials=credentials,
            )

        endpoint.__name__ = f"tool_{capability.value}"
        router.add_api_route(
            path,
            endpoint,
            methods=["POST"],
            response_model=BusinessCapabilityResponse,
            responses=(
                _ERROR_RESPONSES if document_ingress_boundary else _COMPATIBILITY_RESPONSES
            ),
            operation_id=(
                f"dify_tool_{capability.value}" if document_ingress_boundary else None
            ),
            summary=f"Invoke {capability.value}" if document_ingress_boundary else None,
        )

    for path, capability in DIFY_TOOL_PATHS.items():
        add_route(path, capability)
    return router

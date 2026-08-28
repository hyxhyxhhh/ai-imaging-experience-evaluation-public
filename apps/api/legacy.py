"""FastAPI entry point for the local first-week Web Demo."""

import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from apps.api.config import Settings
from apps.api.dify_tool_routes import DifyToolService, create_dify_tool_router
from contracts.api import (
    BusinessResultResponse,
    ConversationListResponse,
    ConversationResponse,
    CreateConversationRequest,
    CreateConversationResponse,
    DemoUser,
    ErrorBody,
    ErrorResponse,
    HealthResponse,
    MeResponse,
    MessageListResponse,
    MessageSubmissionResponse,
    SendMessageRequest,
)
from contracts.models import AgentKey
from imaging_domain.business import (
    BusinessCapabilityGateway,
    BusinessResultRepository,
    FakeBusinessCapabilityGateway,
    InMemoryBusinessResultRepository,
    get_business_result_or_error,
)
from imaging_domain.chat_service import ChatService
from imaging_domain.errors import DomainError
from imaging_domain.identity import derive_provider_user
from imaging_domain.repository import ConversationRepository, InMemoryConversationRepository
from observability import new_request_id
from provider_adapters import (
    BasicAgentRouter,
    CitationRegistry,
    DifyApiAdapter,
    DifyGateway,
    DifyTestCitationRegistry,
    FakeCitationRegistry,
    FakeDifyGateway,
    FakeModelGateway,
    FakeOrchestrationDifyGateway,
    ModelGateway,
    OrchestrationDifyGateway,
    TranAIModelAdapter,
    UnconfiguredDifyAdapter,
)

DEMO_USER_ID = "demo-user"
LOGGER = logging.getLogger("imaging_demo.api")
_LOG_VALUE_PATTERN = re.compile(r"[^\w .()|/-]", flags=re.UNICODE)
@dataclass(slots=True)
class AppContainer:
    settings: Settings
    repository: ConversationRepository
    model_gateway: ModelGateway
    dify_gateway: DifyGateway
    citation_registry: CitationRegistry
    chat_service: ChatService
    result_repository: BusinessResultRepository
    business_gateway: BusinessCapabilityGateway
    orchestration_gateway: OrchestrationDifyGateway | None


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = new_request_id()
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class ToolApiBoundaryMiddleware(BaseHTTPMiddleware):
    """Keeps server-to-server Dify tools outside the browser CORS surface."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not request.url.path.startswith("/api/v1/dify-tools/"):
            return await call_next(request)
        if request.headers.get("Origin"):
            request_id = new_request_id()
            boundary_response = _error_response(
                request_id=request_id,
                code="TOOL_BROWSER_ORIGIN_FORBIDDEN",
                message="业务工具接口不接受浏览器跨域请求。",
                status_code=403,
            )
            boundary_response.headers["X-Request-ID"] = request_id
            return boundary_response
        content_length = request.headers.get("Content-Length")
        if request.method == "POST" and content_length is None:
            request_id = new_request_id()
            boundary_response = _error_response(
                request_id=request_id,
                code="TOOL_CONTENT_LENGTH_REQUIRED",
                message="业务工具请求必须提供受控的内容长度。",
                status_code=411,
            )
            boundary_response.headers["X-Request-ID"] = request_id
            return boundary_response
        if content_length is not None:
            try:
                parsed_content_length = int(content_length)
                invalid_length = (
                    parsed_content_length <= 0 or parsed_content_length > 32_000
                )
            except ValueError:
                invalid_length = True
            if invalid_length:
                request_id = new_request_id()
                boundary_response = _error_response(
                    request_id=request_id,
                    code="TOOL_REQUEST_TOO_LARGE",
                    message="业务工具请求超过安全限制。",
                    status_code=413,
                )
                boundary_response.headers["X-Request-ID"] = request_id
                return boundary_response
        response = await call_next(request)
        for name in tuple(response.headers):
            if name.casefold().startswith("access-control-"):
                del response.headers[name]
        return response


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else new_request_id()


def _safe_log_value(value: str, *, fallback: str) -> str:
    sanitized = _LOG_VALUE_PATTERN.sub("_", value)[:160]
    return sanitized or fallback


def _log_failure(
    *,
    request: Request,
    request_id: str,
    error_code: str,
    exc: Exception,
    level: int,
) -> None:
    container = request.app.state.container
    provider = "|".join(
        (
            container.model_gateway.provider_name,
            (
                container.orchestration_gateway.provider_name
                if container.orchestration_gateway is not None
                else container.dify_gateway.provider_name
            ),
        )
    )
    exception_type = getattr(exc, "diagnostic_exception_type", None) or type(exc).__name__
    payload = {
        "event": "request.failed",
        "requestId": _safe_log_value(request_id, fallback="unknown-request"),
        "errorCode": _safe_log_value(error_code, fallback="UNKNOWN_ERROR"),
        "provider": _safe_log_value(provider, fallback="unknown-provider"),
        "exceptionType": _safe_log_value(exception_type, fallback="Exception"),
    }
    LOGGER.log(level, json.dumps(payload, ensure_ascii=False, sort_keys=True))


def _error_response(
    *,
    request_id: str,
    code: str,
    message: str,
    status_code: int,
    retryable: bool = False,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorBody(
            code=code,
            message=message,
            details=details or {},
            retryable=retryable,
            request_id=request_id,
        )
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json", by_alias=True),
    )


def create_app(
    *,
    settings: Settings | None = None,
    repository: ConversationRepository | None = None,
    model_gateway: ModelGateway | None = None,
    dify_gateway: DifyGateway | None = None,
    citation_registry: CitationRegistry | None = None,
    orchestration_gateway: OrchestrationDifyGateway | None = None,
    result_repository: BusinessResultRepository | None = None,
    business_gateway: BusinessCapabilityGateway | None = None,
) -> FastAPI:
    resolved_settings = settings or Settings.from_env()
    resolved_repository = repository or InMemoryConversationRepository()
    resolved_model = model_gateway or (
        FakeModelGateway()
        if resolved_settings.model_provider == "fake"
        else TranAIModelAdapter()
    )
    resolved_result_repository = result_repository or InMemoryBusinessResultRepository()
    resolved_business_gateway = business_gateway or FakeBusinessCapabilityGateway(
        resolved_result_repository
    )
    if dify_gateway is not None:
        resolved_dify = dify_gateway
    elif resolved_settings.dify_provider == "fake":
        resolved_dify = FakeDifyGateway()
    elif resolved_settings.dify_test_profile_enabled:
        resolved_dify = DifyApiAdapter(
            api_base_url=resolved_settings.dify_api_base_url,
            api_key=resolved_settings.dify_api_key,
            expected_dataset_id=resolved_settings.dify_expected_dataset_id,
            knowledge_status=resolved_settings.dify_knowledge_status,
        )
    else:
        resolved_dify = UnconfiguredDifyAdapter()

    resolved_orchestration = orchestration_gateway
    if resolved_orchestration is None and resolved_settings.orchestration_profile_enabled:
        if resolved_settings.dify_provider == "fake_orchestration":
            resolved_orchestration = FakeOrchestrationDifyGateway(
                resolved_business_gateway,
                knowledge_version=resolved_settings.knowledge_version,
            )
        elif resolved_settings.real_orchestration_profile_enabled:
            resolved_orchestration = DifyApiAdapter(
                api_base_url=resolved_settings.dify_api_base_url,
                api_key=resolved_settings.dify_api_key,
                expected_dataset_id=resolved_settings.dify_expected_dataset_id,
                knowledge_status=resolved_settings.dify_knowledge_status,
                orchestration_mode=True,
                result_repository=resolved_result_repository,
                expected_knowledge_version=resolved_settings.knowledge_version,
            )

    if citation_registry is not None:
        resolved_citation_registry = citation_registry
    elif (
        resolved_settings.dify_test_profile_enabled
        or resolved_settings.real_orchestration_profile_enabled
    ):
        resolved_citation_registry = DifyTestCitationRegistry(
            expected_dataset_id=resolved_settings.dify_expected_dataset_id,
            expected_knowledge_version=resolved_settings.knowledge_version,
        )
    else:
        resolved_citation_registry = FakeCitationRegistry()
    router = BasicAgentRouter({AgentKey.BASIC_QA: resolved_dify})
    chat_service = ChatService(
        repository=resolved_repository,
        model_gateway=resolved_model,
        agent_router=router,
        citation_registry=resolved_citation_registry,
        knowledge_version=resolved_settings.knowledge_version,
        demo_mode=resolved_settings.demo_mode,
        orchestration_gateway=resolved_orchestration,
        result_repository=resolved_result_repository,
        provider_user_secret=resolved_settings.provider_user_secret,
    )
    container = AppContainer(
        settings=resolved_settings,
        repository=resolved_repository,
        model_gateway=resolved_model,
        dify_gateway=resolved_dify,
        citation_registry=resolved_citation_registry,
        chat_service=chat_service,
        result_repository=resolved_result_repository,
        business_gateway=resolved_business_gateway,
        orchestration_gateway=resolved_orchestration,
    )

    api = FastAPI(
        title="影像体验 AI Demo API",
        version="0.1.0-demo",
        description="本地基础问答与受控 Dify 编排契约演示；非生产服务。",
        responses={
            404: {"model": ErrorResponse, "description": "资源不存在或不可访问"},
            422: {"model": ErrorResponse, "description": "请求或领域校验失败"},
            500: {"model": ErrorResponse, "description": "脱敏后的服务错误"},
            502: {"model": ErrorResponse, "description": "Provider 输出校验失败"},
            503: {"model": ErrorResponse, "description": "Provider 未配置或服务未就绪"},
        },
    )
    api.state.container = container
    api.add_middleware(RequestIdMiddleware)
    api.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Request-ID"],
    )
    api.add_middleware(ToolApiBoundaryMiddleware)

    @api.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
        request_id = _request_id(request)
        _log_failure(
            request=request,
            request_id=request_id,
            error_code=exc.code,
            exc=exc,
            level=logging.ERROR if exc.status_code >= 500 else logging.WARNING,
        )
        return _error_response(
            request_id=request_id,
            code=exc.code,
            message=exc.message,
            status_code=exc.status_code,
            retryable=exc.retryable,
            details=exc.details,
        )

    @api.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = _request_id(request)
        _log_failure(
            request=request,
            request_id=request_id,
            error_code="VALIDATION_FAILED",
            exc=exc,
            level=logging.WARNING,
        )
        errors = [
            {"location": [str(part) for part in item["loc"]], "type": item["type"]}
            for item in exc.errors()
        ]
        return _error_response(
            request_id=request_id,
            code="VALIDATION_FAILED",
            message="请求格式或字段校验失败。",
            status_code=422,
            details={"errors": errors},
        )

    @api.exception_handler(ValidationError)
    async def handle_provider_validation(request: Request, exc: ValidationError) -> JSONResponse:
        request_id = _request_id(request)
        _log_failure(
            request=request,
            request_id=request_id,
            error_code="OUTPUT_VALIDATION_FAILED",
            exc=exc,
            level=logging.ERROR,
        )
        return _error_response(
            request_id=request_id,
            code="OUTPUT_VALIDATION_FAILED",
            message="Provider 输出未通过契约校验。",
            status_code=502,
        )

    @api.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = _request_id(request)
        _log_failure(
            request=request,
            request_id=request_id,
            error_code="INTERNAL_ERROR",
            exc=exc,
            level=logging.ERROR,
        )
        return _error_response(
            request_id=request_id,
            code="INTERNAL_ERROR",
            message="服务发生未预期错误，请使用 requestId 联系维护人员。",
            status_code=500,
        )

    @api.get("/api/v1/health/live", response_model=HealthResponse)
    async def health_live(request: Request) -> HealthResponse:
        return HealthResponse(
            request_id=_request_id(request),
            status="live",
            environment=resolved_settings.app_env,
            demo_mode=resolved_settings.demo_mode,
            provider=resolved_model.provider_name,
            knowledge_version=resolved_settings.knowledge_version,
            knowledge_status=resolved_settings.public_knowledge_status,
            persistence="InMemoryRepository；API 重启后清空",
        )

    @api.get(
        "/api/v1/health/ready",
        response_model=HealthResponse,
        responses={503: {"model": HealthResponse, "description": "Provider 未就绪"}},
    )
    async def health_ready(request: Request, response: Response) -> HealthResponse:
        providers_ready = False
        active_gateway = resolved_orchestration or resolved_dify
        model_ready = bool(
            resolved_orchestration is not None
            or getattr(resolved_model, "configured", False)
        )
        if model_ready and getattr(active_gateway, "configured", False):
            try:
                providers_ready = await active_gateway.check_ready()
            except Exception as exc:
                _log_failure(
                    request=request,
                    request_id=_request_id(request),
                    error_code="PROVIDER_READINESS_FAILED",
                    exc=exc,
                    level=logging.WARNING,
                )
        payload = HealthResponse(
            request_id=_request_id(request),
            status="ready" if providers_ready else "not_ready",
            environment=resolved_settings.app_env,
            demo_mode=resolved_settings.demo_mode,
            provider=active_gateway.provider_name,
            knowledge_version=resolved_settings.knowledge_version,
            knowledge_status=resolved_settings.public_knowledge_status,
            persistence="InMemoryRepository；API 重启后清空",
        )
        if not providers_ready:
            response.status_code = 503
        return payload

    @api.get("/api/v1/me", response_model=MeResponse)
    async def get_me(request: Request) -> MeResponse:
        return MeResponse(
            request_id=_request_id(request),
            user=DemoUser(id=DEMO_USER_ID, display_name="Demo 用户", roles=["viewer", "tester"]),
            demo_mode=True,
            limitations=["鉴权为本地演示占位上下文。", "不代表正式角色与权限已经配置。"],
        )

    @api.post("/api/v1/conversations", response_model=CreateConversationResponse)
    async def create_conversation(
        request: Request, payload: CreateConversationRequest
    ) -> CreateConversationResponse:
        conversation = resolved_repository.create_conversation(
            owner_user_id=DEMO_USER_ID, title=payload.title
        )
        return CreateConversationResponse(
            request_id=_request_id(request), conversation=conversation
        )

    @api.get("/api/v1/conversations", response_model=ConversationListResponse)
    async def list_conversations(request: Request) -> ConversationListResponse:
        return ConversationListResponse(
            request_id=_request_id(request),
            items=resolved_repository.list_conversations(owner_user_id=DEMO_USER_ID),
        )

    @api.get("/api/v1/conversations/{conversation_id}", response_model=ConversationResponse)
    async def get_conversation(request: Request, conversation_id: str) -> ConversationResponse:
        conversation = resolved_repository.get_conversation(
            conversation_id=conversation_id, owner_user_id=DEMO_USER_ID
        )
        return ConversationResponse(
            request_id=_request_id(request), conversation=conversation
        )

    @api.get(
        "/api/v1/conversations/{conversation_id}/messages",
        response_model=MessageListResponse,
    )
    async def list_messages(request: Request, conversation_id: str) -> MessageListResponse:
        return MessageListResponse(
            request_id=_request_id(request),
            items=resolved_repository.list_messages(
                conversation_id=conversation_id, owner_user_id=DEMO_USER_ID
            ),
        )

    @api.post(
        "/api/v1/conversations/{conversation_id}/messages",
        response_model=MessageSubmissionResponse,
    )
    async def submit_message(
        request: Request, conversation_id: str, payload: SendMessageRequest
    ) -> MessageSubmissionResponse:
        request_id = _request_id(request)
        result = await chat_service.submit_message(
            conversation_id=conversation_id,
            owner_user_id=DEMO_USER_ID,
            question=payload.content,
            trace_id=request_id,
            page_context=payload.page_context,
        )
        return MessageSubmissionResponse(
            request_id=request_id,
            user_message=result.user_message,
            assistant_message=result.assistant_message,
            events=result.events,
        )

    @api.get(
        "/api/v1/conversations/{conversation_id}/results/{result_ref}",
        response_model=BusinessResultResponse,
        responses={410: {"model": ErrorResponse, "description": "结果引用已过期"}},
    )
    async def get_business_result(
        request: Request, conversation_id: str, result_ref: str
    ) -> BusinessResultResponse:
        if not resolved_settings.orchestration_profile_enabled:
            raise DomainError(
                code="ORCHESTRATION_NOT_ENABLED",
                message="受控编排 profile 未启用。",
                status_code=404,
            )
        resolved_repository.get_conversation(
            conversation_id=conversation_id,
            owner_user_id=DEMO_USER_ID,
        )
        owner_ref = derive_provider_user(
            conversation_id=conversation_id,
            secret=resolved_settings.provider_user_secret,
        )
        snapshot = get_business_result_or_error(
            repository=resolved_result_repository,
            owner_ref=owner_ref,
            result_ref=result_ref,
        )
        return BusinessResultResponse(request_id=_request_id(request), result=snapshot)

    api.include_router(
        create_dify_tool_router(
            service=DifyToolService(
                gateway=resolved_business_gateway,
                enabled=resolved_settings.tool_api_profile_enabled,
                token=resolved_settings.dify_tool_api_token,
                max_payload_bytes=32_000,
            )
        )
    )

    @api.get("/api/v1/conversations/{conversation_id}/events")
    async def stream_events(request: Request, conversation_id: str) -> StreamingResponse:
        events = resolved_repository.list_events(
            conversation_id=conversation_id, owner_user_id=DEMO_USER_ID
        )

        async def event_stream() -> AsyncIterator[str]:
            if not events:
                yield ": no public events yet\n\n"
                return
            for event in events:
                data = json.dumps(
                    event.model_dump(mode="json", by_alias=True), ensure_ascii=False
                )
                yield f"id: {event.id}\nevent: {event.event_type.value}\ndata: {data}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Request-ID": _request_id(request),
            },
        )

    return api

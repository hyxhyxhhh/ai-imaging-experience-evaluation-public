"""Formal `/api/v1` routes; controllers depend only on application services."""

import hmac
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response, Security
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from apps.api.formal_config import FormalApiSettings
from apps.api.formal_runtime import FormalRuntime
from apps.api.http_common import request_id
from contracts.formal_api import (
    ComponentStatus,
    FormalConversationListResponse,
    FormalConversationResponse,
    FormalCreateConversationRequest,
    FormalErrorResponse,
    FormalKnowledgeStatus,
    FormalLiveResponse,
    FormalMeResponse,
    FormalMessageListResponse,
    FormalPatchConversationRequest,
    FormalPrincipal,
    FormalReadyResponse,
    FormalRunStatusResultResponse,
    FormalSendMessageRequest,
    FormalSystemStatusResponse,
    KnowledgeAuthorityStatus,
    KnowledgePreparationStatus,
    KnowledgeRetrievalStatus,
    MessageCommandAcceptedResponse,
    MessageCommandStatusResponse,
    PrincipalScope,
    ReadinessComponent,
)
from contracts.scoring_slice import FormalBaseTierResultResponse
from imaging_domain.errors import DomainError
from imaging_domain.formal_persistence import TrustedPrincipalRecord
from imaging_domain.formal_service import (
    FormalConversationService,
    command_message_ids,
    command_status,
)
from imaging_domain.persistence import RepositoryError

_LOCAL_MVP_BEARER = HTTPBearer(
    auto_error=False,
    scheme_name="LocalMvpBearer",
    description=(
        "Loopback local_mvp access token; tenant, user, roles, and scopes are server-owned."
    ),
)
LocalMvpCredentials = Annotated[
    HTTPAuthorizationCredentials | None,
    Security(_LOCAL_MVP_BEARER),
]

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": FormalErrorResponse, "description": "请求参数无效"},
    401: {"model": FormalErrorResponse, "description": "未认证"},
    403: {"model": FormalErrorResponse, "description": "操作不允许"},
    404: {"model": FormalErrorResponse, "description": "资源不存在或不可访问"},
    409: {"model": FormalErrorResponse, "description": "版本或幂等冲突"},
    422: {"model": FormalErrorResponse, "description": "请求 Schema 校验失败"},
    500: {"model": FormalErrorResponse, "description": "脱敏后的内部错误"},
    502: {"model": FormalErrorResponse, "description": "Provider 输出无效"},
    503: {"model": FormalErrorResponse, "description": "服务未就绪"},
}


def create_formal_router(
    *,
    settings: FormalApiSettings,
    runtime: FormalRuntime,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    async def principal_dependency(
        credentials: LocalMvpCredentials,
    ) -> TrustedPrincipalRecord:
        if (
            credentials is None
            or credentials.scheme.casefold() != "bearer"
            or not settings.auth_token
            or not hmac.compare_digest(credentials.credentials, settings.auth_token)
        ):
            raise DomainError(
                code="UNAUTHENTICATED",
                message="需要有效的本地 MVP 访问凭据。",
                status_code=401,
            )
        try:
            return await runtime.resolve_principal()
        except RepositoryError:
            raise DomainError(
                code="SERVICE_NOT_READY",
                message="服务尚未就绪。",
                status_code=503,
                retryable=True,
            ) from None

    Principal = Annotated[TrustedPrincipalRecord, Security(principal_dependency)]

    @router.get("/health/live", response_model=FormalLiveResponse)
    async def health_live(request: Request) -> FormalLiveResponse:
        return FormalLiveResponse(request_id=request_id(request))

    @router.get(
        "/health/ready",
        response_model=FormalReadyResponse,
        responses={503: {"model": FormalReadyResponse, "description": "依赖未就绪"}},
    )
    async def health_ready(request: Request, response: Response) -> FormalReadyResponse:
        ready, components = await runtime.readiness()
        if not ready:
            response.status_code = 503
        return FormalReadyResponse(
            request_id=request_id(request),
            status="ready" if ready else "not_ready",
            components=components,
        )

    @router.get("/me", response_model=FormalMeResponse, responses=ERROR_RESPONSES)
    async def get_me(request: Request, principal: Principal) -> FormalMeResponse:
        return FormalMeResponse(
            request_id=request_id(request),
            principal=_principal_contract(principal),
            capabilities=_capabilities(settings),
        )

    @router.get(
        "/system/status",
        response_model=FormalSystemStatusResponse,
        responses=ERROR_RESPONSES,
    )
    async def system_status(request: Request, principal: Principal) -> FormalSystemStatusResponse:
        del principal
        ready, components = await runtime.readiness()
        persistence = components.get(
            "database",
            ReadinessComponent(status=ComponentStatus.NOT_READY, code="database_unavailable"),
        )
        provider = components.get(
            "provider",
            ReadinessComponent(status=ComponentStatus.NOT_READY, code="provider_unavailable"),
        )
        if not ready and persistence.status is ComponentStatus.READY:
            persistence = ReadinessComponent(
                status=ComponentStatus.DEGRADED,
                code="dependency_not_ready",
            )
        return FormalSystemStatusResponse(
            request_id=request_id(request),
            build_version=settings.build_version,
            persistence=persistence,
            provider=provider,
            knowledge=FormalKnowledgeStatus(
                authority_status=KnowledgeAuthorityStatus.DEPARTMENT_APPROVED,
                preparation_status=(KnowledgePreparationStatus.SOURCE_MATERIAL_PENDING_STRUCTURING),
                retrieval_status=(
                    KnowledgeRetrievalStatus.READY
                    if settings.dify_formal_enabled
                    and provider.status is ComponentStatus.READY
                    else (
                        KnowledgeRetrievalStatus.DEGRADED
                        if settings.dify_formal_enabled
                        else KnowledgeRetrievalStatus.NOT_CONNECTED
                    )
                ),
                knowledge_version=settings.knowledge_version,
            ),
            capabilities=_capabilities(settings),
        )

    @router.post(
        "/conversations",
        response_model=FormalConversationResponse,
        status_code=201,
        responses=ERROR_RESPONSES,
    )
    async def create_conversation(
        request: Request,
        payload: FormalCreateConversationRequest,
        principal: Principal,
    ) -> FormalConversationResponse:
        service = _service(runtime)
        conversation = await service.create_conversation(
            principal=principal,
            title=payload.title,
        )
        return FormalConversationResponse(request_id=request_id(request), conversation=conversation)

    @router.get(
        "/conversations",
        response_model=FormalConversationListResponse,
        responses=ERROR_RESPONSES,
    )
    async def list_conversations(
        request: Request,
        principal: Principal,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
        cursor: Annotated[str | None, Query(max_length=500)] = None,
    ) -> FormalConversationListResponse:
        page = await _service(runtime).list_conversations(
            principal=principal,
            limit=limit,
            cursor=cursor,
        )
        return FormalConversationListResponse(
            request_id=request_id(request),
            items=list(page.items),
            next_cursor=page.next_cursor,
            has_more=page.next_cursor is not None,
        )

    @router.get(
        "/conversations/{conversation_id}",
        response_model=FormalConversationResponse,
        responses=ERROR_RESPONSES,
    )
    async def get_conversation(
        request: Request,
        conversation_id: UUID,
        principal: Principal,
    ) -> FormalConversationResponse:
        conversation = await _service(runtime).get_conversation(
            principal=principal,
            conversation_id=conversation_id,
        )
        return FormalConversationResponse(request_id=request_id(request), conversation=conversation)

    @router.patch(
        "/conversations/{conversation_id}",
        response_model=FormalConversationResponse,
        responses=ERROR_RESPONSES,
    )
    async def patch_conversation(
        request: Request,
        conversation_id: UUID,
        payload: FormalPatchConversationRequest,
        principal: Principal,
    ) -> FormalConversationResponse:
        conversation = await _service(runtime).patch_conversation(
            principal=principal,
            conversation_id=conversation_id,
            row_version=payload.row_version,
            title=payload.title,
            archive=payload.archive is True,
        )
        return FormalConversationResponse(request_id=request_id(request), conversation=conversation)

    @router.get(
        "/conversations/{conversation_id}/messages",
        response_model=FormalMessageListResponse,
        responses=ERROR_RESPONSES,
    )
    async def list_messages(
        request: Request,
        conversation_id: UUID,
        principal: Principal,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        cursor: Annotated[
            str | None,
            Query(
                max_length=500,
                description=(
                    "Opaque nextCursor from the previous response; loads the next older "
                    "message window. Omit it to load the newest window."
                ),
            ),
        ] = None,
    ) -> FormalMessageListResponse:
        items, next_cursor = await _service(runtime).list_messages(
            principal=principal,
            conversation_id=conversation_id,
            limit=limit,
            cursor=cursor,
        )
        return FormalMessageListResponse(
            request_id=request_id(request),
            items=list(items),
            next_cursor=next_cursor,
            has_more=next_cursor is not None,
        )

    @router.post(
        "/conversations/{conversation_id}/messages",
        response_model=MessageCommandAcceptedResponse,
        status_code=202,
        responses=ERROR_RESPONSES,
    )
    async def submit_message(
        request: Request,
        conversation_id: UUID,
        payload: FormalSendMessageRequest,
        principal: Principal,
        idempotency_key: Annotated[
            str,
            Header(
                alias="Idempotency-Key",
                min_length=8,
                max_length=80,
                pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$",
            ),
        ],
    ) -> MessageCommandAcceptedResponse:
        job, user_message, replayed = await _service(runtime).submit_message(
            principal=principal,
            conversation_id=conversation_id,
            content=payload.content,
            page_context=payload.page_context,
            idempotency_key=idempotency_key,
        )
        return MessageCommandAcceptedResponse(
            request_id=request_id(request),
            command_id=str(job.id),
            job_id=str(job.id),
            status=command_status(job),
            user_message=user_message,
            status_url=f"/api/v1/message-commands/{job.id}",
            events_url=f"/api/v1/conversations/{conversation_id}/events",
            idempotent_replay=replayed,
        )

    @router.get(
        "/message-commands/{job_id}",
        response_model=MessageCommandStatusResponse,
        responses=ERROR_RESPONSES,
    )
    async def get_message_command(
        request: Request,
        job_id: UUID,
        principal: Principal,
    ) -> MessageCommandStatusResponse:
        job = await _service(runtime).get_command(principal=principal, job_id=job_id)
        user_message_id, assistant_message_id = command_message_ids(job)
        return MessageCommandStatusResponse(
            request_id=request_id(request),
            command_id=str(job.id),
            job_id=str(job.id),
            status=command_status(job),
            attempt=job.attempt,
            max_attempts=job.max_attempts,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            error_code=job.error_code,
        )

    @router.get(
        "/scoring-results/{result_id}",
        response_model=FormalBaseTierResultResponse,
        responses=ERROR_RESPONSES,
    )
    async def get_scoring_result(
        request: Request,
        result_id: UUID,
        principal: Principal,
    ) -> FormalBaseTierResultResponse:
        result = await _service(runtime).get_scoring_result(
            principal=principal,
            result_id=result_id,
        )
        return FormalBaseTierResultResponse(
            request_id=request_id(request),
            result=result,
        )

    @router.get(
        "/run-status-results/{result_id}",
        response_model=FormalRunStatusResultResponse,
        responses=ERROR_RESPONSES,
    )
    async def get_run_status_result(
        request: Request,
        result_id: UUID,
        principal: Principal,
    ) -> FormalRunStatusResultResponse:
        result = await _service(runtime).get_run_status_result(
            principal=principal,
            result_id=result_id,
        )
        return FormalRunStatusResultResponse(
            request_id=request_id(request),
            result=result,
        )

    @router.get(
        "/conversations/{conversation_id}/events",
        response_class=StreamingResponse,
        openapi_extra={"x-sse-event-schema": {"$ref": "#/components/schemas/FormalPublicEvent"}},
        responses={
            200: {
                "description": "Persisted public event replay",
                "content": {"text/event-stream": {"schema": {"type": "string"}}},
            },
            **ERROR_RESPONSES,
        },
    )
    async def stream_events(
        request: Request,
        conversation_id: UUID,
        principal: Principal,
        last_event_id_header: Annotated[
            str | None, Header(alias="Last-Event-ID", max_length=128)
        ] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 200,
    ) -> StreamingResponse:
        try:
            last_event_id = UUID(last_event_id_header) if last_event_id_header is not None else None
        except ValueError as exc:
            raise RepositoryError("INVALID_EVENT_CURSOR", "Event cursor is invalid.") from exc
        events = await _service(runtime).list_public_events(
            principal=principal,
            conversation_id=conversation_id,
            last_event_id=last_event_id,
            limit=limit,
        )

        async def event_stream() -> AsyncIterator[str]:
            if not events:
                yield ": no new public events\n\n"
                return
            for event in events:
                data = json.dumps(
                    event.model_dump(mode="json", by_alias=True),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                yield f"id: {event.event_id}\nevent: {event.event_type}\ndata: {data}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Request-ID": request_id(request),
            },
        )

    return router


def _service(runtime: FormalRuntime) -> FormalConversationService:
    if runtime.service is None:
        raise DomainError(
            code="SERVICE_NOT_READY",
            message="服务尚未就绪。",
            status_code=503,
            retryable=True,
        )
    return runtime.service


def _principal_contract(principal: TrustedPrincipalRecord) -> FormalPrincipal:
    return FormalPrincipal(
        id=str(principal.user_id),
        display_name=principal.display_name,
        roles=list(principal.roles),
        scopes=[
            PrincipalScope.model_validate(
                {
                    "id": str(scope.id),
                    "name": scope.name,
                    "classificationClearance": scope.classification_clearance,
                }
            )
            for scope in principal.scopes
        ],
    )


def _capabilities(settings: FormalApiSettings) -> dict[str, bool]:
    return {
        "persistentConversations": True,
        "recoverableMessageCommands": True,
        "publicEventReplay": True,
        "knowledgeAnswers": settings.dify_formal_enabled,
        "deterministicScoring": settings.scoring_enabled,
        "reportPublishing": False,
        "difyTools": settings.tool_api_enabled and len(settings.tool_api_token) >= 32,
    }

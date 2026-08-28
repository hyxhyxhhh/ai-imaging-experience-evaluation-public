"""FastAPI composition root for the formal local-MVP target."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.config import Settings as LegacySettings
from apps.api.dify_tool_routes import DifyToolService, create_dify_tool_router
from apps.api.formal_config import FormalApiSettings
from apps.api.formal_routes import create_formal_router
from apps.api.formal_runtime import FormalRuntime
from apps.api.http_common import RequestIdMiddleware, install_error_handlers
from apps.api.intelligent_answering_resources import AdvisorApplicationResources
from apps.api.legacy import ToolApiBoundaryMiddleware
from apps.api.legacy import create_app as create_legacy_app
from contracts.formal_api import FormalPublicEvent
from imaging_domain.business import (
    BusinessCapabilityGateway,
    FakeBusinessCapabilityGateway,
    InMemoryBusinessResultRepository,
)
from imaging_domain.formal_service import FormalAnswerGateway


def create_formal_app(
    *,
    settings: FormalApiSettings | None = None,
    engine: AsyncEngine | None = None,
    gateway: FormalAnswerGateway | None = None,
    advisor_resources: AdvisorApplicationResources | None = None,
) -> FastAPI:
    """Compose the formal app without connecting to PostgreSQL at import time."""

    resolved_settings = settings or FormalApiSettings.from_environment()
    resolved_advisor_resources = advisor_resources
    if (
        resolved_settings.intelligent_advisor_enabled
        and resolved_settings.configured
        and resolved_advisor_resources is None
    ):
        resolved_advisor_resources = AdvisorApplicationResources.memory_single_worker(
            worker_count=resolved_settings.advisor_worker_count
        )
    runtime = FormalRuntime(
        settings=resolved_settings,
        engine=engine,
        gateway=gateway,
        advisor_resources=resolved_advisor_resources,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    api = FastAPI(
        title="影像体验 AI 正式 API",
        version="1.0.0-local-mvp",
        description=(
            "正式本地 MVP API。知识资料权威性与检索质量分别公开；"
            "显式 scoring profile 提供有界确定性基础档位，不提供报告发布。"
        ),
        lifespan=lifespan,
    )
    api.state.formal_runtime = runtime
    api.state.advisor_resources = resolved_advisor_resources
    api.add_middleware(RequestIdMiddleware)
    api.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "Last-Event-ID",
            "X-Request-ID",
        ],
    )
    # Added last so it is the outer boundary and strips/rejects browser CORS
    # before a Dify tool request reaches the compatibility route.
    api.add_middleware(ToolApiBoundaryMiddleware)
    install_error_handlers(api)
    api.include_router(create_formal_router(settings=resolved_settings, runtime=runtime))
    _include_tool_routes(api, resolved_settings, runtime)
    _install_formal_openapi(api, resolved_settings)
    return api


def create_formal_openapi_app() -> FastAPI:
    """Create the deterministic schema-only formal target."""

    return create_formal_app(settings=FormalApiSettings.for_openapi())


def _include_tool_routes(api: FastAPI, settings: FormalApiSettings, runtime: FormalRuntime) -> None:
    """Inject the shared router without mounting or copying the legacy app."""

    gateway: BusinessCapabilityGateway
    if settings.scoring_enabled and runtime.service is not None:
        gateway = runtime.build_scoring_business_gateway()
    else:
        result_repository = InMemoryBusinessResultRepository()
        gateway = FakeBusinessCapabilityGateway(result_repository)
    api.include_router(
        create_dify_tool_router(
            service=DifyToolService(
                gateway=gateway,
                enabled=settings.tool_api_enabled and len(settings.tool_api_token) >= 32,
                token=settings.tool_api_token,
                max_payload_bytes=32_000,
            )
        )
    )


def _install_formal_openapi(api: FastAPI, settings: FormalApiSettings) -> None:
    """Keep old generated UI aliases while formal paths use only formal DTOs."""

    def formal_openapi() -> dict[str, Any]:
        if api.openapi_schema is not None:
            return api.openapi_schema
        document = get_openapi(
            title=api.title,
            version=api.version,
            description=api.description,
            routes=api.routes,
        )
        formal_components = document.setdefault("components", {})
        formal_schemas = formal_components.setdefault("schemas", {})
        public_event_schema = FormalPublicEvent.model_json_schema(
            by_alias=True,
            ref_template="#/components/schemas/{model}",
        )
        for name, schema in public_event_schema.pop("$defs", {}).items():
            formal_schemas.setdefault(name, schema)
        formal_schemas["FormalPublicEvent"] = public_event_schema
        legacy_settings = LegacySettings(
            app_env="orchestration_demo",
            dify_provider="fake_orchestration",
            orchestration_enabled=True,
            provider_user_secret="formal-tool-route-isolation-secret",
            dify_tool_api_enabled=settings.tool_api_enabled,
            dify_tool_api_token=settings.tool_api_token,
        )
        legacy_schemas = (
            create_legacy_app(settings=legacy_settings)
            .openapi()
            .get("components", {})
            .get("schemas", {})
        )
        for name, schema in legacy_schemas.items():
            formal_schemas.setdefault(name, schema)
        document["x-legacy-compatibility-schemas"] = True
        api.openapi_schema = document
        return document

    api.openapi = formal_openapi  # type: ignore[method-assign]

"""Explicit PostgreSQL-backed composition for the seven Dify business tools."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace

from fastapi import FastAPI

from apps.api.dify_tool_app import create_dify_tool_app
from apps.api.dify_tool_config import (
    DIFY_TOOL_FORMAL_INGRESS_PROFILE,
    DIFY_TOOL_SCORING_INGRESS_PROFILE,
    DifyToolIngressSettings,
)
from apps.api.formal_config import FormalApiSettings
from apps.api.formal_runtime import FormalRuntime
from contracts.business import BusinessCapability, BusinessCapabilityResult
from contracts.orchestration import QueryPlan
from database.config import DatabaseConfigurationError, DatabaseSettings
from database.feishu_formal_target import SqlAlchemyFeishuFormalTargetResolver
from database.session import create_database_engine, create_session_factory
from database.task011a_target import (
    validate_task011a_database_url,
    validate_task011a_runtime_role,
)
from imaging_domain.business import BusinessCapabilityGateway
from imaging_domain.errors import DomainError


@dataclass(frozen=True, slots=True)
class DifyScoringToolRuntimeSettings:
    """Database settings loaded only by the explicit scoring ingress profile."""

    database: DatabaseSettings
    tenant_key: str = "local-mvp"
    user_key: str = "local-mvp-principal"
    scoring_source_scope_name: str = "本地 MVP 范围"
    scoring_source_classification: str = "S1"
    require_turn_binding: bool = False
    runtime_role: str = field(default="", repr=False)

    @classmethod
    def from_environment(cls) -> DifyScoringToolRuntimeSettings:
        profile = os.environ.get("APP_ENV", "")
        if profile not in {
            DIFY_TOOL_SCORING_INGRESS_PROFILE,
            DIFY_TOOL_FORMAL_INGRESS_PROFILE,
        }:
            raise DatabaseConfigurationError("scoring tool ingress profile is required")
        if profile == DIFY_TOOL_FORMAL_INGRESS_PROFILE:
            database = DatabaseSettings.from_environment()
            try:
                validate_task011a_database_url(database.url)
                runtime_role = validate_task011a_runtime_role(
                    os.environ.get("DB_RUNTIME_ROLE", "")
                )
            except ValueError:
                raise DatabaseConfigurationError(
                    "formal tool ingress database target is invalid"
                ) from None
            return cls(
                database=database,
                require_turn_binding=True,
                runtime_role=runtime_role,
            )
        scope_name = os.environ.get("LOCAL_MVP_SCORING_SCOPE_NAME", "").strip()
        classification = os.environ.get("LOCAL_MVP_SCORING_CLASSIFICATION", "").strip()
        if not scope_name or classification not in {"S1", "S2", "S3", "S4"}:
            raise DatabaseConfigurationError("scoring source authority is invalid")
        database = DatabaseSettings.from_environment()
        return cls(
            database=database,
            tenant_key=os.environ.get("LOCAL_MVP_TENANT_KEY", "local-mvp"),
            user_key=os.environ.get("LOCAL_MVP_USER_KEY", "local-mvp-principal"),
            scoring_source_scope_name=scope_name,
            scoring_source_classification=classification,
        )


class DeferredScoringBusinessGateway:
    """Fail closed until the PostgreSQL-backed runtime passes startup gates."""

    def __init__(self) -> None:
        self.delegate: BusinessCapabilityGateway | None = None

    async def execute(
        self,
        *,
        capability: BusinessCapability,
        query_plan: QueryPlan,
        conversation_ref: str,
        turn_ref: str,
    ) -> BusinessCapabilityResult:
        if self.delegate is None:
            raise DomainError(
                code="DIFY_SCORING_TOOL_NOT_READY",
                message="Scoring tool runtime is not ready.",
                status_code=503,
            )
        return await self.delegate.execute(
            capability=capability,
            query_plan=query_plan,
            conversation_ref=conversation_ref,
            turn_ref=turn_ref,
        )


def create_dify_scoring_tool_app(
    *,
    ingress_settings: DifyToolIngressSettings,
    runtime_settings: DifyScoringToolRuntimeSettings,
) -> FastAPI:
    """Create an isolated ingress whose seven tools use authoritative PostgreSQL facts."""

    if ingress_settings.profile not in {
        DIFY_TOOL_SCORING_INGRESS_PROFILE,
        DIFY_TOOL_FORMAL_INGRESS_PROFILE,
    }:
        raise ValueError("scoring tool ingress profile is required")
    deferred_gateway = DeferredScoringBusinessGateway()
    base_settings = FormalApiSettings(
        profile="local_mvp_scoring",
        bind_host="127.0.0.1",
        auth_token="internal-scoring-tool-runtime-not-browser-auth",
        dispatcher_enabled=False,
        scoring_enabled=True,
        tenant_key=runtime_settings.tenant_key,
        user_key=runtime_settings.user_key,
        scoring_source_scope_name=runtime_settings.scoring_source_scope_name,
        scoring_source_classification=runtime_settings.scoring_source_classification,
        database=runtime_settings.database,
    )
    runtime: FormalRuntime | None = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        nonlocal runtime
        engine = None
        try:
            effective_settings = base_settings
            if ingress_settings.profile == DIFY_TOOL_FORMAL_INGRESS_PROFILE:
                engine = create_database_engine(runtime_settings.database)
                target = await SqlAlchemyFeishuFormalTargetResolver(
                    create_session_factory(engine),
                    expected_runtime_role=runtime_settings.runtime_role,
                ).resolve()
                effective_settings = replace(
                    base_settings,
                    tenant_key=target.tenant_key,
                    user_key=target.user_key,
                    scoring_source_scope_name=target.scope_name,
                    scoring_source_classification="S1",
                )
            runtime = FormalRuntime(settings=effective_settings, engine=engine)
            _app.state.scoring_runtime = runtime
            await runtime.start()
            ready, components = await runtime.readiness()
            if not ready:
                failed_codes = ",".join(
                    component.code
                    for component in components.values()
                    if component.status.value != "ready"
                )
                raise RuntimeError(
                    f"scoring tool runtime failed readiness gates: {failed_codes}"
                )
            deferred_gateway.delegate = runtime.build_scoring_business_gateway(
                require_turn_binding=runtime_settings.require_turn_binding
            )
            yield
        finally:
            deferred_gateway.delegate = None
            if runtime is not None:
                await runtime.stop()
            if engine is not None:
                await engine.dispose()

    app = create_dify_tool_app(
        settings=ingress_settings,
        gateway=deferred_gateway,
        lifespan=lifespan,
    )
    app.state.scoring_runtime = runtime
    return app

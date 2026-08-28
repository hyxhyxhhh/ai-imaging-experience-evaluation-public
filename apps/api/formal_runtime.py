"""Runtime composition for the explicit local_mvp FastAPI target."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from apps.api.formal_config import PAAS_MYSQL_DIFY_PROFILE, FormalApiSettings
from apps.api.intelligent_answering_resources import AdvisorApplicationResources
from contracts.domain_v1.enums import Classification
from contracts.formal_api import ComponentStatus, ReadinessComponent
from contracts.intelligent_answering import AdvisorySourceType
from database.intelligent_answering_repository import (
    SessionFactoryConfirmedResultGateway,
)
from database.migration_status import MigrationState, check_migration_status
from database.session import create_database_engine, create_session_factory
from database.unit_of_work import SqlAlchemyUnitOfWork
from imaging_domain.formal_persistence import (
    FormalUnitOfWorkFactory,
    TrustedPrincipalRecord,
)
from imaging_domain.formal_service import (
    FormalAnswerGateway,
    FormalConversationService,
    LocalDeterministicAnswerGateway,
    LocalMvpDispatcher,
    PostgresScoringAnswerGateway,
    select_principal_scope,
)
from imaging_domain.intelligent_advisor_formal import IntelligentAdvisorFormalGateway
from imaging_domain.intelligent_answering import (
    IntelligentAnswerCoordinator,
)
from imaging_domain.persistence import RepositoryError
from imaging_domain.scoring_business import PostgresScoringBusinessCapabilityGateway
from imaging_domain.scoring_source import verify_scoring_source
from mysql_runtime.session import create_mysql_runtime_engine
from mysql_runtime.unit_of_work import create_mysql_runtime_formal_uow_factory
from provider_adapters.dify import DIFY_FORMAL_KNOWLEDGE_STATUS, DifyApiAdapter
from provider_adapters.formal_dify import FormalDifyAnswerGateway
from provider_adapters.intelligent_answering import (
    ControlledKnowledgeHttpGateway,
    ControlledPublicSearchHttpGateway,
    DifyAdvisorDraftClient,
    DifyAdvisorResponseMode,
    ProviderHttpLimits,
)

_ADVISOR_SINGLE_WORKER_LOCK_KEY = 7_701_110_002


class FormalRuntime:
    def __init__(
        self,
        *,
        settings: FormalApiSettings,
        engine: AsyncEngine | None = None,
        gateway: FormalAnswerGateway | None = None,
        advisor_resources: AdvisorApplicationResources | None = None,
    ) -> None:
        self.settings = settings
        self.engine = engine
        self._owns_engine = False
        self._gateway_explicit = gateway is not None
        self.advisor_resources = advisor_resources
        self.gateway = gateway or LocalDeterministicAnswerGateway()
        self.principal: TrustedPrincipalRecord | None = None
        self.dispatcher: LocalMvpDispatcher | None = None
        self.service: FormalConversationService | None = None
        self._uow_factory: FormalUnitOfWorkFactory | None = None
        self._advisor_worker_lock_connection: AsyncConnection | None = None
        if (
            self.settings.intelligent_advisor_enabled
            and self.settings.configured
            and self.advisor_resources is None
        ):
            raise RuntimeError("ADVISOR_APPLICATION_RESOURCES_REQUIRED")
        if self.engine is not None:
            self._configure_persistence(self.engine)

    def _configure_persistence(self, engine: AsyncEngine) -> None:
        session_factory = None
        if self.settings.persistence_backend == "mysql_runtime":
            self._uow_factory = cast(
                FormalUnitOfWorkFactory,
                create_mysql_runtime_formal_uow_factory(engine),
            )
        else:
            session_factory = create_session_factory(engine)
            self._uow_factory = cast(
                FormalUnitOfWorkFactory,
                lambda: SqlAlchemyUnitOfWork(session_factory),
            )
        default_scope_name = (
            self.settings.scoring_source_scope_name
            if (self.settings.confirmed_results_enabled or self.settings.scoring_enabled)
            else None
        )
        try:
            default_classification = Classification(
                self.settings.scoring_source_classification
                if (self.settings.confirmed_results_enabled or self.settings.scoring_enabled)
                else "S1"
            )
        except ValueError as exc:
            raise RepositoryError(
                "SCORING_SOURCE_AUTHORITY_INVALID", "Scoring source authority is invalid."
            ) from exc
        self.service = FormalConversationService(
            self._uow_factory,
            default_scope_name=default_scope_name,
            default_classification=default_classification,
        )
        if (
            self.settings.intelligent_advisor_enabled
            and self.settings.configured
            and not self._gateway_explicit
        ):
            if session_factory is None:
                raise RuntimeError("ADVISOR_POSTGRESQL_PERSISTENCE_REQUIRED")
            assert self.advisor_resources is not None
            confirmed_results = SessionFactoryConfirmedResultGateway(
                session_factory,
                cursor_signing_key=self.settings.advisor_cursor_signing_key.encode("utf-8"),
                collection_store=(self.advisor_resources.confirmed_result_collection_store),
            )
            knowledge = ControlledKnowledgeHttpGateway(
                endpoint=self.settings.advisor_knowledge_endpoint,
                api_token=self.settings.advisor_knowledge_api_key,
                dataset_id=self.settings.advisor_dataset_id,
                limits=ProviderHttpLimits(
                    timeout_seconds=self.settings.advisor_knowledge_timeout_seconds
                ),
            )
            external_search = ControlledPublicSearchHttpGateway(
                endpoint=self.settings.advisor_public_search_endpoint,
                api_token=self.settings.advisor_public_search_api_key,
                limits=ProviderHttpLimits(
                    timeout_seconds=self.settings.advisor_public_search_timeout_seconds
                ),
            )
            coordinator = IntelligentAnswerCoordinator(
                confirmed_results=confirmed_results,
                knowledge=knowledge,
                external_search=external_search,
                model=None,
                turn_store=self.advisor_resources.turn_store,
                preparation_store=self.advisor_resources.preparation_store,
                source_timeouts={
                    AdvisorySourceType.CONFIRMED_RESULT: (
                        self.settings.advisor_confirmed_timeout_seconds
                    ),
                    AdvisorySourceType.APPROVED_KNOWLEDGE: (
                        self.settings.advisor_knowledge_timeout_seconds
                    ),
                    AdvisorySourceType.PUBLIC_WEB: (
                        self.settings.advisor_public_search_timeout_seconds
                    ),
                },
                approved_dataset_ids=frozenset({self.settings.advisor_dataset_id}),
            )
            draft_client = DifyAdvisorDraftClient(
                endpoint=f"{self.settings.advisor_dify_api_base_url}/chat-messages",
                api_key=self.settings.advisor_dify_api_key,
                response_mode=DifyAdvisorResponseMode(self.settings.advisor_dify_response_mode),
                limits=ProviderHttpLimits(
                    timeout_seconds=self.settings.advisor_dify_timeout_seconds
                ),
            )
            self.gateway = IntelligentAdvisorFormalGateway(
                coordinator=coordinator,
                draft_client=draft_client,
                model_version=self.settings.advisor_model_version,
            )
        elif self.settings.dify_formal_enabled and not self._gateway_explicit:
            self.gateway = FormalDifyAnswerGateway(
                DifyApiAdapter(
                    api_base_url=self.settings.dify_api_base_url,
                    api_key=self.settings.dify_api_key,
                    expected_dataset_id=self.settings.dify_dataset_id,
                    knowledge_status=DIFY_FORMAL_KNOWLEDGE_STATUS,
                    orchestration_mode=True,
                    formal_mode=True,
                )
            )
        elif self.settings.scoring_enabled and not self._gateway_explicit:
            # This gateway only relies on the FormalUnitOfWork scoring and
            # principal ports.  Those ports are implemented by both formal
            # backends; its historical class name is retained for API
            # compatibility with the PostgreSQL regression suite.
            self.gateway = PostgresScoringAnswerGateway(
                uow_factory=self._uow_factory,
                tenant_key=self.settings.tenant_key,
                user_key=self.settings.user_key,
            )

    async def resolve_principal(self) -> TrustedPrincipalRecord:
        """Resolve current authorization; a prior successful value is never trusted."""

        self.principal = None
        if self.service is None:
            raise RepositoryError(
                "SERVICE_NOT_READY",
                "Service is not ready.",
            )
        principal = await self.service.resolve_principal(
            tenant_key=self.settings.tenant_key,
            user_key=self.settings.user_key,
        )
        self.principal = principal
        return principal

    async def readiness(self) -> tuple[bool, dict[str, ReadinessComponent]]:
        self.principal = None
        components: dict[str, ReadinessComponent] = {}
        if (
            self.settings.configuration_error is not None
            or self.engine is None
            or self.service is None
        ):
            components["configuration"] = ReadinessComponent(
                status=ComponentStatus.NOT_READY,
                code=self.settings.configuration_error or "LOCAL_MVP_NOT_CONFIGURED",
            )
            return False, components
        components["configuration"] = ReadinessComponent(
            status=ComponentStatus.READY,
            code="local_mvp_configured",
        )
        try:
            if self.settings.persistence_backend == "mysql_runtime":
                async with self.engine.connect() as connection:
                    revision = await connection.scalar(
                        text("SELECT version_num FROM imaging_ai_runtime_alembic_version LIMIT 1")
                    )
                migration_current = revision == "0029_feishu_conv_time"
            else:
                migration = await check_migration_status(self.engine)
                migration_current = migration.state is MigrationState.CURRENT
        except Exception:
            components["database"] = ReadinessComponent(
                status=ComponentStatus.NOT_READY,
                code="database_unavailable",
            )
            return False, components
        components["database"] = ReadinessComponent(
            status=ComponentStatus.READY,
            code=(
                "mysql_runtime_available"
                if self.settings.persistence_backend == "mysql_runtime"
                else "postgresql_available"
            ),
        )
        if not migration_current:
            components["migration"] = ReadinessComponent(
                status=ComponentStatus.NOT_READY,
                code=(
                    "migration_not_current"
                    if self.settings.persistence_backend == "mysql_runtime"
                    else f"migration_{migration.state.value}"
                ),
            )
            return False, components
        components["migration"] = ReadinessComponent(
            status=ComponentStatus.READY,
            code="migration_current",
        )
        try:
            await self.resolve_principal()
        except RepositoryError:
            components["principal"] = ReadinessComponent(
                status=ComponentStatus.NOT_READY,
                code="principal_unavailable",
            )
            return False, components
        components["principal"] = ReadinessComponent(
            status=ComponentStatus.READY,
            code="trusted_principal_available",
        )
        try:
            provider_ready = await self.gateway.check_ready()
        except Exception:
            provider_ready = False
        components["provider"] = ReadinessComponent(
            status=ComponentStatus.READY if provider_ready else ComponentStatus.NOT_READY,
            code="local_command_processor_ready" if provider_ready else "provider_unavailable",
        )
        components["knowledge"] = ReadinessComponent(
            status=(
                ComponentStatus.READY
                if (self.settings.dify_formal_enabled or self.settings.intelligent_advisor_enabled)
                and provider_ready
                else ComponentStatus.DEGRADED
            ),
            code=(
                "department_approved_retrieval_ready"
                if (self.settings.dify_formal_enabled or self.settings.intelligent_advisor_enabled)
                and provider_ready
                else "department_approved_retrieval_not_connected"
            ),
        )
        return provider_ready, components

    async def start(self) -> None:
        if self.engine is None and self.settings.configured:
            if self.settings.persistence_backend == "mysql_runtime":
                assert self.settings.mysql_runtime_url is not None
                self.engine = create_mysql_runtime_engine(
                    self.settings.mysql_runtime_url,
                    company_test_approved=self.settings.mysql_company_test_approved,
                )
            else:
                assert self.settings.database is not None
                self.engine = create_database_engine(self.settings.database)
            self._owns_engine = True
            self._configure_persistence(self.engine)
        if self.settings.intelligent_advisor_enabled:
            await self._acquire_advisor_single_worker_lock()
        if self.settings.scoring_enabled:
            await self._ensure_scoring_seed()
        # Dispatcher recoverability depends on the local persistence boundary, not on the
        # Provider being reachable at this exact startup instant. ``readiness`` leaves a
        # principal only when configuration, database, migration, and authorization are
        # current; a transient Provider failure still starts the durable queue consumer.
        await self.readiness()
        if (
            not self.settings.dispatcher_enabled
            or self.principal is None
            or self.service is None
            or self._uow_factory is None
        ):
            return
        self.dispatcher = self.build_dispatcher(worker_id="local-mvp-dispatcher")
        self.dispatcher.start()

    async def _ensure_scoring_seed(self) -> None:
        if self._uow_factory is None or self.service is None:
            raise RepositoryError("SERVICE_NOT_READY", "Service is not ready.")
        principal = await self.service.resolve_principal(
            tenant_key=self.settings.tenant_key,
            user_key=self.settings.user_key,
        )
        source_scope = select_principal_scope(
            principal,
            scope_name=self.settings.scoring_source_scope_name,
            classification=self.settings.scoring_source_classification,
        )
        if self.settings.profile == PAAS_MYSQL_DIFY_PROFILE:
            async with self._uow_factory() as uow:
                authority = await uow.scoring.load_authority_context(
                    tenant_id=principal.tenant_id,
                    allowed_scope_ids=frozenset({source_scope.id}),
                )
                if authority is None:
                    raise RepositoryError(
                        "SCORING_SOURCE_UNAVAILABLE",
                        "Approved scoring facts are unavailable.",
                    )
                await uow.commit()
            return
        source_path = (
            Path(__file__).resolve().parents[2]
            / "data"
            / "controlled_sources"
            / "feishu_exports"
            / "2026-07-30"
            / "05_test_cases_and_results"
            / "基础体验打分模型_测试用例_数据采集.xlsx"
        )
        verified = verify_scoring_source(source_path)
        async with self._uow_factory() as uow:
            await uow.scoring.seed_verified_source(
                tenant_id=principal.tenant_id,
                permission_scope_id=source_scope.id,
                classification=self.settings.scoring_source_classification,
                source=verified,
                published_at=datetime(2026, 7, 30, tzinfo=UTC),
            )
            await uow.commit()

    def build_dispatcher(self, *, worker_id: str) -> LocalMvpDispatcher:
        if self.service is None or self._uow_factory is None:
            raise RuntimeError("formal runtime is not ready")
        return LocalMvpDispatcher(
            service=self.service,
            uow_factory=self._uow_factory,
            gateway=self.gateway,
            tenant_key=self.settings.tenant_key,
            user_key=self.settings.user_key,
            worker_id=worker_id,
            lease_duration=timedelta(seconds=self.settings.dispatcher_lease_seconds),
            gateway_timeout_seconds=self.settings.gateway_timeout_seconds,
            poll_interval_seconds=self.settings.dispatcher_poll_interval_seconds,
            provider_user_secret=(
                self.settings.provider_user_secret or "local-mvp-provider-user-derivation-secret"
            ),
        )

    def build_scoring_business_gateway(
        self, *, require_turn_binding: bool = False
    ) -> PostgresScoringBusinessCapabilityGateway:
        if not self.settings.scoring_enabled or self._uow_factory is None:
            raise RuntimeError("formal scoring runtime is not ready")
        return PostgresScoringBusinessCapabilityGateway(
            uow_factory=self._uow_factory,
            tenant_key=self.settings.tenant_key,
            user_key=self.settings.user_key,
            require_turn_binding=require_turn_binding,
        )

    async def stop(self) -> None:
        if self.dispatcher is not None:
            await self.dispatcher.stop()
            self.dispatcher = None
        await self._release_advisor_single_worker_lock()
        if self.engine is not None and self._owns_engine:
            await self.engine.dispose()
            self.engine = None
            self._uow_factory = None
            self.service = None
            self._owns_engine = False
        self.principal = None

    async def _acquire_advisor_single_worker_lock(self) -> None:
        if self._advisor_worker_lock_connection is not None:
            return
        if self.engine is None:
            raise RuntimeError("ADVISOR_APPLICATION_RESOURCES_REQUIRED")
        connection = await self.engine.connect()
        try:
            acquired = await connection.scalar(
                text("SELECT pg_try_advisory_lock(:lock_key)"),
                {"lock_key": _ADVISOR_SINGLE_WORKER_LOCK_KEY},
            )
        except Exception:
            await connection.close()
            raise RuntimeError("ADVISOR_COLLECTION_STORE_SINGLE_WORKER_REQUIRED") from None
        if acquired is not True:
            await connection.close()
            raise RuntimeError("ADVISOR_COLLECTION_STORE_SINGLE_WORKER_REQUIRED")
        self._advisor_worker_lock_connection = connection

    async def _release_advisor_single_worker_lock(self) -> None:
        connection = self._advisor_worker_lock_connection
        if connection is None:
            return
        self._advisor_worker_lock_connection = None
        try:
            await connection.scalar(
                text("SELECT pg_advisory_unlock(:lock_key)"),
                {"lock_key": _ADVISOR_SINGLE_WORKER_LOCK_KEY},
            )
        finally:
            await connection.close()

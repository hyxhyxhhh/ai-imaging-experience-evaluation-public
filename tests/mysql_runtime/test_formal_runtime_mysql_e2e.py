"""Controlled Formal Runtime proof using only the local MySQL runtime account."""

from __future__ import annotations

import os
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text

from apps.api.formal_app import create_formal_app
from apps.api.formal_config import FormalApiSettings
from apps.api.formal_runtime import FormalRuntime
from contracts.domain_v1.conversation import ProviderTraceV1
from contracts.orchestration import AssistantPayload, AssistantPayloadStatus, QueryIntent, UiView
from imaging_domain.errors import DomainError
from imaging_domain.formal_service import FormalGatewayRequestContext, LocalAssistantOutput
from imaging_domain.meta_help import META_HELP_ANSWER
from mysql_runtime.repositories import MySQLRuntimeUserRoleRepository
from mysql_runtime.session import create_mysql_runtime_engine


async def _seed_principal(
    connection, *, tenant_key: str, scope_name: str = "Formal runtime"
) -> tuple[UUID, str]:
    tenant, user, role, scope = (uuid4() for _ in range(4))
    user_key = f"formal-user-{tenant.hex}"
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_tenants(id,tenant_key,name) "
            "VALUES(UUID_TO_BIN(:id,1),:key,'Formal runtime')"
        ),
        {"id": str(tenant), "key": tenant_key},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_users(id,tenant_id,user_key,display_name) "
            "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:key,'Formal runtime user')"
        ),
        {"id": str(user), "tenant": str(tenant), "key": user_key},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_roles(id,tenant_id,code,name) "
            "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'formal_runtime','Formal runtime')"
        ),
        {"id": str(role), "tenant": str(tenant)},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_scopes(id,tenant_id,name,classification_clearance,"
            "project_ids_json,scenario_ids_json,source_ids_json,document_ids_json,valid_from) "
            "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:name,'S1',"
            "JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),UTC_TIMESTAMP(6))"
        ),
        {"id": str(scope), "tenant": str(tenant), "name": scope_name},
    )
    await MySQLRuntimeUserRoleRepository().grant(
        connection,
        grant_id=uuid4(),
        tenant_id=tenant,
        user_id=user,
        role_id=role,
        permission_scope_id=scope,
        valid_from="2026-01-01",
        valid_to=None,
    )
    return tenant, user_key


@pytest.mark.asyncio
async def test_formal_runtime_uses_only_mysql_for_controlled_command_e2e() -> None:
    migration_url = os.environ["MYSQL_RUNTIME_MIGRATION_URL"]
    runtime_url = os.environ["MYSQL_RUNTIME_RUNTIME_URL"]
    migration = create_mysql_runtime_engine(migration_url)
    runtime_engine = create_mysql_runtime_engine(runtime_url)
    tenant_key = f"formal-e2e-{uuid4().hex}"
    try:
        async with migration.begin() as connection:
            await _seed_principal(connection, tenant_key=tenant_key)
        runtime = FormalRuntime(
            settings=FormalApiSettings(
                profile="local_mvp_mysql",
                bind_host="127.0.0.1",
                auth_token="x" * 32,
                mysql_runtime_url=runtime_url,
                tenant_key=tenant_key,
                user_key=(await _principal_user_key(migration, tenant_key)),
                dispatcher_enabled=False,
            ),
            engine=runtime_engine,
        )
        await runtime.start()
        ready, components = await runtime.readiness()
        assert ready
        assert components["database"].code == "mysql_runtime_available"
        assert components["migration"].status.value == "ready"
        assert runtime.service is not None
        principal = await runtime.resolve_principal()
        conversation = await runtime.service.create_conversation(
            principal=principal, title="MySQL E2E"
        )
        job, _, replayed = await runtime.service.submit_message(
            principal=principal,
            conversation_id=UUID(conversation.id),
            content="controlled MySQL runtime request",
            page_context=None,
            idempotency_key=f"mysql-e2e-{uuid4().hex}",
        )
        assert not replayed
        assert await runtime.build_dispatcher(worker_id="mysql-e2e-worker").run_once()
        persisted = await runtime.service.get_command(principal=principal, job_id=job.id)
        messages, _ = await runtime.service.list_messages(
            principal=principal, conversation_id=UUID(conversation.id), limit=20, cursor=None
        )
        assert persisted.status == "succeeded"
        assert [message.role.value for message in messages] == ["user", "assistant"]
        async with runtime_engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT @@transaction_isolation")) == "READ-COMMITTED"
            )
            assert await connection.scalar(text("SELECT @@session.time_zone")) == "+00:00"
            assert (
                await connection.scalar(
                    text(
                        "SELECT COUNT(*) FROM imaging_ai_outbox_events "
                        "WHERE tenant_id=UUID_TO_BIN(:tenant,1)"
                    ),
                    {"tenant": str(principal.tenant_id)},
                )
                >= 3
            )
        await runtime.stop()
    finally:
        await migration.dispose()
        await runtime_engine.dispose()


@pytest.mark.asyncio
async def test_formal_runtime_persists_controlled_dify_turn_only_in_mysql() -> None:
    migration_url = os.environ["MYSQL_RUNTIME_MIGRATION_URL"]
    runtime_url = os.environ["MYSQL_RUNTIME_RUNTIME_URL"]
    migration = create_mysql_runtime_engine(migration_url)
    runtime_engine = create_mysql_runtime_engine(runtime_url)
    tenant_key = f"formal-dify-e2e-{uuid4().hex}"
    try:
        async with migration.begin() as connection:
            _, user_key = await _seed_principal(connection, tenant_key=tenant_key)
        runtime = FormalRuntime(
            settings=FormalApiSettings(
                profile="local_mvp_mysql_dify",
                bind_host="127.0.0.1",
                auth_token="x" * 32,
                mysql_runtime_url=runtime_url,
                tenant_key=tenant_key,
                user_key=user_key,
                scoring_enabled=True,
                confirmed_results_enabled=True,
                dify_formal_enabled=True,
                scoring_source_scope_name="Formal runtime",
                scoring_source_classification="S1",
                dispatcher_enabled=False,
            ),
            engine=runtime_engine,
            gateway=_ControlledDifyGateway(),
        )
        await runtime.start()
        assert runtime.service is not None
        principal = await runtime.resolve_principal()
        conversation = await runtime.service.create_conversation(
            principal=principal, title="MySQL controlled Dify"
        )
        job, _, _ = await runtime.service.submit_message(
            principal=principal,
            conversation_id=UUID(conversation.id),
            content="controlled Dify request",
            page_context=None,
            idempotency_key=f"mysql-dify-e2e-{uuid4().hex}",
        )
        assert await runtime.build_dispatcher(worker_id="mysql-dify-e2e-worker").run_once()
        persisted = await runtime.service.get_command(principal=principal, job_id=job.id)
        assert persisted.status == "succeeded"
        async with runtime_engine.connect() as connection:
            assert (
                await connection.scalar(
                    text(
                        "SELECT COUNT(*) FROM imaging_ai_dify_orchestration_turns "
                        "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:job,1) "
                        "AND status='completed'"
                    ),
                    {"tenant": str(principal.tenant_id), "job": str(job.id)},
                )
                == 1
            )
        await runtime.stop()
    finally:
        await migration.dispose()
        await runtime_engine.dispose()


@pytest.mark.asyncio
async def test_formal_runtime_persists_controlled_meta_help_without_rag() -> None:
    migration_url = os.environ["MYSQL_RUNTIME_MIGRATION_URL"]
    runtime_url = os.environ["MYSQL_RUNTIME_RUNTIME_URL"]
    migration = create_mysql_runtime_engine(migration_url)
    runtime_engine = create_mysql_runtime_engine(runtime_url)
    tenant_key = f"formal-meta-help-{uuid4().hex}"
    try:
        async with migration.begin() as connection:
            _, user_key = await _seed_principal(connection, tenant_key=tenant_key)
        runtime = FormalRuntime(
            settings=FormalApiSettings(
                profile="local_mvp_mysql_dify",
                bind_host="127.0.0.1",
                auth_token="x" * 32,
                mysql_runtime_url=runtime_url,
                tenant_key=tenant_key,
                user_key=user_key,
                scoring_enabled=True,
                confirmed_results_enabled=True,
                dify_formal_enabled=True,
                scoring_source_scope_name="Formal runtime",
                scoring_source_classification="S1",
                dispatcher_enabled=False,
            ),
            engine=runtime_engine,
            gateway=_ControlledMetaHelpGateway(),
        )
        await runtime.start()
        assert runtime.service is not None
        principal = await runtime.resolve_principal()
        conversation = await runtime.service.create_conversation(
            principal=principal, title="MySQL controlled meta help"
        )
        job, _, _ = await runtime.service.submit_message(
            principal=principal,
            conversation_id=UUID(conversation.id),
            content="你是谁",
            page_context=None,
            idempotency_key=f"mysql-meta-help-{uuid4().hex}",
        )
        assert await runtime.build_dispatcher(worker_id="mysql-meta-help-worker").run_once()
        persisted = await runtime.service.get_command(principal=principal, job_id=job.id)
        messages, _ = await runtime.service.list_messages(
            principal=principal, conversation_id=UUID(conversation.id), limit=20, cursor=None
        )
        assert persisted.status == "succeeded"
        assert [message.role.value for message in messages] == ["user", "assistant"]
        assistant = messages[-1].content
        assert assistant.markdown == META_HELP_ANSWER
        assert assistant.citations == []
        assert assistant.analysis_summary is None
        await runtime.stop()
    finally:
        await migration.dispose()
        await runtime_engine.dispose()


@pytest.mark.asyncio
async def test_mysql_runtime_persists_controlled_dify_failure_without_assistant() -> None:
    migration_url = os.environ["MYSQL_RUNTIME_MIGRATION_URL"]
    runtime_url = os.environ["MYSQL_RUNTIME_RUNTIME_URL"]
    migration = create_mysql_runtime_engine(migration_url)
    runtime_engine = create_mysql_runtime_engine(runtime_url)
    tenant_key = f"formal-dify-failure-e2e-{uuid4().hex}"
    try:
        async with migration.begin() as connection:
            _, user_key = await _seed_principal(connection, tenant_key=tenant_key)
        runtime = FormalRuntime(
            settings=FormalApiSettings(
                profile="local_mvp_mysql",
                bind_host="127.0.0.1",
                auth_token="x" * 32,
                mysql_runtime_url=runtime_url,
                tenant_key=tenant_key,
                user_key=user_key,
                dispatcher_enabled=False,
            ),
            engine=runtime_engine,
            gateway=_FailingControlledDifyGateway(),
        )
        await runtime.start()
        assert runtime.service is not None
        principal = await runtime.resolve_principal()
        conversation = await runtime.service.create_conversation(
            principal=principal, title="MySQL controlled Dify failure"
        )
        job, _, _ = await runtime.service.submit_message(
            principal=principal,
            conversation_id=UUID(conversation.id),
            content="trigger controlled Dify failure",
            page_context=None,
            idempotency_key=f"mysql-dify-failure-{uuid4().hex}",
        )
        assert await runtime.build_dispatcher(worker_id="mysql-dify-failure-worker").run_once()
        persisted = await runtime.service.get_command(principal=principal, job_id=job.id)
        messages, _ = await runtime.service.list_messages(
            principal=principal, conversation_id=UUID(conversation.id), limit=20, cursor=None
        )
        assert persisted.status == "failed"
        assert persisted.error_code == "DIFY_CITATION_REQUIRED"
        assert [message.role.value for message in messages] == ["user"]
        async with runtime_engine.connect() as connection:
            assert (
                await connection.scalar(
                    text(
                        "SELECT COUNT(*) FROM imaging_ai_dify_orchestration_turns "
                        "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:job,1) "
                        "AND status='failed'"
                    ),
                    {"tenant": str(principal.tenant_id), "job": str(job.id)},
                )
                == 1
            )
        await runtime.stop()
    finally:
        await migration.dispose()
        await runtime_engine.dispose()


@pytest.mark.asyncio
async def test_formal_runtime_uses_mysql_scoring_facts_without_postgresql() -> None:
    migration_url = os.environ["MYSQL_RUNTIME_MIGRATION_URL"]
    runtime_url = os.environ["MYSQL_RUNTIME_RUNTIME_URL"]
    migration = create_mysql_runtime_engine(migration_url)
    runtime_engine = create_mysql_runtime_engine(runtime_url)
    tenant_key = f"formal-scoring-e2e-{uuid4().hex}"
    scope_name = "Formal MySQL scoring scope"
    try:
        async with migration.begin() as connection:
            _, user_key = await _seed_principal(
                connection, tenant_key=tenant_key, scope_name=scope_name
            )
        runtime = FormalRuntime(
            settings=FormalApiSettings(
                profile="local_mvp_mysql_scoring",
                bind_host="127.0.0.1",
                auth_token="x" * 32,
                mysql_runtime_url=runtime_url,
                tenant_key=tenant_key,
                user_key=user_key,
                scoring_enabled=True,
                confirmed_results_enabled=True,
                scoring_source_scope_name=scope_name,
                scoring_source_classification="S1",
                dispatcher_enabled=False,
            ),
            engine=runtime_engine,
        )
        await runtime.start()
        assert runtime.service is not None
        principal = await runtime.resolve_principal()
        conversation = await runtime.service.create_conversation(
            principal=principal, title="MySQL scoring E2E"
        )
        job, _, _ = await runtime.service.submit_message(
            principal=principal,
            conversation_id=UUID(conversation.id),
            content="VIVO V60 的评分是多少分？",
            page_context=None,
            idempotency_key=f"mysql-scoring-{uuid4().hex}",
        )
        assert await runtime.build_dispatcher(worker_id="mysql-scoring-worker").run_once()
        persisted = await runtime.service.get_command(principal=principal, job_id=job.id)
        assert persisted.status == "succeeded"
        async with runtime_engine.connect() as connection:
            assert (
                await connection.scalar(
                    text(
                        "SELECT COUNT(*) FROM imaging_ai_scoring_results "
                        "WHERE tenant_id=UUID_TO_BIN(:tenant,1)"
                    ),
                    {"tenant": str(principal.tenant_id)},
                )
                == 1
            )
        await runtime.stop()
    finally:
        await migration.dispose()
        await runtime_engine.dispose()


@pytest.mark.asyncio
async def test_mysql_formal_runtime_restart_recovers_durable_command() -> None:
    migration_url = os.environ["MYSQL_RUNTIME_MIGRATION_URL"]
    runtime_url = os.environ["MYSQL_RUNTIME_RUNTIME_URL"]
    migration = create_mysql_runtime_engine(migration_url)
    tenant_key = f"formal-restart-e2e-{uuid4().hex}"
    user_key = ""
    try:
        async with migration.begin() as connection:
            _, user_key = await _seed_principal(connection, tenant_key=tenant_key)
        settings = FormalApiSettings(
            profile="local_mvp_mysql",
            bind_host="127.0.0.1",
            auth_token="x" * 32,
            mysql_runtime_url=runtime_url,
            tenant_key=tenant_key,
            user_key=user_key,
            dispatcher_enabled=False,
        )
        first = FormalRuntime(settings=settings)
        await first.start()
        assert first.service is not None
        principal = await first.resolve_principal()
        conversation = await first.service.create_conversation(
            principal=principal, title="MySQL restart recovery"
        )
        job, _, _ = await first.service.submit_message(
            principal=principal,
            conversation_id=UUID(conversation.id),
            content="recover after a controlled restart",
            page_context=None,
            idempotency_key=f"mysql-restart-{uuid4().hex}",
        )
        await first.stop()

        second = FormalRuntime(settings=settings)
        await second.start()
        assert await second.build_dispatcher(worker_id="mysql-restart-worker").run_once()
        principal_after_restart = await second.resolve_principal()
        persisted = await second.service.get_command(  # type: ignore[union-attr]
            principal=principal_after_restart, job_id=job.id
        )
        assert persisted.status == "succeeded"
        await second.stop()
    finally:
        await migration.dispose()


@pytest.mark.asyncio
async def test_formal_fastapi_route_persists_command_only_in_mysql() -> None:
    migration_url = os.environ["MYSQL_RUNTIME_MIGRATION_URL"]
    runtime_url = os.environ["MYSQL_RUNTIME_RUNTIME_URL"]
    migration = create_mysql_runtime_engine(migration_url)
    runtime_engine = create_mysql_runtime_engine(runtime_url)
    tenant_key = f"formal-http-e2e-{uuid4().hex}"
    token = "x" * 32
    try:
        async with migration.begin() as connection:
            _, user_key = await _seed_principal(connection, tenant_key=tenant_key)
        settings = FormalApiSettings(
            profile="local_mvp_mysql",
            bind_host="127.0.0.1",
            auth_token=token,
            mysql_runtime_url=runtime_url,
            tenant_key=tenant_key,
            user_key=user_key,
            dispatcher_enabled=False,
        )
        app = create_formal_app(settings=settings, engine=runtime_engine)
        runtime = app.state.formal_runtime
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://mysql-runtime"
            ) as client,
        ):
            headers = {"Authorization": f"Bearer {token}"}
            ready = await client.get("/api/v1/health/ready")
            created = await client.post(
                "/api/v1/conversations", headers=headers, json={"title": "HTTP MySQL"}
            )
            assert ready.status_code == 200
            assert ready.json()["components"]["database"]["code"] == "mysql_runtime_available"
            assert created.status_code == 201
            conversation_id = created.json()["conversation"]["id"]
            accepted = await client.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                headers={**headers, "Idempotency-Key": f"mysql-http-{uuid4().hex}"},
                json={"content": "HTTP controlled MySQL command"},
            )
            assert accepted.status_code == 202
            assert await runtime.build_dispatcher(worker_id="mysql-http-worker").run_once()
            async with runtime_engine.connect() as connection:
                assert (
                    await connection.scalar(
                        text(
                            "SELECT COUNT(*) FROM imaging_ai_jobs "
                            "WHERE tenant_id=(SELECT id FROM imaging_ai_tenants "
                            "WHERE tenant_key=:key)"
                        ),
                        {"key": tenant_key},
                    )
                    == 1
                )
    finally:
        await migration.dispose()
        await runtime_engine.dispose()


async def _principal_user_key(engine, tenant_key: str) -> str:
    async with engine.connect() as connection:
        value = await connection.scalar(
            text(
                "SELECT u.user_key FROM imaging_ai_users u "
                "JOIN imaging_ai_tenants t ON t.id=u.tenant_id WHERE t.tenant_key=:tenant LIMIT 1"
            ),
            {"tenant": tenant_key},
        )
    assert isinstance(value, str)
    return value


@pytest.mark.asyncio
async def test_mysql_runtime_readiness_fails_closed_when_mysql_is_unavailable() -> None:
    runtime_url = os.environ["MYSQL_RUNTIME_RUNTIME_URL"]
    missing_url = runtime_url.rsplit("/", 1)[0] + "/imaging_mysql_runtime_missing"
    engine = create_mysql_runtime_engine(missing_url)
    runtime = FormalRuntime(
        settings=FormalApiSettings(
            profile="local_mvp_mysql",
            bind_host="127.0.0.1",
            auth_token="x" * 32,
            mysql_runtime_url=missing_url,
            dispatcher_enabled=False,
        ),
        engine=engine,
    )
    try:
        ready, components = await runtime.readiness()
        assert not ready
        assert components["database"].code == "database_unavailable"
        assert "postgresql_available" not in {component.code for component in components.values()}
    finally:
        await runtime.stop()
        await engine.dispose()


class _ControlledDifyGateway:
    """A no-network Formal Dify provider preserving the deployed response contract."""

    formal_orchestration = True

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        question: str,
        page_context: object,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        del question, page_context
        assert request_context is not None
        return LocalAssistantOutput(
            markdown="受控 Dify 结果。",
            assistant_payload=AssistantPayload(
                turn_ref=request_context.turn_ref,
                intent=QueryIntent.SCORE_OVERVIEW,
                status=AssistantPayloadStatus.INSUFFICIENT,
                ui_view=UiView.TEXT,
            ),
            provider_trace=ProviderTraceV1(
                conversation_id=f"provider-conversation-{request_context.turn_ref}",
                message_id=f"provider-message-{request_context.turn_ref}",
                task_id=f"provider-task-{request_context.turn_ref}",
            ),
        )


class _ControlledMetaHelpGateway:
    """Fixed application-owned help copy with no knowledge retrieval."""

    formal_orchestration = True

    async def check_ready(self) -> bool:
        return True

    async def generate(
        self,
        *,
        question: str,
        page_context: object,
        request_context: FormalGatewayRequestContext | None = None,
    ) -> LocalAssistantOutput:
        del page_context
        assert question == "你是谁"
        assert request_context is not None
        return LocalAssistantOutput(
            markdown=META_HELP_ANSWER,
            assistant_payload=AssistantPayload(
                turn_ref=request_context.turn_ref,
                intent=QueryIntent.GENERAL_QA,
                status=AssistantPayloadStatus.OK,
                ui_view=UiView.TEXT,
            ),
            provider_trace=ProviderTraceV1(
                conversation_id=f"provider-conversation-{request_context.turn_ref}",
                message_id=f"provider-message-{request_context.turn_ref}",
                task_id=f"provider-task-{request_context.turn_ref}",
            ),
        )


class _FailingControlledDifyGateway:
    formal_orchestration = True

    async def check_ready(self) -> bool:
        return True

    async def generate(self, **_: object) -> LocalAssistantOutput:
        raise DomainError(
            code="DIFY_CITATION_REQUIRED",
            message="controlled provider rejection",
            status_code=502,
        )

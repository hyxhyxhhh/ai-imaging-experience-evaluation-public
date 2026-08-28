"""Formal local-MVP API behavior against real PostgreSQL 16."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.formal_app import create_formal_app
from apps.api.formal_config import FormalApiSettings
from apps.api.formal_runtime import FormalRuntime
from contracts.formal_api import LocalAssistantOutput
from database.bootstrap import LocalMvpBootstrapSpec, bootstrap_local_mvp
from database.config import DatabaseSettings
from database.migration_status import HEAD_REVISION
from database.models import (
    ConversationMessageRow,
    JobRow,
    OutboxEventRow,
    PermissionScopeRow,
    ScoringSourceRow,
    TenantRow,
    UserRoleRow,
    UserRow,
)
from database.session import create_session_factory
from database.unit_of_work import SqlAlchemyUnitOfWork
from imaging_domain.formal_service import MESSAGE_JOB_TYPE, FormalAnswerGateway
from imaging_domain.persistence import ConcurrentUpdateError, JobClaim

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("clean_database")]
TOKEN = "synthetic-local-mvp-token-000000000000"


class InvalidOutputGateway:
    async def check_ready(self) -> bool:
        return True

    async def generate(self, **_: object) -> LocalAssistantOutput:
        return LocalAssistantOutput.model_construct(markdown="<think>private</think>")


class ForgedScoreGateway:
    async def check_ready(self) -> bool:
        return True

    async def generate(self, **_: object) -> LocalAssistantOutput:
        return LocalAssistantOutput.model_construct(
            markdown="forged score",
            score_result=cast(Any, {"resultId": "provider-forged-score-result"}),
        )


class ExceptionGateway:
    async def check_ready(self) -> bool:
        return True

    async def generate(self, **_: object) -> LocalAssistantOutput:
        raise RuntimeError("postgresql+psycopg://secret@private/hidden")


class TimeoutGateway:
    async def check_ready(self) -> bool:
        return True

    async def generate(self, **_: object) -> LocalAssistantOutput:
        await asyncio.sleep(0.2)
        return LocalAssistantOutput(markdown="must not be persisted")


def _settings(
    *,
    tenant_key: str = "local-mvp",
    user_key: str = "local-mvp-principal",
    gateway_timeout_seconds: float = 1.0,
) -> FormalApiSettings:
    return FormalApiSettings(
        profile="local_mvp",
        bind_host="127.0.0.1",
        auth_token=TOKEN,
        tenant_key=tenant_key,
        user_key=user_key,
        database=DatabaseSettings(
            url="postgresql+psycopg://unused@127.0.0.1/imaging_business_test",
            ssl_mode="disable",
        ),
        dispatcher_enabled=False,
        gateway_timeout_seconds=gateway_timeout_seconds,
        dispatcher_poll_interval_seconds=0.01,
    )


async def _bootstrap(
    engine: AsyncEngine,
    *,
    tenant_key: str = "local-mvp",
    user_key: str = "local-mvp-principal",
) -> None:
    factory = create_session_factory(engine)
    first = await bootstrap_local_mvp(
        factory,
        spec=LocalMvpBootstrapSpec(tenant_key=tenant_key, user_key=user_key),
    )
    second = await bootstrap_local_mvp(
        factory,
        spec=LocalMvpBootstrapSpec(tenant_key=tenant_key, user_key=user_key),
    )
    assert first == second


@pytest_asyncio.fixture
async def formal_client(
    database_engine: AsyncEngine,
) -> AsyncIterator[tuple[httpx.AsyncClient, FormalRuntime]]:
    await _bootstrap(database_engine)
    app = create_formal_app(settings=_settings(), engine=database_engine)
    runtime = app.state.formal_runtime
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, runtime


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


async def _create_conversation(
    client: httpx.AsyncClient, title: str = "Synthetic"
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/conversations",
        headers=_auth(),
        json={"title": title},
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json()["conversation"])


async def _exhaust_job_with_worker_loss(
    *,
    database_engine: AsyncEngine,
    tenant_id: UUID,
    owner_user_id: UUID | None = None,
) -> JobClaim:
    factory = create_session_factory(database_engine)
    last_claim: JobClaim | None = None
    for attempt in range(1, 4):
        async with SqlAlchemyUnitOfWork(factory) as uow:
            claim = await uow.jobs.claim_next(
                tenant_id=tenant_id,
                worker_id=f"lost-worker-{attempt}",
                lease_duration=timedelta(minutes=1),
                job_type=MESSAGE_JOB_TYPE,
                owner_user_id=owner_user_id,
            )
            assert claim is not None
            assert claim.attempt == attempt
            await uow.commit()
        last_claim = claim
        async with factory.begin() as session:
            await session.execute(
                update(JobRow)
                .where(JobRow.id == claim.id)
                .values(lease_until=func.clock_timestamp() - text("interval '1 second'"))
            )
    assert last_claim is not None
    return last_claim


@pytest.mark.asyncio
async def test_readiness_me_and_knowledge_authority_are_formal(
    formal_client: tuple[httpx.AsyncClient, FormalRuntime],
) -> None:
    client, _ = formal_client
    ready = await client.get("/api/v1/health/ready")
    unauthorized = await client.get("/api/v1/me")
    me = await client.get("/api/v1/me", headers=_auth())
    status = await client.get("/api/v1/system/status", headers=_auth())

    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert unauthorized.status_code == 401
    assert me.status_code == 200
    assert me.json()["principal"]["displayName"] == "本地评测用户"
    assert me.json()["principal"]["roles"] == ["tester"]
    knowledge = status.json()["knowledge"]
    assert knowledge["authorityStatus"] == "department_approved"
    assert knowledge["preparationStatus"] == "source_material_pending_structuring"
    assert knowledge["retrievalStatus"] == "not_connected"
    serialized = status.text
    for forbidden in ("FakeProvider", "unverified", "演示数据", "测试智能体"):
        assert forbidden not in serialized


@pytest.mark.parametrize(
    "revocation",
    ["user_disabled", "tenant_disabled", "grant_revoked", "grant_expired"],
)
@pytest.mark.asyncio
async def test_revoked_principal_blocks_http_and_dispatcher_immediately(
    database_engine: AsyncEngine,
    revocation: str,
) -> None:
    await _bootstrap(database_engine)
    app = create_formal_app(settings=_settings(), engine=database_engine)
    runtime = app.state.formal_runtime
    factory = create_session_factory(database_engine)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        conversation = await _create_conversation(client, "Authorization revocation")
        accepted = await client.post(
            f"/api/v1/conversations/{conversation['id']}/messages",
            headers={**_auth(), "Idempotency-Key": f"revoke-{revocation}"},
            json={"content": "Must not be processed after revocation"},
        )
        assert accepted.status_code == 202
        dispatcher = runtime.build_dispatcher(worker_id=f"revoked-{revocation}")

        async with factory.begin() as session:
            if revocation == "user_disabled":
                await session.execute(update(UserRow).values(status="disabled"))
            elif revocation == "tenant_disabled":
                await session.execute(update(TenantRow).values(status="disabled"))
            elif revocation == "grant_revoked":
                await session.execute(update(UserRoleRow).values(status="revoked"))
            else:
                grant = await session.scalar(select(UserRoleRow))
                assert grant is not None
                await session.execute(
                    update(UserRoleRow)
                    .where(UserRoleRow.id == grant.id)
                    .values(valid_to=grant.valid_from + timedelta(milliseconds=1))
                )
        if revocation == "grant_expired":
            await asyncio.sleep(0.02)

        ready = await client.get("/api/v1/health/ready")
        me = await client.get("/api/v1/me", headers=_auth())
        write = await client.post(
            "/api/v1/conversations",
            headers=_auth(),
            json={"title": "Must be rejected"},
        )
        processed = await dispatcher.run_once()

    assert ready.status_code == 503
    assert ready.json()["components"]["principal"]["code"] == "principal_unavailable"
    assert runtime.principal is None
    assert me.status_code == 503
    assert write.status_code == 503
    assert processed is False
    async with factory() as session:
        job = await session.get(JobRow, UUID(accepted.json()["jobId"]))
        message_count = await session.scalar(
            select(func.count()).select_from(ConversationMessageRow)
        )
    assert job is not None
    assert job.status == "queued"
    assert message_count == 1
    serialized = ready.text + me.text + write.text
    for forbidden in ("postgresql+psycopg", "LOCAL_MVP_AUTH_TOKEN", TOKEN):
        assert forbidden not in serialized


@pytest.mark.asyncio
async def test_startup_does_not_seed_principal_implicitly(
    database_engine: AsyncEngine,
) -> None:
    app = create_formal_app(settings=_settings(), engine=database_engine)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        ready = await client.get("/api/v1/health/ready")
    async with database_engine.connect() as connection:
        tenant_count = await connection.scalar(select(func.count()).select_from(TenantRow))

    assert ready.status_code == 503
    assert ready.json()["components"]["principal"]["code"] == "principal_unavailable"
    assert tenant_count == 0


@pytest.mark.parametrize(
    ("revision", "expected_code"),
    [
        ("0001_m0_postgresql_baseline", "migration_upgrade_required"),
        ("future_unknown_revision", "migration_incompatible"),
    ],
)
@pytest.mark.asyncio
async def test_readiness_rejects_old_and_unknown_revisions(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
    revision: str,
    expected_code: str,
) -> None:
    try:
        async with migration_engine.begin() as connection:
            await connection.execute(
                text("UPDATE public.alembic_version SET version_num=:revision"),
                {"revision": revision},
            )
        app = create_formal_app(settings=_settings(), engine=database_engine)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/v1/health/ready")
        assert response.status_code == 503
        assert response.json()["components"]["migration"]["code"] == expected_code
    finally:
        async with migration_engine.begin() as connection:
            await connection.execute(
                text("UPDATE public.alembic_version SET version_num=:revision"),
                {"revision": HEAD_REVISION},
            )


@pytest.mark.asyncio
async def test_conversation_crud_cursor_and_optimistic_lock(
    formal_client: tuple[httpx.AsyncClient, FormalRuntime],
) -> None:
    client, _ = formal_client
    first = await _create_conversation(client, "First")
    second = await _create_conversation(client, "Second")
    third = await _create_conversation(client, "Third")

    page_one = await client.get("/api/v1/conversations?limit=2", headers=_auth())
    assert page_one.status_code == 200
    assert page_one.json()["hasMore"] is True
    assert len(page_one.json()["items"]) == 2
    cursor = page_one.json()["nextCursor"]
    page_two = await client.get(
        "/api/v1/conversations",
        params={"limit": 2, "cursor": cursor},
        headers=_auth(),
    )
    listed_ids = {
        *(item["id"] for item in page_one.json()["items"]),
        *(item["id"] for item in page_two.json()["items"]),
    }
    assert listed_ids == {first["id"], second["id"], third["id"]}

    renamed = await client.patch(
        f"/api/v1/conversations/{first['id']}",
        headers=_auth(),
        json={"rowVersion": first["rowVersion"], "title": "Renamed"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["conversation"]["title"] == "Renamed"
    stale = await client.patch(
        f"/api/v1/conversations/{first['id']}",
        headers=_auth(),
        json={"rowVersion": first["rowVersion"], "archive": True},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"


@pytest.mark.asyncio
async def test_message_command_is_idempotent_recoverable_and_replayable(
    formal_client: tuple[httpx.AsyncClient, FormalRuntime],
) -> None:
    client, runtime = formal_client
    conversation = await _create_conversation(client)
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    headers = {**_auth(), "Idempotency-Key": "synthetic-command-001"}
    accepted = await client.post(path, headers=headers, json={"content": "A question"})
    replay = await client.post(path, headers=headers, json={"content": "A question"})
    conflict = await client.post(path, headers=headers, json={"content": "Different"})

    assert accepted.status_code == 202
    assert accepted.json()["idempotentReplay"] is False
    assert replay.status_code == 202, replay.text
    assert replay.json()["idempotentReplay"] is True
    assert replay.json()["commandId"] == accepted.json()["commandId"]
    assert conflict.status_code == 409

    dispatcher = runtime.build_dispatcher(worker_id="synthetic-worker")
    assert await dispatcher.run_once() is True
    command = await client.get(accepted.json()["statusUrl"], headers=_auth())
    messages = await client.get(path, headers=_auth())
    assert command.json()["status"] == "succeeded"
    assert [item["role"] for item in messages.json()["items"]] == ["user", "assistant"]
    assistant = messages.json()["items"][1]
    assert assistant["content"]["citationIds"] == []
    assert assistant["content"]["scoreResultIds"] == []

    event_response = await client.get(
        f"/api/v1/conversations/{conversation['id']}/events", headers=_auth()
    )
    assert event_response.status_code == 200
    assert "conversation.message.accepted" in event_response.text
    assert "conversation.answer.completed" in event_response.text
    assert "pageContext" not in event_response.text
    first_event_id = next(
        line.removeprefix("id: ")
        for line in event_response.text.splitlines()
        if line.startswith("id: ")
    )
    resumed = await client.get(
        f"/api/v1/conversations/{conversation['id']}/events",
        headers={**_auth(), "Last-Event-ID": first_event_id},
    )
    assert "conversation.message.accepted" not in resumed.text
    assert "conversation.answer.completed" in resumed.text


@pytest.mark.asyncio
async def test_scoring_profile_persists_and_serves_authoritative_base_tier_result(
    database_engine: AsyncEngine,
) -> None:
    await _bootstrap(database_engine)
    settings = FormalApiSettings(
        profile="local_mvp_scoring",
        bind_host="127.0.0.1",
        auth_token=TOKEN,
        tenant_key="local-mvp",
        user_key="local-mvp-principal",
        database=DatabaseSettings(
            url="postgresql+psycopg://unused@127.0.0.1/imaging_business_test",
            ssl_mode="disable",
        ),
        dispatcher_enabled=False,
        scoring_enabled=True,
    )
    app = create_formal_app(settings=settings, engine=database_engine)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        conversation = await _create_conversation(client, title="评分分析")
        path = f"/api/v1/conversations/{conversation['id']}/messages"
        accepted = await client.post(
            path,
            headers={**_auth(), "Idempotency-Key": "task005b-scoring-command"},
            json={"content": "请计算 CN5C 的基础档位并说明依据"},
        )
        assert accepted.status_code == 202, accepted.text
        dispatcher = app.state.formal_runtime.build_dispatcher(worker_id="scoring-worker")
        assert await dispatcher.run_once() is True
        messages = await client.get(path, headers=_auth())
        assert messages.status_code == 200
        assistant = messages.json()["items"][1]
        result_ids = assistant["content"]["scoreResultIds"]
        assert len(result_ids) == 1
        assert assistant["content"]["citationIds"] == []
        result_response = await client.get(
            f"/api/v1/scoring-results/{result_ids[0]}", headers=_auth()
        )

    assert result_response.status_code == 200, result_response.text
    result = result_response.json()["result"]
    assert result["scoreSemantics"] == "base_tier_only"
    assert result["synthetic"] is False
    assert [item["baseTierScore"] for item in result["items"]] == [100, 100]
    assert all(item["baseTierScore"] != 99 for item in result["items"])
    assert result["limitation"] == "基础档位，不含未具备变量的扣分项"
    assert all(item["locator"].startswith("数据采集") for item in result["evidence"])


@pytest.mark.asyncio
async def test_scoring_runtime_uses_named_source_scope_not_uuid_order(
    database_engine: AsyncEngine,
) -> None:
    await _bootstrap(database_engine)
    decoy_scope_id = UUID("00000000-0000-4000-8000-000000000001")
    factory = create_session_factory(database_engine)
    async with factory.begin() as session:
        grant = await session.scalar(select(UserRoleRow))
        assert grant is not None
        session.add(
            PermissionScopeRow(
                id=decoy_scope_id,
                tenant_id=grant.tenant_id,
                name="Unrelated Earlier Scope",
                classification_clearance="S4",
                project_ids_json=["unrelated"],
                scenario_ids_json=[],
                source_ids_json=[],
                document_ids_json=[],
                valid_from=grant.valid_from,
                status="active",
                row_version=0,
                created_at=grant.created_at,
                updated_at=grant.created_at,
            )
        )
        session.add(
            UserRoleRow(
                id=uuid4(),
                tenant_id=grant.tenant_id,
                user_id=grant.user_id,
                role_id=grant.role_id,
                permission_scope_id=decoy_scope_id,
                valid_from=grant.valid_from,
                status="active",
                created_at=grant.created_at,
            )
        )
    settings = FormalApiSettings(
        profile="local_mvp_scoring",
        bind_host="127.0.0.1",
        auth_token=TOKEN,
        database=DatabaseSettings(
            url="postgresql+psycopg://unused@127.0.0.1/imaging_business_test",
            ssl_mode="disable",
        ),
        dispatcher_enabled=False,
        scoring_enabled=True,
        scoring_source_scope_name="本地 MVP 范围",
        scoring_source_classification="S1",
    )
    app = create_formal_app(settings=settings, engine=database_engine)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        conversation = await _create_conversation(client, title="Authority scope")
    async with factory() as session:
        source = await session.scalar(select(ScoringSourceRow))
        named_scope = await session.scalar(
            select(PermissionScopeRow).where(PermissionScopeRow.name == "本地 MVP 范围")
        )
    assert source is not None
    assert named_scope is not None
    assert source.permission_scope_id == named_scope.id
    assert source.permission_scope_id != decoy_scope_id
    assert source.classification == "S1"
    assert conversation["permissionScopeId"] == str(named_scope.id)


@pytest.mark.asyncio
async def test_archived_conversation_allows_only_exact_command_replay(
    formal_client: tuple[httpx.AsyncClient, FormalRuntime],
) -> None:
    client, runtime = formal_client
    conversation = await _create_conversation(client, "Archive replay")
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    headers = {**_auth(), "Idempotency-Key": "archive-replay-001"}
    first = await client.post(path, headers=headers, json={"content": "Original"})
    assert first.status_code == 202
    dispatcher = runtime.build_dispatcher(worker_id="archive-replay-worker")
    assert await dispatcher.run_once() is True
    current = await client.get(
        f"/api/v1/conversations/{conversation['id']}", headers=_auth()
    )
    archived = await client.patch(
        f"/api/v1/conversations/{conversation['id']}",
        headers=_auth(),
        json={
            "rowVersion": current.json()["conversation"]["rowVersion"],
            "archive": True,
        },
    )
    exact_replay = await client.post(path, headers=headers, json={"content": "Original"})
    changed_replay = await client.post(
        path,
        headers=headers,
        json={"content": "Changed"},
    )
    new_command = await client.post(
        path,
        headers={**_auth(), "Idempotency-Key": "archive-new-command"},
        json={"content": "New"},
    )

    assert archived.status_code == 200
    assert exact_replay.status_code == 202
    assert exact_replay.json()["idempotentReplay"] is True
    assert exact_replay.json()["commandId"] == first.json()["commandId"]
    assert changed_replay.status_code == 409
    assert new_command.status_code == 409


@pytest.mark.asyncio
async def test_concurrent_idempotent_submit_creates_one_user_message(
    formal_client: tuple[httpx.AsyncClient, FormalRuntime],
) -> None:
    client, _ = formal_client
    conversation = await _create_conversation(client)
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    headers = {**_auth(), "Idempotency-Key": "synthetic-concurrent-001"}
    first, second = await asyncio.gather(
        client.post(path, headers=headers, json={"content": "Same request"}),
        client.post(path, headers=headers, json={"content": "Same request"}),
    )
    assert {first.status_code, second.status_code} == {202}
    assert first.json()["commandId"] == second.json()["commandId"]
    messages = await client.get(path, headers=_auth())
    assert len(messages.json()["items"]) == 1


@pytest.mark.asyncio
async def test_dispatcher_recovers_expired_claim_after_restart(
    formal_client: tuple[httpx.AsyncClient, FormalRuntime],
    database_engine: AsyncEngine,
) -> None:
    client, runtime = formal_client
    conversation = await _create_conversation(client)
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    accepted = await client.post(
        path,
        headers={**_auth(), "Idempotency-Key": "recover-expired-claim"},
        json={"content": "Recover after worker loss"},
    )
    assert accepted.status_code == 202
    session_factory = create_session_factory(database_engine)
    assert runtime.principal is not None
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        claim = await uow.jobs.claim_next(
            tenant_id=runtime.principal.tenant_id,
            worker_id="lost-worker",
            lease_duration=timedelta(milliseconds=20),
            job_type=MESSAGE_JOB_TYPE,
        )
        assert claim is not None
        assert claim.attempt == 1
        await uow.commit()
    await asyncio.sleep(0.05)

    replacement = runtime.build_dispatcher(worker_id="replacement-worker")
    assert await replacement.run_once() is True
    command = await client.get(accepted.json()["statusUrl"], headers=_auth())
    messages = await client.get(path, headers=_auth())
    assert command.json()["status"] == "succeeded"
    assert command.json()["attempt"] == 2
    assert [item["role"] for item in messages.json()["items"]] == ["user", "assistant"]


@pytest.mark.asyncio
async def test_dispatcher_claim_is_atomically_isolated_by_owner(
    database_engine: AsyncEngine,
) -> None:
    tenant_key = "shared-dispatcher-tenant"
    await _bootstrap(database_engine, tenant_key=tenant_key, user_key="user-a")
    await _bootstrap(database_engine, tenant_key=tenant_key, user_key="user-b")
    app_a = create_formal_app(
        settings=_settings(tenant_key=tenant_key, user_key="user-a"),
        engine=database_engine,
    )
    app_b = create_formal_app(
        settings=_settings(tenant_key=tenant_key, user_key="user-b"),
        engine=database_engine,
    )
    runtime_a = app_a.state.formal_runtime
    runtime_b = app_b.state.formal_runtime
    async with (
        app_a.router.lifespan_context(app_a),
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://user-b"
        ) as client_b,
    ):
        conversation = await _create_conversation(client_b, "Owner B command")
        path = f"/api/v1/conversations/{conversation['id']}/messages"
        accepted = await client_b.post(
            path,
            headers={**_auth(), "Idempotency-Key": "owner-b-command-001"},
            json={"content": "Only owner B may process this command"},
        )
        assert accepted.status_code == 202

        dispatcher_a = runtime_a.build_dispatcher(worker_id="owner-a-worker")
        assert await dispatcher_a.run_once() is False
        queued = await client_b.get(accepted.json()["statusUrl"], headers=_auth())
        assert queued.status_code == 200
        assert queued.json()["status"] == "queued"
        assert queued.json()["attempt"] == 0

        dispatcher_b = runtime_b.build_dispatcher(worker_id="owner-b-worker")
        assert await dispatcher_b.run_once() is True
        completed = await client_b.get(accepted.json()["statusUrl"], headers=_auth())
        messages = await client_b.get(path, headers=_auth())
        assert completed.json()["status"] == "succeeded"
        assert completed.json()["attempt"] == 1
        assert [item["role"] for item in messages.json()["items"]] == [
            "user",
            "assistant",
        ]


@pytest.mark.asyncio
async def test_dispatcher_exhausted_sweep_is_atomically_isolated_by_owner(
    database_engine: AsyncEngine,
) -> None:
    tenant_key = "shared-exhausted-tenant"
    await _bootstrap(database_engine, tenant_key=tenant_key, user_key="user-a")
    await _bootstrap(database_engine, tenant_key=tenant_key, user_key="user-b")
    app_a = create_formal_app(
        settings=_settings(tenant_key=tenant_key, user_key="user-a"),
        engine=database_engine,
    )
    app_b = create_formal_app(
        settings=_settings(tenant_key=tenant_key, user_key="user-b"),
        engine=database_engine,
    )
    runtime_a = app_a.state.formal_runtime
    runtime_b = app_b.state.formal_runtime
    async with (
        app_a.router.lifespan_context(app_a),
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://user-b"
        ) as client_b,
    ):
        principal_b = await runtime_b.resolve_principal()
        conversation = await _create_conversation(client_b, "Owner B exhausted")
        path = f"/api/v1/conversations/{conversation['id']}/messages"
        accepted = await client_b.post(
            path,
            headers={**_auth(), "Idempotency-Key": "owner-b-exhausted-001"},
            json={"content": "Only owner B may expire this command"},
        )
        assert accepted.status_code == 202
        await _exhaust_job_with_worker_loss(
            database_engine=database_engine,
            tenant_id=principal_b.tenant_id,
            owner_user_id=principal_b.user_id,
        )

        dispatcher_a = runtime_a.build_dispatcher(worker_id="owner-a-sweeper")
        assert await dispatcher_a.run_once() is False
        untouched = await client_b.get(accepted.json()["statusUrl"], headers=_auth())
        assert untouched.json()["status"] == "running"
        assert untouched.json()["attempt"] == 3

        dispatcher_b = runtime_b.build_dispatcher(worker_id="owner-b-sweeper")
        assert await dispatcher_b.run_once() is True
        dead = await client_b.get(accepted.json()["statusUrl"], headers=_auth())
        events = await client_b.get(
            f"/api/v1/conversations/{conversation['id']}/events", headers=_auth()
        )
        assert dead.json()["status"] == "dead"
        assert dead.json()["errorCode"] == "MAX_ATTEMPTS_EXHAUSTED"
        assert '"status":"dead"' in events.text


@pytest.mark.asyncio
async def test_dispatcher_failure_never_writes_event_to_another_owner(
    database_engine: AsyncEngine,
) -> None:
    tenant_key = "shared-failure-tenant"
    await _bootstrap(database_engine, tenant_key=tenant_key, user_key="user-a")
    await _bootstrap(database_engine, tenant_key=tenant_key, user_key="user-b")
    app_a = create_formal_app(
        settings=_settings(tenant_key=tenant_key, user_key="user-a"),
        engine=database_engine,
    )
    app_b = create_formal_app(
        settings=_settings(tenant_key=tenant_key, user_key="user-b"),
        engine=database_engine,
    )
    runtime_a = app_a.state.formal_runtime
    factory = create_session_factory(database_engine)
    async with (
        app_a.router.lifespan_context(app_a),
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://user-b"
        ) as client_b,
    ):
        principal_a = await runtime_a.resolve_principal()
        conversation_b = await _create_conversation(client_b, "Owner B aggregate")
        job_id = uuid4()
        async with factory() as session:
            database_now = await session.scalar(select(func.clock_timestamp()))
        assert database_now is not None
        async with SqlAlchemyUnitOfWork(factory) as uow:
            await uow.jobs.enqueue_command(
                job_id=job_id,
                tenant_id=principal_a.tenant_id,
                job_type=MESSAGE_JOB_TYPE,
                payload={
                    "schemaVersion": "message-command.v1",
                    "conversationId": conversation_b["id"],
                    "ownerUserId": str(principal_a.user_id),
                    "userMessageId": str(uuid4()),
                    "assistantMessageId": str(uuid4()),
                    "requestHash": "0" * 64,
                    "pageContext": None,
                },
                idempotency_key="formal-message:cross-owner-aggregate",
                priority=0,
                available_at=database_now,
                max_attempts=3,
            )
            await uow.commit()

        dispatcher_a = runtime_a.build_dispatcher(worker_id="owner-a-failure-worker")
        assert await dispatcher_a.run_once() is True
        async with factory() as session:
            job = await session.get(JobRow, job_id)
            cross_owner_events = await session.scalar(
                select(func.count())
                .select_from(OutboxEventRow)
                .where(OutboxEventRow.aggregate_id == UUID(conversation_b["id"]))
            )
        assert job is not None
        assert job.status == "failed"
        assert job.error_code == "ENTITY_NOT_FOUND"
        assert cross_owner_events == 0


@pytest.mark.asyncio
async def test_exhausted_event_never_targets_another_owner_conversation(
    database_engine: AsyncEngine,
) -> None:
    tenant_key = "shared-exhausted-event-tenant"
    await _bootstrap(database_engine, tenant_key=tenant_key, user_key="user-a")
    await _bootstrap(database_engine, tenant_key=tenant_key, user_key="user-b")
    app_a = create_formal_app(
        settings=_settings(tenant_key=tenant_key, user_key="user-a"),
        engine=database_engine,
    )
    app_b = create_formal_app(
        settings=_settings(tenant_key=tenant_key, user_key="user-b"),
        engine=database_engine,
    )
    runtime_a = app_a.state.formal_runtime
    factory = create_session_factory(database_engine)
    async with (
        app_a.router.lifespan_context(app_a),
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_a), base_url="http://user-a"
        ) as client_a,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://user-b"
        ) as client_b,
    ):
        principal_a = await runtime_a.resolve_principal()
        conversation_a = await _create_conversation(client_a, "Owner A command")
        conversation_b = await _create_conversation(client_b, "Owner B event stream")
        accepted = await client_a.post(
            f"/api/v1/conversations/{conversation_a['id']}/messages",
            headers={**_auth(), "Idempotency-Key": "cross-owner-exhausted-event"},
            json={"content": "This command belongs to owner A"},
        )
        assert accepted.status_code == 202
        job_id = UUID(accepted.json()["commandId"])
        async with factory.begin() as session:
            job = await session.get(JobRow, job_id)
            assert job is not None
            corrupted_payload = dict(job.payload_json)
            corrupted_payload["conversationId"] = conversation_b["id"]
            job.payload_json = corrupted_payload

        await _exhaust_job_with_worker_loss(
            database_engine=database_engine,
            tenant_id=principal_a.tenant_id,
            owner_user_id=principal_a.user_id,
        )
        dispatcher_a = runtime_a.build_dispatcher(worker_id="owner-a-exhaustion-sweeper")
        assert await dispatcher_a.run_once() is True

        command = await client_a.get(accepted.json()["statusUrl"], headers=_auth())
        owner_b_events = await client_b.get(
            f"/api/v1/conversations/{conversation_b['id']}/events", headers=_auth()
        )
        async with factory() as session:
            cross_owner_events = await session.scalar(
                select(func.count())
                .select_from(OutboxEventRow)
                .where(
                    OutboxEventRow.aggregate_id == UUID(conversation_b["id"]),
                    OutboxEventRow.event_type == "conversation.answer.failed",
                )
            )
        assert command.status_code == 200
        assert command.json()["status"] == "dead"
        assert command.json()["errorCode"] == "MAX_ATTEMPTS_EXHAUSTED"
        assert owner_b_events.status_code == 200
        assert '"status":"dead"' not in owner_b_events.text
        assert '"status":"failed"' not in owner_b_events.text
        assert cross_owner_events == 0


@pytest.mark.asyncio
async def test_exhausted_command_becomes_dead_and_fences_last_worker(
    formal_client: tuple[httpx.AsyncClient, FormalRuntime],
    database_engine: AsyncEngine,
) -> None:
    client, runtime = formal_client
    principal = await runtime.resolve_principal()
    conversation = await _create_conversation(client, "Exhausted command")
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    accepted = await client.post(
        path,
        headers={**_auth(), "Idempotency-Key": "exhausted-command-001"},
        json={"content": "Three workers will be lost"},
    )
    assert accepted.status_code == 202
    last_claim = await _exhaust_job_with_worker_loss(
        database_engine=database_engine,
        tenant_id=principal.tenant_id,
    )

    dispatcher = runtime.build_dispatcher(worker_id="exhaustion-sweeper")
    assert await dispatcher.run_once() is True
    command = await client.get(accepted.json()["statusUrl"], headers=_auth())
    events = await client.get(
        f"/api/v1/conversations/{conversation['id']}/events", headers=_auth()
    )
    messages = await client.get(path, headers=_auth())
    assert command.status_code == 200
    assert command.json()["status"] == "dead"
    assert command.json()["attempt"] == 3
    assert command.json()["errorCode"] == "MAX_ATTEMPTS_EXHAUSTED"
    assert '"status":"dead"' in events.text
    assert [item["role"] for item in messages.json()["items"]] == ["user"]

    factory = create_session_factory(database_engine)
    async with SqlAlchemyUnitOfWork(factory) as uow:
        with pytest.raises(ConcurrentUpdateError):
            await uow.jobs.finish(
                tenant_id=principal.tenant_id,
                job_id=last_claim.id,
                worker_id=last_claim.lease_owner,
                lease_token=last_claim.lease_token,
                expected_attempt=last_claim.attempt,
                succeeded=True,
            )


@pytest.mark.asyncio
async def test_malformed_or_unattributed_command_reaches_terminal_without_event(
    formal_client: tuple[httpx.AsyncClient, FormalRuntime],
    database_engine: AsyncEngine,
) -> None:
    _, runtime = formal_client
    principal = await runtime.resolve_principal()
    factory = create_session_factory(database_engine)
    unattributed_job_id = uuid4()
    unknown_owner_job_id = uuid4()
    malformed_owned_job_id = uuid4()
    async with factory() as session:
        database_now = await session.scalar(select(func.clock_timestamp()))
    assert database_now is not None
    async with SqlAlchemyUnitOfWork(factory) as uow:
        await uow.jobs.enqueue_command(
            job_id=unattributed_job_id,
            tenant_id=principal.tenant_id,
            job_type=MESSAGE_JOB_TYPE,
            payload={"schemaVersion": "malformed"},
            idempotency_key="formal-message:unattributed-command",
            priority=0,
            available_at=database_now,
            max_attempts=3,
        )
        await uow.jobs.enqueue_command(
            job_id=unknown_owner_job_id,
            tenant_id=principal.tenant_id,
            job_type=MESSAGE_JOB_TYPE,
            payload={
                "schemaVersion": "malformed",
                "ownerUserId": str(uuid4()),
            },
            idempotency_key="formal-message:unknown-owner-command",
            priority=0,
            available_at=database_now,
            max_attempts=3,
        )
        await uow.jobs.enqueue_command(
            job_id=malformed_owned_job_id,
            tenant_id=principal.tenant_id,
            job_type=MESSAGE_JOB_TYPE,
            payload={
                "schemaVersion": "malformed",
                "ownerUserId": str(principal.user_id),
            },
            idempotency_key="formal-message:malformed-owned-command",
            priority=0,
            available_at=database_now,
            max_attempts=3,
        )
        await uow.commit()

    dispatcher = runtime.build_dispatcher(worker_id="malformed-sweeper")
    assert await dispatcher.run_once() is True
    async with factory() as session:
        unattributed = await session.get(JobRow, unattributed_job_id)
        unknown_owner = await session.get(JobRow, unknown_owner_job_id)
        malformed_owned = await session.get(JobRow, malformed_owned_job_id)
        event_count = await session.scalar(
            select(func.count()).select_from(OutboxEventRow)
        )
    assert unattributed is not None
    assert unattributed.status == "dead"
    assert unattributed.attempt == 0
    assert unattributed.error_code == "COMMAND_OWNER_INVALID"
    assert unattributed.lease_owner is None
    assert unattributed.lease_until is None
    assert unattributed.lease_token is None
    assert unknown_owner is not None
    assert unknown_owner.status == "dead"
    assert unknown_owner.attempt == 0
    assert unknown_owner.error_code == "COMMAND_OWNER_INVALID"
    assert malformed_owned is not None
    assert malformed_owned.status == "failed"
    assert malformed_owned.attempt == 1
    assert malformed_owned.error_code == "COMMAND_PROCESSING_FAILED"
    assert event_count == 0


@pytest.mark.parametrize(
    "gateway",
    [
        InvalidOutputGateway(),
        ForgedScoreGateway(),
        ExceptionGateway(),
        TimeoutGateway(),
    ],
)
@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings:UserWarning")
@pytest.mark.asyncio
async def test_invalid_exception_and_timeout_outputs_fail_without_assistant(
    database_engine: AsyncEngine,
    gateway: FormalAnswerGateway,
) -> None:
    await _bootstrap(database_engine)
    app = create_formal_app(
        settings=_settings(gateway_timeout_seconds=0.01),
        engine=database_engine,
        gateway=gateway,
    )
    runtime = app.state.formal_runtime
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        conversation = await _create_conversation(client)
        path = f"/api/v1/conversations/{conversation['id']}/messages"
        accepted = await client.post(
            path,
            headers={**_auth(), "Idempotency-Key": f"failure-{type(gateway).__name__}"},
            json={"content": "Synthetic failure request"},
        )
        assert accepted.status_code == 202
        dispatcher = runtime.build_dispatcher(worker_id="failure-worker")
        assert await dispatcher.run_once() is True
        command = await client.get(accepted.json()["statusUrl"], headers=_auth())
        messages = await client.get(path, headers=_auth())
        events = await client.get(
            f"/api/v1/conversations/{conversation['id']}/events", headers=_auth()
        )
    assert command.json()["status"] == "failed"
    assert [item["role"] for item in messages.json()["items"]] == ["user"]
    assert "conversation.answer.failed" in events.text
    for forbidden in ("<think>", "postgresql+psycopg", "private/hidden"):
        assert forbidden not in command.text + messages.text + events.text


@pytest.mark.asyncio
async def test_owner_scope_and_event_cursor_do_not_cross_conversations_or_tenants(
    database_engine: AsyncEngine,
) -> None:
    await _bootstrap(database_engine, tenant_key="tenant-a", user_key="user-a")
    await _bootstrap(database_engine, tenant_key="tenant-b", user_key="user-b")
    app_a = create_formal_app(
        settings=_settings(tenant_key="tenant-a", user_key="user-a"),
        engine=database_engine,
    )
    app_b = create_formal_app(
        settings=_settings(tenant_key="tenant-b", user_key="user-b"),
        engine=database_engine,
    )
    async with (
        app_a.router.lifespan_context(app_a),
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_a), base_url="http://a"
        ) as client_a,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://b"
        ) as client_b,
    ):
        first = await _create_conversation(client_a, "A1")
        second = await _create_conversation(client_a, "A2")
        submitted = await client_a.post(
            f"/api/v1/conversations/{first['id']}/messages",
            headers={**_auth(), "Idempotency-Key": "cross-boundary-event"},
            json={"content": "Synthetic"},
        )
        assert submitted.status_code == 202
        events = await client_a.get(
            f"/api/v1/conversations/{first['id']}/events", headers=_auth()
        )
        event_id = next(
            line.removeprefix("id: ")
            for line in events.text.splitlines()
            if line.startswith("id: ")
        )
        cross_event = await client_a.get(
            f"/api/v1/conversations/{second['id']}/events",
            headers={**_auth(), "Last-Event-ID": event_id},
        )
        cross_tenant = await client_b.get(
            f"/api/v1/conversations/{first['id']}", headers=_auth()
        )
    assert cross_event.status_code == 404
    assert cross_tenant.status_code == 404


@pytest.mark.asyncio
async def test_persistence_survives_formal_app_recomposition(
    database_engine: AsyncEngine,
) -> None:
    await _bootstrap(database_engine)
    first_app = create_formal_app(settings=_settings(), engine=database_engine)
    async with first_app.router.lifespan_context(first_app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=first_app), base_url="http://first"
    ) as client:
        conversation = await _create_conversation(client, "Persistent")
        path = f"/api/v1/conversations/{conversation['id']}/messages"
        accepted = await client.post(
            path,
            headers={**_auth(), "Idempotency-Key": "restart-command-001"},
            json={"content": "Survive recomposition"},
        )
        dispatcher = first_app.state.formal_runtime.build_dispatcher(
            worker_id="restart-worker"
        )
        assert await dispatcher.run_once() is True

    second_app = create_formal_app(settings=_settings(), engine=database_engine)
    async with second_app.router.lifespan_context(second_app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=second_app), base_url="http://second"
    ) as client:
        fetched = await client.get(
            f"/api/v1/conversations/{conversation['id']}", headers=_auth()
        )
        messages = await client.get(path, headers=_auth())
        replay = await client.post(
            path,
            headers={**_auth(), "Idempotency-Key": "restart-command-001"},
            json={"content": "Survive recomposition"},
        )
    assert fetched.status_code == 200
    assert len(messages.json()["items"]) == 2
    assert replay.json()["idempotentReplay"] is True
    assert replay.json()["commandId"] == accepted.json()["commandId"]


@pytest.mark.asyncio
async def test_message_api_returns_latest_window_and_pages_older_history_without_gaps(
    formal_client: tuple[httpx.AsyncClient, FormalRuntime],
) -> None:
    client, runtime = formal_client
    conversation = await _create_conversation(client, "Long formal history")
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    dispatcher = runtime.build_dispatcher(worker_id="long-history-worker")

    for index in range(51):
        submitted = await client.post(
            path,
            headers={
                **_auth(),
                "Idempotency-Key": f"long-history-command-{index + 1:03d}",
            },
            json={"content": f"Persistent round {index + 1:03d}"},
        )
        assert submitted.status_code == 202
        assert await dispatcher.run_once() is True

    latest = await client.get(f"{path}?limit=100", headers=_auth())
    assert latest.status_code == 200
    latest_payload = latest.json()
    assert len(latest_payload["items"]) == 100
    assert latest_payload["hasMore"] is True
    assert latest_payload["nextCursor"]
    latest_text = json.dumps(latest_payload["items"], ensure_ascii=False)
    assert "Persistent round 051" in latest_text
    assert "Persistent round 001" not in latest_text

    older = await client.get(
        path,
        headers=_auth(),
        params={"limit": 100, "cursor": latest_payload["nextCursor"]},
    )
    assert older.status_code == 200
    older_payload = older.json()
    assert len(older_payload["items"]) == 2
    assert older_payload["hasMore"] is False
    assert older_payload["nextCursor"] is None
    assert "Persistent round 001" in json.dumps(
        older_payload["items"], ensure_ascii=False
    )

    combined = older_payload["items"] + latest_payload["items"]
    combined_ids = [item["id"] for item in combined]
    assert len(combined_ids) == 102
    assert len(set(combined_ids)) == 102
    assert [
        (item["createdAt"], item["id"]) for item in combined
    ] == sorted((item["createdAt"], item["id"]) for item in combined)

    refreshed = await client.get(f"{path}?limit=100", headers=_auth())
    assert refreshed.status_code == 200
    assert [item["id"] for item in refreshed.json()["items"]] == [
        item["id"] for item in latest_payload["items"]
    ]

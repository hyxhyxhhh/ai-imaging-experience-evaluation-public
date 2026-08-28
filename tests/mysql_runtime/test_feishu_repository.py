# ruff: noqa: E501
import asyncio
import hashlib
import json
import os
from copy import deepcopy
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from apps.api.formal_config import FormalApiSettings
from apps.api.formal_runtime import FormalRuntime
from contracts.domain_v1.conversation import ProviderTraceV1
from contracts.feishu import (
    FeishuIngressDecision,
    FeishuIngressStatus,
    FeishuPrincipalSource,
)
from contracts.orchestration import AssistantPayload, AssistantPayloadStatus, QueryIntent, UiView
from imaging_domain.feishu_outbound import (
    FeishuCardDispatcher,
    FeishuCardProjector,
    build_initial_feishu_card_projection,
)
from imaging_domain.feishu_outbound_persistence import FeishuOutboundUnitOfWork
from imaging_domain.feishu_persistence import FeishuIngressDraft
from imaging_domain.feishu_service import FeishuInboundService
from imaging_domain.feishu_worker import FeishuOutboundWorker
from imaging_domain.formal_persistence import PrincipalScopeRecord, TrustedPrincipalRecord
from imaging_domain.formal_service import (
    FormalGatewayRequestContext,
    LocalAssistantOutput,
    submit_formal_message_in_uow,
)
from mysql_runtime.feishu_repository import (
    MySQLRuntimeFeishuDeliveryRepository,
    MySQLRuntimeFeishuIngressRepository,
    MySQLRuntimeFeishuOutboundRepository,
    MySQLRuntimePublicEventRepository,
)
from mysql_runtime.feishu_unit_of_work import create_mysql_runtime_feishu_outbound_uow_factory
from mysql_runtime.repositories import MySQLRuntimeJobRepository
from mysql_runtime.session import create_mysql_runtime_engine
from mysql_runtime.unit_of_work import create_mysql_runtime_formal_uow_factory
from provider_adapters.feishu_delivery_fake import FakeFeishuCardClient
from provider_adapters.feishu_fake import FakeFeishuSdkEventAdapter
from tests.contracts.test_feishu_contracts import feishu_event_payload


class _ControlledDifyGateway:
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


async def _graph(connection, *, isolate_deliveries: bool = True):
    tenant, user, role, scope, conversation, app, ingress, job, delivery = (
        uuid4() for _ in range(9)
    )
    # Delivery workers intentionally claim globally, like PostgreSQL. Retire
    # previous test graphs so the concurrent-claim assertions exercise this
    # graph rather than an earlier eligible delivery.
    projection = build_initial_feishu_card_projection(
        trace_id=f"trace-{ingress}", request_id=str(job)
    ).model_dump_json(by_alias=True)
    if isolate_deliveries:
        await connection.execute(text("SET @imaging_ai_feishu_write=1"))
        await connection.execute(
            text(
                "UPDATE imaging_ai_feishu_deliveries SET status='terminal',lease_owner=NULL,"
                "lease_until=NULL,lease_token=NULL,terminal_code='TEST_ISOLATION',"
                "terminal_at=UTC_TIMESTAMP(6) WHERE status<>'terminal'"
            )
        )
        await connection.execute(text("SET @imaging_ai_feishu_write=0"))
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_tenants(id,tenant_key,name) VALUES(UUID_TO_BIN(:id,1),:key,'Feishu test')"
        ),
        {"id": str(tenant), "key": f"feishu-{tenant.hex}"},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_users(id,tenant_id,user_key,display_name) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:key,'Feishu user')"
        ),
        {"id": str(user), "tenant": str(tenant), "key": f"user-{user.hex}"},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_roles(id,tenant_id,code,name) "
            "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'feishu_runtime','Feishu runtime')"
        ),
        {"id": str(role), "tenant": str(tenant)},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_scopes(id,tenant_id,name,classification_clearance,project_ids_json,scenario_ids_json,source_ids_json,document_ids_json,valid_from) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'scope','S1',JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),UTC_TIMESTAMP(6))"
        ),
        {"id": str(scope), "tenant": str(tenant)},
    )
    role_values = {
        "id": str(uuid4()),
        "tenant": str(tenant),
        "user": str(user),
        "role": str(role),
        "scope": str(scope),
    }
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_user_role_guards(tenant_id,user_id,role_id,permission_scope_id) "
            "VALUES(UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:user,1),UUID_TO_BIN(:role,1),UUID_TO_BIN(:scope,1))"
        ),
        role_values,
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_user_roles("
            "id,tenant_id,user_id,role_id,permission_scope_id,valid_from,status) VALUES("
            "UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:user,1),"
            "UUID_TO_BIN(:role,1),UUID_TO_BIN(:scope,1),UTC_TIMESTAMP(6),'active')"
        ),
        role_values,
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_conversations(id,tenant_id,owner_user_id,title,permission_scope_id,source_channel,classification,status) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:user,1),'Feishu',UUID_TO_BIN(:scope,1),'feishu','S1','active')"
        ),
        {"id": str(conversation), "tenant": str(tenant), "user": str(user), "scope": str(scope)},
    )
    payload = json.dumps(
        {
            "schemaVersion": "message-command.v1",
            "conversationId": str(conversation),
            "ownerUserId": str(user),
            "userMessageId": str(uuid4()),
            "assistantMessageId": str(uuid4()),
            "requestHash": "a" * 64,
            "pageContext": None,
        }
    )
    await MySQLRuntimeJobRepository().enqueue_message_command(
        connection,
        job_id=job,
        tenant_id=tenant,
        payload=payload,
        idempotency_key=f"feishu-{job}",
        request_fingerprint=hashlib.sha256(str(job).encode()).hexdigest(),
    )
    await connection.execute(text("SET @imaging_ai_feishu_write=1"))
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_feishu_app_bindings(id,tenant_id,app_id,tenant_key,bot_open_id,audience_mode,status) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:app,:key,'bot','mapped_only','active')"
        ),
        {"id": str(uuid4()), "tenant": str(tenant), "app": str(app), "key": f"feishu-{tenant.hex}"},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_feishu_ingress(id,event_id,message_id,tenant_id,app_id,tenant_key,event_fingerprint,message_fingerprint,status,decision_code,trace_id,conversation_id,command_id,principal_source,audit_json,received_at,processed_at) VALUES(UUID_TO_BIN(:id,1),:event,:message,UUID_TO_BIN(:tenant,1),:app,:key,:hash,:hash,'command_submitted','accepted',:trace,UUID_TO_BIN(:conversation,1),UUID_TO_BIN(:job,1),'explicit_identity',JSON_OBJECT('principalSource','explicit_identity'),UTC_TIMESTAMP(6),UTC_TIMESTAMP(6))"
        ),
        {
            "id": str(ingress),
            "event": f"event-{ingress}",
            "message": f"message-{ingress}",
            "tenant": str(tenant),
            "app": str(app),
            "key": f"feishu-{tenant.hex}",
            "hash": "b" * 64,
            "trace": f"trace-{ingress}",
            "conversation": str(conversation),
            "job": str(job),
        },
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_feishu_deliveries(id,tenant_id,ingress_id,command_id,conversation_id,app_id,source_message_id,trace_id,request_id,reply_idempotency_key,card_idempotency_key,projection_json,max_attempts,next_attempt_at) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:ingress,1),UUID_TO_BIN(:job,1),UUID_TO_BIN(:conversation,1),:app,'source',:trace,:request,UUID_TO_BIN(:reply,1),UUID_TO_BIN(:card,1),CAST(:projection AS JSON),3,UTC_TIMESTAMP(6))"
        ),
        {
            "id": str(delivery),
            "tenant": str(tenant),
            "ingress": str(ingress),
            "job": str(job),
            "conversation": str(conversation),
            "app": str(app),
            "trace": f"trace-{ingress}",
            "request": str(job),
            "reply": str(uuid4()),
            "card": str(uuid4()),
            "projection": projection,
        },
    )
    await connection.execute(text("SET @imaging_ai_feishu_write=0"))
    return tenant, user, scope, conversation, app, ingress, job, delivery


@pytest.mark.asyncio
async def test_feishu_delivery_projection_cursor_lifecycle():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            tenant, _user, _scope, conversation, _app, _ingress, _job, delivery = await _graph(
                connection
            )
            first, second = uuid4(), uuid4()
            await connection.execute(text("SET @imaging_ai_outbox_write=1"))
            for event, kind, created in (
                (first, "conversation.analysis.started", "UTC_TIMESTAMP(6)-INTERVAL 1 SECOND"),
                (second, "conversation.answer.composing", "UTC_TIMESTAMP(6)"),
            ):
                await connection.execute(
                    text(
                        "INSERT INTO imaging_ai_outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload_json,created_at,attempts) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'Conversation',UUID_TO_BIN(:conversation,1),:kind,JSON_OBJECT('event',:kind),"
                        + created
                        + ",0)"
                    ),
                    {
                        "id": str(event),
                        "tenant": str(tenant),
                        "conversation": str(conversation),
                        "kind": kind,
                    },
                )
            await connection.execute(text("SET @imaging_ai_outbox_write=0"))
        async with runtime.begin() as connection:
            replay = MySQLRuntimePublicEventRepository(connection)
            events = await replay.list_for_conversation(
                tenant_id=tenant, conversation_id=conversation, last_event_id=None, limit=10
            )
            assert tuple(event.id for event in events) == (first, second)
            delivery_repo = MySQLRuntimeFeishuDeliveryRepository(connection)
            assert await delivery_repo.apply_projection(
                delivery_id=delivery,
                public_event_id=first,
                stage="understanding",
                projection={"stage": "understanding"},
            )
            assert await delivery_repo.apply_projection(
                delivery_id=delivery,
                public_event_id=first,
                stage="understanding",
                projection={"stage": "understanding"},
            )
            claim = await delivery_repo.claim_next(worker_id="worker-a", lease_seconds=30)
            assert claim is not None and claim[0] == delivery
            assert await delivery_repo.heartbeat(
                delivery_id=delivery,
                worker_id="worker-a",
                lease_token=claim[1],
                attempt=claim[2],
                lease_seconds=30,
            )
            assert await delivery_repo.fail(
                delivery_id=delivery,
                worker_id="worker-a",
                lease_token=claim[1],
                attempt=claim[2],
                failure_code="TEMPORARY",
                retry_at=datetime.now(UTC),
            )
            retry_claim = await delivery_repo.claim_next(worker_id="worker-b", lease_seconds=30)
            assert retry_claim is not None and retry_claim[0] == delivery
            assert not await delivery_repo.finish(
                delivery_id=delivery,
                worker_id="worker-a",
                lease_token=claim[1],
                attempt=claim[2],
                succeeded=True,
            )
            assert await delivery_repo.finish(
                delivery_id=delivery,
                worker_id="worker-b",
                lease_token=retry_claim[1],
                attempt=retry_claim[2],
                succeeded=True,
                reply_message_id="reply-message",
                card_message_id="card-message",
            )
            initial_delivery = (
                (
                    await connection.execute(
                        text(
                            "SELECT status,initial_reply_message_id,card_message_id,"
                            "initial_delivery_started_at,initial_sent_at "
                            "FROM imaging_ai_feishu_deliveries WHERE id=UUID_TO_BIN(:delivery,1)"
                        ),
                        {"delivery": str(delivery)},
                    )
                )
                .mappings()
                .one()
            )
            assert initial_delivery["status"] == "delivered"
            assert initial_delivery["initial_reply_message_id"] == "reply-message"
            assert initial_delivery["card_message_id"] == "card-message"
            assert initial_delivery["initial_delivery_started_at"] is not None
            assert initial_delivery["initial_sent_at"] is not None
            # A newer public projection after an already delivered card must
            # re-enable the delivery projection atomically.  This is the
            # application-side replacement for the former trigger-maintained
            # claim projection.
            assert await delivery_repo.apply_projection(
                delivery_id=delivery,
                public_event_id=second,
                stage="composing",
                projection={"stage": "composing"},
            )
            projection_claim = await delivery_repo.claim_next(
                worker_id="worker-c", lease_seconds=30
            )
            assert projection_claim is not None and projection_claim[0] == delivery
            assert await delivery_repo.finish(
                delivery_id=delivery,
                worker_id="worker-c",
                lease_token=projection_claim[1],
                attempt=projection_claim[2],
                succeeded=True,
                card_message_id="card-message",
            )
            attempts = await delivery_repo.list_attempts(delivery_id=delivery)
            assert len(attempts) == 3
            assert [row["outcome"] for row in attempts] == [
                "retry_scheduled",
                "succeeded",
                "succeeded",
            ]
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_formal_outbound_adapter_returns_typed_delivery_and_attempt_facts():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            _tenant, _user, _scope, _conversation, _app, ingress, _job, delivery = await _graph(
                connection
            )
        async with runtime.begin() as connection:
            repository = MySQLRuntimeFeishuOutboundRepository(connection)
            ensured = await repository.ensure_delivery(
                ingress_id=ingress, now=datetime.now(UTC), max_attempts=3
            )
            assert ensured is not None and ensured.id == delivery
            records = await repository.list_deliveries(ingress_id=ingress)
            assert len(records) == 1 and records[0].id == delivery
            claim = await repository.claim_next(
                worker_id="typed-worker", now=datetime.now(UTC), lease_seconds=30
            )
            assert claim is not None and claim.delivery.id == delivery
            terminal = await repository.mark_failure(
                claim=claim,
                failure_code="TEST_TERMINAL",
                retry_at=None,
                now=datetime.now(UTC),
            )
            assert terminal.status.value == "terminal"
            attempts = await repository.list_attempts(delivery_id=delivery)
            assert attempts[-1].outcome == "terminal"
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_authorized_snapshot_normalizes_mysql_datetime_to_utc():
    """MySQL DATETIME facts must satisfy the formal UTC-aware message contract."""

    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            tenant, _user, scope, conversation, _app, _ingress, job, delivery = await _graph(
                connection
            )
            assistant_message = uuid4()
            content = json.dumps(
                {
                    "kind": "assistant_answer",
                    "markdown": "公开结果。",
                    "citationIds": [],
                    "scoreResultIds": [],
                    "runStatusResultIds": [],
                    "limitations": [],
                    "citations": [],
                }
            )
            await connection.execute(text("SET @imaging_ai_message_write=1"))
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_conversation_messages("
                    "id,tenant_id,conversation_id,role,message_type,content_json,status,"
                    "classification,permission_scope_id,correlation_id,created_at) VALUES("
                    "UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:conversation,1),"
                    "'assistant','assistant_answer',CAST(:content AS JSON),'accepted','S1',"
                    "UUID_TO_BIN(:scope,1),:correlation,UTC_TIMESTAMP(6))"
                ),
                {
                    "id": str(assistant_message),
                    "tenant": str(tenant),
                    "conversation": str(conversation),
                    "content": content,
                    "scope": str(scope),
                    "correlation": str(job),
                },
            )
            await connection.execute(text("SET @imaging_ai_message_write=0"))
        async with runtime.begin() as connection:
            delivery_record = await MySQLRuntimeFeishuOutboundRepository(connection)._get(delivery)
            snapshot = await MySQLRuntimeFeishuOutboundRepository(
                connection
            ).load_authorized_snapshot(
                delivery=delivery_record, assistant_message_id=assistant_message
            )
            assert snapshot is not None
            assert snapshot.markdown == "公开结果。"
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_delivery_claim_uses_two_connections_and_skip_locked():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            first = await _graph(connection)
            second = await _graph(connection, isolate_deliveries=False)
        expected = {first[-1], second[-1]}
        async with (
            runtime.connect() as worker_a,
            runtime.connect() as worker_b,
            runtime.connect() as worker_c,
        ):
            transaction_a = await worker_a.begin()
            transaction_b = await worker_b.begin()
            try:
                claimed_a = await MySQLRuntimeFeishuOutboundRepository(worker_a).claim_next(
                    worker_id="worker-a", now=datetime.now(UTC), lease_seconds=30
                )
                assert claimed_a is not None
                claimed_b = await MySQLRuntimeFeishuOutboundRepository(worker_b).claim_next(
                    worker_id="worker-b", now=datetime.now(UTC), lease_seconds=30
                )
                assert claimed_b is not None
                assert {claimed_a.delivery.id, claimed_b.delivery.id} == expected
                claimed_c = await MySQLRuntimeFeishuOutboundRepository(worker_c).claim_next(
                    worker_id="worker-c", now=datetime.now(UTC), lease_seconds=30
                )
                assert claimed_c is None
            finally:
                await transaction_b.rollback()
                await transaction_a.rollback()
        async with runtime.begin() as connection:
            reclaimed = await MySQLRuntimeFeishuOutboundRepository(connection).claim_next(
                worker_id="worker-after-rollback", now=datetime.now(UTC), lease_seconds=30
            )
            assert reclaimed is not None and reclaimed.delivery.id in expected
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_delivery_expiry_takeover_fences_old_worker_with_database_utc():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            *_parents, delivery = await _graph(connection)
        async with runtime.begin() as connection:
            repository = MySQLRuntimeFeishuDeliveryRepository(connection)
            first = await repository.claim_next(worker_id="expired-worker", lease_seconds=1)
            assert first is not None and first[0] == delivery
        await asyncio.sleep(1.1)
        async with runtime.begin() as connection:
            repository = MySQLRuntimeFeishuDeliveryRepository(connection)
            second = await repository.claim_next(worker_id="takeover-worker", lease_seconds=30)
            assert second is not None and second[0] == delivery
            assert not await repository.finish(
                delivery_id=delivery,
                worker_id="expired-worker",
                lease_token=first[1],
                attempt=first[2],
                succeeded=True,
            )
            assert await repository.finish(
                delivery_id=delivery,
                worker_id="takeover-worker",
                lease_token=second[1],
                attempt=second[2],
                succeeded=True,
                reply_message_id="reply-after-takeover",
                card_message_id="card-after-takeover",
            )
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_terminal_manual_replay_only_accepts_retry_exhausted():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            *_parents, delivery = await _graph(connection)
            await connection.execute(text("SET @imaging_ai_feishu_write=1"))
            await connection.execute(
                text(
                    "UPDATE imaging_ai_feishu_deliveries SET status='terminal',"
                    "terminal_code='RETRY_EXHAUSTED',terminal_at=UTC_TIMESTAMP(6) "
                    "WHERE id=UUID_TO_BIN(:id,1)"
                ),
                {"id": str(delivery)},
            )
            await connection.execute(text("SET @imaging_ai_feishu_write=0"))
        async with runtime.begin() as connection:
            repository = MySQLRuntimeFeishuOutboundRepository(connection)
            replayed = await repository.replay_terminal(delivery_id=delivery, now=datetime.now(UTC))
            assert replayed is not None and replayed.status.value == "retryable"
            assert replayed.manual_replay_at is not None
            assert (
                await repository.replay_terminal(delivery_id=delivery, now=datetime.now(UTC))
                is None
            )
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_outbound_unit_of_work_rolls_back_cursor_mutation_without_commit():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            tenant, _user, _scope, conversation, _app, _ingress, _job, delivery = await _graph(
                connection
            )
            event = uuid4()
            await connection.execute(text("SET @imaging_ai_outbox_write=1"))
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_outbox_events(id,tenant_id,aggregate_type,aggregate_id,"
                    "event_type,payload_json,created_at,attempts) VALUES(UUID_TO_BIN(:id,1),"
                    "UUID_TO_BIN(:tenant,1),'Conversation',UUID_TO_BIN(:conversation,1),"
                    "'conversation.analysis.started',JSON_OBJECT(),UTC_TIMESTAMP(6),0)"
                ),
                {"id": str(event), "tenant": str(tenant), "conversation": str(conversation)},
            )
            await connection.execute(text("SET @imaging_ai_outbox_write=0"))
        factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)
        async with factory() as uow:
            updated = await uow.feishu_outbound.advance_public_event_cursor(
                delivery_id=delivery, public_event_id=event, now=datetime.now(UTC)
            )
            assert updated.last_public_event_id == event
        async with runtime.begin() as connection:
            delivery_row = await MySQLRuntimeFeishuOutboundRepository(connection)._get(delivery)
            assert delivery_row.last_public_event_id is None
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_feishu_ingress_registration_is_runtime_execute_only_and_idempotent():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    draft = FeishuIngressDraft(
        id=uuid4(),
        event_id=f"event-{uuid4()}",
        message_id=f"message-{uuid4()}",
        app_id="unresolved-app",
        tenant_key="unresolved-tenant",
        sender_open_id="open-id",
        sender_type="user",
        chat_id="chat-id",
        chat_type="group",
        schema_version="2.0",
        event_type="im.message.receive_v1",
        message_type="text",
        content_sha256="c" * 64,
        event_fingerprint="d" * 64,
        message_fingerprint="e" * 64,
        trace_id=f"trace-{uuid4()}",
        audit={},
        received_at=datetime.now(UTC),
    )
    try:
        async with runtime.begin() as connection:
            repository = MySQLRuntimeFeishuIngressRepository(connection)
            first = await repository.register_event(draft=draft)
            replay = await repository.register_event(draft=draft)
            assert not first.replay and replay.replay and replay.record.id == draft.id
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_feishu_runtime_binding_principal_conversation_and_ingress_parent_chain():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            tenant, user, scope, conversation, app, _ingress, job, _delivery = await _graph(
                connection
            )
        async with runtime.begin() as connection:
            repository = MySQLRuntimeFeishuIngressRepository(connection)
            app_record = await repository.resolve_app(app_id=str(app))
            assert app_record is not None and app_record.tenant_id == tenant
            await repository.bind_identity(
                binding_id=uuid4(),
                tenant_id=tenant,
                app_id=str(app),
                open_id="bound-open-id",
                user_id=user,
                permission_scope_id=scope,
            )
            resolution = await repository.resolve_principal(app=app_record, open_id="bound-open-id")
            assert resolution.principal is not None and resolution.principal.user_id == user
            created = await repository.ensure_conversation(
                principal=resolution.principal,
                app_id=str(app),
                chat_id="chat",
                chat_type="group",
                conversation_id=uuid4(),
                title="Feishu bound",
                created_at=datetime.now(UTC),
            )
            draft = FeishuIngressDraft(
                id=uuid4(),
                event_id=f"event-{uuid4()}",
                message_id=f"message-{uuid4()}",
                app_id=str(app),
                tenant_key=app_record.tenant_key,
                sender_open_id="bound-open-id",
                sender_type="user",
                chat_id="chat",
                chat_type="group",
                schema_version="2.0",
                event_type="im.message.receive_v1",
                message_type="text",
                content_sha256="c" * 64,
                event_fingerprint="d" * 64,
                message_fingerprint="e" * 64,
                trace_id=f"trace-{uuid4()}",
                audit={},
                received_at=datetime.now(UTC),
            )
            registered = await repository.register_event(draft=draft)
            marked = await repository.mark_decision(
                ingress_id=registered.record.id,
                tenant_id=tenant,
                status=FeishuIngressStatus.COMMAND_SUBMITTED,
                decision=FeishuIngressDecision.ACCEPTED,
                processed_at=datetime.now(UTC),
                conversation_id=conversation,
                command_id=job,
                principal_source=FeishuPrincipalSource.EXPLICIT_IDENTITY,
            )
            assert marked.status is FeishuIngressStatus.COMMAND_SUBMITTED
            assert marked.conversation_id == conversation and marked.command_id == job
            assert created
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_core_uow_rolls_back_formal_command_message_and_outbox_together():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    try:
        async with migration.begin() as connection:
            tenant, user, scope, conversation, _app, _ingress, _job, _delivery = await _graph(
                connection
            )
            baseline = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_conversation_messages WHERE tenant_id=UUID_TO_BIN(:tenant,1)"
                ),
                {"tenant": str(tenant)},
            )
            baseline_jobs = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_jobs WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                    "AND job_type='conversation.message.generate.v1'"
                ),
                {"tenant": str(tenant)},
            )
            baseline_events = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_outbox_events WHERE tenant_id=UUID_TO_BIN(:tenant,1)"
                ),
                {"tenant": str(tenant)},
            )
        factory = create_mysql_runtime_formal_uow_factory(migration)
        principal = TrustedPrincipalRecord(
            tenant_id=tenant,
            user_id=user,
            display_name="Feishu user",
            roles=(),
            scopes=(PrincipalScopeRecord(scope, "scope", "S1"),),
        )
        with pytest.raises(RuntimeError, match="callback timeout"):
            async with factory() as uow:
                await submit_formal_message_in_uow(
                    uow,
                    principal=principal,
                    conversation_id=conversation,
                    content="atomic callback",
                    page_context=None,
                    idempotency_key=f"atomic-{uuid4()}",
                )
                raise RuntimeError("callback timeout")
        async with migration.connect() as connection:
            messages = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_conversation_messages WHERE tenant_id=UUID_TO_BIN(:tenant,1)"
                ),
                {"tenant": str(tenant)},
            )
            jobs = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_jobs WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND job_type='conversation.message.generate.v1'"
                ),
                {"tenant": str(tenant)},
            )
            events = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_outbox_events WHERE tenant_id=UUID_TO_BIN(:tenant,1)"
                ),
                {"tenant": str(tenant)},
            )
        assert messages == baseline
        assert jobs == baseline_jobs
        assert events == baseline_events
    finally:
        await migration.dispose()


@pytest.mark.asyncio
async def test_runtime_callback_uses_one_formal_mysql_transaction():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            tenant, user, scope, _conversation, app, _ingress, _job, _delivery = await _graph(
                connection
            )
            repository = MySQLRuntimeFeishuIngressRepository(connection)
            await repository.bind_identity(
                binding_id=uuid4(),
                tenant_id=tenant,
                app_id=str(app),
                open_id="runtime-callback-user",
                user_id=user,
                permission_scope_id=scope,
            )
        payload = deepcopy(feishu_event_payload())
        header = payload["header"]
        event = payload["event"]
        assert isinstance(header, dict) and isinstance(event, dict)
        sender = event["sender"]
        message = event["message"]
        assert isinstance(sender, dict) and isinstance(message, dict)
        sender_id = sender["sender_id"]
        assert isinstance(sender_id, dict)
        header.update(
            {"event_id": f"evt-{uuid4()}", "app_id": str(app), "tenant_key": f"feishu-{tenant.hex}"}
        )
        sender.update({"tenant_key": f"feishu-{tenant.hex}"})
        sender_id["open_id"] = "runtime-callback-user"
        message.update({"message_id": f"msg-{uuid4()}", "chat_id": "runtime-direct"})
        service = FeishuInboundService(create_mysql_runtime_formal_uow_factory(runtime))
        ack = await FakeFeishuSdkEventAdapter(service).handle(payload)
        assert ack.status == "accepted"
        async with migration.connect() as connection:
            counts = []
            for table in (
                "imaging_ai_feishu_ingress",
                "imaging_ai_conversations",
                "imaging_ai_conversation_messages",
                "imaging_ai_jobs",
                "imaging_ai_outbox_events",
            ):
                counts.append(
                    int(await connection.scalar(text(f"SELECT COUNT(*) FROM {table}")) or 0)
                )
        assert all(count >= 1 for count in counts)
        replay = await FakeFeishuSdkEventAdapter(service).handle(payload)
        assert replay.status == "replayed"
        async with migration.connect() as connection:
            replay_counts = [
                int(await connection.scalar(text(f"SELECT COUNT(*) FROM {table}")) or 0)
                for table in (
                    "imaging_ai_feishu_ingress",
                    "imaging_ai_conversations",
                    "imaging_ai_conversation_messages",
                    "imaging_ai_jobs",
                    "imaging_ai_outbox_events",
                )
            ]
        assert replay_counts == counts
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_runtime_callback_timeout_rolls_back_every_formal_fact():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])

    async def _timeout() -> None:
        await asyncio.sleep(3.2)

    try:
        async with migration.begin() as connection:
            tenant, user, scope, _conversation, app, _ingress, _job, _delivery = await _graph(
                connection
            )
            await MySQLRuntimeFeishuIngressRepository(connection).bind_identity(
                binding_id=uuid4(),
                tenant_id=tenant,
                app_id=str(app),
                open_id="runtime-timeout-user",
                user_id=user,
                permission_scope_id=scope,
            )
            baseline = {
                table: int(await connection.scalar(text(f"SELECT COUNT(*) FROM {table}")) or 0)
                for table in (
                    "imaging_ai_feishu_ingress",
                    "imaging_ai_conversations",
                    "imaging_ai_conversation_messages",
                    "imaging_ai_jobs",
                    "imaging_ai_outbox_events",
                )
            }
        payload = deepcopy(feishu_event_payload())
        header, event = payload["header"], payload["event"]
        assert isinstance(header, dict) and isinstance(event, dict)
        sender, message = event["sender"], event["message"]
        assert isinstance(sender, dict) and isinstance(message, dict)
        sender_id = sender["sender_id"]
        assert isinstance(sender_id, dict)
        header.update(
            {"event_id": f"evt-{uuid4()}", "app_id": str(app), "tenant_key": f"feishu-{tenant.hex}"}
        )
        sender["tenant_key"] = f"feishu-{tenant.hex}"
        sender_id["open_id"] = "runtime-timeout-user"
        message.update({"message_id": f"msg-{uuid4()}", "chat_id": "runtime-direct"})
        service = FeishuInboundService(
            create_mysql_runtime_formal_uow_factory(runtime),
            after_command_submission=_timeout,
        )
        timed_out = await FakeFeishuSdkEventAdapter(service).handle(payload)
        assert timed_out.status == "retry"
        assert timed_out.decision is FeishuIngressDecision.CALLBACK_BUDGET_EXCEEDED
        async with migration.connect() as connection:
            actual = {
                table: int(await connection.scalar(text(f"SELECT COUNT(*) FROM {table}")) or 0)
                for table in baseline
            }
        assert actual == baseline
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_runtime_callback_projects_and_dispatches_with_formal_mysql_uows():
    """The real inbound and outbound services share only formal runtime objects."""

    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            tenant, user, scope, _conversation, app, _ingress, _job, _delivery = await _graph(
                connection
            )
            await MySQLRuntimeFeishuIngressRepository(connection).bind_identity(
                binding_id=uuid4(),
                tenant_id=tenant,
                app_id=str(app),
                open_id="runtime-outbound-user",
                user_id=user,
                permission_scope_id=scope,
            )
        event_id = f"evt-{uuid4()}"
        payload = deepcopy(feishu_event_payload())
        header, event = payload["header"], payload["event"]
        assert isinstance(header, dict) and isinstance(event, dict)
        sender, message = event["sender"], event["message"]
        assert isinstance(sender, dict) and isinstance(message, dict)
        sender_id = sender["sender_id"]
        assert isinstance(sender_id, dict)
        header.update(
            {"event_id": event_id, "app_id": str(app), "tenant_key": f"feishu-{tenant.hex}"}
        )
        sender["tenant_key"] = f"feishu-{tenant.hex}"
        sender_id["open_id"] = "runtime-outbound-user"
        message.update({"message_id": f"msg-{uuid4()}", "chat_id": "runtime-outbound"})
        inbound = FeishuInboundService(create_mysql_runtime_formal_uow_factory(runtime))
        assert (await FakeFeishuSdkEventAdapter(inbound).handle(payload)).status == "accepted"
        async with runtime.connect() as connection:
            ingress_id = await connection.scalar(
                text(
                    "SELECT BIN_TO_UUID(id,1) FROM imaging_ai_feishu_ingress "
                    "WHERE event_id=:event_id"
                ),
                {"event_id": event_id},
            )
        assert isinstance(ingress_id, str)
        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)
        delivery = await FeishuCardProjector(outbound_factory).project_ingress(
            ingress_id=UUID(ingress_id)
        )
        assert delivery is not None and delivery.status.value == "pending"
        client = FakeFeishuCardClient()
        delivered = await FeishuCardDispatcher(
            outbound_factory, client, enabled=True
        ).dispatch_once()
        assert delivered is not None and delivered.status.value == "delivered"
        assert len(client.calls) == 1
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_formal_runtime_mysql_controlled_feishu_to_dify_to_delivery_chain():
    """Prove the durable inbound → Dify → outbox → card chain uses MySQL only."""

    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime_engine = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            tenant, user, _scope, _conversation, app, _ingress, job, _delivery = await _graph(
                connection
            )
            # _graph also supplies a legacy queued delivery fixture.  It must
            # not be claimed ahead of the callback's formal command.
            await connection.execute(
                text(
                    "UPDATE imaging_ai_jobs SET status='succeeded',claim_enabled=0 "
                    "WHERE id=UUID_TO_BIN(:job,1)"
                ),
                {"job": str(job)},
            )
            await MySQLRuntimeFeishuIngressRepository(connection).bind_identity(
                binding_id=uuid4(),
                tenant_id=tenant,
                app_id=str(app),
                open_id="formal-runtime-chain-user",
                user_id=user,
                permission_scope_id=_scope,
            )
        payload = deepcopy(feishu_event_payload())
        header, event = payload["header"], payload["event"]
        assert isinstance(header, dict) and isinstance(event, dict)
        sender, message = event["sender"], event["message"]
        assert isinstance(sender, dict) and isinstance(message, dict)
        sender_id = sender["sender_id"]
        assert isinstance(sender_id, dict)
        event_id = f"formal-runtime-chain-event-{uuid4()}"
        header.update(
            {"event_id": event_id, "app_id": str(app), "tenant_key": f"feishu-{tenant.hex}"}
        )
        sender["tenant_key"] = f"feishu-{tenant.hex}"
        sender_id["open_id"] = "formal-runtime-chain-user"
        message.update(
            {
                "message_id": f"formal-runtime-chain-message-{uuid4()}",
                "chat_id": "formal-runtime-chain",
            }
        )

        inbound = FeishuInboundService(create_mysql_runtime_formal_uow_factory(runtime_engine))
        assert (await FakeFeishuSdkEventAdapter(inbound).handle(payload)).status == "accepted"
        runtime = FormalRuntime(
            settings=FormalApiSettings(
                profile="local_mvp_mysql",
                bind_host="127.0.0.1",
                auth_token="x" * 32,
                mysql_runtime_url=os.environ["MYSQL_RUNTIME_RUNTIME_URL"],
                tenant_key=f"feishu-{tenant.hex}",
                user_key=f"user-{user.hex}",
                dispatcher_enabled=False,
            ),
            engine=runtime_engine,
            gateway=_ControlledDifyGateway(),
        )
        await runtime.start()
        assert await runtime.build_dispatcher(worker_id="formal-runtime-chain-worker").run_once()
        async with runtime_engine.connect() as connection:
            ingress_id = await connection.scalar(
                text(
                    "SELECT BIN_TO_UUID(id,1) FROM imaging_ai_feishu_ingress WHERE event_id=:event"
                ),
                {"event": event_id},
            )
            command_id = await connection.scalar(
                text(
                    "SELECT BIN_TO_UUID(command_id,1) FROM imaging_ai_feishu_ingress WHERE event_id=:event"
                ),
                {"event": event_id},
            )
            assert isinstance(ingress_id, str) and isinstance(command_id, str)
            assert (
                await connection.scalar(
                    text(
                        "SELECT COUNT(*) FROM imaging_ai_dify_orchestration_turns "
                        "WHERE id=UUID_TO_BIN(:job,1) AND status='completed'"
                    ),
                    {"job": command_id},
                )
                == 1
            )
        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime_engine)
        delivery = await FeishuCardProjector(outbound_factory).project_ingress(
            ingress_id=UUID(ingress_id)
        )
        assert delivery is not None and delivery.stage.value == "final"
        client = FakeFeishuCardClient()
        delivered = await FeishuCardDispatcher(
            outbound_factory, client, enabled=True
        ).dispatch_once()
        assert delivered is not None and delivered.status.value == "delivered"
        assert len(client.calls) == 1
        await runtime.stop()
    finally:
        await migration.dispose()
        await runtime_engine.dispose()


async def _projectable_graph(
    connection,
    *,
    received_at: str,
    isolate_deliveries: bool,
    answer_completed: bool = False,
):
    graph = await _graph(connection, isolate_deliveries=isolate_deliveries)
    tenant, _user, _scope, conversation, _app, ingress, job, delivery = graph
    await connection.execute(
        text("DELETE FROM imaging_ai_feishu_deliveries WHERE id=UUID_TO_BIN(:id,1)"),
        {"id": str(delivery)},
    )
    await connection.execute(
        text(
            "UPDATE imaging_ai_feishu_ingress SET received_at=:received WHERE id=UUID_TO_BIN(:id,1)"
        ),
        {"id": str(ingress), "received": received_at},
    )
    if answer_completed:
        payload = json.dumps(
            {
                "correlationId": str(job),
                "status": "succeeded",
                "resourceRefs": [],
            },
            separators=(",", ":"),
        )
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_outbox_events("
                "id,tenant_id,aggregate_type,aggregate_id,event_type,payload_json,created_at,attempts) "
                "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'Conversation',"
                "UUID_TO_BIN(:conversation,1),'conversation.answer.completed',"
                "CAST(:payload AS JSON),UTC_TIMESTAMP(6),0)"
            ),
            {
                "id": str(uuid4()),
                "tenant": str(tenant),
                "conversation": str(conversation),
                "payload": payload,
            },
        )
    return graph


async def _isolate_projectable_ingress(connection) -> None:
    await connection.execute(
        text(
            "UPDATE imaging_ai_feishu_ingress "
            "SET status='rejected',decision_code='TEST_ISOLATION' "
            "WHERE status='command_submitted' AND decision_code='accepted'"
        )
    )


@pytest.mark.asyncio
async def test_mysql_outbound_existing_delivery_ignores_other_request_events() -> None:
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            tenant, _user, _scope, conversation, _app, ingress, job, _delivery = await _graph(
                connection
            )
            await connection.execute(text("SET @imaging_ai_outbox_write=1"))
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_outbox_events("
                    "id,tenant_id,aggregate_type,aggregate_id,event_type,payload_json,created_at,attempts) "
                    "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'Conversation',"
                    "UUID_TO_BIN(:conversation,1),'conversation.answer.completed',"
                    "JSON_OBJECT('correlationId',:correlation,'status','succeeded',"
                    "'resourceRefs',JSON_ARRAY()),UTC_TIMESTAMP(6),0)"
                ),
                {
                    "id": str(uuid4()),
                    "tenant": str(tenant),
                    "conversation": str(conversation),
                    "correlation": str(uuid4()),
                },
            )
            await connection.execute(text("SET @imaging_ai_outbox_write=0"))
        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)
        async with outbound_factory() as uow:
            unrelated = await uow.feishu_outbound.list_projectable_ingress_ids(limit=20)
            await uow.commit()
        assert ingress not in unrelated

        async with migration.begin() as connection:
            await connection.execute(text("SET @imaging_ai_outbox_write=1"))
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_outbox_events("
                    "id,tenant_id,aggregate_type,aggregate_id,event_type,payload_json,created_at,attempts) "
                    "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'Conversation',"
                    "UUID_TO_BIN(:conversation,1),'conversation.answer.completed',"
                    "JSON_OBJECT('correlationId',:correlation,'status','succeeded',"
                    "'resourceRefs',JSON_ARRAY()),UTC_TIMESTAMP(6),0)"
                ),
                {
                    "id": str(uuid4()),
                    "tenant": str(tenant),
                    "conversation": str(conversation),
                    "correlation": str(job),
                },
            )
            await connection.execute(text("SET @imaging_ai_outbox_write=0"))
        async with outbound_factory() as uow:
            related = await uow.feishu_outbound.list_projectable_ingress_ids(limit=20)
            await uow.commit()
        assert ingress in related
    finally:
        await migration.dispose()
        await runtime.dispose()


class _DelayedProjector:
    def __init__(self, projector: FeishuCardProjector, *, delay_seconds: float) -> None:
        self._projector = projector
        self._delay_seconds = delay_seconds
        self.calls: list[UUID] = []

    async def project_ingress(self, *, ingress_id: UUID):
        self.calls.append(ingress_id)
        await asyncio.sleep(self._delay_seconds)
        return await self._projector.project_ingress(ingress_id=ingress_id)

    async def project_claimed_ingress(
        self,
        *,
        uow: FeishuOutboundUnitOfWork,
        ingress_id: UUID,
    ):
        self.calls.append(ingress_id)
        await asyncio.sleep(self._delay_seconds)
        return await self._projector.project_claimed_ingress(
            uow=uow,
            ingress_id=ingress_id,
        )


class _FailAfterProjection:
    def __init__(self, projector: FeishuCardProjector) -> None:
        self._projector = projector

    async def project_claimed_ingress(
        self,
        *,
        uow: FeishuOutboundUnitOfWork,
        ingress_id: UUID,
    ):
        await self._projector.project_claimed_ingress(
            uow=uow,
            ingress_id=ingress_id,
        )
        raise RuntimeError("synthetic projection rollback")


@pytest.mark.asyncio
async def test_mysql_outbound_two_workers_project_the_same_discovered_ingress_only_once():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            graph = await _projectable_graph(
                connection,
                received_at="1999-01-01 00:00:00.000000",
                isolate_deliveries=True,
            )
        ingress = graph[5]
        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)

        async def discover() -> tuple[UUID, ...]:
            async with outbound_factory() as uow:
                discovered = await uow.feishu_outbound.list_projectable_ingress_ids(limit=20)
                await uow.commit()
                return discovered

        first_scan, second_scan = await asyncio.gather(discover(), discover())
        assert ingress in first_scan
        assert ingress in second_scan

        started = monotonic()
        first, second = await asyncio.gather(
            FeishuCardProjector(outbound_factory).project_ingress(ingress_id=ingress),
            FeishuCardProjector(outbound_factory).project_ingress(ingress_id=ingress),
        )
        elapsed = monotonic() - started
        assert sum(item is not None for item in (first, second)) == 1
        assert elapsed < 2.0
        async with outbound_factory() as uow:
            remaining = await uow.feishu_outbound.list_projectable_ingress_ids(limit=20)
            await uow.commit()
        assert ingress not in remaining
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_mysql_outbound_duplicate_projection_skips_the_locked_ingress_without_waiting():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    holder = None
    try:
        async with migration.begin() as connection:
            graph = await _projectable_graph(
                connection,
                received_at="1999-01-01 00:00:01.000000",
                isolate_deliveries=True,
            )
        ingress = graph[5]
        holder = await runtime.connect()
        transaction = await holder.begin()
        await holder.execute(
            text("SELECT id FROM imaging_ai_feishu_ingress WHERE id=UUID_TO_BIN(:id,1) FOR UPDATE"),
            {"id": str(ingress)},
        )
        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)
        started = monotonic()
        projection_task = asyncio.create_task(
            FeishuCardProjector(outbound_factory).project_ingress(ingress_id=ingress)
        )
        await asyncio.sleep(0.2)
        assert projection_task.done()
        assert await projection_task is None
        await transaction.rollback()
        elapsed = monotonic() - started
        assert elapsed < 0.5
    finally:
        if holder is not None:
            await holder.close()
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_mysql_outbound_exact_ingress_lock_skips_owned_candidate_for_second_worker():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    first_connection = None
    second_connection = None
    try:
        async with migration.begin() as connection:
            first_graph = await _projectable_graph(
                connection,
                received_at="1998-01-01 00:00:00.000000",
                isolate_deliveries=True,
            )
            second_graph = await _projectable_graph(
                connection,
                received_at="1998-01-01 00:00:01.000000",
                isolate_deliveries=False,
            )
        first_ingress, second_ingress = first_graph[5], second_graph[5]
        first_connection = await runtime.connect()
        second_connection = await runtime.connect()
        first_transaction = await first_connection.begin()
        second_transaction = await second_connection.begin()
        locked_first = await first_connection.scalar(
            text(
                "SELECT BIN_TO_UUID(id,1) FROM imaging_ai_feishu_ingress "
                "WHERE id=UUID_TO_BIN(:id,1) FOR UPDATE SKIP LOCKED"
            ),
            {"id": str(first_ingress)},
        )
        skipped_first = await second_connection.scalar(
            text(
                "SELECT BIN_TO_UUID(id,1) FROM imaging_ai_feishu_ingress "
                "WHERE id=UUID_TO_BIN(:id,1) FOR UPDATE SKIP LOCKED"
            ),
            {"id": str(first_ingress)},
        )
        locked_second = await second_connection.scalar(
            text(
                "SELECT BIN_TO_UUID(id,1) FROM imaging_ai_feishu_ingress "
                "WHERE id=UUID_TO_BIN(:id,1) FOR UPDATE SKIP LOCKED"
            ),
            {"id": str(second_ingress)},
        )
        assert locked_first == str(first_ingress)
        assert skipped_first is None
        assert locked_second == str(second_ingress)
        await first_transaction.rollback()
        await second_transaction.rollback()

        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)
        await asyncio.gather(
            FeishuCardProjector(outbound_factory).project_ingress(ingress_id=first_ingress),
            FeishuCardProjector(outbound_factory).project_ingress(ingress_id=second_ingress),
        )
    finally:
        if first_connection is not None:
            await first_connection.close()
        if second_connection is not None:
            await second_connection.close()
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_mysql_outbound_two_workers_claim_distinct_ingress_without_duplicate_projection():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            await _isolate_projectable_ingress(connection)
            graphs = [
                await _projectable_graph(
                    connection,
                    received_at=f"2001-01-01 00:00:0{index}.000000",
                    isolate_deliveries=index == 0,
                )
                for index in range(8)
            ]
        ingress_ids = {graph[5] for graph in graphs}
        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)
        first_projector = _DelayedProjector(
            FeishuCardProjector(outbound_factory),
            delay_seconds=0.03,
        )
        second_projector = _DelayedProjector(
            FeishuCardProjector(outbound_factory),
            delay_seconds=0.03,
        )
        first_worker = FeishuOutboundWorker(
            outbound_factory,
            first_projector,
            FeishuCardDispatcher(
                outbound_factory,
                FakeFeishuCardClient(),
                enabled=False,
            ),
            enabled=True,
            batch_size=8,
        )
        second_worker = FeishuOutboundWorker(
            outbound_factory,
            second_projector,
            FeishuCardDispatcher(
                outbound_factory,
                FakeFeishuCardClient(),
                enabled=False,
            ),
            enabled=True,
            batch_size=8,
        )

        started = monotonic()
        first_result, second_result = await asyncio.gather(
            first_worker.run_projection_once(),
            second_worker.run_projection_once(),
        )
        elapsed = monotonic() - started
        projected_calls = first_projector.calls + second_projector.calls

        assert first_result.claimed > 0
        assert second_result.claimed > 0
        assert first_result.projected + second_result.projected == 8
        assert len(projected_calls) == 8
        assert set(projected_calls) == ingress_ids
        assert elapsed < 0.5
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_mysql_outbound_projection_claim_rolls_back_all_facts_and_remains_replayable():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            await _isolate_projectable_ingress(connection)
            graph = await _projectable_graph(
                connection,
                received_at="2002-01-01 00:00:00.000000",
                isolate_deliveries=True,
            )
        ingress = graph[5]
        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)
        failing_worker = FeishuOutboundWorker(
            outbound_factory,
            _FailAfterProjection(FeishuCardProjector(outbound_factory)),
            FeishuCardDispatcher(
                outbound_factory,
                FakeFeishuCardClient(),
                enabled=False,
            ),
            enabled=True,
            batch_size=1,
        )

        with pytest.raises(RuntimeError, match="synthetic projection rollback"):
            await failing_worker.run_projection_once()
        async with runtime.connect() as connection:
            delivery_count = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_feishu_deliveries "
                    "WHERE ingress_id=UUID_TO_BIN(:ingress,1)"
                ),
                {"ingress": str(ingress)},
            )
        assert delivery_count == 0

        recovery = FeishuOutboundWorker(
            outbound_factory,
            FeishuCardProjector(outbound_factory),
            FeishuCardDispatcher(
                outbound_factory,
                FakeFeishuCardClient(),
                enabled=False,
            ),
            enabled=True,
            batch_size=1,
        )
        recovered = await recovery.run_projection_once()
        assert recovered.projected == 1
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_mysql_outbound_projection_preserves_received_at_and_id_candidate_order():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            await _isolate_projectable_ingress(connection)
            latest = await _projectable_graph(
                connection,
                received_at="2003-01-01 00:00:02.000000",
                isolate_deliveries=True,
            )
            earliest = await _projectable_graph(
                connection,
                received_at="2003-01-01 00:00:00.000000",
                isolate_deliveries=False,
            )
            middle = await _projectable_graph(
                connection,
                received_at="2003-01-01 00:00:01.000000",
                isolate_deliveries=False,
            )
        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)
        recording = _DelayedProjector(
            FeishuCardProjector(outbound_factory),
            delay_seconds=0.001,
        )
        worker = FeishuOutboundWorker(
            outbound_factory,
            recording,
            FeishuCardDispatcher(
                outbound_factory,
                FakeFeishuCardClient(),
                enabled=False,
            ),
            enabled=True,
            batch_size=3,
        )
        result = await worker.run_projection_once()

        assert result.projected == 3
        assert result.backlog_depth == 3
        assert result.oldest_projectable_age_seconds is not None
        assert recording.calls == [earliest[5], middle[5], latest[5]]
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_mysql_outbound_ready_delivery_dispatch_is_not_starved_by_projection_backlog():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with migration.begin() as connection:
            await _isolate_projectable_ingress(connection)
            await _graph(connection, isolate_deliveries=True)
            backlog = [
                await _projectable_graph(
                    connection,
                    received_at=f"2000-01-01 00:00:0{index}.000000",
                    isolate_deliveries=False,
                )
                for index in range(5)
            ]
            newest = await _projectable_graph(
                connection,
                received_at="2000-01-01 00:00:10.000000",
                isolate_deliveries=False,
                answer_completed=True,
            )
        newest_ingress = newest[5]
        outbound_factory = create_mysql_runtime_feishu_outbound_uow_factory(runtime)
        delayed = _DelayedProjector(
            FeishuCardProjector(outbound_factory),
            delay_seconds=0.05,
        )
        client = FakeFeishuCardClient()
        worker = FeishuOutboundWorker(
            outbound_factory,
            delayed,
            FeishuCardDispatcher(outbound_factory, client, enabled=True),
            enabled=True,
            batch_size=5,
            poll_interval_seconds=0.05,
        )

        started = monotonic()
        first_cycle = asyncio.create_task(worker.run_once())
        await asyncio.sleep(0.15)
        assert client.calls
        assert not first_cycle.done()
        first_result = await first_cycle
        first_elapsed = monotonic() - started
        assert first_result.projected == 5
        assert first_elapsed >= 0.25
        assert set(delayed.calls) == {graph[5] for graph in backlog}
        async with runtime.connect() as connection:
            newest_delivery_count = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_feishu_deliveries "
                    "WHERE ingress_id=UUID_TO_BIN(:ingress,1)"
                ),
                {"ingress": str(newest_ingress)},
            )
        assert newest_delivery_count == 0

        second_worker = FeishuOutboundWorker(
            outbound_factory,
            delayed,
            FeishuCardDispatcher(outbound_factory, client, enabled=True),
            enabled=True,
            batch_size=1,
            poll_interval_seconds=0.05,
        )
        second_result = await second_worker.run_once()
        assert second_result.projected == 1
        async with runtime.connect() as connection:
            newest_delivery_count = await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_feishu_deliveries "
                    "WHERE ingress_id=UUID_TO_BIN(:ingress,1)"
                ),
                {"ingress": str(newest_ingress)},
            )
        assert newest_delivery_count == 1
    finally:
        await migration.dispose()
        await runtime.dispose()

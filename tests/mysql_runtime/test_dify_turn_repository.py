# ruff: noqa: E501
"""Real isolated-MySQL checks for the deployed Dify turn contract."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import text

from imaging_domain.formal_persistence import DifyTurnRecord
from imaging_domain.persistence import RepositoryError
from mysql_runtime.dify_turn_repository import MySQLRuntimeDifyTurnRepository
from mysql_runtime.session import create_mysql_runtime_engine


async def _parents(connection):
    tenant, owner, scope, conversation, job, user_message, assistant_message = (
        uuid4() for _ in range(7)
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_tenants(id,tenant_key,name) VALUES(UUID_TO_BIN(:id,1),:key,'Dify')"
        ),
        {"id": str(tenant), "key": f"dify-{tenant.hex}"},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_users(id,tenant_id,user_key,display_name) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:key,'Owner')"
        ),
        {"id": str(owner), "tenant": str(tenant), "key": f"owner-{owner.hex}"},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_scopes(id,tenant_id,name,classification_clearance,project_ids_json,scenario_ids_json,source_ids_json,document_ids_json,valid_from) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'scope','S1',JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),JSON_ARRAY(),UTC_TIMESTAMP(6))"
        ),
        {"id": str(scope), "tenant": str(tenant)},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_conversations(id,tenant_id,owner_user_id,title,status,source_channel,classification,permission_scope_id) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:owner,1),'Dify','active','web','S1',UUID_TO_BIN(:scope,1))"
        ),
        {"id": str(conversation), "tenant": str(tenant), "owner": str(owner), "scope": str(scope)},
    )
    for message, role, kind in (
        (user_message, "user", "user_text"),
        (assistant_message, "assistant", "assistant_answer"),
    ):
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_conversation_messages(id,tenant_id,conversation_id,role,message_type,content_json,status,classification,permission_scope_id,correlation_id) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:conversation,1),:role,:kind,JSON_OBJECT(),'accepted','S1',UUID_TO_BIN(:scope,1),:correlation)"
            ),
            {
                "id": str(message),
                "tenant": str(tenant),
                "conversation": str(conversation),
                "role": role,
                "kind": kind,
                "scope": str(scope),
                "correlation": str(job),
            },
        )
    payload = {
        "schemaVersion": "message-command.v1",
        "conversationId": str(conversation),
        "ownerUserId": str(owner),
        "userMessageId": str(user_message),
        "assistantMessageId": str(assistant_message),
        "requestHash": "a" * 64,
        "pageContext": None,
    }
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_jobs(id,tenant_id,job_type,payload_json,status,priority,available_at,max_attempts,idempotency_key,request_fingerprint) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'conversation.message.generate.v1',CAST(:payload AS JSON),'queued',0,UTC_TIMESTAMP(6),3,:key,:hash)"
        ),
        {
            "id": str(job),
            "tenant": str(tenant),
            "payload": json.dumps(payload),
            "key": f"dify-{job.hex}",
            "hash": "a" * 64,
        },
    )
    return tenant, owner, scope, conversation, job, user_message, assistant_message


def _record(values) -> DifyTurnRecord:
    tenant, owner, scope, conversation, job, user_message, assistant_message = values
    return DifyTurnRecord(
        id=job,
        tenant_id=tenant,
        owner_user_id=owner,
        permission_scope_id=scope,
        conversation_id=conversation,
        user_message_id=user_message,
        assistant_message_id=assistant_message,
        turn_ref=f"turn-{job.hex}",
        conversation_ref=f"user-{job.hex}",
        classification="S1",
        status="pending",
        source_capability=None,
        query_intent=None,
        result_id=None,
        run_status_job_id=None,
        provider_conversation_id=None,
        provider_message_id=None,
        provider_task_id=None,
    )


@pytest.fixture
async def engines():
    migration = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_MIGRATION_URL"])
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        yield migration, runtime
    finally:
        await migration.dispose()
        await runtime.dispose()


@pytest.mark.asyncio
async def test_dify_turn_repository_lifecycle(engines) -> None:
    migration, runtime = engines
    async with migration.begin() as connection:
        values = await _parents(connection)
    record = _record(values)
    async with runtime.begin() as connection:
        repository = MySQLRuntimeDifyTurnRepository(connection)
        registered = await repository.register(record=record)
        assert registered.status == "pending"
        assert await repository.begin_dispatch(
            tenant_id=record.tenant_id,
            owner_user_id=record.owner_user_id,
            conversation_id=record.conversation_id,
            turn_ref=record.turn_ref,
        )
        await repository.complete(
            tenant_id=record.tenant_id,
            owner_user_id=record.owner_user_id,
            conversation_id=record.conversation_id,
            turn_ref=record.turn_ref,
            provider_conversation_id="provider-a",
            provider_message_id="message-a",
            provider_task_id="task-a",
        )
        assert (
            await repository.get_for_context(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_ref=record.conversation_ref,
                turn_ref=record.turn_ref,
            )
        ).status == "completed"


@pytest.mark.asyncio
async def test_dify_provider_guard_serializes_owner_collision_and_rollback(engines) -> None:
    migration, runtime = engines
    async with migration.begin() as connection:
        first = await _parents(connection)
        tenant, _owner, scope, _conversation, _job, _user_message, _assistant_message = first
        second = list(await _parents(connection))
        # A real collision is tenant-local; reparent the second independent
        # fixture into the first tenant with its own valid user/scope/conversation.
        await connection.execute(
            text(
                "DELETE FROM imaging_ai_conversation_messages WHERE tenant_id=UUID_TO_BIN(:tenant,1)"
            ),
            {"tenant": str(second[0])},
        )
        await connection.execute(
            text("DELETE FROM imaging_ai_jobs WHERE tenant_id=UUID_TO_BIN(:tenant,1)"),
            {"tenant": str(second[0])},
        )
        await connection.execute(
            text("DELETE FROM imaging_ai_conversations WHERE tenant_id=UUID_TO_BIN(:tenant,1)"),
            {"tenant": str(second[0])},
        )
        await connection.execute(
            text("DELETE FROM imaging_ai_users WHERE tenant_id=UUID_TO_BIN(:tenant,1)"),
            {"tenant": str(second[0])},
        )
        await connection.execute(
            text("DELETE FROM imaging_ai_scopes WHERE tenant_id=UUID_TO_BIN(:tenant,1)"),
            {"tenant": str(second[0])},
        )
        await connection.execute(
            text("DELETE FROM imaging_ai_tenants WHERE id=UUID_TO_BIN(:tenant,1)"),
            {"tenant": str(second[0])},
        )
        # Rebuild distinct owner/conversation under the first tenant.
        second[0], second[2], second[3] = tenant, scope, uuid4()
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_users(id,tenant_id,user_key,display_name) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:key,'Other')"
            ),
            {"id": str(second[1]), "tenant": str(tenant), "key": f"other-{second[1].hex}"},
        )
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_conversations(id,tenant_id,owner_user_id,title,status,source_channel,classification,permission_scope_id) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:owner,1),'Other','active','web','S1',UUID_TO_BIN(:scope,1))"
            ),
            {
                "id": str(second[3]),
                "tenant": str(tenant),
                "owner": str(second[1]),
                "scope": str(scope),
            },
        )
        for message, role, kind in (
            (second[5], "user", "user_text"),
            (second[6], "assistant", "assistant_answer"),
        ):
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_conversation_messages(id,tenant_id,conversation_id,role,message_type,content_json,status,classification,permission_scope_id,correlation_id) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:conversation,1),:role,:kind,JSON_OBJECT(),'accepted','S1',UUID_TO_BIN(:scope,1),:correlation)"
                ),
                {
                    "id": str(message),
                    "tenant": str(tenant),
                    "conversation": str(second[3]),
                    "role": role,
                    "kind": kind,
                    "scope": str(scope),
                    "correlation": str(second[4]),
                },
            )
        payload = {
            "schemaVersion": "message-command.v1",
            "conversationId": str(second[3]),
            "ownerUserId": str(second[1]),
            "userMessageId": str(second[5]),
            "assistantMessageId": str(second[6]),
            "requestHash": "a" * 64,
            "pageContext": None,
        }
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_jobs(id,tenant_id,job_type,payload_json,status,priority,available_at,max_attempts,idempotency_key,request_fingerprint) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'conversation.message.generate.v1',CAST(:payload AS JSON),'queued',0,UTC_TIMESTAMP(6),3,:key,:hash)"
            ),
            {
                "id": str(second[4]),
                "tenant": str(tenant),
                "payload": json.dumps(payload),
                "key": f"dify-{second[4].hex}",
                "hash": "a" * 64,
            },
        )
        second = tuple(second)
    one, two = _record(first), _record(second)
    async with runtime.begin() as connection:
        repository = MySQLRuntimeDifyTurnRepository(connection)
        for record in (one, two):
            await repository.register(record=record)
            assert await repository.begin_dispatch(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_id=record.conversation_id,
                turn_ref=record.turn_ref,
            )
        await repository.complete(
            tenant_id=one.tenant_id,
            owner_user_id=one.owner_user_id,
            conversation_id=one.conversation_id,
            turn_ref=one.turn_ref,
            provider_conversation_id="same-provider",
            provider_message_id="message-one",
            provider_task_id="task-one",
        )
    async with runtime.begin() as connection:
        with pytest.raises(RepositoryError):
            await MySQLRuntimeDifyTurnRepository(connection).complete(
                tenant_id=two.tenant_id,
                owner_user_id=two.owner_user_id,
                conversation_id=two.conversation_id,
                turn_ref=two.turn_ref,
                provider_conversation_id="same-provider",
                provider_message_id="message-two",
                provider_task_id="task-two",
            )
    async with runtime.connect() as connection:
        transaction = await connection.begin()
        repository = MySQLRuntimeDifyTurnRepository(connection)
        assert await repository.fail(
            tenant_id=two.tenant_id,
            owner_user_id=two.owner_user_id,
            conversation_id=two.conversation_id,
            turn_ref=two.turn_ref,
        )
        await transaction.rollback()
    async with runtime.begin() as connection:
        row = await MySQLRuntimeDifyTurnRepository(connection).get_for_context(
            tenant_id=two.tenant_id,
            owner_user_id=two.owner_user_id,
            conversation_ref=two.conversation_ref,
            turn_ref=two.turn_ref,
        )
        assert row.status == "dispatching"


@pytest.mark.asyncio
async def test_dify_provider_guard_allows_same_local_conversation_concurrently(engines) -> None:
    migration, runtime = engines
    async with migration.begin() as connection:
        first = await _parents(connection)
    second = list(first)
    second[4] = uuid4()
    second[5] = uuid4()
    second[6] = uuid4()
    async with migration.begin() as connection:
        tenant, owner, scope, conversation, job, user_message, assistant_message = second
        for message, role, kind in (
            (user_message, "user", "user_text"),
            (assistant_message, "assistant", "assistant_answer"),
        ):
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_conversation_messages(id,tenant_id,conversation_id,role,message_type,content_json,status,classification,permission_scope_id,correlation_id) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:conversation,1),:role,:kind,JSON_OBJECT(),'accepted','S1',UUID_TO_BIN(:scope,1),:correlation)"
                ),
                {
                    "id": str(message),
                    "tenant": str(tenant),
                    "conversation": str(conversation),
                    "role": role,
                    "kind": kind,
                    "scope": str(scope),
                    "correlation": str(job),
                },
            )
        payload = {
            "schemaVersion": "message-command.v1",
            "conversationId": str(conversation),
            "ownerUserId": str(owner),
            "userMessageId": str(user_message),
            "assistantMessageId": str(assistant_message),
            "requestHash": "a" * 64,
            "pageContext": None,
        }
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_jobs(id,tenant_id,job_type,payload_json,status,priority,available_at,max_attempts,idempotency_key,request_fingerprint) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'conversation.message.generate.v1',CAST(:payload AS JSON),'queued',0,UTC_TIMESTAMP(6),3,:key,:hash)"
            ),
            {
                "id": str(job),
                "tenant": str(tenant),
                "payload": json.dumps(payload),
                "key": f"dify-{job.hex}",
                "hash": "a" * 64,
            },
        )
    second_record = _record(tuple(second))
    second_record = replace(second_record, conversation_ref=_record(first).conversation_ref)
    for record in (_record(first), second_record):
        async with runtime.begin() as connection:
            repo = MySQLRuntimeDifyTurnRepository(connection)
            await repo.register(record=record)
            assert await repo.begin_dispatch(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_id=record.conversation_id,
                turn_ref=record.turn_ref,
            )
            await repo.complete(
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                conversation_id=record.conversation_id,
                turn_ref=record.turn_ref,
                provider_conversation_id="same-local-provider",
                provider_message_id=f"message-{record.id.hex}",
                provider_task_id=f"task-{record.id.hex}",
            )

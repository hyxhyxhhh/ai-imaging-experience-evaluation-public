# ruff: noqa: E501
import asyncio
import hashlib
import json
import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from mysql_runtime.repositories import MySQLRuntimeJobRepository, MySQLRuntimeUserRoleRepository
from mysql_runtime.session import create_mysql_runtime_engine


@pytest.fixture
async def engine():
    url = os.environ["MYSQL_RUNTIME_MIGRATION_URL"]
    engine = create_mysql_runtime_engine(url)
    async with engine.begin() as connection:
        await connection.execute(text("SET time_zone = '+00:00'"))
        # Runtime facts are deliberately append-only.  Tests create a fresh
        # tenant graph per case instead of using a migration-account bypass to
        # delete published Scoring, Dify, or Feishu facts.
    yield engine
    await engine.dispose()


async def _parents(connection):
    tenant, user, scope, conversation = (uuid4() for _ in range(4))
    for ident, key, name in ((tenant, f"tenant-{tenant.hex}", "Tenant A"),):
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_tenants(id,tenant_key,name) VALUES(UUID_TO_BIN(:id,1),:key,:name)"
            ),
            {"id": str(ident), "key": key, "name": name},
        )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_users(id,tenant_id,user_key,display_name) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'user-a','User A')"
        ),
        {"id": str(user), "tenant": str(tenant)},
    )
    arrays = "JSON_ARRAY('p')"
    await connection.execute(
        text(
            f"INSERT INTO imaging_ai_scopes(id,tenant_id,name,classification_clearance,project_ids_json,scenario_ids_json,source_ids_json,document_ids_json,valid_from) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'scope','S1',{arrays},{arrays},{arrays},{arrays},UTC_TIMESTAMP(6))"
        ),
        {"id": str(scope), "tenant": str(tenant)},
    )
    await connection.execute(
        text(
            "INSERT INTO imaging_ai_conversations(id,tenant_id,owner_user_id,title,status,source_channel,classification,permission_scope_id) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:user,1),'title','active','web','S1',UUID_TO_BIN(:scope,1))"
        ),
        {"id": str(conversation), "tenant": str(tenant), "user": str(user), "scope": str(scope)},
    )
    return tenant, user, scope, conversation


async def _grant_role(connection, values, valid_from, valid_to=None) -> None:
    await MySQLRuntimeUserRoleRepository().grant(
        connection,
        grant_id=UUID(values["id"]),
        tenant_id=UUID(values["tenant"]),
        user_id=UUID(values["user"]),
        role_id=UUID(values["role"]),
        permission_scope_id=UUID(values["scope"]),
        valid_from=valid_from,
        valid_to=valid_to,
    )


@pytest.mark.asyncio
async def test_runtime_lineage_and_message_command_contract(engine):
    async with engine.begin() as connection:
        assert await connection.scalar(text("SELECT @@transaction_isolation")) == "READ-COMMITTED"
        assert await connection.scalar(text("SELECT @@session.time_zone")) == "+00:00"
        tenant, user, _scope, conversation = await _parents(connection)
        job = uuid4()
        user_message = uuid4()
        assistant = uuid4()
        payload = {
            "schemaVersion": "message-command.v1",
            "conversationId": str(conversation),
            "ownerUserId": str(user),
            "userMessageId": str(user_message),
            "assistantMessageId": str(assistant),
            "requestHash": "a" * 64,
            "pageContext": None,
        }
        repo = MySQLRuntimeJobRepository()
        await repo.enqueue_message_command(
            connection,
            job_id=job,
            tenant_id=tenant,
            payload=json.dumps(payload),
            idempotency_key=f"command-a-{uuid4()}",
            request_fingerprint=hashlib.sha256(b"a").hexdigest(),
        )
        claim = await repo.claim(connection, tenant_id=tenant, worker="worker-a")
        assert claim is not None and claim.job_id == job
        assert await repo.heartbeat(
            connection,
            job_id=job,
            worker="worker-a",
            lease_token=claim.lease_token,
            attempt=claim.attempt,
        )


@pytest.mark.asyncio
async def test_composite_foreign_keys_reject_cross_tenant(engine):
    async with engine.begin() as connection:
        _tenant, user, scope, _ = await _parents(connection)
        other = uuid4()
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_tenants(id,tenant_key,name) VALUES(UUID_TO_BIN(:id,1),:key,'Tenant B')"
            ),
            {"id": str(other), "key": f"tenant-b-{other.hex}"},
        )
        with pytest.raises(IntegrityError):
            await connection.execute(
                text(
                    "INSERT INTO imaging_ai_conversations(id,tenant_id,owner_user_id,title,status,source_channel,classification,permission_scope_id) VALUES(UUID_TO_BIN(UUID(),1),UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:user,1),'x','active','web','S1',UUID_TO_BIN(:scope,1))"
                ),
                {"tenant": str(other), "user": str(user), "scope": str(scope)},
            )


@pytest.mark.asyncio
async def test_user_role_timeline_blocks_overlap_and_allows_adjacent(engine):
    async with engine.begin() as connection:
        tenant, user, scope, _ = await _parents(connection)
        role = uuid4()
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_roles(id,tenant_id,code,name) "
                "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'viewer','Viewer')"
            ),
            {"id": str(role), "tenant": str(tenant)},
        )
        first = uuid4()
        arguments = {
            "id": str(first),
            "tenant": str(tenant),
            "user": str(user),
            "role": str(role),
            "scope": str(scope),
        }
        await _grant_role(connection, arguments, "2026-01-01", "2026-02-01")
        arguments["id"] = str(uuid4())
        with pytest.raises(ValueError, match="overlaps"):
            await _grant_role(connection, arguments, "2026-01-15", "2026-03-01")
        arguments["id"] = str(uuid4())
        await _grant_role(connection, arguments, "2026-02-01")
        with pytest.raises(ValueError, match="overlaps"):
            await MySQLRuntimeUserRoleRepository().update_interval(
                connection,
                grant_id=first,
                valid_from="2026-01-15",
                valid_to="2026-02-15",
            )
        assert await MySQLRuntimeUserRoleRepository().revoke(connection, grant_id=first)
        arguments["id"] = str(uuid4())
        await _grant_role(connection, arguments, "2026-01-01", "2026-02-01")


@pytest.mark.asyncio
async def test_user_role_guard_rolls_back_without_reserving_interval(engine):
    async with engine.connect() as connection:
        transaction = await connection.begin()
        tenant, user, scope, _ = await _parents(connection)
        role = uuid4()
        await connection.execute(
            text(
                "INSERT INTO imaging_ai_roles(id,tenant_id,code,name) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'rollback','Rollback')"
            ),
            {"id": str(role), "tenant": str(tenant)},
        )
        args = {
            "id": str(uuid4()),
            "tenant": str(tenant),
            "user": str(user),
            "role": str(role),
            "scope": str(scope),
        }
        await _grant_role(connection, args, "2026-01-01")
        await transaction.rollback()
    async with engine.begin() as connection:
        assert (
            await connection.scalar(
                text(
                    "SELECT COUNT(*) FROM imaging_ai_user_roles "
                    "WHERE tenant_id=UUID_TO_BIN(:tenant,1)"
                ),
                {"tenant": str(tenant)},
            )
            == 0
        )


@pytest.mark.asyncio
async def test_user_role_guard_serializes_concurrent_first_writes(engine):
    async with engine.begin() as setup:
        tenant, user, scope, _ = await _parents(setup)
        role = uuid4()
        await setup.execute(
            text(
                "INSERT INTO imaging_ai_roles(id,tenant_id,code,name) "
                "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'concurrent','Concurrent')"
            ),
            {"id": str(role), "tenant": str(tenant)},
        )
    first = await engine.connect()
    second = await engine.connect()
    try:
        first_tx = await first.begin()
        args = {"tenant": str(tenant), "user": str(user), "role": str(role), "scope": str(scope)}
        await _grant_role(first, {**args, "id": str(uuid4())}, "2026-01-01")
        second_tx = await second.begin()

        async def overlapping_grant() -> None:
            await _grant_role(second, {**args, "id": str(uuid4())}, "2026-01-15")

        contender = asyncio.create_task(overlapping_grant())
        await asyncio.sleep(0.05)
        assert not contender.done()
        await first_tx.commit()
        with pytest.raises(ValueError, match="overlaps"):
            await contender
        await second_tx.rollback()
    finally:
        await first.close()
        await second.close()


@pytest.mark.asyncio
async def test_user_role_guard_serializes_concurrent_interval_updates(engine):
    async with engine.begin() as setup:
        tenant, user, scope, _ = await _parents(setup)
        role = uuid4()
        await setup.execute(
            text(
                "INSERT INTO imaging_ai_roles(id,tenant_id,code,name) "
                "VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),'update-race','Update race')"
            ),
            {"id": str(role), "tenant": str(tenant)},
        )
        args = {"tenant": str(tenant), "user": str(user), "role": str(role), "scope": str(scope)}
        first_role, second_role = uuid4(), uuid4()
        for role_id, start, end in (
            (first_role, "2026-01-01", "2026-02-01"),
            (second_role, "2026-05-01", "2026-06-01"),
        ):
            await _grant_role(
                setup,
                {**args, "id": str(role_id)},
                start,
                end,
            )
    first = await engine.connect()
    second = await engine.connect()
    try:
        first_tx = await first.begin()
        await MySQLRuntimeUserRoleRepository().update_interval(
            first,
            grant_id=first_role,
            valid_from="2026-01-01",
            valid_to="2026-04-01",
        )
        second_tx = await second.begin()

        async def conflicting_update() -> None:
            await MySQLRuntimeUserRoleRepository().update_interval(
                second,
                grant_id=second_role,
                valid_from="2026-03-01",
                valid_to="2026-06-01",
            )

        contender = asyncio.create_task(conflicting_update())
        await asyncio.sleep(0.05)
        assert not contender.done()
        await first_tx.commit()
        with pytest.raises(ValueError, match="overlaps"):
            await contender
        await second_tx.rollback()
    finally:
        await first.close()
        await second.close()


@pytest.mark.asyncio
async def test_runtime_application_path_can_enqueue_claim_and_finish(engine):
    async with engine.begin() as setup:
        tenant, user, _scope, conversation = await _parents(setup)
    payload = {
        "schemaVersion": "message-command.v1",
        "conversationId": str(conversation),
        "ownerUserId": str(user),
        "userMessageId": str(uuid4()),
        "assistantMessageId": str(uuid4()),
        "requestHash": "e" * 64,
        "pageContext": None,
    }
    runtime = create_mysql_runtime_engine(os.environ["MYSQL_RUNTIME_RUNTIME_URL"])
    try:
        async with runtime.begin() as connection:
            repo = MySQLRuntimeJobRepository()
            job = uuid4()
            await repo.enqueue_message_command(
                connection,
                job_id=job,
                tenant_id=tenant,
                payload=json.dumps(payload),
                idempotency_key=f"runtime-execute-only-{uuid4()}",
                request_fingerprint=hashlib.sha256(b"runtime").hexdigest(),
            )
            claim = await repo.claim(connection, tenant_id=tenant, worker="runtime-worker")
            assert claim is not None and claim.job_id == job
            assert await repo.heartbeat(
                connection,
                job_id=job,
                worker="runtime-worker",
                lease_token=claim.lease_token,
                attempt=claim.attempt,
            )
            assert await repo.finish(
                connection,
                job_id=job,
                worker="runtime-worker",
                lease_token=claim.lease_token,
                attempt=claim.attempt,
                succeeded=True,
            )
    finally:
        await runtime.dispose()


@pytest.mark.asyncio
async def test_two_connections_claim_distinct_jobs_and_stale_finish_is_rejected(engine):
    async with engine.begin() as setup:
        tenant, user, _scope, conversation = await _parents(setup)
        payload = {
            "schemaVersion": "message-command.v1",
            "conversationId": str(conversation),
            "ownerUserId": str(user),
            "userMessageId": str(uuid4()),
            "assistantMessageId": str(uuid4()),
            "requestHash": "b" * 64,
            "pageContext": None,
        }
        jobs: dict[str, UUID] = {}
        for key in ("one", "two"):
            job_id = uuid4()
            jobs[key] = job_id
            await MySQLRuntimeJobRepository().enqueue_message_command(
                setup,
                job_id=job_id,
                tenant_id=tenant,
                payload=json.dumps(payload),
                idempotency_key=f"concurrent-{key}-{uuid4()}",
                request_fingerprint=hashlib.sha256(key.encode()).hexdigest(),
            )
        await setup.execute(
            text("UPDATE imaging_ai_jobs SET priority=1 WHERE id=UUID_TO_BIN(:id,1)"),
            {"id": str(jobs["two"])},
        )
    repo = MySQLRuntimeJobRepository()
    first = await engine.connect()
    second = await engine.connect()
    third = await engine.connect()
    try:
        await first.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
        await second.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
        await first.commit()
        await second.commit()
        tx1 = await first.begin()
        tx2 = await second.begin()
        claim_one = await repo.claim(first, tenant_id=tenant, worker="worker-one")
        claim_two = await repo.claim(second, tenant_id=tenant, worker="worker-two")
        assert claim_one is not None and claim_two is not None
        assert claim_one.job_id != claim_two.job_id
        tx3 = await third.begin()
        assert await repo.claim(third, tenant_id=tenant, worker="worker-three") is None
        await tx3.rollback()
        await tx1.commit()
        await tx2.commit()
        await first.execute(
            text(
                "UPDATE imaging_ai_jobs SET lease_until=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND, "
                "claim_ready_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE id=UUID_TO_BIN(:id,1)"
            ),
            {"id": str(claim_one.job_id)},
        )
        await first.commit()
        tx3 = await second.begin()
        takeover = await repo.claim(second, tenant_id=tenant, worker="worker-three")
        assert takeover is not None and takeover.job_id == claim_one.job_id
        assert takeover.attempt == 2
        await tx3.commit()
        assert not await repo.finish(
            first,
            job_id=claim_one.job_id,
            worker="worker-one",
            lease_token=claim_one.lease_token,
            attempt=claim_one.attempt,
            succeeded=True,
        )
        await first.commit()
        assert await repo.finish(
            second,
            job_id=takeover.job_id,
            worker="worker-three",
            lease_token=takeover.lease_token,
            attempt=takeover.attempt,
            succeeded=True,
        )
        await second.commit()
    finally:
        await first.close()
        await second.close()
        await third.close()


@pytest.mark.asyncio
async def test_message_command_rejects_bad_shape_and_rolls_back(engine):
    async with engine.begin() as connection:
        tenant, user, _scope, conversation = await _parents(connection)
        valid = {
            "schemaVersion": "message-command.v1",
            "conversationId": str(conversation),
            "ownerUserId": str(user),
            "userMessageId": str(uuid4()),
            "assistantMessageId": str(uuid4()),
            "requestHash": "c" * 64,
            "pageContext": None,
        }
        for mutation in (
            {"schemaVersion": "wrong"},
            {"unknown": "x"},
            {"requestHash": "bad"},
            {"conversationId": "not-a-uuid"},
            {"ownerUserId": "not-a-uuid"},
            {"userMessageId": "not-a-uuid"},
            {"assistantMessageId": "not-a-uuid"},
        ):
            payload = dict(valid)
            payload.update(mutation)
            with pytest.raises(ValueError, match="message-command"):
                await MySQLRuntimeJobRepository().enqueue_message_command(
                    connection,
                    job_id=uuid4(),
                    tenant_id=tenant,
                    payload=json.dumps(payload),
                    idempotency_key=f"bad-{uuid4()}",
                    request_fingerprint=hashlib.sha256(b"bad").hexdigest(),
                )
        missing = dict(valid)
        del missing["pageContext"]
        with pytest.raises(ValueError, match="message-command"):
            await MySQLRuntimeJobRepository().enqueue_message_command(
                connection,
                job_id=uuid4(),
                tenant_id=tenant,
                payload=json.dumps(missing),
                idempotency_key=f"missing-{uuid4()}",
                request_fingerprint=hashlib.sha256(b"missing").hexdigest(),
            )
        assert (
            await connection.scalar(
                text("SELECT COUNT(*) FROM imaging_ai_jobs WHERE tenant_id=UUID_TO_BIN(:tenant,1)"),
                {"tenant": str(tenant)},
            )
            == 0
        )


@pytest.mark.asyncio
async def test_message_command_rejects_parent_scope_owner_and_tenant_mismatch(engine):
    async with engine.begin() as connection:
        tenant, user, scope, conversation = await _parents(connection)
        payload = {
            "schemaVersion": "message-command.v1",
            "conversationId": str(conversation),
            "ownerUserId": str(uuid4()),
            "userMessageId": str(uuid4()),
            "assistantMessageId": str(uuid4()),
            "requestHash": "d" * 64,
            "pageContext": None,
        }
        repo = MySQLRuntimeJobRepository()
        with pytest.raises(ValueError, match="parent validation"):
            await repo.enqueue_message_command(
                connection,
                job_id=uuid4(),
                tenant_id=tenant,
                payload=json.dumps(payload),
                idempotency_key="wrong-owner",
                request_fingerprint=hashlib.sha256(b"owner").hexdigest(),
            )
        payload["ownerUserId"] = str(user)
        with pytest.raises(ValueError, match="parent validation"):
            await repo.enqueue_message_command(
                connection,
                job_id=uuid4(),
                tenant_id=uuid4(),
                payload=json.dumps(payload),
                idempotency_key="wrong-tenant",
                request_fingerprint=hashlib.sha256(b"tenant").hexdigest(),
            )
        await connection.execute(
            text(
                "UPDATE imaging_ai_conversations SET classification='S2' "
                "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:conversation,1)"
            ),
            {"tenant": str(tenant), "conversation": str(conversation)},
        )
        with pytest.raises(ValueError, match="parent validation"):
            await repo.enqueue_message_command(
                connection,
                job_id=uuid4(),
                tenant_id=tenant,
                payload=json.dumps(payload),
                idempotency_key="insufficient-clearance",
                request_fingerprint=hashlib.sha256(b"clearance").hexdigest(),
            )
        await connection.execute(
            text(
                "UPDATE imaging_ai_conversations SET classification='S1' "
                "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:conversation,1)"
            ),
            {"tenant": str(tenant), "conversation": str(conversation)},
        )
        await connection.execute(
            text(
                "UPDATE imaging_ai_scopes SET valid_from=UTC_TIMESTAMP(6)-INTERVAL 2 DAY, "
                "valid_to=UTC_TIMESTAMP(6)-INTERVAL 1 DAY "
                "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:scope,1)"
            ),
            {"tenant": str(tenant), "scope": str(scope)},
        )
        with pytest.raises(ValueError, match="parent validation"):
            await repo.enqueue_message_command(
                connection,
                job_id=uuid4(),
                tenant_id=tenant,
                payload=json.dumps(payload),
                idempotency_key="expired-scope",
                request_fingerprint=hashlib.sha256(b"expired").hexdigest(),
            )
        await connection.execute(
            text(
                "UPDATE imaging_ai_scopes SET status='disabled' WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND id=UUID_TO_BIN(:scope,1)"
            ),
            {"tenant": str(tenant), "scope": str(scope)},
        )
        with pytest.raises(ValueError, match="parent validation"):
            await repo.enqueue_message_command(
                connection,
                job_id=uuid4(),
                tenant_id=tenant,
                payload=json.dumps(payload),
                idempotency_key="disabled-scope",
                request_fingerprint=hashlib.sha256(b"scope").hexdigest(),
            )
        assert (
            await connection.scalar(
                text("SELECT COUNT(*) FROM imaging_ai_jobs WHERE tenant_id=UUID_TO_BIN(:tenant,1)"),
                {"tenant": str(tenant)},
            )
            == 0
        )


@pytest.mark.asyncio
async def test_claim_global_order_reclaims_high_priority_expired_running_before_low_queued(engine):
    async with engine.begin() as connection:
        tenant, user, _scope, conversation = await _parents(connection)
        payload = {
            "schemaVersion": "message-command.v1",
            "conversationId": str(conversation),
            "ownerUserId": str(user),
            "userMessageId": str(uuid4()),
            "assistantMessageId": str(uuid4()),
            "requestHash": "f" * 64,
            "pageContext": None,
        }
        repo = MySQLRuntimeJobRepository()
        high, low = uuid4(), uuid4()
        for job, key in ((high, "high"), (low, "low")):
            await repo.enqueue_message_command(
                connection,
                job_id=job,
                tenant_id=tenant,
                payload=json.dumps(payload),
                idempotency_key=f"ordering-{key}-{uuid4()}",
                request_fingerprint=hashlib.sha256(key.encode()).hexdigest(),
            )
        await connection.execute(
            text("UPDATE imaging_ai_jobs SET priority=9 WHERE id=UUID_TO_BIN(:id,1)"),
            {"id": str(high)},
        )
        first = await repo.claim(connection, tenant_id=tenant, worker="first")
        assert first is not None and first.job_id == high
        await connection.execute(
            text(
                "UPDATE imaging_ai_jobs SET lease_until=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND,"
                "claim_ready_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND "
                "WHERE id=UUID_TO_BIN(:id,1)"
            ),
            {"id": str(high)},
        )
        takeover = await repo.claim(connection, tenant_id=tenant, worker="takeover")
        assert takeover is not None and takeover.job_id == high


@pytest.mark.asyncio
async def test_claim_rollback_makes_job_immediately_claimable_again(engine):
    async with engine.begin() as setup:
        tenant, user, _scope, conversation = await _parents(setup)
        payload = {
            "schemaVersion": "message-command.v1",
            "conversationId": str(conversation),
            "ownerUserId": str(user),
            "userMessageId": str(uuid4()),
            "assistantMessageId": str(uuid4()),
            "requestHash": "1" * 64,
            "pageContext": None,
        }
        job = uuid4()
        await MySQLRuntimeJobRepository().enqueue_message_command(
            setup,
            job_id=job,
            tenant_id=tenant,
            payload=json.dumps(payload),
            idempotency_key=f"claim-rollback-{uuid4()}",
            request_fingerprint=hashlib.sha256(b"rollback").hexdigest(),
        )
    repo = MySQLRuntimeJobRepository()
    first = await engine.connect()
    second = await engine.connect()
    try:
        transaction = await first.begin()
        claimed = await repo.claim(first, tenant_id=tenant, worker="rollback-worker")
        assert claimed is not None and claimed.job_id == job
        await transaction.rollback()
        async with second.begin():
            retried = await repo.claim(second, tenant_id=tenant, worker="retry-worker")
            assert retried is not None and retried.job_id == job and retried.attempt == 1
    finally:
        await first.close()
        await second.close()

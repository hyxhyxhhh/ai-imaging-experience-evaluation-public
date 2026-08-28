"""Real PostgreSQL regression for the controlled Feishu provisioning adapter."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine

from database.feishu_live_repository import (
    FEISHU_TABLE_PRIVILEGES,
    SqlAlchemyFeishuProvisioningUnitOfWork,
    feishu_delivery_attempts_are_valid,
    feishu_ingress_evidence_statement,
)
from database.models import (
    FeishuAppBindingRow,
    FeishuCardDeliveryAttemptRow,
    FeishuCardDeliveryRow,
    FeishuChatBindingRow,
    FeishuIdentityBindingRow,
)
from database.session import create_session_factory
from imaging_domain.feishu_live import (
    FeishuAudienceMode,
    FeishuBindingMutation,
    FeishuPreflightSnapshot,
    FeishuProvisioningError,
    FeishuProvisioningService,
    FeishuProvisioningTarget,
    FeishuProvisioningUnitOfWorkFactory,
    content_sha256,
)
from tests.database.helpers import seed_tenant

DELIVERY_ID = UUID("30000000-0000-4000-8000-000000000001")


def _delivery(*, attempts: int, projection_version: int) -> FeishuCardDeliveryRow:
    return FeishuCardDeliveryRow(
        id=DELIVERY_ID,
        attempt=attempts,
        projection_version=projection_version,
        stage="final",
        status="delivered",
    )


def _offline_target() -> FeishuProvisioningTarget:
    return FeishuProvisioningTarget(
        tenant_id=UUID("30000000-0000-4000-8000-000000000002"),
        user_id=UUID("30000000-0000-4000-8000-000000000003"),
        permission_scope_id=UUID("30000000-0000-4000-8000-000000000004"),
        app_id="cli_offline_evidence",
        tenant_key="tenant_offline_evidence",
        user_open_id="ou_offline_evidence_user",
        bot_open_id="ou_offline_evidence_bot",
        group_chat_id="oc_offline_evidence_group",
    )


def _attempt(
    number: int,
    *,
    operation: str,
    projection_version: int,
    outcome: str = "succeeded",
) -> FeishuCardDeliveryAttemptRow:
    return FeishuCardDeliveryAttemptRow(
        delivery_id=DELIVERY_ID,
        attempt=number,
        operation=operation,
        projection_version=projection_version,
        outcome=outcome,
    )


def test_preflight_checks_every_postgresql_table_privilege() -> None:
    assert FEISHU_TABLE_PRIVILEGES == (
        "SELECT",
        "INSERT",
        "UPDATE",
        "DELETE",
        "TRUNCATE",
        "REFERENCES",
        "TRIGGER",
    )
    assert len(FEISHU_TABLE_PRIVILEGES) * 6 == 42
    baseline = FeishuPreflightSnapshot(
        revision="0010_task011a_public_s1_audience",
        expected_mapping_count=3,
        active_mapping_count=3,
        grant_check_count=42,
        valid_grant_count=42,
        internal_target_valid=True,
        runtime_role_matches=True,
        outbound_disabled=True,
    )
    assert baseline.passed
    assert replace(baseline, valid_grant_count=41).passed is False
    assert replace(
        baseline,
        grant_check_count=24,
        valid_grant_count=24,
    ).passed is False


def test_repository_requires_successful_initial_then_strictly_newer_update() -> None:
    initial_only = [
        _attempt(
            1,
            operation="initial_reply_and_card",
            projection_version=1,
        )
    ]
    assert feishu_delivery_attempts_are_valid(
        [_delivery(attempts=1, projection_version=1)],
        initial_only,
    ) is False

    same_version_update = [
        *initial_only,
        _attempt(2, operation="update_card", projection_version=1),
    ]
    assert feishu_delivery_attempts_are_valid(
        [_delivery(attempts=2, projection_version=1)],
        same_version_update,
    ) is False

    valid = [
        _attempt(
            1,
            operation="initial_reply_and_card",
            projection_version=1,
            outcome="retry_scheduled",
        ),
        _attempt(
            2,
            operation="initial_reply_and_card",
            projection_version=1,
        ),
        _attempt(
            3,
            operation="update_card",
            projection_version=2,
            outcome="retry_scheduled",
        ),
        _attempt(4, operation="update_card", projection_version=2),
    ]
    assert feishu_delivery_attempts_are_valid(
        [_delivery(attempts=4, projection_version=2)],
        valid,
    ) is True


def test_repository_rejects_nonfinal_or_last_nonupdate_delivery() -> None:
    attempts = [
        _attempt(
            1,
            operation="initial_reply_and_card",
            projection_version=1,
        ),
        _attempt(2, operation="update_card", projection_version=2),
    ]
    nonfinal = _delivery(attempts=2, projection_version=2)
    nonfinal.stage = "composing"
    assert feishu_delivery_attempts_are_valid([nonfinal], attempts) is False

    last_initial = [
        _attempt(1, operation="update_card", projection_version=1),
        _attempt(
            2,
            operation="initial_reply_and_card",
            projection_version=2,
        ),
    ]
    assert feishu_delivery_attempts_are_valid(
        [_delivery(attempts=2, projection_version=2)],
        last_initial,
    ) is False


def test_repository_ingress_evidence_query_is_explicitly_accepted_text_only() -> None:
    statement = feishu_ingress_evidence_statement(
        _offline_target(),
        challenge_sha256="a" * 64,
        chat_type="group",
        chat_id="oc_offline_evidence_group",
        challenge_not_before=datetime(2026, 8, 11, tzinfo=UTC),
    )
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    compiled = str(
        statement.compile(
            dialect=dialect,
            compile_kwargs={"literal_binds": True},
        )
    ).lower()
    assert "feishu_ingress_events.status = 'command_submitted'" in compiled
    assert "feishu_ingress_events.decision_code = 'accepted'" in compiled
    assert "feishu_ingress_events.message_type = 'text'" in compiled
    assert "feishu_ingress_events.chat_type = 'group'" in compiled
    assert "feishu_ingress_events.chat_id = 'oc_offline_evidence_group'" in compiled


def _service(engine: AsyncEngine) -> FeishuProvisioningService:
    session_factory = create_session_factory(engine)
    return FeishuProvisioningService(
        cast(
            FeishuProvisioningUnitOfWorkFactory,
            lambda: SqlAlchemyFeishuProvisioningUnitOfWork(session_factory),
        )
    )


async def _target(engine: AsyncEngine, key: str) -> FeishuProvisioningTarget:
    seed = await seed_tenant(
        engine,
        key,
        classification_clearance="S1",
        role_codes=("feishu_reader",),
    )
    return FeishuProvisioningTarget(
        tenant_id=seed.tenant_id,
        user_id=seed.user_id,
        permission_scope_id=seed.scope_id,
        app_id=f"cli_{key}",
        tenant_key=f"tenant_{key}",
        user_open_id=f"ou_{key}_user",
        bot_open_id=f"ou_{key}_bot",
        group_chat_id=f"oc_{key}_group",
    )


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_provision_replay_mismatch_and_disable_are_fail_closed(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    target = replace(
        await _target(database_engine, "live-provision"),
        audience_mode=FeishuAudienceMode.TENANT_S1_PUBLIC,
    )
    service = _service(migration_engine)
    assert await service.provision(target) == FeishuBindingMutation(created_count=3)
    assert await service.provision(target) == FeishuBindingMutation(reused_count=3)

    with pytest.raises(FeishuProvisioningError, match="APP_BINDING_MISMATCH"):
        await service.provision(replace(target, tenant_key="tenant_mismatch"))

    assert await service.disable(target) == FeishuBindingMutation(disabled_count=3)
    assert await service.disable(target) == FeishuBindingMutation(reused_count=3)
    async with create_session_factory(migration_engine)() as session:
        counts = [
            int(await session.scalar(select(func.count()).select_from(model)) or 0)
            for model in (
                FeishuAppBindingRow,
                FeishuIdentityBindingRow,
                FeishuChatBindingRow,
            )
        ]
        statuses = {
            *(await session.scalars(select(FeishuAppBindingRow.status))),
            *(await session.scalars(select(FeishuIdentityBindingRow.status))),
            *(await session.scalars(select(FeishuChatBindingRow.status))),
        }
    assert counts == [1, 1, 1]
    assert statuses == {"disabled"}


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_preflight_proves_head_exact_mapping_and_minimum_runtime_grants(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
    postgres_urls: tuple[str, str, str],
) -> None:
    target = await _target(database_engine, "live-preflight")
    await _service(migration_engine).provision(target)
    _, _, runtime_role = postgres_urls
    snapshot = await _service(database_engine).preflight(
        target,
        runtime_role=runtime_role,
        outbound_disabled=True,
    )
    assert snapshot.passed
    assert snapshot.revision == "0010_task011a_public_s1_audience"
    assert snapshot.active_mapping_count == 3
    assert snapshot.valid_grant_count == snapshot.grant_check_count == 42


@pytest.mark.postgres
@pytest.mark.usefixtures("clean_database")
async def test_message_inspection_fails_closed_until_both_challenges_exist(
    database_engine: AsyncEngine,
    migration_engine: AsyncEngine,
) -> None:
    target = await _target(database_engine, "live-message")
    await _service(migration_engine).provision(target)
    snapshot = await _service(database_engine).message_evidence(
        target,
        direct_challenge_sha256=content_sha256("TASK011A-LIVE-DIRECT:" + "a" * 32),
        group_challenge_sha256=content_sha256("TASK011A-LIVE-GROUP:" + "b" * 32),
        challenge_not_before=datetime.now(UTC),
    )
    assert snapshot.passed is False
    assert snapshot.direct.ingress_count == 0
    assert snapshot.group.ingress_count == 0

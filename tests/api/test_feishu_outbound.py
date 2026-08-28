"""Zero-network delivery proofs for the TASK-011A outbound card slice."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4, uuid5

import pytest
from pydantic import ValidationError

from contracts.feishu import (
    FeishuCardDeliveryOperation,
    FeishuCardDeliveryStatus,
    FeishuCardOutcome,
    FeishuCardProjection,
    FeishuCardStage,
)
from contracts.orchestration import AssistantPayloadStatus
from contracts.scoring_slice import BaseTierMeasurementV1
from imaging_domain.feishu_outbound import (
    FEISHU_CARD_DELIVERY_NAMESPACE,
    FeishuCardDeliveryError,
    FeishuCardDispatcher,
    FeishuCardProjector,
    FeishuDispatcherCrash,
    build_authorized_result_basis,
)
from imaging_domain.feishu_outbound_persistence import (
    AuthorizedFeishuResultSnapshot,
    FeishuCardDeliveryAttemptRecord,
    FeishuCardDeliveryClaim,
    FeishuCardDeliveryRecord,
    FeishuCardSendReceipt,
    FeishuOutboundUnitOfWorkFactory,
    FeishuProjectionBacklogStats,
)
from imaging_domain.feishu_worker import FeishuOutboundWorker, FeishuWorkerCycleResult
from imaging_domain.formal_persistence import PublicEventRecord
from imaging_domain.persistence import RepositoryError
from imaging_domain.scoring_slice import build_base_tier_result
from provider_adapters.feishu_delivery_fake import FakeFeishuCardClient
from provider_adapters.feishu_sdk import AsyncioThreadBridge
from scripts import run_feishu_worker as worker_entrypoint


class _Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 8, 11, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += timedelta(seconds=seconds)


class _Events:
    def __init__(self, records: list[PublicEventRecord]) -> None:
        self.records = records

    async def list_for_conversation(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        last_event_id: UUID | None,
        limit: int,
    ) -> Sequence[PublicEventRecord]:
        matching = [
            record
            for record in self.records
            if record.tenant_id == tenant_id and record.aggregate_id == conversation_id
        ]
        if last_event_id is not None:
            index = next(
                index for index, record in enumerate(matching) if record.id == last_event_id
            )
            matching = matching[index + 1 :]
        return matching[:limit]


class _OutboundRepository:
    def __init__(self, *, clock: _Clock) -> None:
        self.clock = clock
        self.active = True
        self.delivery: FeishuCardDeliveryRecord | None = None
        self.snapshots: dict[UUID, AuthorizedFeishuResultSnapshot] = {}
        self.attempts: list[FeishuCardDeliveryAttemptRecord] = []
        self.tenant_id = uuid4()
        self.ingress_id = uuid4()
        self.command_id = uuid4()
        self.conversation_id = uuid4()
        self.projectable_ingress_ids: list[UUID] = []
        self.cursor_advances: list[UUID] = []

    async def list_projectable_ingress_ids(self, *, limit: int) -> tuple[UUID, ...]:
        return tuple(self.projectable_ingress_ids[:limit])

    async def inspect_projectable_backlog(self) -> FeishuProjectionBacklogStats:
        return FeishuProjectionBacklogStats(
            depth=len(self.projectable_ingress_ids),
            oldest_received_at=self.clock() if self.projectable_ingress_ids else None,
        )

    async def claim_projectable_ingress(self, *, ingress_id: UUID) -> bool:
        if not self.active or ingress_id != self.ingress_id:
            return False
        if self.projectable_ingress_ids:
            if ingress_id not in self.projectable_ingress_ids:
                return False
            self.projectable_ingress_ids.remove(ingress_id)
        return True

    async def ensure_delivery(
        self,
        *,
        ingress_id: UUID,
        now: datetime,
        max_attempts: int,
    ) -> FeishuCardDeliveryRecord | None:
        if not self.active or ingress_id != self.ingress_id:
            return None
        if self.delivery is None:
            from imaging_domain.feishu_outbound import build_initial_feishu_card_projection

            self.delivery = FeishuCardDeliveryRecord(
                id=uuid5(FEISHU_CARD_DELIVERY_NAMESPACE, f"delivery:{ingress_id}"),
                tenant_id=self.tenant_id,
                ingress_id=ingress_id,
                command_id=self.command_id,
                conversation_id=self.conversation_id,
                app_id="cli_synthetic",
                source_message_id="om_synthetic",
                trace_id="trace-synthetic",
                request_id=str(self.command_id),
                reply_idempotency_key=uuid5(FEISHU_CARD_DELIVERY_NAMESPACE, f"reply:{ingress_id}"),
                card_idempotency_key=uuid5(FEISHU_CARD_DELIVERY_NAMESPACE, f"card:{ingress_id}"),
                stage=FeishuCardStage.QUEUED,
                projection_version=1,
                projection=build_initial_feishu_card_projection(
                    trace_id="trace-synthetic", request_id=str(self.command_id)
                ),
                last_public_event_id=None,
                status=FeishuCardDeliveryStatus.PENDING,
                attempt=0,
                max_attempts=max_attempts,
                next_attempt_at=now,
                lease_owner=None,
                lease_until=None,
                lease_token=None,
                initial_reply_message_id=None,
                card_message_id=None,
                initial_delivery_started_at=None,
                initial_sent_at=None,
                last_attempt_at=None,
                last_delivered_at=None,
                terminal_code=None,
                terminal_at=None,
                manual_replay_at=None,
                created_at=now,
                updated_at=now,
            )
        return self.delivery

    async def list_deliveries(self, *, ingress_id: UUID) -> tuple[FeishuCardDeliveryRecord, ...]:
        if self.delivery is None or ingress_id != self.delivery.ingress_id:
            return ()
        return (self.delivery,)

    async def apply_projection(
        self,
        *,
        delivery_id: UUID,
        public_event_id: UUID,
        stage: FeishuCardStage,
        projection: object,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        assert self.delivery is not None and self.delivery.id == delivery_id
        current = self.delivery
        if current.last_public_event_id == public_event_id:
            return current
        rank = list(FeishuCardStage).index(stage)
        current_rank = list(FeishuCardStage).index(current.stage)
        if current.status is FeishuCardDeliveryStatus.TERMINAL or rank < current_rank:
            self.delivery = replace(current, last_public_event_id=public_event_id, updated_at=now)
            return self.delivery
        typed_projection = cast(FeishuCardProjection, projection)
        if current.stage == stage and current.projection == typed_projection:
            self.delivery = replace(current, last_public_event_id=public_event_id, updated_at=now)
            return self.delivery
        status = (
            FeishuCardDeliveryStatus.PENDING
            if current.status is not FeishuCardDeliveryStatus.LEASED
            else current.status
        )
        self.delivery = replace(
            current,
            stage=stage,
            projection_version=current.projection_version + 1,
            projection=typed_projection,
            last_public_event_id=public_event_id,
            status=status,
            next_attempt_at=now,
            updated_at=now,
        )
        return self.delivery

    async def advance_public_event_cursor(
        self,
        *,
        delivery_id: UUID,
        public_event_id: UUID,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        assert self.delivery is not None and self.delivery.id == delivery_id
        self.cursor_advances.append(public_event_id)
        self.delivery = replace(self.delivery, last_public_event_id=public_event_id, updated_at=now)
        return self.delivery

    async def load_authorized_snapshot(
        self,
        *,
        delivery: FeishuCardDeliveryRecord,
        assistant_message_id: UUID,
    ) -> AuthorizedFeishuResultSnapshot | None:
        assert delivery.id == (self.delivery.id if self.delivery is not None else None)
        return self.snapshots.get(assistant_message_id)

    async def claim_next(
        self,
        *,
        worker_id: str,
        now: datetime,
        lease_seconds: float,
    ) -> FeishuCardDeliveryClaim | None:
        current = self.delivery
        if current is None:
            return None
        available = (
            current.status in {FeishuCardDeliveryStatus.PENDING, FeishuCardDeliveryStatus.RETRYABLE}
            and current.next_attempt_at <= now
            and current.attempt < current.max_attempts
        ) or (
            current.status is FeishuCardDeliveryStatus.LEASED
            and current.lease_until is not None
            and current.lease_until <= now
        )
        if not available:
            return None
        if (
            current.status is FeishuCardDeliveryStatus.LEASED
            and current.attempt >= current.max_attempts
        ):
            self.delivery = replace(
                current,
                status=FeishuCardDeliveryStatus.TERMINAL,
                lease_owner=None,
                lease_until=None,
                lease_token=None,
                terminal_code="FEISHU_DELIVERY_OUTCOME_UNKNOWN",
                terminal_at=now,
                updated_at=now,
            )
            self.attempts.append(
                FeishuCardDeliveryAttemptRecord(
                    id=uuid4(),
                    delivery_id=current.id,
                    operation=(
                        FeishuCardDeliveryOperation.INITIAL_REPLY_AND_CARD
                        if current.card_message_id is None
                        else FeishuCardDeliveryOperation.UPDATE_CARD
                    ),
                    projection_version=current.projection_version,
                    attempt=current.attempt,
                    outcome="terminal",
                    failure_code="FEISHU_DELIVERY_OUTCOME_UNKNOWN",
                    occurred_at=now,
                )
            )
            return None
        token = uuid4()
        self.delivery = replace(
            current,
            status=FeishuCardDeliveryStatus.LEASED,
            attempt=current.attempt + 1,
            lease_owner=worker_id,
            lease_until=now + timedelta(seconds=lease_seconds),
            lease_token=token,
            last_attempt_at=now,
            initial_delivery_started_at=(
                now
                if current.card_message_id is None and current.initial_delivery_started_at is None
                else current.initial_delivery_started_at
            ),
            updated_at=now,
        )
        return FeishuCardDeliveryClaim(delivery=self.delivery, lease_token=token)

    async def mark_succeeded(
        self,
        *,
        claim: FeishuCardDeliveryClaim,
        receipt: FeishuCardSendReceipt,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        current = self._claim_current(claim)
        initial = claim.delivery.card_message_id is None
        self.delivery = replace(
            current,
            status=(
                FeishuCardDeliveryStatus.PENDING
                if current.projection_version > claim.delivery.projection_version
                else FeishuCardDeliveryStatus.DELIVERED
            ),
            lease_owner=None,
            lease_until=None,
            lease_token=None,
            initial_reply_message_id=(
                receipt.reply_message_id if initial else current.initial_reply_message_id
            ),
            card_message_id=receipt.card_message_id,
            initial_sent_at=now if initial else current.initial_sent_at,
            last_delivered_at=now,
            next_attempt_at=now,
            updated_at=now,
        )
        self._append_attempt(claim, "succeeded", None, now)
        return self.delivery

    async def mark_failure(
        self,
        *,
        claim: FeishuCardDeliveryClaim,
        failure_code: str,
        retry_at: datetime | None,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        current = self._claim_current(claim)
        terminal = retry_at is None
        self.delivery = replace(
            current,
            status=(
                FeishuCardDeliveryStatus.TERMINAL
                if terminal
                else FeishuCardDeliveryStatus.RETRYABLE
            ),
            lease_owner=None,
            lease_until=None,
            lease_token=None,
            next_attempt_at=current.next_attempt_at if terminal else cast(datetime, retry_at),
            terminal_code=failure_code if terminal else None,
            terminal_at=now if terminal else None,
            updated_at=now,
        )
        self._append_attempt(
            claim, "terminal" if terminal else "retry_scheduled", failure_code, now
        )
        return self.delivery

    async def replay_terminal(
        self,
        *,
        delivery_id: UUID,
        now: datetime,
    ) -> FeishuCardDeliveryRecord | None:
        current = self.delivery
        if (
            current is None
            or current.id != delivery_id
            or current.status is not FeishuCardDeliveryStatus.TERMINAL
            or current.terminal_code != "RETRY_EXHAUSTED"
        ):
            return None
        self.delivery = replace(
            current,
            status=FeishuCardDeliveryStatus.RETRYABLE,
            max_attempts=current.attempt + 5,
            next_attempt_at=now,
            terminal_code=None,
            terminal_at=None,
            manual_replay_at=now,
            updated_at=now,
        )
        return self.delivery

    async def list_attempts(
        self, *, delivery_id: UUID
    ) -> tuple[FeishuCardDeliveryAttemptRecord, ...]:
        return tuple(item for item in self.attempts if item.delivery_id == delivery_id)

    def _claim_current(self, claim: FeishuCardDeliveryClaim) -> FeishuCardDeliveryRecord:
        assert self.delivery is not None
        assert self.delivery.id == claim.delivery.id
        assert self.delivery.lease_token == claim.lease_token
        return self.delivery

    def _append_attempt(
        self,
        claim: FeishuCardDeliveryClaim,
        outcome: str,
        failure_code: str | None,
        now: datetime,
    ) -> None:
        self.attempts.append(
            FeishuCardDeliveryAttemptRecord(
                id=uuid4(),
                delivery_id=claim.delivery.id,
                operation=(
                    FeishuCardDeliveryOperation.INITIAL_REPLY_AND_CARD
                    if claim.delivery.card_message_id is None
                    else FeishuCardDeliveryOperation.UPDATE_CARD
                ),
                projection_version=claim.delivery.projection_version,
                attempt=claim.delivery.attempt,
                outcome=outcome,
                failure_code=failure_code,
                occurred_at=now,
            )
        )


class _UnitOfWork:
    def __init__(self, *, events: _Events, outbound: _OutboundRepository) -> None:
        self.events = events
        self.feishu_outbound = outbound

    async def __aenter__(self) -> _UnitOfWork:
        return self

    async def __aexit__(self, *args: object) -> None:
        del args

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _factory(*, events: _Events, outbound: _OutboundRepository) -> FeishuOutboundUnitOfWorkFactory:
    return cast(
        FeishuOutboundUnitOfWorkFactory,
        lambda: _UnitOfWork(events=events, outbound=outbound),
    )


def _event(
    *,
    outbound: _OutboundRepository,
    event_type: str,
    status: str,
    resource_refs: list[str] | None = None,
    stage: str | None = None,
    correlation_id: UUID | None = None,
) -> PublicEventRecord:
    payload: dict[str, object] = {
        "status": status,
        "correlationId": str(correlation_id or outbound.command_id),
        "resourceRefs": resource_refs or [str(outbound.command_id)],
    }
    if stage is not None:
        payload["progress"] = {"stage": stage}
        if stage == "composing":
            payload["progress"] = {
                "stage": stage,
                "intent": "general_qa",
                "basis": "controlled_status",
            }
    return PublicEventRecord(
        id=uuid4(),
        tenant_id=outbound.tenant_id,
        aggregate_id=outbound.conversation_id,
        event_type=event_type,
        payload=payload,
        created_at=outbound.clock(),
    )


@pytest.mark.asyncio
async def test_projector_coalesces_contiguous_unrelated_cursor_advances() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    unrelated = uuid4()
    records = [
        _event(
            outbound=outbound,
            event_type="conversation.analysis.started",
            status="running",
            correlation_id=unrelated,
        )
        for _ in range(100)
    ]
    records.append(
        _event(
            outbound=outbound,
            event_type="conversation.message.accepted",
            status="queued",
        )
    )
    records.extend(
        _event(
            outbound=outbound,
            event_type="conversation.analysis.started",
            status="running",
            correlation_id=unrelated,
        )
        for _ in range(99)
    )
    projected = await FeishuCardProjector(
        _factory(events=_Events(records), outbound=outbound),
        now=clock,
    ).project_ingress(ingress_id=outbound.ingress_id)

    assert projected is not None
    assert projected.last_public_event_id == records[-1].id
    assert outbound.cursor_advances == [records[99].id, records[-1].id]


def test_result_basis_is_deterministic_from_authorized_snapshot_items_only() -> None:
    result = build_base_tier_result(
        tenant_id=UUID("11111111-1111-4111-8111-111111111111"),
        owner_user_id=UUID("22222222-2222-4222-8222-222222222222"),
        permission_scope_id=UUID("33333333-3333-4333-8333-333333333333"),
        classification="S1",
        query_kind="score",
        title="CN5C AG23 基础档位",
        measurements=[
            BaseTierMeasurementV1(
                measurement_id="measurement-cn5c-run-1",
                subject="CN5C",
                run_label="第 1 轮",
                maximum_dropped_frames=1,
                source_cell="X23",
                source_text_hash="0" * 64,
            ),
            BaseTierMeasurementV1(
                measurement_id="measurement-cn5c-run-2",
                subject="CN5C",
                run_label="第 2 轮",
                maximum_dropped_frames=1,
                source_cell="Y23",
                source_text_hash="1" * 64,
            ),
        ],
        generated_at=datetime(2026, 8, 13, tzinfo=UTC),
    )

    assert build_authorized_result_basis(result) == ("CN5C · AG23 基础档位 · 2 个有效轮次",)
    unavailable = result.model_copy(
        update={
            "items": [
                item.model_copy(
                    update={
                        "availability": "score_unavailable",
                        "base_tier_score": None,
                        "unavailable_reason": "missing_measurement",
                    }
                )
                for item in result.items
            ]
        }
    )
    assert build_authorized_result_basis(unavailable) == ()


@pytest.mark.asyncio
async def test_card_projector_and_dispatcher_use_public_events_for_direct_and_group() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    events = _Events(
        [
            _event(
                outbound=outbound,
                event_type="conversation.message.accepted",
                status="queued",
            )
        ]
    )
    client = FakeFeishuCardClient()
    factory = _factory(events=events, outbound=outbound)
    projector = FeishuCardProjector(factory, now=clock)
    dispatcher = FeishuCardDispatcher(factory, client, enabled=True, now=clock)

    initial = await projector.project_ingress(ingress_id=outbound.ingress_id)
    assert initial is not None and initial.stage is FeishuCardStage.QUEUED
    delivered = await dispatcher.dispatch_once()
    assert delivered is not None and delivered.card_message_id is not None
    assert client.calls[0].operation == "initial_reply_and_card"
    assert client.calls[0].source_message_id == "om_synthetic"

    clock.advance(1)
    events.records.append(
        _event(
            outbound=outbound,
            event_type="conversation.analysis.started",
            status="running",
            stage="understanding",
        )
    )
    progress = await projector.project_ingress(ingress_id=outbound.ingress_id)
    assert progress is not None and progress.stage is FeishuCardStage.UNDERSTANDING
    await dispatcher.dispatch_once()
    assert [call.operation for call in client.calls] == ["initial_reply_and_card", "update_card"]

    clock.advance(1)
    assistant_message_id = uuid4()
    outbound.snapshots[assistant_message_id] = AuthorizedFeishuResultSnapshot(
        markdown="Approved public answer.",
        business_status=AssistantPayloadStatus.OK,
        citation_ids=("citation-approved",),
        result_basis=("CN5C · AG23 基础档位 · 2 个有效轮次",),
        result_refs=("result-approved",),
        limitations=("No unapproved score is shown.",),
    )
    events.records.append(
        _event(
            outbound=outbound,
            event_type="conversation.answer.completed",
            status="succeeded",
            resource_refs=[str(assistant_message_id), str(outbound.command_id)],
        )
    )
    final = await projector.project_ingress(ingress_id=outbound.ingress_id)
    assert final is not None and final.stage is FeishuCardStage.FINAL
    assert final.projection.outcome is FeishuCardOutcome.SUCCEEDED
    assert final.projection.public_markdown == "Approved public answer."
    assert final.projection.citation_ids == ["citation-approved"]
    assert final.projection.result_basis == ["CN5C · AG23 基础档位 · 2 个有效轮次"]
    assert final.projection.result_refs == ["result-approved"]
    await dispatcher.dispatch_once()
    assert client.calls[-1].operation == "update_card"
    assert client.calls[-1].projection.stage is FeishuCardStage.FINAL


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("business_status", "expected_outcome", "expected_title"),
    [
        (AssistantPayloadStatus.OK, FeishuCardOutcome.SUCCEEDED, "处理结果"),
        (AssistantPayloadStatus.INSUFFICIENT, FeishuCardOutcome.INSUFFICIENT, "处理结果"),
        (AssistantPayloadStatus.CONFLICT, FeishuCardOutcome.INSUFFICIENT, "处理结果"),
        (AssistantPayloadStatus.FAILED, FeishuCardOutcome.FAILED, "处理未完成"),
    ],
)
async def test_completed_delivery_uses_formal_business_status_for_card_style(
    business_status: AssistantPayloadStatus,
    expected_outcome: FeishuCardOutcome,
    expected_title: str,
) -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    assistant_message_id = uuid4()
    outbound.snapshots[assistant_message_id] = AuthorizedFeishuResultSnapshot(
        markdown=(
            "本次处理未完成，请稍后重试。"
            if business_status is AssistantPayloadStatus.FAILED
            else "受控业务结果。"
        ),
        business_status=business_status,
        citation_ids=(),
        result_basis=(),
        result_refs=(),
        limitations=(),
    )
    events = _Events(
        [
            _event(
                outbound=outbound,
                event_type="conversation.answer.completed",
                status="succeeded",
                resource_refs=[str(assistant_message_id)],
            )
        ]
    )

    projected = await FeishuCardProjector(
        _factory(events=events, outbound=outbound), now=clock
    ).project_ingress(ingress_id=outbound.ingress_id)

    assert projected is not None
    assert projected.projection.outcome is expected_outcome
    assert projected.projection.title == expected_title


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event_type", "expected_outcome", "expected_title"),
    [
        (
            "conversation.answer.completed",
            FeishuCardOutcome.INSUFFICIENT,
            "暂无公开结果",
        ),
        ("conversation.answer.failed", FeishuCardOutcome.FAILED, "处理未完成"),
    ],
)
async def test_final_projection_distinguishes_success_from_no_result_and_failure(
    event_type: str,
    expected_outcome: FeishuCardOutcome,
    expected_title: str,
) -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    events = _Events(
        [
            _event(
                outbound=outbound,
                event_type=event_type,
                status=("succeeded" if event_type.endswith("completed") else "failed"),
            )
        ]
    )
    factory = _factory(events=events, outbound=outbound)
    projected = await FeishuCardProjector(factory, now=clock).project_ingress(
        ingress_id=outbound.ingress_id
    )
    assert projected is not None
    assert projected.projection.stage is FeishuCardStage.FINAL
    assert projected.projection.outcome is expected_outcome
    assert projected.projection.title == expected_title
    assert projected.projection.result_refs == []


@pytest.mark.asyncio
async def test_out_of_order_events_cannot_regress_card_stage_or_overwrite_final() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    events = _Events([])
    projector = FeishuCardProjector(_factory(events=events, outbound=outbound), now=clock)
    await projector.project_ingress(ingress_id=outbound.ingress_id)
    events.records.extend(
        [
            _event(
                outbound=outbound,
                event_type="conversation.answer.composing",
                status="running",
                stage="composing",
            ),
            _event(
                outbound=outbound,
                event_type="conversation.retrieval.started",
                status="running",
                stage="retrieving",
            ),
        ]
    )
    projected = await projector.project_ingress(ingress_id=outbound.ingress_id)
    assert projected is not None and projected.stage is FeishuCardStage.COMPOSING
    assert projected.last_public_event_id == events.records[-1].id

    events.records.append(
        _event(
            outbound=outbound,
            event_type="conversation.answer.completed",
            status="succeeded",
        )
    )
    final = await projector.project_ingress(ingress_id=outbound.ingress_id)
    assert final is not None and final.stage is FeishuCardStage.FINAL
    original = final.projection
    events.records.append(
        _event(
            outbound=outbound,
            event_type="conversation.answer.composing",
            status="running",
            stage="composing",
        )
    )
    unchanged = await projector.project_ingress(ingress_id=outbound.ingress_id)
    assert unchanged is not None and unchanged.projection == original


@pytest.mark.asyncio
async def test_concurrent_workers_and_restart_after_send_use_stable_platform_uuid() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    events = _Events([])
    factory = _factory(events=events, outbound=outbound)
    await FeishuCardProjector(factory, now=clock).project_ingress(ingress_id=outbound.ingress_id)
    client = FakeFeishuCardClient()
    first = FeishuCardDispatcher(factory, client, enabled=True, now=clock, worker_id="first")
    second = FeishuCardDispatcher(factory, client, enabled=True, now=clock, worker_id="second")
    first_result, second_result = await asyncio.gather(
        first.dispatch_once(), second.dispatch_once()
    )
    assert [result is not None for result in (first_result, second_result)].count(True) == 1
    assert len(client.calls) == 1

    clock.advance(1)
    crash_outbound = _OutboundRepository(clock=clock)
    crash_factory = _factory(events=_Events([]), outbound=crash_outbound)
    await FeishuCardProjector(crash_factory, now=clock).project_ingress(
        ingress_id=crash_outbound.ingress_id
    )
    crashed = FeishuCardDispatcher(
        crash_factory,
        client,
        enabled=True,
        now=clock,
        after_platform_success=lambda claim, receipt: _crash(claim, receipt),
    )
    with pytest.raises(FeishuDispatcherCrash):
        await crashed.dispatch_once()
    calls_after_crash = len(client.calls)
    clock.advance(31)
    recovered = await FeishuCardDispatcher(
        crash_factory, client, enabled=True, now=clock
    ).dispatch_once()
    assert recovered is not None and recovered.card_message_id is not None
    assert len(client.calls) == calls_after_crash


async def _crash(claim: FeishuCardDeliveryClaim, receipt: FeishuCardSendReceipt) -> None:
    del claim, receipt
    raise FeishuDispatcherCrash


@pytest.mark.asyncio
async def test_initial_delivery_after_platform_idempotency_window_fails_closed() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    factory = _factory(events=_Events([]), outbound=outbound)
    await FeishuCardProjector(factory, now=clock).project_ingress(ingress_id=outbound.ingress_id)
    client = FakeFeishuCardClient()
    crashed = FeishuCardDispatcher(
        factory,
        client,
        enabled=True,
        now=clock,
        after_platform_success=_crash,
    )
    with pytest.raises(FeishuDispatcherCrash):
        await crashed.dispatch_once()
    assert len(client.calls) == 1

    clock.advance(60 * 60 + 1)
    terminal = await FeishuCardDispatcher(factory, client, enabled=True, now=clock).dispatch_once()
    assert terminal is not None
    assert terminal.status is FeishuCardDeliveryStatus.TERMINAL
    assert terminal.terminal_code == "FEISHU_DELIVERY_OUTCOME_UNKNOWN"
    assert len(client.calls) == 1
    assert outbound.attempts[-1].outcome == "terminal"


@pytest.mark.asyncio
async def test_expired_final_attempt_becomes_auditable_unknown_terminal() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    factory = _factory(events=_Events([]), outbound=outbound)
    await FeishuCardProjector(factory, now=clock, max_attempts=1).project_ingress(
        ingress_id=outbound.ingress_id
    )
    client = FakeFeishuCardClient()
    with pytest.raises(FeishuDispatcherCrash):
        await FeishuCardDispatcher(
            factory,
            client,
            enabled=True,
            now=clock,
            after_platform_success=_crash,
        ).dispatch_once()
    clock.advance(31)
    recovered = await FeishuCardDispatcher(factory, client, enabled=True, now=clock).dispatch_once()
    assert recovered is None
    assert outbound.delivery is not None
    assert outbound.delivery.status is FeishuCardDeliveryStatus.TERMINAL
    assert outbound.delivery.terminal_code == "FEISHU_DELIVERY_OUTCOME_UNKNOWN"
    assert outbound.attempts[-1].failure_code == "FEISHU_DELIVERY_OUTCOME_UNKNOWN"


@pytest.mark.asyncio
async def test_retry_terminal_replay_and_disabled_profile_are_bounded_and_auditable() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    events = _Events([])
    factory = _factory(events=events, outbound=outbound)
    await FeishuCardProjector(factory, now=clock, max_attempts=2).project_ingress(
        ingress_id=outbound.ingress_id
    )
    client = FakeFeishuCardClient()
    disabled = FeishuCardDispatcher(factory, client, enabled=False, now=clock)
    assert await disabled.dispatch_once() is None
    assert not client.calls

    dispatcher = FeishuCardDispatcher(
        factory, client, enabled=True, now=clock, random_source=lambda: 0.5
    )
    client.queue_failure("FEISHU_SERVER_ERROR")
    retry = await dispatcher.dispatch_once()
    assert retry is not None and retry.status is FeishuCardDeliveryStatus.RETRYABLE
    clock.advance(2)
    client.queue_failure("FEISHU_SERVER_ERROR")
    terminal = await dispatcher.dispatch_once()
    assert terminal is not None
    assert terminal.status is FeishuCardDeliveryStatus.TERMINAL
    assert terminal.terminal_code == "RETRY_EXHAUSTED"
    assert [item.outcome for item in outbound.attempts] == ["retry_scheduled", "terminal"]
    replayed = await dispatcher.replay_terminal(delivery_id=terminal.id)
    assert replayed is not None and replayed.status is FeishuCardDeliveryStatus.RETRYABLE

    client.queue_failure("FEISHU_PERMISSION_DENIED")
    denied = await dispatcher.dispatch_once()
    assert denied is not None and denied.status is FeishuCardDeliveryStatus.TERMINAL
    assert await dispatcher.replay_terminal(delivery_id=denied.id) is None


@pytest.mark.asyncio
async def test_fake_client_enforces_update_rate_and_window_without_network() -> None:
    clock = _Clock()
    client = FakeFeishuCardClient()
    from imaging_domain.feishu_outbound import build_initial_feishu_card_projection

    card = build_initial_feishu_card_projection(trace_id="trace", request_id="request")
    oversized_bypass = FeishuCardProjection.model_construct(
        stage=FeishuCardStage.FINAL,
        title="Synthetic",
        public_markdown="测" * 8_000,
        trace_id="trace",
        request_id="request",
        citation_ids=[],
        result_refs=[],
        limitations=["限" * 500 for _ in range(20)],
    )
    with pytest.raises(ValidationError, match="30KB"):
        await client.reply_with_initial_card(
            app_id="cli_synthetic",
            source_message_id="om_synthetic",
            reply_idempotency_key=uuid4(),
            card_idempotency_key=uuid4(),
            projection=oversized_bypass,
            now=clock(),
        )
    receipt = await client.reply_with_initial_card(
        app_id="cli_synthetic",
        source_message_id="om_synthetic",
        reply_idempotency_key=uuid4(),
        card_idempotency_key=uuid4(),
        projection=card,
        now=clock(),
    )
    with pytest.raises(FeishuCardDeliveryError, match="FEISHU_RATE_LIMITED"):
        await client.update_card(
            app_id="cli_synthetic",
            card_message_id=receipt.card_message_id,
            update_idempotency_key=uuid4(),
            projection=card,
            initial_sent_at=clock(),
            now=clock(),
        )
    clock.advance(14 * 24 * 60 * 60 + 1)
    with pytest.raises(FeishuCardDeliveryError, match="FEISHU_UPDATE_WINDOW_EXPIRED"):
        await client.update_card(
            app_id="cli_synthetic",
            card_message_id=receipt.card_message_id,
            update_idempotency_key=uuid4(),
            projection=card,
            initial_sent_at=datetime(2026, 8, 11, 1, tzinfo=UTC),
            now=clock(),
        )


@pytest.mark.asyncio
async def test_autonomous_worker_discovers_projects_dispatches_and_restarts_once() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    outbound.projectable_ingress_ids.append(outbound.ingress_id)
    events = _Events(
        [
            _event(
                outbound=outbound,
                event_type="conversation.message.accepted",
                status="queued",
            )
        ]
    )
    client = FakeFeishuCardClient()
    factory = _factory(events=events, outbound=outbound)
    worker = FeishuOutboundWorker(
        factory,
        FeishuCardProjector(factory, now=clock),
        FeishuCardDispatcher(factory, client, enabled=True, now=clock),
        enabled=True,
        batch_size=5,
        poll_interval_seconds=0.05,
    )

    first = await worker.run_once()
    assert first.projected == 1
    assert first.dispatched == 1
    assert len(client.calls) == 1

    outbound.projectable_ingress_ids.clear()
    restarted = await worker.run_once()
    assert restarted.projected == 0
    assert restarted.dispatched == 0
    assert len(client.calls) == 1


class _FailingClaimedProjector:
    async def project_claimed_ingress(self, **kwargs: object) -> None:
        del kwargs
        await asyncio.sleep(0.02)
        raise RepositoryError("PROJECTION_FAILED", "synthetic projection failure")


class _FailingDispatcher:
    async def dispatch_once(self) -> None:
        await asyncio.sleep(0.02)
        raise RepositoryError("DELIVERY_FAILED", "synthetic delivery failure")


@pytest.mark.asyncio
async def test_projection_failure_does_not_block_already_ready_delivery_dispatch() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    factory = _factory(events=_Events([]), outbound=outbound)
    await FeishuCardProjector(factory, now=clock).project_ingress(ingress_id=outbound.ingress_id)
    outbound.projectable_ingress_ids.append(outbound.ingress_id)
    client = FakeFeishuCardClient()
    worker = FeishuOutboundWorker(
        factory,
        cast(Any, _FailingClaimedProjector()),
        FeishuCardDispatcher(factory, client, enabled=True, now=clock),
        enabled=True,
    )

    with pytest.raises(RepositoryError, match="synthetic projection failure"):
        await worker.run_once()
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_dispatch_failure_does_not_rollback_independent_projection() -> None:
    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    outbound.projectable_ingress_ids.append(outbound.ingress_id)
    factory = _factory(events=_Events([]), outbound=outbound)
    worker = FeishuOutboundWorker(
        factory,
        FeishuCardProjector(factory, now=clock),
        cast(Any, _FailingDispatcher()),
        enabled=True,
    )

    with pytest.raises(RepositoryError, match="synthetic delivery failure"):
        await worker.run_once()
    assert outbound.delivery is not None


class _SequencedProjectableRepository(_OutboundRepository):
    def __init__(
        self,
        *,
        clock: _Clock,
        outcomes: list[BaseException | None],
    ) -> None:
        super().__init__(clock=clock)
        self.outcomes = outcomes
        self.calls = 0

    async def list_projectable_ingress_ids(self, *, limit: int) -> tuple[UUID, ...]:
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        return await super().list_projectable_ingress_ids(limit=limit)


async def _wait_for_repository_calls(
    repository: _SequencedProjectableRepository,
    expected: int,
) -> None:
    for _ in range(500):
        if repository.calls >= expected:
            return
        await asyncio.sleep(0.001)
    raise AssertionError("repository call was not observed")


@pytest.mark.asyncio
async def test_outbound_worker_recovers_only_bounded_retryable_repository_errors() -> None:
    clock = _Clock()

    def retryable() -> RepositoryError:
        return RepositoryError(
            "REPOSITORY_UNAVAILABLE",
            "synthetic unavailable",
            retryable=True,
        )

    outbound = _SequencedProjectableRepository(
        clock=clock,
        outcomes=[retryable(), None, retryable(), None],
    )
    factory = _factory(events=_Events([]), outbound=outbound)
    worker = FeishuOutboundWorker(
        factory,
        FeishuCardProjector(factory, now=clock),
        FeishuCardDispatcher(
            factory,
            FakeFeishuCardClient(),
            enabled=True,
            now=clock,
        ),
        enabled=True,
        poll_interval_seconds=60.0,
        repository_retry_budget=1,
        repository_retry_base_seconds=0.01,
        repository_retry_max_seconds=0.01,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_forever(stop))
    await _wait_for_repository_calls(outbound, 2)
    worker.wake()
    await _wait_for_repository_calls(outbound, 4)
    stop.set()
    worker.wake()
    await asyncio.wait_for(task, timeout=0.2)
    assert outbound.calls == 4


@pytest.mark.asyncio
async def test_outbound_worker_exhausts_retry_budget_with_original_fixed_error() -> None:
    clock = _Clock()
    failures: list[BaseException | None] = [
        RepositoryError(
            "REPOSITORY_UNAVAILABLE",
            "synthetic unavailable",
            retryable=True,
        )
        for _ in range(2)
    ]
    outbound = _SequencedProjectableRepository(clock=clock, outcomes=failures)
    factory = _factory(events=_Events([]), outbound=outbound)
    worker = FeishuOutboundWorker(
        factory,
        FeishuCardProjector(factory, now=clock),
        FeishuCardDispatcher(
            factory,
            FakeFeishuCardClient(),
            enabled=True,
            now=clock,
        ),
        enabled=True,
        repository_retry_budget=1,
        repository_retry_base_seconds=0.01,
        repository_retry_max_seconds=0.01,
    )
    with pytest.raises(RepositoryError) as caught:
        await worker.run_forever(asyncio.Event())
    assert caught.value.code == "REPOSITORY_UNAVAILABLE"
    assert outbound.calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        RepositoryError("REPOSITORY_INVALID", "synthetic invalid"),
        RuntimeError("synthetic unknown failure"),
    ],
)
async def test_outbound_worker_does_not_retry_nonretryable_or_unknown_errors(
    failure: BaseException,
) -> None:
    clock = _Clock()
    outbound = _SequencedProjectableRepository(clock=clock, outcomes=[failure])
    factory = _factory(events=_Events([]), outbound=outbound)
    worker = FeishuOutboundWorker(
        factory,
        FeishuCardProjector(factory, now=clock),
        FeishuCardDispatcher(
            factory,
            FakeFeishuCardClient(),
            enabled=True,
            now=clock,
        ),
        enabled=True,
    )
    with pytest.raises(type(failure)):
        await worker.run_forever(asyncio.Event())
    assert outbound.calls == 1


@pytest.mark.asyncio
async def test_outbound_worker_stop_interrupts_repository_backoff() -> None:
    clock = _Clock()
    outbound = _SequencedProjectableRepository(
        clock=clock,
        outcomes=[
            RepositoryError(
                "REPOSITORY_UNAVAILABLE",
                "synthetic unavailable",
                retryable=True,
            )
        ],
    )
    factory = _factory(events=_Events([]), outbound=outbound)
    worker = FeishuOutboundWorker(
        factory,
        FeishuCardProjector(factory, now=clock),
        FeishuCardDispatcher(
            factory,
            FakeFeishuCardClient(),
            enabled=True,
            now=clock,
        ),
        enabled=True,
        repository_retry_base_seconds=5.0,
        repository_retry_max_seconds=5.0,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_forever(stop))
    await _wait_for_repository_calls(outbound, 1)
    stop.set()
    worker.wake()
    await asyncio.wait_for(task, timeout=0.2)
    assert outbound.calls == 1


def test_bridge_thread_first_accepted_direct_commit_wake_projects_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from imaging_domain import feishu_service as service_module
    from imaging_domain.feishu_service import FeishuInboundService
    from tests.api.test_feishu_public_authorization import NAMESPACE
    from tests.api.test_feishu_public_authorization import _event as inbound_event
    from tests.api.test_feishu_public_authorization import (
        _Repository as InboundRepository,
    )
    from tests.api.test_feishu_public_authorization import (
        _UnitOfWork as InboundUnitOfWork,
    )

    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    events = _Events(
        [
            _event(
                outbound=outbound,
                event_type="conversation.message.accepted",
                status="queued",
            )
        ]
    )
    client = FakeFeishuCardClient()
    factory = _factory(events=events, outbound=outbound)
    worker = FeishuOutboundWorker(
        factory,
        FeishuCardProjector(factory, now=clock),
        FeishuCardDispatcher(factory, client, enabled=True, now=clock),
        enabled=True,
        batch_size=5,
        poll_interval_seconds=60.0,
    )
    bridge = AsyncioThreadBridge()
    previous_policy = asyncio.get_event_loop_policy()
    inbound_repository = InboundRepository()

    class CommitUnitOfWork(InboundUnitOfWork):
        async def commit(self) -> None:
            outbound.projectable_ingress_ids.append(outbound.ingress_id)

    async def submit(*args: object, **kwargs: object) -> tuple[object, object, bool]:
        del args, kwargs
        return type("Job", (), {"id": uuid5(NAMESPACE, "first-direct")})(), object(), False

    monkeypatch.setattr(service_module, "submit_formal_message_in_uow", submit)

    async def wake() -> None:
        worker.wake()

    ingress = FeishuInboundService(
        cast(Any, lambda: CommitUnitOfWork(inbound_repository)),
        now=clock,
        after_command_submission=wake,
    )

    async def first_direct_after_commit() -> str:
        stop = asyncio.Event()
        task = asyncio.create_task(worker.run_forever(stop))
        await asyncio.sleep(0)
        acknowledgement = await ingress.receive(
            inbound_event(
                event_id="evt_first_committed_direct",
                message_id="om_first_committed_direct",
                chat_id="oc_first_committed_direct",
            )
        )
        assert acknowledgement.status == "accepted"
        for _ in range(100):
            if client.calls:
                break
            await asyncio.sleep(0.001)
        stop.set()
        worker.wake()
        await task
        return type(asyncio.get_running_loop()).__name__

    try:
        if sys.platform == "win32":
            worker_entrypoint._install_windows_selector_event_loop_policy()
        bridge.start()
        loop_name = bridge.call(first_direct_after_commit(), timeout=2.0)
    finally:
        bridge.close()
        asyncio.set_event_loop_policy(previous_policy)
    if sys.platform == "win32":
        assert "Selector" in loop_name
    assert [(call.operation, call.projection.stage) for call in client.calls] == [
        ("initial_reply_and_card", FeishuCardStage.QUEUED)
    ]


@pytest.mark.asyncio
async def test_disabled_autonomous_worker_does_not_open_uow_or_deliver() -> None:
    def forbidden_factory() -> object:
        raise AssertionError("disabled worker must not access PostgreSQL")

    clock = _Clock()
    outbound = _OutboundRepository(clock=clock)
    events = _Events([])
    active_factory = _factory(events=events, outbound=outbound)
    client = FakeFeishuCardClient()
    worker = FeishuOutboundWorker(
        cast(FeishuOutboundUnitOfWorkFactory, forbidden_factory),
        FeishuCardProjector(active_factory, now=clock),
        FeishuCardDispatcher(active_factory, client, enabled=False, now=clock),
        enabled=False,
    )
    assert await worker.run_once() == FeishuWorkerCycleResult()
    assert client.calls == []

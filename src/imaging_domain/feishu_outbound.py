"""Offline projection and reliable delivery of persisted Feishu public cards."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from random import random
from time import monotonic
from typing import Protocol, cast
from uuid import UUID, uuid5

from pydantic import ValidationError

from contracts.feishu import FeishuCardOutcome, FeishuCardProjection, FeishuCardStage
from contracts.formal_api import FormalProgressContext, FormalPublicEvent
from contracts.orchestration import AssistantPayloadStatus
from contracts.scoring_slice import BaseTierResultV1, ScoreAvailability
from imaging_domain.feishu_outbound_persistence import (
    AuthorizedFeishuResultSnapshot,
    FeishuCardDeliveryClaim,
    FeishuCardDeliveryRecord,
    FeishuCardSendReceipt,
    FeishuOutboundUnitOfWork,
    FeishuOutboundUnitOfWorkFactory,
)
from imaging_domain.formal_persistence import PublicEventRecord
from imaging_domain.persistence import RepositoryError

FEISHU_CARD_MAX_ATTEMPTS = 5
FEISHU_CARD_LEASE_SECONDS = 30.0
FEISHU_PLATFORM_IDEMPOTENCY_WINDOW = timedelta(hours=1)
FEISHU_CARD_DELIVERY_NAMESPACE = UUID("ba1cba52-5f25-4f91-a82b-7a553cf437ef")
_LOGGER = logging.getLogger(__name__)
_RETRYABLE_CODES = frozenset({"FEISHU_TIMEOUT", "FEISHU_RATE_LIMITED", "FEISHU_SERVER_ERROR"})
_EVENT_STAGES = {
    "conversation.message.accepted": FeishuCardStage.QUEUED,
    "conversation.analysis.started": FeishuCardStage.UNDERSTANDING,
    "conversation.retrieval.started": FeishuCardStage.RETRIEVING,
    "conversation.gateway.received": FeishuCardStage.VALIDATING,
    "conversation.answer.composing": FeishuCardStage.COMPOSING,
    "conversation.answer.completed": FeishuCardStage.FINAL,
    "conversation.answer.failed": FeishuCardStage.FINAL,
}
FEISHU_PROJECTABLE_EVENT_TYPES = frozenset(_EVENT_STAGES)


class FeishuCardDeliveryError(RuntimeError):
    """Sanitized platform-equivalent failure exposed by the injectable client."""

    def __init__(
        self,
        code: str,
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after_seconds = retry_after_seconds

    @property
    def retryable(self) -> bool:
        return self.code in _RETRYABLE_CODES


class FeishuDispatcherCrash(RuntimeError):
    """Test-only boundary for a crash after platform success and before DB recording."""


class FeishuCardClient(Protocol):
    async def reply_with_initial_card(
        self,
        *,
        app_id: str,
        source_message_id: str,
        reply_idempotency_key: UUID,
        card_idempotency_key: UUID,
        projection: FeishuCardProjection,
        now: datetime,
    ) -> FeishuCardSendReceipt: ...

    async def update_card(
        self,
        *,
        app_id: str,
        card_message_id: str,
        update_idempotency_key: UUID,
        projection: FeishuCardProjection,
        initial_sent_at: datetime,
        now: datetime,
    ) -> FeishuCardSendReceipt: ...


@dataclass(frozen=True, slots=True)
class FeishuRetryPolicy:
    """Finite exponential retry policy with an injectable jitter source."""

    base_seconds: float = 1.0
    max_seconds: float = 60.0
    jitter_ratio: float = 0.25

    def delay_seconds(
        self,
        *,
        attempt: int,
        random_source: Callable[[], float],
        minimum_seconds: float | None = None,
    ) -> float:
        if attempt < 1:
            raise ValueError("retry attempt must be positive")
        bounded_random = min(1.0, max(0.0, random_source()))
        exponential = min(self.max_seconds, self.base_seconds * (2 ** (attempt - 1)))
        jitter = (bounded_random * 2.0 - 1.0) * exponential * self.jitter_ratio
        delay = min(self.max_seconds, max(0.0, exponential + jitter))
        if minimum_seconds is not None:
            delay = max(delay, minimum_seconds)
        return cast(float, delay)


_DEFAULT_RETRY_POLICY = FeishuRetryPolicy()


class FeishuCardProjector:
    """Projects only committed formal facts; it never talks to a platform client."""

    def __init__(
        self,
        uow_factory: FeishuOutboundUnitOfWorkFactory,
        *,
        now: Callable[[], datetime] | None = None,
        max_attempts: int = FEISHU_CARD_MAX_ATTEMPTS,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        self._uow_factory = uow_factory
        self._now = now or (lambda: datetime.now(UTC))
        self._max_attempts = max_attempts

    async def project_ingress(
        self,
        *,
        ingress_id: UUID,
    ) -> FeishuCardDeliveryRecord | None:
        """Claim one ingress and project it in the same database transaction."""

        async with self._uow_factory() as uow:
            claimed = await uow.feishu_outbound.claim_projectable_ingress(ingress_id=ingress_id)
            if not claimed:
                await uow.commit()
                return None
            delivery = await self.project_claimed_ingress(
                uow=uow,
                ingress_id=ingress_id,
            )
            await uow.commit()
            return delivery

    async def project_claimed_ingress(
        self,
        *,
        uow: FeishuOutboundUnitOfWork,
        ingress_id: UUID,
    ) -> FeishuCardDeliveryRecord | None:
        """Project an ingress whose parent row is already locked by this UoW."""

        now = self._now()
        delivery = await uow.feishu_outbound.ensure_delivery(
            ingress_id=ingress_id,
            now=now,
            max_attempts=self._max_attempts,
        )
        if delivery is None:
            return None
        records = await uow.events.list_for_conversation(
            tenant_id=delivery.tenant_id,
            conversation_id=delivery.conversation_id,
            last_event_id=delivery.last_public_event_id,
            limit=200,
        )
        pending_cursor_event_id: UUID | None = None
        for record in records:
            event = _formal_event(record)
            if event.correlation_id != delivery.request_id:
                pending_cursor_event_id = record.id
                continue
            if pending_cursor_event_id is not None:
                delivery = await uow.feishu_outbound.advance_public_event_cursor(
                    delivery_id=delivery.id,
                    public_event_id=pending_cursor_event_id,
                    now=now,
                )
                pending_cursor_event_id = None
            stage = _stage_for_event(event)
            snapshot = None
            if (
                stage is FeishuCardStage.FINAL
                and event.event_type == "conversation.answer.completed"
            ):
                snapshot = await _load_final_snapshot(
                    uow=uow,
                    delivery=delivery,
                    event=event,
                )
            projection = build_feishu_card_projection(
                delivery=delivery,
                event=event,
                stage=stage,
                snapshot=snapshot,
            )
            delivery = await uow.feishu_outbound.apply_projection(
                delivery_id=delivery.id,
                public_event_id=record.id,
                stage=stage,
                projection=projection,
                now=now,
            )
        if pending_cursor_event_id is not None:
            delivery = await uow.feishu_outbound.advance_public_event_cursor(
                delivery_id=delivery.id,
                public_event_id=pending_cursor_event_id,
                now=now,
            )
        return delivery


class FeishuCardDispatcher:
    """Independently claims a persisted card delivery and records its outcome."""

    def __init__(
        self,
        uow_factory: FeishuOutboundUnitOfWorkFactory,
        client: FeishuCardClient,
        *,
        enabled: bool,
        worker_id: str = "feishu-card-dispatcher",
        now: Callable[[], datetime] | None = None,
        random_source: Callable[[], float] = random,
        retry_policy: FeishuRetryPolicy = _DEFAULT_RETRY_POLICY,
        lease_seconds: float = FEISHU_CARD_LEASE_SECONDS,
        after_platform_success: (
            Callable[[FeishuCardDeliveryClaim, FeishuCardSendReceipt], Awaitable[None]] | None
        ) = None,
    ) -> None:
        if not worker_id or lease_seconds <= 0:
            raise ValueError("dispatcher worker id and lease duration must be valid")
        self._uow_factory = uow_factory
        self._client = client
        self._enabled = enabled
        self._worker_id = worker_id
        self._now = now or (lambda: datetime.now(UTC))
        self._random_source = random_source
        self._retry_policy = retry_policy
        self._lease_seconds = lease_seconds
        self._after_platform_success = after_platform_success

    async def dispatch_once(self) -> FeishuCardDeliveryRecord | None:
        """Claim one record, call the injected client outside the transaction, then persist."""

        if not self._enabled:
            return None
        dispatch_started = monotonic()
        claimed_at = self._now()
        async with self._uow_factory() as uow:
            claim = await uow.feishu_outbound.claim_next(
                worker_id=self._worker_id,
                now=claimed_at,
                lease_seconds=self._lease_seconds,
            )
            await uow.commit()
        if claim is None:
            return None
        ready_wait = max(
            0.0,
            (claimed_at - claim.delivery.next_attempt_at).total_seconds(),
        )
        _LOGGER.info(
            "FEISHU_DELIVERY_CLAIMED ready_wait_seconds=%.6f "
            "claim_duration_seconds=%.6f attempt=%d",
            ready_wait,
            monotonic() - dispatch_started,
            claim.delivery.attempt,
        )
        try:
            receipt = await self._send(claim, now=self._now())
            if self._after_platform_success is not None:
                await self._after_platform_success(claim, receipt)
        except FeishuDispatcherCrash:
            raise
        except FeishuCardDeliveryError as exc:
            return await self._record_failure(claim, exc)
        except TimeoutError:
            return await self._record_failure(
                claim,
                FeishuCardDeliveryError("FEISHU_TIMEOUT"),
            )
        except Exception:
            return await self._record_failure(
                claim,
                FeishuCardDeliveryError("FEISHU_SERVER_ERROR"),
            )
        async with self._uow_factory() as uow:
            record = await uow.feishu_outbound.mark_succeeded(
                claim=claim,
                receipt=receipt,
                now=self._now(),
            )
            await uow.commit()
            _LOGGER.info(
                "FEISHU_DELIVERY_SUCCEEDED claim_to_success_seconds=%.6f attempt=%d",
                monotonic() - dispatch_started,
                claim.delivery.attempt,
            )
            return record

    async def replay_terminal(self, *, delivery_id: UUID) -> FeishuCardDeliveryRecord | None:
        """Only retry a delivery repository has marked as safely replayable."""

        async with self._uow_factory() as uow:
            record = await uow.feishu_outbound.replay_terminal(
                delivery_id=delivery_id,
                now=self._now(),
            )
            await uow.commit()
            return record

    async def _send(
        self,
        claim: FeishuCardDeliveryClaim,
        *,
        now: datetime,
    ) -> FeishuCardSendReceipt:
        delivery = claim.delivery
        if delivery.card_message_id is None:
            if (
                delivery.attempt > 1
                and delivery.initial_delivery_started_at is not None
                and now - delivery.initial_delivery_started_at > FEISHU_PLATFORM_IDEMPOTENCY_WINDOW
            ):
                raise FeishuCardDeliveryError("FEISHU_DELIVERY_OUTCOME_UNKNOWN")
            return await self._client.reply_with_initial_card(
                app_id=delivery.app_id,
                source_message_id=delivery.source_message_id,
                reply_idempotency_key=delivery.reply_idempotency_key,
                card_idempotency_key=delivery.card_idempotency_key,
                projection=delivery.projection,
                now=now,
            )
        if delivery.initial_sent_at is None:
            raise FeishuCardDeliveryError("FEISHU_DELIVERY_STATE_INVALID")
        return await self._client.update_card(
            app_id=delivery.app_id,
            card_message_id=delivery.card_message_id,
            update_idempotency_key=uuid5(
                FEISHU_CARD_DELIVERY_NAMESPACE,
                f"update:{delivery.id}:{delivery.projection_version}",
            ),
            projection=delivery.projection,
            initial_sent_at=delivery.initial_sent_at,
            now=now,
        )

    async def _record_failure(
        self,
        claim: FeishuCardDeliveryClaim,
        failure: FeishuCardDeliveryError,
    ) -> FeishuCardDeliveryRecord:
        retry_at = None
        if failure.retryable and claim.delivery.attempt < claim.delivery.max_attempts:
            delay = self._retry_policy.delay_seconds(
                attempt=claim.delivery.attempt,
                random_source=self._random_source,
                minimum_seconds=failure.retry_after_seconds,
            )
            retry_at = self._now() + timedelta(seconds=delay)
        failure_code = (
            failure.code
            if retry_at is not None
            else ("RETRY_EXHAUSTED" if failure.retryable else failure.code)
        )
        async with self._uow_factory() as uow:
            record = await uow.feishu_outbound.mark_failure(
                claim=claim,
                failure_code=failure_code,
                retry_at=retry_at,
                now=self._now(),
            )
            await uow.commit()
            _LOGGER.warning(
                "FEISHU_DELIVERY_FAILED attempt=%d code=%s retry_scheduled=%s",
                claim.delivery.attempt,
                failure_code,
                retry_at is not None,
            )
            return record


def build_initial_feishu_card_projection(
    *,
    trace_id: str,
    request_id: str,
) -> FeishuCardProjection:
    return FeishuCardProjection(
        stage=FeishuCardStage.QUEUED,
        title="请求已接收",
        public_markdown="请求已接收，正在排队处理。",
        trace_id=trace_id,
        request_id=request_id,
    )


def build_feishu_card_projection(
    *,
    delivery: FeishuCardDeliveryRecord,
    event: FormalPublicEvent,
    stage: FeishuCardStage,
    snapshot: AuthorizedFeishuResultSnapshot | None,
) -> FeishuCardProjection:
    """Render only trusted formal public data, never event/provider internals."""

    if stage is FeishuCardStage.FINAL:
        if event.event_type == "conversation.answer.completed" and snapshot is not None:
            if snapshot.business_status is AssistantPayloadStatus.FAILED:
                outcome = FeishuCardOutcome.FAILED
                title = "处理未完成"
            elif snapshot.business_status in {
                AssistantPayloadStatus.INSUFFICIENT,
                AssistantPayloadStatus.CONFLICT,
            }:
                outcome = FeishuCardOutcome.INSUFFICIENT
                title = "处理结果"
            else:
                outcome = FeishuCardOutcome.SUCCEEDED
                title = "处理结果"
            return FeishuCardProjection(
                stage=stage,
                outcome=outcome,
                title=title,
                public_markdown=snapshot.markdown,
                trace_id=delivery.trace_id,
                request_id=delivery.request_id,
                citation_ids=list(snapshot.citation_ids),
                result_basis=list(snapshot.result_basis),
                result_refs=list(snapshot.result_refs),
                limitations=list(snapshot.limitations),
            )
        completed_without_snapshot = event.event_type == "conversation.answer.completed"
        limitation = (
            "公开结果尚未就绪或缺少已授权快照。"
            if completed_without_snapshot
            else "本次处理未完成，未生成可公开展示的结果。"
        )
        return FeishuCardProjection(
            stage=stage,
            outcome=(
                FeishuCardOutcome.INSUFFICIENT
                if completed_without_snapshot
                else FeishuCardOutcome.FAILED
            ),
            title=("暂无公开结果" if completed_without_snapshot else "处理未完成"),
            public_markdown="当前没有可公开展示的最终结果。",
            trace_id=delivery.trace_id,
            request_id=delivery.request_id,
            limitations=[limitation],
        )
    messages = {
        FeishuCardStage.QUEUED: ("请求已接收", "请求已接收，正在排队处理。"),
        FeishuCardStage.UNDERSTANDING: ("正在理解请求", "正在理解请求。"),
        FeishuCardStage.RETRIEVING: ("正在检索", "正在检索已批准的公开事实。"),
        FeishuCardStage.VALIDATING: ("正在校验", "正在校验可公开展示的结果。"),
        FeishuCardStage.COMPOSING: ("正在整理结果", "正在整理可公开展示的答复。"),
    }
    title, markdown = messages[stage]
    return FeishuCardProjection(
        stage=stage,
        title=title,
        public_markdown=markdown,
        trace_id=delivery.trace_id,
        request_id=delivery.request_id,
    )


def build_authorized_result_basis(result: BaseTierResultV1) -> tuple[str, ...]:
    """Summarize only authorized PostgreSQL result facts for the card business area."""

    available_by_subject: dict[str, int] = {}
    for item in result.items:
        if item.availability is ScoreAvailability.AVAILABLE:
            available_by_subject[item.subject] = available_by_subject.get(item.subject, 0) + 1
    return tuple(
        f"{subject} · AG23 基础档位 · {available_by_subject[subject]} 个有效轮次"
        for subject in sorted(available_by_subject)
    )


def _formal_event(record: PublicEventRecord) -> FormalPublicEvent:
    payload = record.payload
    try:
        return FormalPublicEvent(
            event_id=str(record.id),
            event_type=record.event_type,
            occurred_at=record.created_at,
            correlation_id=_required_string(payload, "correlationId"),
            status=_required_string(payload, "status"),
            resource_refs=_string_list(payload, "resourceRefs"),
            progress=(
                FormalProgressContext.model_validate(payload["progress"])
                if payload.get("progress") is not None
                else None
            ),
        )
    except (KeyError, TypeError, ValidationError, ValueError) as exc:
        raise RepositoryError("PUBLIC_EVENT_INVALID", "Public event is invalid.") from exc


def _stage_for_event(event: FormalPublicEvent) -> FeishuCardStage:
    stage = _EVENT_STAGES.get(event.event_type)
    if stage is None:
        raise RepositoryError("PUBLIC_EVENT_INVALID", "Public event type is not projectable.")
    if event.progress is not None:
        progress_stage = FeishuCardStage(event.progress.stage)
        if progress_stage is not stage:
            raise RepositoryError("PUBLIC_EVENT_INVALID", "Public event stage is inconsistent.")
    return stage


async def _load_final_snapshot(
    *,
    uow: FeishuOutboundUnitOfWork,
    delivery: FeishuCardDeliveryRecord,
    event: FormalPublicEvent,
) -> AuthorizedFeishuResultSnapshot | None:
    for resource_ref in event.resource_refs:
        try:
            message_id = UUID(resource_ref)
        except ValueError:
            continue
        snapshot = await uow.feishu_outbound.load_authorized_snapshot(
            delivery=delivery,
            assistant_message_id=message_id,
        )
        if snapshot is not None:
            return snapshot
    return None


def _required_string(payload: dict[str, object], key: str) -> str:
    value = payload[key]
    if not isinstance(value, str):
        raise TypeError(key)
    return value


def _string_list(payload: dict[str, object], key: str) -> list[str]:
    values = payload[key]
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise TypeError(key)
    return values

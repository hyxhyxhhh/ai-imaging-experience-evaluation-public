"""Persistence ports for the offline Feishu public-card delivery slice."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from contracts.feishu import (
    FeishuCardDeliveryOperation,
    FeishuCardDeliveryStatus,
    FeishuCardProjection,
    FeishuCardStage,
)
from contracts.orchestration import AssistantPayloadStatus
from imaging_domain.formal_persistence import PublicEventRepository


@dataclass(frozen=True, slots=True)
class AuthorizedFeishuResultSnapshot:
    """S1 formal assistant facts that are approved for a public card."""

    markdown: str
    business_status: AssistantPayloadStatus
    citation_ids: tuple[str, ...]
    result_basis: tuple[str, ...]
    result_refs: tuple[str, ...]
    limitations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FeishuCardDeliveryRecord:
    id: UUID
    tenant_id: UUID
    ingress_id: UUID
    command_id: UUID
    conversation_id: UUID
    app_id: str
    source_message_id: str
    trace_id: str
    request_id: str
    reply_idempotency_key: UUID
    card_idempotency_key: UUID
    stage: FeishuCardStage
    projection_version: int
    projection: FeishuCardProjection
    last_public_event_id: UUID | None
    status: FeishuCardDeliveryStatus
    attempt: int
    max_attempts: int
    next_attempt_at: datetime
    lease_owner: str | None
    lease_until: datetime | None
    lease_token: UUID | None
    initial_reply_message_id: str | None
    card_message_id: str | None
    initial_delivery_started_at: datetime | None
    initial_sent_at: datetime | None
    last_attempt_at: datetime | None
    last_delivered_at: datetime | None
    terminal_code: str | None
    terminal_at: datetime | None
    manual_replay_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class FeishuCardDeliveryClaim:
    delivery: FeishuCardDeliveryRecord
    lease_token: UUID


@dataclass(frozen=True, slots=True)
class FeishuCardSendReceipt:
    reply_message_id: str | None
    card_message_id: str


@dataclass(frozen=True, slots=True)
class FeishuCardDeliveryAttemptRecord:
    id: UUID
    delivery_id: UUID
    operation: FeishuCardDeliveryOperation
    projection_version: int
    attempt: int
    outcome: str
    failure_code: str | None
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class FeishuProjectionBacklogStats:
    depth: int
    oldest_received_at: datetime | None


class FeishuOutboundRepository(Protocol):
    async def list_projectable_ingress_ids(self, *, limit: int) -> tuple[UUID, ...]: ...

    async def inspect_projectable_backlog(self) -> FeishuProjectionBacklogStats: ...

    async def claim_projectable_ingress(self, *, ingress_id: UUID) -> bool: ...

    async def ensure_delivery(
        self,
        *,
        ingress_id: UUID,
        now: datetime,
        max_attempts: int,
    ) -> FeishuCardDeliveryRecord | None: ...

    async def list_deliveries(
        self, *, ingress_id: UUID
    ) -> tuple[FeishuCardDeliveryRecord, ...]: ...

    async def apply_projection(
        self,
        *,
        delivery_id: UUID,
        public_event_id: UUID,
        stage: FeishuCardStage,
        projection: FeishuCardProjection,
        now: datetime,
    ) -> FeishuCardDeliveryRecord: ...

    async def advance_public_event_cursor(
        self,
        *,
        delivery_id: UUID,
        public_event_id: UUID,
        now: datetime,
    ) -> FeishuCardDeliveryRecord: ...

    async def load_authorized_snapshot(
        self,
        *,
        delivery: FeishuCardDeliveryRecord,
        assistant_message_id: UUID,
    ) -> AuthorizedFeishuResultSnapshot | None: ...

    async def claim_next(
        self,
        *,
        worker_id: str,
        now: datetime,
        lease_seconds: float,
    ) -> FeishuCardDeliveryClaim | None: ...

    async def mark_succeeded(
        self,
        *,
        claim: FeishuCardDeliveryClaim,
        receipt: FeishuCardSendReceipt,
        now: datetime,
    ) -> FeishuCardDeliveryRecord: ...

    async def mark_failure(
        self,
        *,
        claim: FeishuCardDeliveryClaim,
        failure_code: str,
        retry_at: datetime | None,
        now: datetime,
    ) -> FeishuCardDeliveryRecord: ...

    async def replay_terminal(
        self,
        *,
        delivery_id: UUID,
        now: datetime,
    ) -> FeishuCardDeliveryRecord | None: ...

    async def list_attempts(
        self,
        *,
        delivery_id: UUID,
    ) -> tuple[FeishuCardDeliveryAttemptRecord, ...]: ...


class FeishuOutboundUnitOfWork(Protocol):
    events: PublicEventRepository
    feishu_outbound: FeishuOutboundRepository

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class FeishuOutboundUnitOfWorkFactory(Protocol):
    def __call__(self) -> FeishuOutboundUnitOfWork: ...

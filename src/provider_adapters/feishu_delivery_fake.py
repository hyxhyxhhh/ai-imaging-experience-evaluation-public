"""Offline-only Fake Feishu interactive-card client for TASK-011A."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from contracts.feishu import FeishuCardProjection
from imaging_domain.feishu_outbound import FeishuCardDeliveryError
from imaging_domain.feishu_outbound_persistence import FeishuCardSendReceipt

_PLATFORM_IDEMPOTENCY_WINDOW = timedelta(hours=1)
_CARD_UPDATE_WINDOW = timedelta(days=14)
_CARD_UPDATE_INTERVAL = timedelta(milliseconds=200)


@dataclass(frozen=True, slots=True)
class FakeFeishuCardCall:
    operation: str
    app_id: str
    source_message_id: str | None
    card_message_id: str
    idempotency_key: UUID
    projection: FeishuCardProjection


@dataclass(slots=True)
class _FakeCard:
    app_id: str
    source_message_id: str
    initial_sent_at: datetime
    last_updated_at: datetime
    projection: FeishuCardProjection


class FakeFeishuCardClient:
    """Deterministic fake with platform-equivalent cardinality and retry boundaries.

    This adapter has no SDK dependency and never performs I/O.  Initial delivery is
    always modeled as a reply to the source message plus one interactive card;
    later calls can update only that application-owned card.
    """

    def __init__(self) -> None:
        self.calls: list[FakeFeishuCardCall] = []
        self._cards: dict[str, _FakeCard] = {}
        self._idempotent_receipts: dict[UUID, tuple[datetime, FeishuCardSendReceipt]] = {}
        self._planned_failures: deque[FeishuCardDeliveryError] = deque()

    def queue_failure(
        self,
        code: str,
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        self._planned_failures.append(
            FeishuCardDeliveryError(code, retry_after_seconds=retry_after_seconds)
        )

    async def reply_with_initial_card(
        self,
        *,
        app_id: str,
        source_message_id: str,
        reply_idempotency_key: UUID,
        card_idempotency_key: UUID,
        projection: FeishuCardProjection,
        now: datetime,
    ) -> FeishuCardSendReceipt:
        projection = _validated_projection(projection)
        self._raise_planned_failure()
        existing = self._idempotent_receipt(card_idempotency_key, now=now)
        if existing is not None:
            return existing
        card_message_id = f"card_{card_idempotency_key.hex}"
        receipt = FeishuCardSendReceipt(
            reply_message_id=f"reply_{reply_idempotency_key.hex}",
            card_message_id=card_message_id,
        )
        self._cards[card_message_id] = _FakeCard(
            app_id=app_id,
            source_message_id=source_message_id,
            initial_sent_at=now,
            last_updated_at=now,
            projection=projection,
        )
        self._idempotent_receipts[card_idempotency_key] = (now, receipt)
        self.calls.append(
            FakeFeishuCardCall(
                operation="initial_reply_and_card",
                app_id=app_id,
                source_message_id=source_message_id,
                card_message_id=card_message_id,
                idempotency_key=card_idempotency_key,
                projection=projection,
            )
        )
        return receipt

    async def update_card(
        self,
        *,
        app_id: str,
        card_message_id: str,
        update_idempotency_key: UUID,
        projection: FeishuCardProjection,
        initial_sent_at: datetime,
        now: datetime,
    ) -> FeishuCardSendReceipt:
        projection = _validated_projection(projection)
        self._raise_planned_failure()
        existing = self._idempotent_receipt(update_idempotency_key, now=now)
        if existing is not None:
            return existing
        card = self._cards.get(card_message_id)
        if card is None or card.app_id != app_id:
            raise FeishuCardDeliveryError("FEISHU_MESSAGE_NOT_UPDATABLE")
        if initial_sent_at != card.initial_sent_at:
            raise FeishuCardDeliveryError("FEISHU_DELIVERY_STATE_INVALID")
        if now - card.initial_sent_at > _CARD_UPDATE_WINDOW:
            raise FeishuCardDeliveryError("FEISHU_UPDATE_WINDOW_EXPIRED")
        if now - card.last_updated_at < _CARD_UPDATE_INTERVAL:
            remaining = _CARD_UPDATE_INTERVAL - (now - card.last_updated_at)
            raise FeishuCardDeliveryError(
                "FEISHU_RATE_LIMITED",
                retry_after_seconds=remaining.total_seconds(),
            )
        card.last_updated_at = now
        card.projection = projection
        receipt = FeishuCardSendReceipt(
            reply_message_id=None,
            card_message_id=card_message_id,
        )
        self._idempotent_receipts[update_idempotency_key] = (now, receipt)
        self.calls.append(
            FakeFeishuCardCall(
                operation="update_card",
                app_id=app_id,
                source_message_id=None,
                card_message_id=card_message_id,
                idempotency_key=update_idempotency_key,
                projection=projection,
            )
        )
        return receipt

    def card_projection(self, *, card_message_id: str) -> FeishuCardProjection | None:
        card = self._cards.get(card_message_id)
        return None if card is None else card.projection

    def _raise_planned_failure(self) -> None:
        if self._planned_failures:
            raise self._planned_failures.popleft()

    def _idempotent_receipt(
        self,
        idempotency_key: UUID,
        *,
        now: datetime,
    ) -> FeishuCardSendReceipt | None:
        existing = self._idempotent_receipts.get(idempotency_key)
        if existing is None:
            return None
        sent_at, receipt = existing
        if now - sent_at <= _PLATFORM_IDEMPOTENCY_WINDOW:
            return receipt
        return None


def _validated_projection(projection: FeishuCardProjection) -> FeishuCardProjection:
    """Revalidate even a ``model_construct`` bypass before the platform boundary."""

    return FeishuCardProjection.model_validate(
        projection.model_dump(mode="json", by_alias=True)
    )

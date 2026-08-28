"""PostgreSQL adapter for offline Feishu public-card delivery facts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4, uuid5

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from contracts.domain_v1.conversation import AssistantAnswerContentV1, MessageV1
from contracts.feishu import (
    FeishuCardDeliveryOperation,
    FeishuCardDeliveryStatus,
    FeishuCardProjection,
    FeishuCardStage,
)
from contracts.orchestration import AssistantPayloadStatus
from contracts.scoring_slice import BaseTierResultV1
from database.models import (
    ConversationMessageRow,
    ConversationRow,
    FeishuAppBindingRow,
    FeishuCardDeliveryAttemptRow,
    FeishuCardDeliveryRow,
    FeishuIngressEventRow,
    OutboxEventRow,
    PermissionScopeRow,
    ScoringResultRow,
    TenantRow,
)
from imaging_domain.feishu_outbound import (
    FEISHU_PROJECTABLE_EVENT_TYPES,
    build_authorized_result_basis,
    build_initial_feishu_card_projection,
)
from imaging_domain.feishu_outbound_persistence import (
    AuthorizedFeishuResultSnapshot,
    FeishuCardDeliveryAttemptRecord,
    FeishuCardDeliveryClaim,
    FeishuCardDeliveryRecord,
    FeishuCardSendReceipt,
    FeishuProjectionBacklogStats,
)
from imaging_domain.persistence import EntityNotFoundError, RepositoryError

FEISHU_CARD_DELIVERY_NAMESPACE = UUID("4f3fbc0b-a3e8-4cf9-8f71-25e22a0b6d75")
_STAGE_RANK = {
    FeishuCardStage.QUEUED: 0,
    FeishuCardStage.UNDERSTANDING: 1,
    FeishuCardStage.RETRIEVING: 2,
    FeishuCardStage.VALIDATING: 3,
    FeishuCardStage.COMPOSING: 4,
    FeishuCardStage.FINAL: 5,
}


def _failure(exc: BaseException) -> RepositoryError:
    retryable = isinstance(exc, DBAPIError) and bool(exc.connection_invalidated)
    return RepositoryError(
        "REPOSITORY_UNAVAILABLE" if retryable else "REPOSITORY_OPERATION_FAILED",
        "Persistence operation failed.",
        retryable=retryable,
    )


def _delivery_record(row: FeishuCardDeliveryRow) -> FeishuCardDeliveryRecord:
    try:
        projection = FeishuCardProjection.model_validate(row.projection_json)
        return FeishuCardDeliveryRecord(
            id=row.id,
            tenant_id=row.tenant_id,
            ingress_id=row.ingress_id,
            command_id=row.command_id,
            conversation_id=row.conversation_id,
            app_id=row.app_id,
            source_message_id=row.source_message_id,
            trace_id=row.trace_id,
            request_id=row.request_id,
            reply_idempotency_key=row.reply_idempotency_key,
            card_idempotency_key=row.card_idempotency_key,
            stage=FeishuCardStage(row.stage),
            projection_version=row.projection_version,
            projection=projection,
            last_public_event_id=row.last_public_event_id,
            status=FeishuCardDeliveryStatus(row.status),
            attempt=row.attempt,
            max_attempts=row.max_attempts,
            next_attempt_at=row.next_attempt_at,
            lease_owner=row.lease_owner,
            lease_until=row.lease_until,
            lease_token=row.lease_token,
            initial_reply_message_id=row.initial_reply_message_id,
            card_message_id=row.card_message_id,
            initial_delivery_started_at=row.initial_delivery_started_at,
            initial_sent_at=row.initial_sent_at,
            last_attempt_at=row.last_attempt_at,
            last_delivered_at=row.last_delivered_at,
            terminal_code=row.terminal_code,
            terminal_at=row.terminal_at,
            manual_replay_at=row.manual_replay_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
    except (TypeError, ValueError) as exc:
        raise RepositoryError("FEISHU_CARD_FACT_INVALID", "Card delivery fact is invalid.") from exc


def _attempt_record(row: FeishuCardDeliveryAttemptRow) -> FeishuCardDeliveryAttemptRecord:
    return FeishuCardDeliveryAttemptRecord(
        id=row.id,
        delivery_id=row.delivery_id,
        operation=FeishuCardDeliveryOperation(row.operation),
        projection_version=row.projection_version,
        attempt=row.attempt,
        outcome=row.outcome,
        failure_code=row.failure_code,
        occurred_at=row.occurred_at,
    )


class SqlAlchemyFeishuOutboundRepository:
    """No-delete repository for durable card projection and delivery state."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_projectable_ingress_ids(self, *, limit: int) -> tuple[UUID, ...]:
        """Find accepted ingresses with no delivery or newer committed public events."""

        if not 1 <= limit <= 100:
            raise RepositoryError("INVALID_LIMIT", "Limit is outside the allowed range.")
        candidate_event = aliased(OutboxEventRow)
        anchor_event = aliased(OutboxEventRow)
        anchor_created_at = (
            select(anchor_event.created_at)
            .where(anchor_event.id == FeishuCardDeliveryRow.last_public_event_id)
            .correlate(FeishuCardDeliveryRow)
            .scalar_subquery()
        )
        has_new_public_event = exists(
            select(candidate_event.id).where(
                candidate_event.tenant_id == FeishuIngressEventRow.tenant_id,
                candidate_event.aggregate_type == "Conversation",
                candidate_event.aggregate_id == FeishuIngressEventRow.conversation_id,
                candidate_event.event_type.in_(FEISHU_PROJECTABLE_EVENT_TYPES),
                candidate_event.payload_json["correlationId"].astext
                == FeishuCardDeliveryRow.request_id,
                or_(
                    FeishuCardDeliveryRow.last_public_event_id.is_(None),
                    candidate_event.created_at > anchor_created_at,
                    and_(
                        candidate_event.created_at == anchor_created_at,
                        candidate_event.id > FeishuCardDeliveryRow.last_public_event_id,
                    ),
                ),
            )
        )
        statement = (
            select(FeishuIngressEventRow.id)
            .join(TenantRow, TenantRow.id == FeishuIngressEventRow.tenant_id)
            .join(
                FeishuAppBindingRow,
                (FeishuAppBindingRow.tenant_id == FeishuIngressEventRow.tenant_id)
                & (FeishuAppBindingRow.app_id == FeishuIngressEventRow.app_id),
            )
            .outerjoin(
                FeishuCardDeliveryRow,
                FeishuCardDeliveryRow.ingress_id == FeishuIngressEventRow.id,
            )
            .where(
                FeishuIngressEventRow.status == "command_submitted",
                FeishuIngressEventRow.decision_code == "accepted",
                TenantRow.status == "active",
                FeishuAppBindingRow.status == "active",
                or_(FeishuCardDeliveryRow.id.is_(None), has_new_public_event),
            )
            .order_by(FeishuIngressEventRow.received_at, FeishuIngressEventRow.id)
            .limit(limit)
        )
        try:
            rows = tuple((await self._session.scalars(statement)).all())
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        return rows

    async def inspect_projectable_backlog(self) -> FeishuProjectionBacklogStats:
        candidate_event = aliased(OutboxEventRow)
        anchor_event = aliased(OutboxEventRow)
        anchor_created_at = (
            select(anchor_event.created_at)
            .where(anchor_event.id == FeishuCardDeliveryRow.last_public_event_id)
            .correlate(FeishuCardDeliveryRow)
            .scalar_subquery()
        )
        has_new_public_event = exists(
            select(candidate_event.id).where(
                candidate_event.tenant_id == FeishuIngressEventRow.tenant_id,
                candidate_event.aggregate_type == "Conversation",
                candidate_event.aggregate_id == FeishuIngressEventRow.conversation_id,
                candidate_event.event_type.in_(FEISHU_PROJECTABLE_EVENT_TYPES),
                candidate_event.payload_json["correlationId"].astext
                == FeishuCardDeliveryRow.request_id,
                or_(
                    FeishuCardDeliveryRow.last_public_event_id.is_(None),
                    candidate_event.created_at > anchor_created_at,
                    and_(
                        candidate_event.created_at == anchor_created_at,
                        candidate_event.id > FeishuCardDeliveryRow.last_public_event_id,
                    ),
                ),
            )
        )
        statement = (
            select(
                func.count(FeishuIngressEventRow.id),
                func.min(FeishuIngressEventRow.received_at),
            )
            .join(TenantRow, TenantRow.id == FeishuIngressEventRow.tenant_id)
            .join(
                FeishuAppBindingRow,
                (FeishuAppBindingRow.tenant_id == FeishuIngressEventRow.tenant_id)
                & (FeishuAppBindingRow.app_id == FeishuIngressEventRow.app_id),
            )
            .outerjoin(
                FeishuCardDeliveryRow,
                FeishuCardDeliveryRow.ingress_id == FeishuIngressEventRow.id,
            )
            .where(
                FeishuIngressEventRow.status == "command_submitted",
                FeishuIngressEventRow.decision_code == "accepted",
                TenantRow.status == "active",
                FeishuAppBindingRow.status == "active",
                or_(FeishuCardDeliveryRow.id.is_(None), has_new_public_event),
            )
        )
        try:
            depth, oldest = (await self._session.execute(statement)).one()
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        return FeishuProjectionBacklogStats(
            depth=int(depth),
            oldest_received_at=oldest,
        )

    async def claim_projectable_ingress(self, *, ingress_id: UUID) -> bool:
        try:
            locked = await self._session.scalar(
                select(FeishuIngressEventRow.id)
                .where(FeishuIngressEventRow.id == ingress_id)
                .with_for_update(skip_locked=True)
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if locked is None:
            return False

        candidate_event = aliased(OutboxEventRow)
        anchor_event = aliased(OutboxEventRow)
        anchor_created_at = (
            select(anchor_event.created_at)
            .where(anchor_event.id == FeishuCardDeliveryRow.last_public_event_id)
            .correlate(FeishuCardDeliveryRow)
            .scalar_subquery()
        )
        has_new_public_event = exists(
            select(candidate_event.id).where(
                candidate_event.tenant_id == FeishuIngressEventRow.tenant_id,
                candidate_event.aggregate_type == "Conversation",
                candidate_event.aggregate_id == FeishuIngressEventRow.conversation_id,
                candidate_event.event_type.in_(FEISHU_PROJECTABLE_EVENT_TYPES),
                candidate_event.payload_json["correlationId"].astext
                == FeishuCardDeliveryRow.request_id,
                or_(
                    FeishuCardDeliveryRow.last_public_event_id.is_(None),
                    candidate_event.created_at > anchor_created_at,
                    and_(
                        candidate_event.created_at == anchor_created_at,
                        candidate_event.id > FeishuCardDeliveryRow.last_public_event_id,
                    ),
                ),
            )
        )
        statement = (
            select(FeishuIngressEventRow.id)
            .join(TenantRow, TenantRow.id == FeishuIngressEventRow.tenant_id)
            .join(
                FeishuAppBindingRow,
                (FeishuAppBindingRow.tenant_id == FeishuIngressEventRow.tenant_id)
                & (FeishuAppBindingRow.app_id == FeishuIngressEventRow.app_id),
            )
            .outerjoin(
                FeishuCardDeliveryRow,
                FeishuCardDeliveryRow.ingress_id == FeishuIngressEventRow.id,
            )
            .where(
                FeishuIngressEventRow.id == ingress_id,
                FeishuIngressEventRow.status == "command_submitted",
                FeishuIngressEventRow.decision_code == "accepted",
                TenantRow.status == "active",
                FeishuAppBindingRow.status == "active",
                or_(FeishuCardDeliveryRow.id.is_(None), has_new_public_event),
            )
        )
        try:
            return (await self._session.scalar(statement)) is not None
        except SQLAlchemyError as exc:
            raise _failure(exc) from None

    async def ensure_delivery(
        self,
        *,
        ingress_id: UUID,
        now: datetime,
        max_attempts: int,
    ) -> FeishuCardDeliveryRecord | None:
        if max_attempts < 1:
            raise RepositoryError("INVALID_LIMIT", "Delivery max attempts is invalid.")
        try:
            result = await self._session.execute(
                select(FeishuIngressEventRow)
                .join(TenantRow, TenantRow.id == FeishuIngressEventRow.tenant_id)
                .join(
                    FeishuAppBindingRow,
                    (FeishuAppBindingRow.tenant_id == FeishuIngressEventRow.tenant_id)
                    & (FeishuAppBindingRow.app_id == FeishuIngressEventRow.app_id),
                )
                .where(
                    FeishuIngressEventRow.id == ingress_id,
                    FeishuIngressEventRow.status == "command_submitted",
                    FeishuIngressEventRow.decision_code == "accepted",
                    TenantRow.status == "active",
                    FeishuAppBindingRow.status == "active",
                )
            )
            ingress = result.scalar_one_or_none()
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if ingress is None:
            return None
        if (
            ingress.tenant_id is None
            or ingress.command_id is None
            or ingress.conversation_id is None
            or ingress.message_id is None
        ):
            raise RepositoryError("FEISHU_CARD_FACT_INVALID", "Accepted ingress is incomplete.")
        delivery_id = uuid5(FEISHU_CARD_DELIVERY_NAMESPACE, f"ingress:{ingress.id}")
        projection = build_initial_feishu_card_projection(
            trace_id=ingress.trace_id,
            request_id=str(ingress.command_id),
        )
        statement = (
            pg_insert(FeishuCardDeliveryRow)
            .values(
                id=delivery_id,
                tenant_id=ingress.tenant_id,
                ingress_id=ingress.id,
                command_id=ingress.command_id,
                conversation_id=ingress.conversation_id,
                app_id=ingress.app_id,
                source_message_id=ingress.message_id,
                trace_id=ingress.trace_id,
                request_id=str(ingress.command_id),
                reply_idempotency_key=uuid5(FEISHU_CARD_DELIVERY_NAMESPACE, f"reply:{ingress.id}"),
                card_idempotency_key=uuid5(FEISHU_CARD_DELIVERY_NAMESPACE, f"card:{ingress.id}"),
                stage=FeishuCardStage.QUEUED.value,
                stage_rank=_STAGE_RANK[FeishuCardStage.QUEUED],
                projection_version=1,
                projection_json=projection.model_dump(mode="json", by_alias=True),
                status=FeishuCardDeliveryStatus.PENDING.value,
                attempt=0,
                max_attempts=max_attempts,
                next_attempt_at=now,
            )
            .on_conflict_do_nothing(index_elements=[FeishuCardDeliveryRow.ingress_id])
        )
        try:
            await self._session.execute(statement)
            row = await self._session.scalar(
                select(FeishuCardDeliveryRow).where(FeishuCardDeliveryRow.ingress_id == ingress_id)
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            raise RepositoryError("REPOSITORY_OPERATION_FAILED", "Persistence operation failed.")
        return _delivery_record(row)

    async def list_deliveries(self, *, ingress_id: UUID) -> tuple[FeishuCardDeliveryRecord, ...]:
        try:
            rows = list(
                (
                    await self._session.scalars(
                        select(FeishuCardDeliveryRow)
                        .where(FeishuCardDeliveryRow.ingress_id == ingress_id)
                        .order_by(FeishuCardDeliveryRow.created_at, FeishuCardDeliveryRow.id)
                    )
                ).all()
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        return tuple(_delivery_record(row) for row in rows)

    async def apply_projection(
        self,
        *,
        delivery_id: UUID,
        public_event_id: UUID,
        stage: FeishuCardStage,
        projection: FeishuCardProjection,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        row = await self._locked_delivery(delivery_id)
        if row.last_public_event_id == public_event_id:
            return _delivery_record(row)
        requested_rank = _STAGE_RANK[stage]
        if (
            row.status == FeishuCardDeliveryStatus.TERMINAL.value
            or requested_rank < row.stage_rank
            or row.stage_rank == _STAGE_RANK[FeishuCardStage.FINAL]
        ):
            row.last_public_event_id = public_event_id
            row.updated_at = now
            await self._flush_delivery(row)
            return _delivery_record(row)
        serialized = projection.model_dump(mode="json", by_alias=True)
        row.last_public_event_id = public_event_id
        if row.stage == stage.value and row.projection_json == serialized:
            row.updated_at = now
            await self._flush_delivery(row)
            return _delivery_record(row)
        row.stage = stage.value
        row.stage_rank = requested_rank
        row.projection_version += 1
        row.projection_json = serialized
        row.updated_at = now
        if row.status in {
            FeishuCardDeliveryStatus.PENDING.value,
            FeishuCardDeliveryStatus.RETRYABLE.value,
            FeishuCardDeliveryStatus.DELIVERED.value,
        }:
            row.status = FeishuCardDeliveryStatus.PENDING.value
            row.next_attempt_at = now
        await self._flush_delivery(row)
        return _delivery_record(row)

    async def advance_public_event_cursor(
        self,
        *,
        delivery_id: UUID,
        public_event_id: UUID,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        row = await self._locked_delivery(delivery_id)
        if row.last_public_event_id != public_event_id:
            row.last_public_event_id = public_event_id
            row.updated_at = now
            await self._flush_delivery(row)
        return _delivery_record(row)

    async def load_authorized_snapshot(
        self,
        *,
        delivery: FeishuCardDeliveryRecord,
        assistant_message_id: UUID,
    ) -> AuthorizedFeishuResultSnapshot | None:
        now = datetime.now(UTC)
        try:
            row = await self._session.scalar(
                select(ConversationMessageRow)
                .join(
                    ConversationRow,
                    (ConversationRow.tenant_id == ConversationMessageRow.tenant_id)
                    & (ConversationRow.id == ConversationMessageRow.conversation_id),
                )
                .join(TenantRow, TenantRow.id == ConversationMessageRow.tenant_id)
                .join(
                    PermissionScopeRow,
                    (PermissionScopeRow.tenant_id == ConversationMessageRow.tenant_id)
                    & (PermissionScopeRow.id == ConversationMessageRow.permission_scope_id),
                )
                .where(
                    ConversationMessageRow.tenant_id == delivery.tenant_id,
                    ConversationMessageRow.conversation_id == delivery.conversation_id,
                    ConversationMessageRow.id == assistant_message_id,
                    ConversationMessageRow.role == "assistant",
                    ConversationMessageRow.message_type == "assistant_answer",
                    ConversationMessageRow.status == "accepted",
                    ConversationMessageRow.classification == "S1",
                    ConversationMessageRow.correlation_id == delivery.request_id,
                    ConversationRow.source_channel == "feishu",
                    ConversationRow.status == "active",
                    ConversationRow.classification == "S1",
                    TenantRow.status == "active",
                    PermissionScopeRow.status == "active",
                    PermissionScopeRow.valid_from <= now,
                    or_(
                        PermissionScopeRow.valid_to.is_(None),
                        PermissionScopeRow.valid_to > now,
                    ),
                )
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            return None
        try:
            message = MessageV1.model_validate(
                {
                    "id": str(row.id),
                    "conversationId": str(row.conversation_id),
                    "role": row.role,
                    "messageType": row.message_type,
                    "content": row.content_json,
                    "status": row.status,
                    "classification": row.classification,
                    "permissionScopeId": str(row.permission_scope_id),
                    "correlationId": row.correlation_id,
                    "createdAt": row.created_at,
                }
            )
        except (TypeError, ValueError) as exc:
            raise RepositoryError("FEISHU_CARD_FACT_INVALID", "Formal message is invalid.") from exc
        if not isinstance(message.content, AssistantAnswerContentV1):
            return None
        content = message.content
        result_basis: tuple[str, ...] = ()
        if content.score_result_ids:
            if len(content.score_result_ids) != 1:
                return None
            try:
                score_result_id = UUID(content.score_result_ids[0])
                score_row = await self._session.scalar(
                    select(ScoringResultRow)
                    .join(
                        ConversationRow,
                        (ConversationRow.tenant_id == ScoringResultRow.tenant_id)
                        & (ConversationRow.id == delivery.conversation_id),
                    )
                    .where(
                        ScoringResultRow.tenant_id == delivery.tenant_id,
                        ScoringResultRow.id == score_result_id,
                        ScoringResultRow.owner_user_id == ConversationRow.owner_user_id,
                        ScoringResultRow.permission_scope_id == row.permission_scope_id,
                        ScoringResultRow.classification == "S1",
                    )
                )
            except (SQLAlchemyError, ValueError) as exc:
                if isinstance(exc, SQLAlchemyError):
                    raise _failure(exc) from None
                return None
            if score_row is None:
                return None
            try:
                score_result = BaseTierResultV1.model_validate(score_row.result_json)
            except (TypeError, ValueError):
                return None
            if (
                score_result.result_id != str(score_row.id)
                or score_result.tenant_id != str(score_row.tenant_id)
                or score_result.owner_user_id != str(score_row.owner_user_id)
                or score_result.permission_scope_id != str(score_row.permission_scope_id)
                or score_result.classification != score_row.classification
                or score_result.query_kind != score_row.query_kind
                or score_result.calculation_hash != score_row.calculation_hash
            ):
                return None
            result_basis = build_authorized_result_basis(score_result)
        return AuthorizedFeishuResultSnapshot(
            markdown=content.markdown,
            business_status=(
                content.assistant_payload.status
                if content.assistant_payload is not None
                else AssistantPayloadStatus.OK
            ),
            citation_ids=tuple(content.citation_ids),
            result_basis=result_basis,
            result_refs=tuple(content.score_result_ids + content.run_status_result_ids),
            limitations=tuple(content.limitations),
        )

    async def claim_next(
        self,
        *,
        worker_id: str,
        now: datetime,
        lease_seconds: float,
    ) -> FeishuCardDeliveryClaim | None:
        if not worker_id or lease_seconds <= 0:
            raise RepositoryError("INVALID_LIMIT", "Card delivery lease is invalid.")
        available = or_(
            and_(
                FeishuCardDeliveryRow.status.in_(
                    [
                        FeishuCardDeliveryStatus.PENDING.value,
                        FeishuCardDeliveryStatus.RETRYABLE.value,
                    ]
                ),
                FeishuCardDeliveryRow.next_attempt_at <= now,
                FeishuCardDeliveryRow.attempt < FeishuCardDeliveryRow.max_attempts,
            ),
            and_(
                FeishuCardDeliveryRow.status == FeishuCardDeliveryStatus.LEASED.value,
                FeishuCardDeliveryRow.lease_until <= now,
            ),
        )
        try:
            row = await self._session.scalar(
                select(FeishuCardDeliveryRow)
                .join(TenantRow, TenantRow.id == FeishuCardDeliveryRow.tenant_id)
                .join(
                    FeishuAppBindingRow,
                    (FeishuAppBindingRow.tenant_id == FeishuCardDeliveryRow.tenant_id)
                    & (FeishuAppBindingRow.app_id == FeishuCardDeliveryRow.app_id),
                )
                .where(
                    available,
                    TenantRow.status == "active",
                    FeishuAppBindingRow.status == "active",
                )
                .order_by(
                    FeishuCardDeliveryRow.next_attempt_at,
                    FeishuCardDeliveryRow.created_at,
                    FeishuCardDeliveryRow.id,
                )
                .with_for_update(of=FeishuCardDeliveryRow, skip_locked=True)
                .limit(1)
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        if row is None:
            return None
        if row.status == FeishuCardDeliveryStatus.LEASED.value and row.attempt >= row.max_attempts:
            row.status = FeishuCardDeliveryStatus.TERMINAL.value
            row.lease_owner = None
            row.lease_until = None
            row.lease_token = None
            row.terminal_code = "FEISHU_DELIVERY_OUTCOME_UNKNOWN"
            row.terminal_at = now
            row.updated_at = now
            self._session.add(
                FeishuCardDeliveryAttemptRow(
                    id=uuid4(),
                    tenant_id=row.tenant_id,
                    delivery_id=row.id,
                    operation=(
                        FeishuCardDeliveryOperation.INITIAL_REPLY_AND_CARD.value
                        if row.card_message_id is None
                        else FeishuCardDeliveryOperation.UPDATE_CARD.value
                    ),
                    projection_version=row.projection_version,
                    attempt=row.attempt,
                    outcome="terminal",
                    failure_code="FEISHU_DELIVERY_OUTCOME_UNKNOWN",
                    occurred_at=now,
                )
            )
            await self._flush()
            return None
        token = uuid4()
        row.status = FeishuCardDeliveryStatus.LEASED.value
        row.attempt += 1
        row.lease_owner = worker_id
        row.lease_until = now + timedelta(seconds=lease_seconds)
        row.lease_token = token
        row.last_attempt_at = now
        if row.card_message_id is None and row.initial_delivery_started_at is None:
            row.initial_delivery_started_at = now
        row.updated_at = now
        await self._flush_delivery(row)
        return FeishuCardDeliveryClaim(delivery=_delivery_record(row), lease_token=token)

    async def mark_succeeded(
        self,
        *,
        claim: FeishuCardDeliveryClaim,
        receipt: FeishuCardSendReceipt,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        row = await self._locked_claim(claim)
        initial = claim.delivery.card_message_id is None
        if initial:
            if receipt.reply_message_id is None:
                raise RepositoryError("FEISHU_CARD_RECEIPT_INVALID", "Initial reply is missing.")
            if row.initial_reply_message_id is not None or row.card_message_id is not None:
                raise RepositoryError(
                    "FEISHU_CARD_STATE_CONFLICT", "Initial card is already bound."
                )
            row.initial_reply_message_id = receipt.reply_message_id
            row.card_message_id = receipt.card_message_id
            row.initial_sent_at = now
        elif receipt.reply_message_id is not None or receipt.card_message_id != row.card_message_id:
            raise RepositoryError("FEISHU_CARD_RECEIPT_INVALID", "Card update receipt is invalid.")
        row.lease_owner = None
        row.lease_until = None
        row.lease_token = None
        row.last_delivered_at = now
        row.updated_at = now
        if row.projection_version > claim.delivery.projection_version:
            row.status = FeishuCardDeliveryStatus.PENDING.value
            row.next_attempt_at = now
        else:
            row.status = FeishuCardDeliveryStatus.DELIVERED.value
        self._add_attempt(
            row=row,
            claim=claim,
            outcome="succeeded",
            failure_code=None,
            occurred_at=now,
        )
        await self._flush_delivery(row)
        return _delivery_record(row)

    async def mark_failure(
        self,
        *,
        claim: FeishuCardDeliveryClaim,
        failure_code: str,
        retry_at: datetime | None,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        safe_code = _safe_failure_code(failure_code)
        row = await self._locked_claim(claim)
        row.lease_owner = None
        row.lease_until = None
        row.lease_token = None
        row.updated_at = now
        if retry_at is None:
            row.status = FeishuCardDeliveryStatus.TERMINAL.value
            row.terminal_code = safe_code
            row.terminal_at = now
            outcome = "terminal"
        else:
            row.status = FeishuCardDeliveryStatus.RETRYABLE.value
            row.next_attempt_at = retry_at
            outcome = "retry_scheduled"
        self._add_attempt(
            row=row,
            claim=claim,
            outcome=outcome,
            failure_code=safe_code,
            occurred_at=now,
        )
        await self._flush_delivery(row)
        return _delivery_record(row)

    async def replay_terminal(
        self,
        *,
        delivery_id: UUID,
        now: datetime,
    ) -> FeishuCardDeliveryRecord | None:
        row = await self._locked_delivery_or_none(delivery_id)
        if row is None:
            return None
        if (
            row.status != FeishuCardDeliveryStatus.TERMINAL.value
            or row.terminal_code != "RETRY_EXHAUSTED"
        ):
            return None
        row.status = FeishuCardDeliveryStatus.RETRYABLE.value
        row.max_attempts = row.attempt + 5
        row.next_attempt_at = now
        row.terminal_code = None
        row.terminal_at = None
        row.manual_replay_at = now
        row.updated_at = now
        await self._flush_delivery(row)
        return _delivery_record(row)

    async def list_attempts(
        self,
        *,
        delivery_id: UUID,
    ) -> tuple[FeishuCardDeliveryAttemptRecord, ...]:
        try:
            rows = list(
                (
                    await self._session.scalars(
                        select(FeishuCardDeliveryAttemptRow)
                        .where(FeishuCardDeliveryAttemptRow.delivery_id == delivery_id)
                        .order_by(FeishuCardDeliveryAttemptRow.attempt)
                    )
                ).all()
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None
        return tuple(_attempt_record(row) for row in rows)

    async def _locked_delivery(self, delivery_id: UUID) -> FeishuCardDeliveryRow:
        row = await self._locked_delivery_or_none(delivery_id)
        if row is None:
            raise EntityNotFoundError
        return row

    async def _locked_delivery_or_none(self, delivery_id: UUID) -> FeishuCardDeliveryRow | None:
        try:
            return cast(
                FeishuCardDeliveryRow | None,
                await self._session.scalar(
                    select(FeishuCardDeliveryRow)
                    .where(FeishuCardDeliveryRow.id == delivery_id)
                    .with_for_update()
                ),
            )
        except SQLAlchemyError as exc:
            raise _failure(exc) from None

    async def _locked_claim(self, claim: FeishuCardDeliveryClaim) -> FeishuCardDeliveryRow:
        row = await self._locked_delivery(claim.delivery.id)
        if (
            row.status != FeishuCardDeliveryStatus.LEASED.value
            or row.lease_token != claim.lease_token
            or row.attempt != claim.delivery.attempt
        ):
            raise RepositoryError("FEISHU_CARD_LEASE_CONFLICT", "Card delivery lease changed.")
        return row

    def _add_attempt(
        self,
        *,
        row: FeishuCardDeliveryRow,
        claim: FeishuCardDeliveryClaim,
        outcome: str,
        failure_code: str | None,
        occurred_at: datetime,
    ) -> None:
        self._session.add(
            FeishuCardDeliveryAttemptRow(
                id=uuid4(),
                tenant_id=row.tenant_id,
                delivery_id=row.id,
                operation=(
                    FeishuCardDeliveryOperation.INITIAL_REPLY_AND_CARD.value
                    if claim.delivery.card_message_id is None
                    else FeishuCardDeliveryOperation.UPDATE_CARD.value
                ),
                projection_version=claim.delivery.projection_version,
                attempt=claim.delivery.attempt,
                outcome=outcome,
                failure_code=failure_code,
                occurred_at=occurred_at,
            )
        )

    async def _flush(self) -> None:
        try:
            await self._session.flush()
        except (IntegrityError, SQLAlchemyError) as exc:
            raise _failure(exc) from None

    async def _flush_delivery(self, row: FeishuCardDeliveryRow) -> None:
        await self._flush()
        try:
            await self._session.refresh(row)
        except SQLAlchemyError as exc:
            raise _failure(exc) from None


def _safe_failure_code(value: str) -> str:
    if not 2 <= len(value) <= 120 or not value.replace("_", "").isalnum():
        return "FEISHU_DELIVERY_FAILURE"
    return value

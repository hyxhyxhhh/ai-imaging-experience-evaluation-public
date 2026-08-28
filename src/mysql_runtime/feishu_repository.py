# ruff: noqa: E501
"""Formal MySQL read adapter for the deployed Feishu public-event replay contract."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from math import ceil
from typing import Any, cast
from uuid import UUID, uuid5

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from contracts.domain_v1.conversation import AssistantAnswerContentV1, MessageV1
from contracts.feishu import (
    FeishuCardDeliveryOperation,
    FeishuCardDeliveryStatus,
    FeishuCardProjection,
    FeishuCardStage,
    FeishuChatType,
    FeishuIngressDecision,
    FeishuIngressStatus,
    FeishuPrincipalSource,
)
from contracts.orchestration import AssistantPayloadStatus
from contracts.scoring_slice import BaseTierResultV1
from imaging_domain.feishu_outbound import (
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
from imaging_domain.feishu_persistence import (
    FeishuAppBindingRecord,
    FeishuChatBindingRecord,
    FeishuIngressDraft,
    FeishuIngressRecord,
    FeishuIngressRegistration,
    FeishuPrincipalResolution,
)
from imaging_domain.formal_persistence import (
    PrincipalScopeRecord,
    PublicEventRecord,
    TrustedPrincipalRecord,
)
from imaging_domain.persistence import EntityNotFoundError, RepositoryError

_DELIVERY_NAMESPACE = UUID("4f3fbc0b-a3e8-4cf9-8f71-25e22a0b6d75")

_EVENT_TYPES = (
    "conversation.message.accepted",
    "conversation.analysis.started",
    "conversation.retrieval.started",
    "conversation.gateway.received",
    "conversation.answer.composing",
    "conversation.answer.completed",
    "conversation.answer.failed",
)


def _database_utc(value: object) -> datetime:
    """Return a UTC-aware timestamp from MySQL's timezone-free DATETIME."""

    timestamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return timestamp.replace(tzinfo=UTC) if timestamp.tzinfo is None else timestamp.astimezone(UTC)


class MySQLRuntimePublicEventRepository:
    """Read-only cursor replay; delivery owns cursor advancement transactionally."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def list_for_conversation(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        last_event_id: UUID | None,
        limit: int,
    ) -> list[PublicEventRecord]:
        if not 1 <= limit <= 200:
            raise RepositoryError("INVALID_LIMIT", "Limit is outside the allowed range.")
        params: dict[str, object] = {
            "tenant": str(tenant_id),
            "conversation": str(conversation_id),
            "limit": limit,
        }
        cursor = ""
        if last_event_id is not None:
            params["last"] = str(last_event_id)
            anchor = await self._connection.execute(
                text(
                    "SELECT created_at FROM imaging_ai_outbox_events WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND aggregate_type='Conversation' AND aggregate_id=UUID_TO_BIN(:conversation,1) AND id=UUID_TO_BIN(:last,1)"
                ),
                params,
            )
            row = anchor.mappings().one_or_none()
            if row is None:
                raise EntityNotFoundError
            params["anchor"] = row["created_at"]
            cursor = " AND (created_at>:anchor OR (created_at=:anchor AND id>UUID_TO_BIN(:last,1)))"
        rows = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,BIN_TO_UUID(aggregate_id,1) aggregate_id,event_type,payload_json,created_at FROM imaging_ai_outbox_events WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND aggregate_type='Conversation' AND aggregate_id=UUID_TO_BIN(:conversation,1) AND event_type IN ('conversation.message.accepted','conversation.analysis.started','conversation.retrieval.started','conversation.gateway.received','conversation.answer.composing','conversation.answer.completed','conversation.answer.failed')"
                        + cursor
                        + " ORDER BY created_at,id LIMIT :limit"
                    ),
                    params,
                )
            )
            .mappings()
            .all()
        )
        return [
            PublicEventRecord(
                id=UUID(row["id"]),
                tenant_id=UUID(row["tenant_id"]),
                aggregate_id=UUID(row["aggregate_id"]),
                event_type=row["event_type"],
                payload=json.loads(row["payload_json"])
                if isinstance(row["payload_json"], str)
                else dict(row["payload_json"]),
                created_at=_database_utc(row["created_at"]),
            )
            for row in rows
        ]


class MySQLRuntimeFeishuDeliveryRepository:
    """Transaction-bound writes for the deployed delivery cursor/lease boundary."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def ensure_delivery(
        self, *, ingress_id: UUID, max_attempts: int, projection: dict[str, object]
    ) -> UUID:
        if max_attempts < 1:
            raise RepositoryError("INVALID_LIMIT", "Delivery max attempts is invalid.")
        delivery_id = uuid5(_DELIVERY_NAMESPACE, f"ingress:{ingress_id}")
        reply_key = uuid5(_DELIVERY_NAMESPACE, f"reply:{ingress_id}")
        card_key = uuid5(_DELIVERY_NAMESPACE, f"card:{ingress_id}")
        ingress = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(i.tenant_id,1) tenant_id,BIN_TO_UUID(i.command_id,1) command_id,"
                        "BIN_TO_UUID(i.conversation_id,1) conversation_id,i.app_id,i.message_id,i.trace_id "
                        "FROM imaging_ai_feishu_ingress i JOIN imaging_ai_tenants t "
                        "ON t.id=i.tenant_id AND t.status='active' JOIN imaging_ai_feishu_app_bindings a "
                        "ON a.tenant_id=i.tenant_id AND a.app_id=i.app_id AND a.status='active' "
                        "WHERE i.id=UUID_TO_BIN(:ingress,1) AND i.status='command_submitted' "
                        "AND i.decision_code='accepted' FOR UPDATE"
                    ),
                    {"ingress": str(ingress_id)},
                )
            )
            .mappings()
            .one_or_none()
        )
        if ingress is None or ingress["command_id"] is None or ingress["conversation_id"] is None:
            raise EntityNotFoundError
        await self._connection.execute(
            text(
                "INSERT INTO imaging_ai_feishu_deliveries("
                "id,tenant_id,ingress_id,command_id,conversation_id,app_id,source_message_id,trace_id,"
                "request_id,reply_idempotency_key,card_idempotency_key,projection_json,max_attempts,"
                "next_attempt_at,claim_enabled,claim_ready_at) VALUES(UUID_TO_BIN(:id,1),"
                "UUID_TO_BIN(:tenant,1),UUID_TO_BIN(:ingress,1),UUID_TO_BIN(:command,1),"
                "UUID_TO_BIN(:conversation,1),:app,:message,:trace,:request,UUID_TO_BIN(:reply,1),"
                "UUID_TO_BIN(:card,1),CAST(:projection AS JSON),:max_attempts,UTC_TIMESTAMP(6),1,UTC_TIMESTAMP(6)) "
                "ON DUPLICATE KEY UPDATE id=id"
            ),
            {
                "id": str(delivery_id),
                "tenant": ingress["tenant_id"],
                "ingress": str(ingress_id),
                "command": ingress["command_id"],
                "conversation": ingress["conversation_id"],
                "app": ingress["app_id"],
                "message": ingress["message_id"],
                "trace": ingress["trace_id"],
                "request": ingress["command_id"],
                "reply": str(reply_key),
                "card": str(card_key),
                "projection": json.dumps(projection, separators=(",", ":")),
                "max_attempts": max_attempts,
            },
        )
        existing = await self._connection.scalar(
            text(
                "SELECT BIN_TO_UUID(id,1) FROM imaging_ai_feishu_deliveries "
                "WHERE ingress_id=UUID_TO_BIN(:ingress,1) FOR UPDATE"
            ),
            {"ingress": str(ingress_id)},
        )
        if existing is None:
            raise RepositoryError("REPOSITORY_OPERATION_FAILED", "Persistence operation failed.")
        return UUID(str(existing))

    async def list_attempts(self, *, delivery_id: UUID) -> list[dict[str, object]]:
        rows = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(delivery_id,1) delivery_id,"
                        "operation,projection_version,attempt,outcome,failure_code,occurred_at "
                        "FROM imaging_ai_feishu_delivery_attempts WHERE delivery_id=UUID_TO_BIN(:id,1) "
                        "ORDER BY attempt,id"
                    ),
                    {"id": str(delivery_id)},
                )
            )
            .mappings()
            .all()
        )
        return [dict(row) for row in rows]

    async def advance_public_event_cursor(
        self, *, delivery_id: UUID, public_event_id: UUID
    ) -> bool:
        delivery = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(tenant_id,1) tenant_id,BIN_TO_UUID(conversation_id,1) conversation_id,"
                        "BIN_TO_UUID(last_public_event_id,1) last_event FROM imaging_ai_feishu_deliveries "
                        "WHERE id=UUID_TO_BIN(:delivery,1) FOR UPDATE"
                    ),
                    {"delivery": str(delivery_id)},
                )
            )
            .mappings()
            .one_or_none()
        )
        if delivery is None:
            raise EntityNotFoundError
        event = (
            (
                await self._connection.execute(
                    text(
                        "SELECT created_at FROM imaging_ai_outbox_events WHERE id=UUID_TO_BIN(:event,1) "
                        "AND tenant_id=UUID_TO_BIN(:tenant,1) AND aggregate_type='Conversation' "
                        "AND aggregate_id=UUID_TO_BIN(:conversation,1) AND event_type IN "
                        "('conversation.message.accepted','conversation.analysis.started',"
                        "'conversation.retrieval.started','conversation.gateway.received',"
                        "'conversation.answer.composing','conversation.answer.completed',"
                        "'conversation.answer.failed')"
                    ),
                    {
                        "event": str(public_event_id),
                        "tenant": delivery["tenant_id"],
                        "conversation": delivery["conversation_id"],
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if event is None:
            raise EntityNotFoundError
        if delivery["last_event"] == str(public_event_id):
            return True
        if delivery["last_event"] is not None:
            cursor = await self._connection.scalar(
                text(
                    "SELECT created_at FROM imaging_ai_outbox_events WHERE id=UUID_TO_BIN(:event,1)"
                ),
                {"event": delivery["last_event"]},
            )
            if cursor is None or (event["created_at"], str(public_event_id)) < (
                cursor,
                delivery["last_event"],
            ):
                raise ValueError("public event cursor regression")
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_feishu_deliveries SET last_public_event_id=UUID_TO_BIN(:event,1),updated_at=UTC_TIMESTAMP(6) WHERE id=UUID_TO_BIN(:delivery,1)"
            ),
            {"delivery": str(delivery_id), "event": str(public_event_id)},
        )
        return result.rowcount == 1

    async def claim_next(
        self, *, worker_id: str, lease_seconds: int
    ) -> tuple[UUID, UUID, int, int] | None:
        now = await self._connection.scalar(text("SELECT UTC_TIMESTAMP(6)"))
        candidates = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(id,1) delivery_id "
                        "FROM imaging_ai_feishu_deliveries "
                        "FORCE INDEX (ix_imaging_ai_feishu_delivery_claim_projection) "
                        "WHERE claim_enabled=1 AND status IN ('pending','retryable','leased') "
                        "AND claim_ready_at<=:now AND next_attempt_at<=:now "
                        "AND attempt<max_attempts ORDER BY next_attempt_at,created_at,id LIMIT 32"
                    ),
                    {"now": now},
                )
            )
            .mappings()
            .all()
        )
        for candidate in candidates:
            row = (
                (
                    await self._connection.execute(
                        text(
                            "SELECT BIN_TO_UUID(id,1) delivery_id FROM imaging_ai_feishu_deliveries "
                            "WHERE id=UUID_TO_BIN(:delivery,1) AND claim_enabled=1 "
                            "AND status IN ('pending','retryable','leased') "
                            "AND claim_ready_at<=:now AND next_attempt_at<=:now "
                            "AND attempt<max_attempts FOR UPDATE SKIP LOCKED"
                        ),
                        {"delivery": candidate["delivery_id"], "now": now},
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                continue
            token = uuid5(
                _DELIVERY_NAMESPACE,
                f"lease:{row['delivery_id']}:{worker_id}:{now}",
            )
            result = await self._connection.execute(
                text(
                    "UPDATE imaging_ai_feishu_deliveries SET status='leased',attempt=attempt+1,lease_owner=:worker,"
                    "lease_token=UUID_TO_BIN(:token,1),lease_until=DATE_ADD(:now,INTERVAL :seconds SECOND),"
                    "claim_enabled=1,claim_ready_at=DATE_ADD(:now,INTERVAL :seconds SECOND),"
                    "initial_delivery_started_at=IF(card_message_id IS NULL AND initial_delivery_started_at IS NULL,:now,initial_delivery_started_at),"
                    "last_attempt_at=:now,updated_at=:now WHERE id=UUID_TO_BIN(:delivery,1) "
                    "AND claim_enabled=1 AND status IN ('pending','retryable','leased') "
                    "AND claim_ready_at<=:now AND next_attempt_at<=:now AND attempt<max_attempts"
                ),
                {
                    "delivery": row["delivery_id"],
                    "worker": worker_id,
                    "token": str(token),
                    "seconds": lease_seconds,
                    "now": now,
                },
            )
            if result.rowcount != 1:
                continue
            state = await self._connection.execute(
                text(
                    "SELECT attempt,projection_version FROM imaging_ai_feishu_deliveries "
                    "WHERE id=UUID_TO_BIN(:id,1)"
                ),
                {"id": row["delivery_id"]},
            )
            current = state.mappings().one()
            return (
                UUID(row["delivery_id"]),
                token,
                int(current["attempt"]),
                int(current["projection_version"]),
            )
        return None

    async def finish(
        self,
        *,
        delivery_id: UUID,
        worker_id: str,
        lease_token: UUID,
        attempt: int,
        succeeded: bool,
        failure_code: str | None = None,
        reply_message_id: str | None = None,
        card_message_id: str | None = None,
        expected_projection_version: int | None = None,
    ) -> bool:
        now = await self._connection.scalar(text("SELECT UTC_TIMESTAMP(6)"))
        locked = (
            (
                await self._connection.execute(
                    text(
                        "SELECT initial_reply_message_id,card_message_id,projection_version "
                        "FROM imaging_ai_feishu_deliveries "
                        "WHERE id=UUID_TO_BIN(:delivery,1) AND status='leased' "
                        "AND lease_owner=:worker AND lease_token=UUID_TO_BIN(:token,1) "
                        "AND attempt=:attempt AND lease_until>:now FOR UPDATE"
                    ),
                    {
                        "delivery": str(delivery_id),
                        "worker": worker_id,
                        "token": str(lease_token),
                        "attempt": attempt,
                        "now": now,
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if locked is None:
            return False
        initial = locked["card_message_id"] is None
        if succeeded and initial:
            if reply_message_id is None or locked["initial_reply_message_id"] is not None:
                raise RepositoryError("FEISHU_CARD_RECEIPT_INVALID", "Initial reply is invalid.")
        elif succeeded and (
            reply_message_id is not None or card_message_id != locked["card_message_id"]
        ):
            raise RepositoryError("FEISHU_CARD_RECEIPT_INVALID", "Card update receipt is invalid.")
        expected_projection = (
            int(locked["projection_version"])
            if expected_projection_version is None
            else expected_projection_version
        )
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_feishu_deliveries SET "
                "status=IF(:succeeded,IF(projection_version>:projection,'pending','delivered'),'terminal'),"
                "terminal_code=IF(:succeeded,NULL,:failure),terminal_at=IF(:succeeded,NULL,:now),lease_owner=NULL,"
                "lease_until=NULL,lease_token=NULL,"
                "claim_enabled=IF(:succeeded,IF(projection_version>:projection,1,0),0),"
                "claim_ready_at=:now,next_attempt_at=IF(:succeeded AND projection_version>:projection,:now,next_attempt_at),"
                "initial_reply_message_id=IF(:initial,:reply,initial_reply_message_id),"
                "card_message_id=IF(:initial,:card,card_message_id),"
                "initial_sent_at=IF(:succeeded AND :initial,:now,initial_sent_at),"
                "last_delivered_at=IF(:succeeded,:now,last_delivered_at),"
                "updated_at=:now WHERE id=UUID_TO_BIN(:delivery,1) AND status='leased' "
                "AND lease_owner=:worker AND lease_token=UUID_TO_BIN(:token,1) "
                "AND attempt=:attempt AND lease_until>:now"
            ),
            {
                "delivery": str(delivery_id),
                "worker": worker_id,
                "token": str(lease_token),
                "attempt": attempt,
                "succeeded": succeeded,
                "failure": failure_code,
                "reply": reply_message_id,
                "card": card_message_id,
                "initial": initial,
                "projection": expected_projection,
                "now": now,
            },
        )
        if result.rowcount != 1:
            return False
        await self._append_attempt(
            delivery_id=delivery_id,
            operation="initial_reply_and_card" if initial else "update_card",
            attempt=attempt,
            outcome="succeeded" if succeeded else "terminal",
            failure_code=None if succeeded else failure_code,
            occurred_at=now,
        )
        return True

    async def heartbeat(
        self,
        *,
        delivery_id: UUID,
        worker_id: str,
        lease_token: UUID,
        attempt: int,
        lease_seconds: int,
    ) -> bool:
        now = await self._connection.scalar(text("SELECT UTC_TIMESTAMP(6)"))
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_feishu_deliveries SET lease_until=DATE_ADD(:now,INTERVAL :seconds SECOND),"
                "claim_ready_at=DATE_ADD(:now,INTERVAL :seconds SECOND),updated_at=:now "
                "WHERE id=UUID_TO_BIN(:delivery,1) AND status='leased' AND lease_owner=:worker "
                "AND lease_token=UUID_TO_BIN(:token,1) AND attempt=:attempt AND lease_until>:now"
            ),
            {
                "delivery": str(delivery_id),
                "worker": worker_id,
                "token": str(lease_token),
                "attempt": attempt,
                "seconds": lease_seconds,
                "now": now,
            },
        )
        return result.rowcount == 1

    async def fail(
        self,
        *,
        delivery_id: UUID,
        worker_id: str,
        lease_token: UUID,
        attempt: int,
        failure_code: str,
        retry_at: datetime | None,
    ) -> bool:
        now = await self._connection.scalar(text("SELECT UTC_TIMESTAMP(6)"))
        terminal = retry_at is None
        prior_card = await self._connection.scalar(
            text(
                "SELECT card_message_id FROM imaging_ai_feishu_deliveries "
                "WHERE id=UUID_TO_BIN(:delivery,1) AND status='leased' "
                "AND lease_owner=:worker AND lease_token=UUID_TO_BIN(:token,1) "
                "AND attempt=:attempt AND lease_until>:now FOR UPDATE"
            ),
            {
                "delivery": str(delivery_id),
                "worker": worker_id,
                "token": str(lease_token),
                "attempt": attempt,
                "now": now,
            },
        )
        if prior_card is None and not await self._connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_feishu_deliveries "
                "WHERE id=UUID_TO_BIN(:delivery,1) AND status='leased' "
                "AND lease_owner=:worker AND lease_token=UUID_TO_BIN(:token,1) "
                "AND attempt=:attempt AND lease_until>:now"
            ),
            {
                "delivery": str(delivery_id),
                "worker": worker_id,
                "token": str(lease_token),
                "attempt": attempt,
                "now": now,
            },
        ):
            return False
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_feishu_deliveries SET status=IF(:terminal,'terminal','retryable'),"
                "terminal_code=IF(:terminal,:failure,NULL),terminal_at=IF(:terminal,:now,NULL),"
                "next_attempt_at=IF(:terminal,next_attempt_at,:retry_at),lease_owner=NULL,lease_until=NULL,"
                "lease_token=NULL,claim_enabled=IF(:terminal,0,1),claim_ready_at=IF(:terminal,:now,:retry_at),"
                "updated_at=:now WHERE id=UUID_TO_BIN(:delivery,1) AND status='leased' "
                "AND lease_owner=:worker AND lease_token=UUID_TO_BIN(:token,1) "
                "AND attempt=:attempt AND lease_until>:now"
            ),
            {
                "delivery": str(delivery_id),
                "worker": worker_id,
                "token": str(lease_token),
                "attempt": attempt,
                "failure": failure_code,
                "retry_at": retry_at,
                "terminal": terminal,
                "now": now,
            },
        )
        if result.rowcount != 1:
            return False
        await self._append_attempt(
            delivery_id=delivery_id,
            operation="update_card" if prior_card is not None else "initial_reply_and_card",
            attempt=attempt,
            outcome="terminal" if terminal else "retry_scheduled",
            failure_code=failure_code,
            occurred_at=now,
        )
        return True

    async def _append_attempt(
        self,
        *,
        delivery_id: UUID,
        operation: str,
        attempt: int,
        outcome: str,
        failure_code: str | None,
        occurred_at: datetime,
    ) -> None:
        await self._connection.execute(
            text(
                "INSERT INTO imaging_ai_feishu_delivery_attempts("
                "id,tenant_id,delivery_id,operation,projection_version,attempt,outcome,"
                "failure_code,occurred_at) SELECT UUID_TO_BIN(UUID(),1),tenant_id,id,"
                ":operation,projection_version,:attempt,:outcome,:failure,:occurred "
                "FROM imaging_ai_feishu_deliveries WHERE id=UUID_TO_BIN(:delivery,1)"
            ),
            {
                "delivery": str(delivery_id),
                "operation": operation,
                "attempt": attempt,
                "outcome": outcome,
                "failure": failure_code,
                "occurred": occurred_at,
            },
        )

    async def apply_projection(
        self,
        *,
        delivery_id: UUID,
        public_event_id: UUID,
        stage: str,
        projection: dict[str, object],
    ) -> bool:
        ranks = {
            "queued": 0,
            "understanding": 1,
            "retrieving": 2,
            "validating": 3,
            "composing": 4,
            "final": 5,
        }
        if stage not in ranks:
            raise ValueError("invalid Feishu projection stage")
        serialized = json.dumps(projection, separators=(",", ":"), sort_keys=True)
        delivery = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(tenant_id,1) tenant_id,"
                        "BIN_TO_UUID(conversation_id,1) conversation_id,"
                        "BIN_TO_UUID(last_public_event_id,1) last_event,stage_rank,status,"
                        "CAST(projection_json AS CHAR) projection_json "
                        "FROM imaging_ai_feishu_deliveries "
                        "WHERE id=UUID_TO_BIN(:delivery,1) FOR UPDATE"
                    ),
                    {"delivery": str(delivery_id)},
                )
            )
            .mappings()
            .one_or_none()
        )
        if delivery is None:
            raise EntityNotFoundError
        event = (
            (
                await self._connection.execute(
                    text(
                        "SELECT created_at FROM imaging_ai_outbox_events "
                        "WHERE id=UUID_TO_BIN(:event,1) AND tenant_id=UUID_TO_BIN(:tenant,1) "
                        "AND aggregate_type='Conversation' "
                        "AND aggregate_id=UUID_TO_BIN(:conversation,1) AND event_type IN "
                        "('conversation.message.accepted','conversation.analysis.started',"
                        "'conversation.retrieval.started','conversation.gateway.received',"
                        "'conversation.answer.composing','conversation.answer.completed',"
                        "'conversation.answer.failed')"
                    ),
                    {
                        "event": str(public_event_id),
                        "tenant": delivery["tenant_id"],
                        "conversation": delivery["conversation_id"],
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if event is None:
            raise EntityNotFoundError
        if delivery["last_event"] == str(public_event_id):
            return True
        if delivery["last_event"] is not None:
            cursor = await self._connection.scalar(
                text(
                    "SELECT created_at FROM imaging_ai_outbox_events WHERE id=UUID_TO_BIN(:event,1)"
                ),
                {"event": delivery["last_event"]},
            )
            if cursor is None or (event["created_at"], str(public_event_id)) < (
                cursor,
                delivery["last_event"],
            ):
                raise ValueError("public event cursor regression")
        same_projection = delivery["projection_json"] == serialized
        only_advance_cursor = (
            delivery["status"] == "terminal"
            or ranks[stage] < int(delivery["stage_rank"])
            or int(delivery["stage_rank"]) == ranks["final"]
            or (ranks[stage] == int(delivery["stage_rank"]) and same_projection)
        )
        if only_advance_cursor:
            result = await self._connection.execute(
                text(
                    "UPDATE imaging_ai_feishu_deliveries SET "
                    "last_public_event_id=UUID_TO_BIN(:event,1),updated_at=UTC_TIMESTAMP(6) "
                    "WHERE id=UUID_TO_BIN(:delivery,1)"
                ),
                {"delivery": str(delivery_id), "event": str(public_event_id)},
            )
        else:
            result = await self._connection.execute(
                text(
                    "UPDATE imaging_ai_feishu_deliveries SET "
                    "last_public_event_id=UUID_TO_BIN(:event,1),stage=:stage,"
                    "stage_rank=:rank,projection_version=projection_version+1,"
                    "projection_json=CAST(:projection AS JSON),"
                    # A post-delivery public event must make the card claimable
                    # again.  The former MySQL trigger maintained this derived
                    # projection; keep it in the same transaction as the state
                    # transition so a worker cannot strand a pending update.
                    "claim_enabled=IF(status IN ('pending','retryable','delivered'),1,claim_enabled),"
                    "claim_ready_at=IF(status IN ('pending','retryable','delivered'),UTC_TIMESTAMP(6),claim_ready_at),"
                    "status=IF(status IN ('pending','retryable','delivered'),'pending',status),"
                    "next_attempt_at=IF(status IN ('pending','retryable','delivered'),UTC_TIMESTAMP(6),next_attempt_at),"
                    "updated_at=UTC_TIMESTAMP(6) WHERE id=UUID_TO_BIN(:delivery,1)"
                ),
                {
                    "delivery": str(delivery_id),
                    "event": str(public_event_id),
                    "stage": stage,
                    "rank": ranks[stage],
                    "projection": serialized,
                },
            )
        return result.rowcount == 1

    async def replay_terminal(self, *, delivery_id: UUID) -> bool:
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_feishu_deliveries SET status='retryable',max_attempts=attempt+5,next_attempt_at=UTC_TIMESTAMP(6),claim_enabled=1,claim_ready_at=UTC_TIMESTAMP(6),terminal_code=NULL,terminal_at=NULL,manual_replay_at=UTC_TIMESTAMP(6),updated_at=UTC_TIMESTAMP(6) WHERE id=UUID_TO_BIN(:delivery,1) AND status='terminal' AND terminal_code='RETRY_EXHAUSTED'"
            ),
            {"delivery": str(delivery_id)},
        )
        return result.rowcount == 1


class MySQLRuntimeFeishuOutboundRepository:
    """Formal MySQL implementation of the deployed Feishu outbound port.

    The underlying procedures own every state mutation.  This adapter only
    marshals the PostgreSQL port's typed facts to and from those procedures;
    it deliberately never uses phase/PoC tables or direct delivery DML.
    """

    _delivery_columns = (
        "BIN_TO_UUID(id,1) id,BIN_TO_UUID(tenant_id,1) tenant_id,"
        "BIN_TO_UUID(ingress_id,1) ingress_id,BIN_TO_UUID(command_id,1) command_id,"
        "BIN_TO_UUID(conversation_id,1) conversation_id,app_id,source_message_id,"
        "trace_id,request_id,BIN_TO_UUID(reply_idempotency_key,1) reply_key,"
        "BIN_TO_UUID(card_idempotency_key,1) card_key,stage,projection_version,"
        "projection_json,BIN_TO_UUID(last_public_event_id,1) last_public_event_id,status,"
        "attempt,max_attempts,next_attempt_at,lease_owner,lease_until,"
        "BIN_TO_UUID(lease_token,1) lease_token,initial_reply_message_id,card_message_id,"
        "initial_delivery_started_at,initial_sent_at,last_attempt_at,last_delivered_at,"
        "terminal_code,terminal_at,manual_replay_at,created_at,updated_at"
    )

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection
        self._raw = MySQLRuntimeFeishuDeliveryRepository(connection)

    @staticmethod
    def _json(value: object) -> dict[str, object]:
        if isinstance(value, str):
            decoded = json.loads(value)
            if isinstance(decoded, dict):
                return cast(dict[str, object], decoded)
            raise ValueError("JSON fact must be an object")
        return cast(dict[str, object], value)  # aiomysql may return a mapping.

    @classmethod
    def _delivery(cls, row: object) -> FeishuCardDeliveryRecord:
        values: Any = row
        try:
            projection = FeishuCardProjection.model_validate(cls._json(values["projection_json"]))
            return FeishuCardDeliveryRecord(
                id=UUID(values["id"]),
                tenant_id=UUID(values["tenant_id"]),
                ingress_id=UUID(values["ingress_id"]),
                command_id=UUID(values["command_id"]),
                conversation_id=UUID(values["conversation_id"]),
                app_id=values["app_id"],
                source_message_id=values["source_message_id"],
                trace_id=values["trace_id"],
                request_id=values["request_id"],
                reply_idempotency_key=UUID(values["reply_key"]),
                card_idempotency_key=UUID(values["card_key"]),
                stage=FeishuCardStage(values["stage"]),
                projection_version=int(values["projection_version"]),
                projection=projection,
                last_public_event_id=(
                    UUID(values["last_public_event_id"]) if values["last_public_event_id"] else None
                ),
                status=FeishuCardDeliveryStatus(values["status"]),
                attempt=int(values["attempt"]),
                max_attempts=int(values["max_attempts"]),
                next_attempt_at=_database_utc(values["next_attempt_at"]),
                lease_owner=values["lease_owner"],
                lease_until=(
                    _database_utc(values["lease_until"])
                    if values["lease_until"] is not None
                    else None
                ),
                lease_token=UUID(values["lease_token"]) if values["lease_token"] else None,
                initial_reply_message_id=values["initial_reply_message_id"],
                card_message_id=values["card_message_id"],
                initial_delivery_started_at=(
                    _database_utc(values["initial_delivery_started_at"])
                    if values["initial_delivery_started_at"] is not None
                    else None
                ),
                initial_sent_at=(
                    _database_utc(values["initial_sent_at"])
                    if values["initial_sent_at"] is not None
                    else None
                ),
                last_attempt_at=(
                    _database_utc(values["last_attempt_at"])
                    if values["last_attempt_at"] is not None
                    else None
                ),
                last_delivered_at=(
                    _database_utc(values["last_delivered_at"])
                    if values["last_delivered_at"] is not None
                    else None
                ),
                terminal_code=values["terminal_code"],
                terminal_at=(
                    _database_utc(values["terminal_at"])
                    if values["terminal_at"] is not None
                    else None
                ),
                manual_replay_at=(
                    _database_utc(values["manual_replay_at"])
                    if values["manual_replay_at"] is not None
                    else None
                ),
                created_at=_database_utc(values["created_at"]),
                updated_at=_database_utc(values["updated_at"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RepositoryError(
                "FEISHU_CARD_FACT_INVALID", "Card delivery fact is invalid."
            ) from exc

    async def _get(self, delivery_id: UUID) -> FeishuCardDeliveryRecord:
        row = (
            (
                await self._connection.execute(
                    text(
                        "SELECT " + self._delivery_columns + " FROM imaging_ai_feishu_deliveries "
                        "WHERE id=UUID_TO_BIN(:id,1)"
                    ),
                    {"id": str(delivery_id)},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise EntityNotFoundError
        return self._delivery(row)

    async def list_projectable_ingress_ids(self, *, limit: int) -> tuple[UUID, ...]:
        if not 1 <= limit <= 100:
            raise RepositoryError("INVALID_LIMIT", "Limit is outside the allowed range.")
        rows = (
            (
                await self._connection.execute(
                    text("""
SELECT BIN_TO_UUID(i.id,1) id
FROM imaging_ai_feishu_ingress i
JOIN imaging_ai_tenants t ON t.id=i.tenant_id AND t.status='active'
JOIN imaging_ai_feishu_app_bindings a ON a.tenant_id=i.tenant_id AND a.app_id=i.app_id AND a.status='active'
LEFT JOIN imaging_ai_feishu_deliveries d ON d.ingress_id=i.id
WHERE i.status='command_submitted' AND i.decision_code='accepted'
AND (d.id IS NULL OR EXISTS (
  SELECT 1 FROM imaging_ai_outbox_events e
  LEFT JOIN imaging_ai_outbox_events anchor ON anchor.id=d.last_public_event_id
  WHERE e.tenant_id=i.tenant_id AND e.aggregate_type='Conversation'
    AND e.aggregate_id=i.conversation_id
    AND e.event_type IN ('conversation.message.accepted','conversation.analysis.started','conversation.retrieval.started','conversation.gateway.received','conversation.answer.composing','conversation.answer.completed','conversation.answer.failed')
    AND JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.correlationId'))=d.request_id
    AND (d.last_public_event_id IS NULL OR e.created_at>anchor.created_at OR (e.created_at=anchor.created_at AND e.id>d.last_public_event_id))
)) ORDER BY i.received_at,i.id LIMIT :limit
"""),
                    {"limit": limit},
                )
            )
            .mappings()
            .all()
        )
        return tuple(UUID(row["id"]) for row in rows)

    async def inspect_projectable_backlog(self) -> FeishuProjectionBacklogStats:
        row = (
            (
                await self._connection.execute(
                    text("""
SELECT COUNT(*) depth,MIN(i.received_at) oldest_received_at
FROM imaging_ai_feishu_ingress i
JOIN imaging_ai_tenants t ON t.id=i.tenant_id AND t.status='active'
JOIN imaging_ai_feishu_app_bindings a ON a.tenant_id=i.tenant_id AND a.app_id=i.app_id AND a.status='active'
LEFT JOIN imaging_ai_feishu_deliveries d ON d.ingress_id=i.id
WHERE i.status='command_submitted' AND i.decision_code='accepted'
AND (d.id IS NULL OR EXISTS (
  SELECT 1 FROM imaging_ai_outbox_events e
  LEFT JOIN imaging_ai_outbox_events anchor ON anchor.id=d.last_public_event_id
  WHERE e.tenant_id=i.tenant_id AND e.aggregate_type='Conversation'
    AND e.aggregate_id=i.conversation_id
    AND e.event_type IN ('conversation.message.accepted','conversation.analysis.started','conversation.retrieval.started','conversation.gateway.received','conversation.answer.composing','conversation.answer.completed','conversation.answer.failed')
    AND JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.correlationId'))=d.request_id
    AND (d.last_public_event_id IS NULL OR e.created_at>anchor.created_at OR (e.created_at=anchor.created_at AND e.id>d.last_public_event_id))
))
""")
                )
            )
            .mappings()
            .one()
        )
        oldest = row["oldest_received_at"]
        return FeishuProjectionBacklogStats(
            depth=int(row["depth"]),
            oldest_received_at=_database_utc(oldest) if oldest is not None else None,
        )

    async def claim_projectable_ingress(self, *, ingress_id: UUID) -> bool:
        locked = await self._connection.scalar(
            text(
                "SELECT BIN_TO_UUID(id,1) FROM imaging_ai_feishu_ingress "
                "WHERE id=UUID_TO_BIN(:id,1) FOR UPDATE SKIP LOCKED"
            ),
            {"id": str(ingress_id)},
        )
        if locked is None:
            return False
        eligible = await self._connection.scalar(
            text("""
SELECT 1
FROM imaging_ai_feishu_ingress i
JOIN imaging_ai_tenants t ON t.id=i.tenant_id AND t.status='active'
JOIN imaging_ai_feishu_app_bindings a ON a.tenant_id=i.tenant_id AND a.app_id=i.app_id AND a.status='active'
LEFT JOIN imaging_ai_feishu_deliveries d ON d.ingress_id=i.id
WHERE i.id=UUID_TO_BIN(:id,1) AND i.status='command_submitted' AND i.decision_code='accepted'
AND (d.id IS NULL OR EXISTS (
  SELECT 1 FROM imaging_ai_outbox_events e
  LEFT JOIN imaging_ai_outbox_events anchor ON anchor.id=d.last_public_event_id
  WHERE e.tenant_id=i.tenant_id AND e.aggregate_type='Conversation'
    AND e.aggregate_id=i.conversation_id
    AND e.event_type IN ('conversation.message.accepted','conversation.analysis.started','conversation.retrieval.started','conversation.gateway.received','conversation.answer.composing','conversation.answer.completed','conversation.answer.failed')
    AND JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.correlationId'))=d.request_id
    AND (d.last_public_event_id IS NULL OR e.created_at>anchor.created_at OR (e.created_at=anchor.created_at AND e.id>d.last_public_event_id))
)) LIMIT 1
"""),
            {"id": str(ingress_id)},
        )
        return eligible is not None

    async def ensure_delivery(
        self, *, ingress_id: UUID, now: datetime, max_attempts: int
    ) -> FeishuCardDeliveryRecord | None:
        del now  # The formal MySQL procedure fixes one database UTC timestamp.
        ingress = (
            (
                await self._connection.execute(
                    text(
                        "SELECT trace_id,BIN_TO_UUID(command_id,1) command_id "
                        "FROM imaging_ai_feishu_ingress WHERE id=UUID_TO_BIN(:id,1)"
                    ),
                    {"id": str(ingress_id)},
                )
            )
            .mappings()
            .one_or_none()
        )
        if ingress is None or ingress["command_id"] is None:
            return None
        projection = build_initial_feishu_card_projection(
            trace_id=cast(str, ingress["trace_id"]),
            request_id=cast(str, ingress["command_id"]),
        ).model_dump(mode="json", by_alias=True)
        try:
            result_id = await self._raw.ensure_delivery(
                ingress_id=ingress_id, max_attempts=max_attempts, projection=projection
            )
        except Exception as exc:
            # PG returns None for an ingress which is not currently projectable.
            if getattr(exc, "code", None) in {"ENTITY_NOT_FOUND", "REPOSITORY_OPERATION_FAILED"}:
                return None
            raise
        return await self._get(result_id)

    async def list_deliveries(self, *, ingress_id: UUID) -> tuple[FeishuCardDeliveryRecord, ...]:
        rows = (
            (
                await self._connection.execute(
                    text(
                        "SELECT " + self._delivery_columns + " FROM imaging_ai_feishu_deliveries "
                        "WHERE ingress_id=UUID_TO_BIN(:id,1) ORDER BY created_at,id"
                    ),
                    {"id": str(ingress_id)},
                )
            )
            .mappings()
            .all()
        )
        return tuple(self._delivery(row) for row in rows)

    async def apply_projection(
        self,
        *,
        delivery_id: UUID,
        public_event_id: UUID,
        stage: FeishuCardStage,
        projection: FeishuCardProjection,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        del now
        await self._raw.apply_projection(
            delivery_id=delivery_id,
            public_event_id=public_event_id,
            stage=stage.value,
            projection=projection.model_dump(mode="json", by_alias=True),
        )
        return await self._get(delivery_id)

    async def advance_public_event_cursor(
        self, *, delivery_id: UUID, public_event_id: UUID, now: datetime
    ) -> FeishuCardDeliveryRecord:
        del now
        await self._raw.advance_public_event_cursor(
            delivery_id=delivery_id, public_event_id=public_event_id
        )
        return await self._get(delivery_id)

    async def claim_next(
        self, *, worker_id: str, now: datetime, lease_seconds: float
    ) -> FeishuCardDeliveryClaim | None:
        del now
        if not worker_id or lease_seconds <= 0:
            raise RepositoryError("INVALID_LIMIT", "Card delivery lease is invalid.")
        result = await self._raw.claim_next(worker_id=worker_id, lease_seconds=ceil(lease_seconds))
        if result is None:
            return None
        delivery_id, token, _attempt, _version = result
        return FeishuCardDeliveryClaim(delivery=await self._get(delivery_id), lease_token=token)

    async def mark_succeeded(
        self, *, claim: FeishuCardDeliveryClaim, receipt: FeishuCardSendReceipt, now: datetime
    ) -> FeishuCardDeliveryRecord:
        del now
        accepted = await self._raw.finish(
            delivery_id=claim.delivery.id,
            worker_id=claim.delivery.lease_owner or "",
            lease_token=claim.lease_token,
            attempt=claim.delivery.attempt,
            succeeded=True,
            reply_message_id=receipt.reply_message_id,
            card_message_id=receipt.card_message_id,
            expected_projection_version=claim.delivery.projection_version,
        )
        if not accepted:
            raise RepositoryError("FEISHU_CARD_LEASE_CONFLICT", "Card delivery lease changed.")
        return await self._get(claim.delivery.id)

    async def mark_failure(
        self,
        *,
        claim: FeishuCardDeliveryClaim,
        failure_code: str,
        retry_at: datetime | None,
        now: datetime,
    ) -> FeishuCardDeliveryRecord:
        del now
        accepted = await self._raw.fail(
            delivery_id=claim.delivery.id,
            worker_id=claim.delivery.lease_owner or "",
            lease_token=claim.lease_token,
            attempt=claim.delivery.attempt,
            failure_code=failure_code,
            retry_at=retry_at,
        )
        if not accepted:
            raise RepositoryError("FEISHU_CARD_LEASE_CONFLICT", "Card delivery lease changed.")
        return await self._get(claim.delivery.id)

    async def replay_terminal(
        self, *, delivery_id: UUID, now: datetime
    ) -> FeishuCardDeliveryRecord | None:
        del now
        if not await self._raw.replay_terminal(delivery_id=delivery_id):
            return None
        return await self._get(delivery_id)

    async def list_attempts(
        self, *, delivery_id: UUID
    ) -> tuple[FeishuCardDeliveryAttemptRecord, ...]:
        rows = (
            (
                await self._connection.execute(
                    text("""
SELECT BIN_TO_UUID(id,1) id,BIN_TO_UUID(delivery_id,1) delivery_id,operation,projection_version,
attempt,outcome,failure_code,occurred_at FROM imaging_ai_feishu_delivery_attempts
WHERE delivery_id=UUID_TO_BIN(:id,1) ORDER BY attempt,id
"""),
                    {"id": str(delivery_id)},
                )
            )
            .mappings()
            .all()
        )
        return tuple(
            FeishuCardDeliveryAttemptRecord(
                id=UUID(row["id"]),
                delivery_id=UUID(row["delivery_id"]),
                operation=FeishuCardDeliveryOperation(row["operation"]),
                projection_version=int(row["projection_version"]),
                attempt=int(row["attempt"]),
                outcome=row["outcome"],
                failure_code=row["failure_code"],
                occurred_at=_database_utc(row["occurred_at"]),
            )
            for row in rows
        )

    async def load_authorized_snapshot(
        self, *, delivery: FeishuCardDeliveryRecord, assistant_message_id: UUID
    ) -> AuthorizedFeishuResultSnapshot | None:
        # This is deliberately a read-only parity check.  The scoring-result JSON
        # validation remains in the formal scoring adapter; no facts are mutated.
        row = (
            (
                await self._connection.execute(
                    text("""
SELECT BIN_TO_UUID(m.id,1) id,BIN_TO_UUID(m.conversation_id,1) conversation_id,m.role,
m.message_type,m.content_json,m.status,m.classification,BIN_TO_UUID(m.permission_scope_id,1) scope_id,
m.correlation_id,m.created_at FROM imaging_ai_conversation_messages m
JOIN imaging_ai_conversations c ON c.tenant_id=m.tenant_id AND c.id=m.conversation_id
JOIN imaging_ai_tenants t ON t.id=m.tenant_id
JOIN imaging_ai_scopes s ON s.tenant_id=m.tenant_id AND s.id=m.permission_scope_id
WHERE m.tenant_id=UUID_TO_BIN(:tenant,1) AND m.conversation_id=UUID_TO_BIN(:conversation,1)
AND m.id=UUID_TO_BIN(:message,1) AND m.role='assistant' AND m.message_type='assistant_answer'
AND m.status='accepted' AND m.classification='S1' AND m.correlation_id=:correlation
AND c.source_channel='feishu' AND c.status='active' AND c.classification='S1'
AND t.status='active' AND s.status='active' AND s.classification_clearance='S1'
AND s.valid_from<=UTC_TIMESTAMP(6) AND (s.valid_to IS NULL OR s.valid_to>UTC_TIMESTAMP(6))
"""),
                    {
                        "tenant": str(delivery.tenant_id),
                        "conversation": str(delivery.conversation_id),
                        "message": str(assistant_message_id),
                        "correlation": delivery.request_id,
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        try:
            message = MessageV1.model_validate(
                {
                    "id": row["id"],
                    "conversationId": row["conversation_id"],
                    "role": row["role"],
                    "messageType": row["message_type"],
                    "content": self._json(row["content_json"]),
                    "status": row["status"],
                    "classification": row["classification"],
                    "permissionScopeId": row["scope_id"],
                    "correlationId": row["correlation_id"],
                    "createdAt": _database_utc(row["created_at"]),
                }
            )
        except (TypeError, ValueError):
            return None
        if not isinstance(message.content, AssistantAnswerContentV1):
            return None
        content = message.content
        result_basis: tuple[str, ...] = ()
        if content.score_result_ids:
            if len(content.score_result_ids) != 1:
                return None
            try:
                result_id = UUID(content.score_result_ids[0])
            except ValueError:
                return None
            score_result = await self._connection.execute(
                text("""
SELECT BIN_TO_UUID(r.id,1) id,BIN_TO_UUID(r.tenant_id,1) tenant_id,
BIN_TO_UUID(r.owner_user_id,1) owner_user_id,BIN_TO_UUID(r.permission_scope_id,1) scope_id,
r.classification,r.query_kind,r.calculation_hash,r.result_json
FROM imaging_ai_scoring_results r JOIN imaging_ai_conversations c
ON c.tenant_id=r.tenant_id AND c.id=UUID_TO_BIN(:conversation,1)
WHERE r.tenant_id=UUID_TO_BIN(:tenant,1) AND r.id=UUID_TO_BIN(:result,1)
AND r.owner_user_id=c.owner_user_id AND r.permission_scope_id=UUID_TO_BIN(:scope,1)
AND r.classification='S1'
"""),
                {
                    "tenant": str(delivery.tenant_id),
                    "conversation": str(delivery.conversation_id),
                    "result": str(result_id),
                    "scope": row["scope_id"],
                },
            )
            score = score_result.mappings().one_or_none()
            if score is None:
                return None
            try:
                result = BaseTierResultV1.model_validate(self._json(score["result_json"]))
            except (TypeError, ValueError):
                return None
            if (
                result.result_id != score["id"]
                or result.tenant_id != score["tenant_id"]
                or result.owner_user_id != score["owner_user_id"]
                or result.permission_scope_id != score["scope_id"]
                or result.classification != score["classification"]
                or result.query_kind != score["query_kind"]
                or result.calculation_hash != score["calculation_hash"]
            ):
                return None
            result_basis = build_authorized_result_basis(result)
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


class MySQLRuntimeFeishuIngressRepository:
    """Transaction-bound mutations for current PostgreSQL inbound state semantics."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def register_event(self, *, draft: FeishuIngressDraft) -> FeishuIngressRegistration:
        if (
            len(draft.event_fingerprint) != 64
            or any(value not in "0123456789abcdef" for value in draft.event_fingerprint)
            or (
                draft.message_fingerprint is not None
                and (
                    len(draft.message_fingerprint) != 64
                    or any(value not in "0123456789abcdef" for value in draft.message_fingerprint)
                )
            )
        ):
            raise RepositoryError("FEISHU_INGRESS_INVALID", "Feishu ingress is invalid.")
        existing = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(id,1) ingress_id,event_fingerprint,message_fingerprint "
                        "FROM imaging_ai_feishu_ingress WHERE event_id=:event_id "
                        "OR (:message_id IS NOT NULL AND message_id=:message_id) LIMIT 1 FOR UPDATE"
                    ),
                    {"event_id": draft.event_id, "message_id": draft.message_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        replay = existing is not None
        if existing is not None:
            if existing["event_fingerprint"] != draft.event_fingerprint and (
                draft.message_id is None
                or existing["message_fingerprint"] != draft.message_fingerprint
            ):
                raise RepositoryError("FEISHU_INGRESS_CONFLICT", "Feishu ingress conflicts.")
            ingress_id = UUID(existing["ingress_id"])
        else:
            await self._connection.execute(
                text(
                    "INSERT INTO imaging_ai_feishu_ingress("
                    "id,event_id,message_id,app_id,tenant_key,sender_open_id,sender_type,chat_id,"
                    "chat_type,schema_version,event_type,message_type,content_sha256,event_fingerprint,"
                    "message_fingerprint,trace_id,audit_json,received_at) VALUES(UUID_TO_BIN(:id,1),"
                    ":event_id,:message_id,:app_id,:tenant_key,:sender_open_id,:sender_type,:chat_id,"
                    ":chat_type,:schema_version,:event_type,:message_type,:content_sha,:event_hash,"
                    ":message_hash,:trace_id,CAST(:audit AS JSON),UTC_TIMESTAMP(6))"
                ),
                {
                    "id": str(draft.id),
                    "event_id": draft.event_id,
                    "message_id": draft.message_id,
                    "app_id": draft.app_id,
                    "tenant_key": draft.tenant_key,
                    "sender_open_id": draft.sender_open_id,
                    "sender_type": draft.sender_type,
                    "chat_id": draft.chat_id,
                    "chat_type": draft.chat_type,
                    "schema_version": draft.schema_version,
                    "event_type": draft.event_type,
                    "message_type": draft.message_type,
                    "content_sha": draft.content_sha256,
                    "event_hash": draft.event_fingerprint,
                    "message_hash": draft.message_fingerprint,
                    "trace_id": draft.trace_id,
                    "audit": json.dumps(draft.audit, separators=(",", ":")),
                },
            )
            ingress_id = draft.id
        if replay:
            stored = (
                (
                    await self._connection.execute(
                        text(
                            "SELECT event_id,message_id,BIN_TO_UUID(tenant_id,1) tenant_id,status,"
                            "decision_code,trace_id,BIN_TO_UUID(conversation_id,1) conversation_id,"
                            "BIN_TO_UUID(command_id,1) command_id,principal_source "
                            "FROM imaging_ai_feishu_ingress WHERE id=UUID_TO_BIN(:id,1)"
                        ),
                        {"id": str(ingress_id)},
                    )
                )
                .mappings()
                .one()
            )
            record = FeishuIngressRecord(
                id=ingress_id,
                event_id=stored["event_id"],
                message_id=stored["message_id"],
                tenant_id=UUID(stored["tenant_id"]) if stored["tenant_id"] else None,
                status=FeishuIngressStatus(stored["status"]),
                decision=(
                    FeishuIngressDecision(stored["decision_code"])
                    if stored["decision_code"]
                    else None
                ),
                trace_id=stored["trace_id"],
                conversation_id=(
                    UUID(stored["conversation_id"]) if stored["conversation_id"] else None
                ),
                command_id=UUID(stored["command_id"]) if stored["command_id"] else None,
                principal_source=(
                    FeishuPrincipalSource(stored["principal_source"])
                    if stored["principal_source"]
                    else None
                ),
            )
        else:
            record = FeishuIngressRecord(
                id=ingress_id,
                event_id=draft.event_id,
                message_id=draft.message_id,
                tenant_id=None,
                status=FeishuIngressStatus.RECEIVED,
                decision=None,
                trace_id=draft.trace_id,
                conversation_id=None,
                command_id=None,
                principal_source=None,
            )
        return FeishuIngressRegistration(
            record=record,
            replay=replay,
            replay_decision=(FeishuIngressDecision.EVENT_REPLAYED if replay else None),
        )

    async def resolve_app(self, *, app_id: str) -> FeishuAppBindingRecord | None:
        row = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(a.tenant_id,1) tenant_id,a.tenant_key,a.app_id,"
                        "a.bot_open_id,a.audience_mode,BIN_TO_UUID(a.public_user_id,1) public_user_id,"
                        "BIN_TO_UUID(a.public_permission_scope_id,1) public_scope "
                        "FROM imaging_ai_feishu_app_bindings a JOIN imaging_ai_tenants t "
                        "ON t.id=a.tenant_id WHERE a.app_id=:app AND a.status='active' "
                        "AND t.status='active'"
                    ),
                    {"app": app_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        return FeishuAppBindingRecord(
            tenant_id=UUID(row["tenant_id"]),
            tenant_key=row["tenant_key"],
            app_id=row["app_id"],
            bot_open_id=row["bot_open_id"],
            audience_mode=row["audience_mode"],
            public_user_id=UUID(row["public_user_id"]) if row["public_user_id"] else None,
            public_permission_scope_id=(UUID(row["public_scope"]) if row["public_scope"] else None),
        )

    async def resolve_group(
        self, *, app: FeishuAppBindingRecord, chat_id: str
    ) -> FeishuChatBindingRecord | None:
        row = (
            (
                await self._connection.execute(
                    text(
                        "SELECT internal FROM imaging_ai_feishu_chat_bindings "
                        "WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND app_id=:app AND chat_id=:chat "
                        "AND chat_type='group' AND status='active'"
                    ),
                    {"tenant": str(app.tenant_id), "app": app.app_id, "chat": chat_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        return FeishuChatBindingRecord(
            tenant_id=app.tenant_id,
            app_id=app.app_id,
            chat_id=chat_id,
            internal=bool(row["internal"]),
        )

    async def resolve_principal(
        self, *, app: FeishuAppBindingRecord, open_id: str
    ) -> FeishuPrincipalResolution:
        identity_row = (
            (
                await self._connection.execute(
                    text(
                        "SELECT BIN_TO_UUID(user_id,1) user_id,BIN_TO_UUID(permission_scope_id,1) scope_id "
                        "FROM imaging_ai_feishu_identity_bindings WHERE tenant_id=UUID_TO_BIN(:tenant,1) "
                        "AND app_id=:app AND open_id=:open AND status='active' AND classification='S1'"
                    ),
                    {"tenant": str(app.tenant_id), "app": app.app_id, "open": open_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        user_id = identity_row["user_id"] if identity_row else None
        scope_id = identity_row["scope_id"] if identity_row else None
        source = FeishuPrincipalSource.EXPLICIT_IDENTITY
        if (
            identity_row is None
            and app.audience_mode == "tenant_s1_public"
            and app.public_user_id is not None
            and app.public_permission_scope_id is not None
        ):
            user_id = str(app.public_user_id)
            scope_id = str(app.public_permission_scope_id)
            source = FeishuPrincipalSource.TENANT_S1_PUBLIC
        if user_id is None or scope_id is None:
            return FeishuPrincipalResolution(
                principal=None,
                source=None,
                decision=FeishuIngressDecision.UNKNOWN_IDENTITY,
            )
        row = (
            (
                await self._connection.execute(
                    text(
                        "SELECT u.display_name,s.name,s.classification_clearance FROM imaging_ai_users u "
                        "JOIN imaging_ai_scopes s ON s.tenant_id=u.tenant_id AND s.id=UUID_TO_BIN(:scope,1) "
                        "WHERE u.tenant_id=UUID_TO_BIN(:tenant,1) AND u.id=UUID_TO_BIN(:user,1) "
                        "AND u.status='active' AND s.status='active' AND s.classification_clearance='S1' "
                        "AND s.valid_from<=UTC_TIMESTAMP(6) AND (s.valid_to IS NULL OR s.valid_to>UTC_TIMESTAMP(6))"
                    ),
                    {
                        "tenant": str(app.tenant_id),
                        "user": user_id,
                        "scope": scope_id,
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return FeishuPrincipalResolution(
                principal=None,
                source=None,
                decision=FeishuIngressDecision.IDENTITY_NOT_AUTHORIZED,
            )
        principal = TrustedPrincipalRecord(
            tenant_id=app.tenant_id,
            user_id=UUID(user_id),
            display_name=row["display_name"],
            roles=(),
            scopes=(
                PrincipalScopeRecord(
                    id=UUID(scope_id),
                    name=row["name"],
                    classification_clearance=row["classification_clearance"],
                ),
            ),
        )
        return FeishuPrincipalResolution(principal=principal, source=source, decision=None)

    async def ensure_conversation(
        self,
        *,
        principal: TrustedPrincipalRecord,
        app_id: str,
        chat_id: str,
        chat_type: FeishuChatType,
        conversation_id: UUID,
        title: str,
        created_at: datetime,
    ) -> UUID:
        del app_id, chat_id, chat_type
        scope = principal.scopes[0]
        parent = await self._connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_users u JOIN imaging_ai_scopes s "
                "ON s.tenant_id=u.tenant_id AND s.id=UUID_TO_BIN(:scope,1) "
                "WHERE u.tenant_id=UUID_TO_BIN(:tenant,1) AND u.id=UUID_TO_BIN(:user,1) "
                "AND u.status='active' AND s.status='active' AND s.classification_clearance='S1' "
                "AND s.valid_from<=UTC_TIMESTAMP(6) AND (s.valid_to IS NULL OR s.valid_to>UTC_TIMESTAMP(6)) FOR UPDATE"
            ),
            {
                "tenant": str(principal.tenant_id),
                "user": str(principal.user_id),
                "scope": str(scope.id),
            },
        )
        if parent is None:
            raise EntityNotFoundError
        await self._connection.execute(
            text(
                "INSERT INTO imaging_ai_conversations("
                "id,tenant_id,owner_user_id,title,status,source_channel,classification,permission_scope_id,"
                "created_at,updated_at) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),"
                "UUID_TO_BIN(:user,1),:title,'active','feishu','S1',UUID_TO_BIN(:scope,1),:created,:created) "
                "ON DUPLICATE KEY UPDATE id=id"
            ),
            {
                "id": str(conversation_id),
                "tenant": str(principal.tenant_id),
                "user": str(principal.user_id),
                "scope": str(scope.id),
                "title": title,
                "created": created_at.astimezone(UTC).replace(tzinfo=None),
            },
        )
        row = await self._connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_conversations WHERE id=UUID_TO_BIN(:id,1) "
                "AND tenant_id=UUID_TO_BIN(:tenant,1) AND owner_user_id=UUID_TO_BIN(:user,1) "
                "AND permission_scope_id=UUID_TO_BIN(:scope,1) AND source_channel='feishu' "
                "AND classification='S1'"
            ),
            {
                "id": str(conversation_id),
                "tenant": str(principal.tenant_id),
                "user": str(principal.user_id),
                "scope": str(scope.id),
            },
        )
        if row is None:
            raise RepositoryError("FEISHU_CONVERSATION_CONFLICT", "Feishu conversation conflicts.")
        return conversation_id

    async def bind_app(
        self,
        *,
        binding_id: UUID,
        tenant_id: UUID,
        app_id: str,
        tenant_key: str,
        bot_open_id: str,
        audience_mode: str = "mapped_only",
        public_user_id: UUID | None = None,
        public_permission_scope_id: UUID | None = None,
    ) -> None:
        parent = await self._connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_tenants WHERE id=UUID_TO_BIN(:tenant,1) AND status='active' FOR UPDATE"
            ),
            {"tenant": str(tenant_id)},
        )
        if parent is None or audience_mode not in {"mapped_only", "tenant_s1_public"}:
            raise EntityNotFoundError
        if audience_mode == "mapped_only" and (public_user_id or public_permission_scope_id):
            raise RepositoryError(
                "FEISHU_BINDING_INVALID", "Mapped app cannot have a public principal."
            )
        await self._connection.execute(
            text(
                "INSERT INTO imaging_ai_feishu_app_bindings(id,tenant_id,app_id,tenant_key,bot_open_id,audience_mode,public_user_id,public_permission_scope_id,status) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:app,:key,:bot,:mode,UUID_TO_BIN(:user,1),UUID_TO_BIN(:scope,1),'active') ON DUPLICATE KEY UPDATE id=id"
            ),
            {
                "id": str(binding_id),
                "tenant": str(tenant_id),
                "app": app_id,
                "key": tenant_key,
                "bot": bot_open_id,
                "mode": audience_mode,
                "user": str(public_user_id) if public_user_id else None,
                "scope": str(public_permission_scope_id) if public_permission_scope_id else None,
            },
        )

    async def bind_chat(
        self, *, binding_id: UUID, tenant_id: UUID, app_id: str, chat_id: str, internal: bool
    ) -> None:
        valid = await self._connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_feishu_app_bindings WHERE tenant_id=UUID_TO_BIN(:tenant,1) AND app_id=:app AND status='active' FOR UPDATE"
            ),
            {"tenant": str(tenant_id), "app": app_id},
        )
        if valid is None:
            raise EntityNotFoundError
        await self._connection.execute(
            text(
                "INSERT INTO imaging_ai_feishu_chat_bindings(id,tenant_id,app_id,chat_id,chat_type,internal,status) VALUES(UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:app,:chat,'group',:internal,'active') ON DUPLICATE KEY UPDATE id=id"
            ),
            {
                "id": str(binding_id),
                "tenant": str(tenant_id),
                "app": app_id,
                "chat": chat_id,
                "internal": internal,
            },
        )

    async def bind_identity(
        self,
        *,
        binding_id: UUID,
        tenant_id: UUID,
        app_id: str,
        open_id: str,
        user_id: UUID,
        permission_scope_id: UUID,
    ) -> None:
        valid = await self._connection.scalar(
            text(
                "SELECT 1 FROM imaging_ai_feishu_app_bindings a JOIN imaging_ai_users u "
                "ON u.tenant_id=a.tenant_id AND u.id=UUID_TO_BIN(:user,1) JOIN imaging_ai_scopes s "
                "ON s.tenant_id=a.tenant_id AND s.id=UUID_TO_BIN(:scope,1) "
                "WHERE a.tenant_id=UUID_TO_BIN(:tenant,1) AND a.app_id=:app AND a.status='active' "
                "AND u.status='active' AND s.status='active' AND s.classification_clearance='S1' "
                "AND s.valid_from<=UTC_TIMESTAMP(6) AND (s.valid_to IS NULL OR s.valid_to>UTC_TIMESTAMP(6)) FOR UPDATE"
            ),
            {
                "tenant": str(tenant_id),
                "app": app_id,
                "user": str(user_id),
                "scope": str(permission_scope_id),
            },
        )
        if valid is None:
            raise EntityNotFoundError
        await self._connection.execute(
            text(
                "INSERT INTO imaging_ai_feishu_identity_bindings("
                "id,tenant_id,app_id,open_id,user_id,permission_scope_id,classification,status) VALUES("
                "UUID_TO_BIN(:id,1),UUID_TO_BIN(:tenant,1),:app,:open,UUID_TO_BIN(:user,1),"
                "UUID_TO_BIN(:scope,1),'S1','active') ON DUPLICATE KEY UPDATE id=id"
            ),
            {
                "id": str(binding_id),
                "tenant": str(tenant_id),
                "app": app_id,
                "open": open_id,
                "user": str(user_id),
                "scope": str(permission_scope_id),
            },
        )

    async def mark_ingress(
        self,
        *,
        ingress_id: UUID,
        tenant_id: UUID | None,
        status: str,
        decision: str,
        conversation_id: UUID | None,
        command_id: UUID | None,
        principal_source: str | None,
        content_sha256: str | None,
    ) -> None:
        result = await self._connection.execute(
            text(
                "UPDATE imaging_ai_feishu_ingress SET tenant_id=UUID_TO_BIN(:tenant,1),"
                "status=:status,decision_code=:decision,conversation_id=UUID_TO_BIN(:conversation,1),"
                "command_id=UUID_TO_BIN(:command,1),principal_source=:source,"
                "content_sha256=:content_sha,processed_at=UTC_TIMESTAMP(6) "
                "WHERE id=UUID_TO_BIN(:id,1) AND status='received'"
            ),
            {
                "id": str(ingress_id),
                "tenant": str(tenant_id) if tenant_id else None,
                "status": status,
                "decision": decision,
                "conversation": str(conversation_id) if conversation_id else None,
                "command": str(command_id) if command_id else None,
                "source": principal_source,
                "content_sha": content_sha256,
            },
        )
        if result.rowcount != 1:
            row = await self._connection.scalar(
                text("SELECT 1 FROM imaging_ai_feishu_ingress WHERE id=UUID_TO_BIN(:id,1)"),
                {"id": str(ingress_id)},
            )
            if row is None:
                raise EntityNotFoundError

    async def mark_decision(
        self,
        *,
        ingress_id: UUID,
        tenant_id: UUID | None,
        status: FeishuIngressStatus,
        decision: FeishuIngressDecision,
        processed_at: datetime,
        conversation_id: UUID | None = None,
        command_id: UUID | None = None,
        principal_source: FeishuPrincipalSource | None = None,
        content_sha256: str | None = None,
    ) -> FeishuIngressRecord:
        del processed_at
        await self.mark_ingress(
            ingress_id=ingress_id,
            tenant_id=tenant_id,
            status=status.value,
            decision=decision.value,
            conversation_id=conversation_id,
            command_id=command_id,
            principal_source=principal_source.value if principal_source else None,
            content_sha256=content_sha256,
        )
        row = (
            (
                await self._connection.execute(
                    text(
                        "SELECT event_id,message_id,BIN_TO_UUID(tenant_id,1) tenant_id,status,"
                        "decision_code,trace_id,BIN_TO_UUID(conversation_id,1) conversation_id,"
                        "BIN_TO_UUID(command_id,1) command_id,principal_source "
                        "FROM imaging_ai_feishu_ingress WHERE id=UUID_TO_BIN(:id,1)"
                    ),
                    {"id": str(ingress_id)},
                )
            )
            .mappings()
            .one()
        )
        return FeishuIngressRecord(
            id=ingress_id,
            event_id=row["event_id"],
            message_id=row["message_id"],
            tenant_id=UUID(row["tenant_id"]) if row["tenant_id"] else None,
            status=FeishuIngressStatus(row["status"]),
            decision=FeishuIngressDecision(row["decision_code"]),
            trace_id=row["trace_id"],
            conversation_id=(UUID(row["conversation_id"]) if row["conversation_id"] else None),
            command_id=UUID(row["command_id"]) if row["command_id"] else None,
            principal_source=(
                FeishuPrincipalSource(row["principal_source"]) if row["principal_source"] else None
            ),
        )

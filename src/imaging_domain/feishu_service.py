"""Deterministic, callback-bounded Feishu inbound application service."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import cast
from uuid import UUID, uuid5

from contracts.feishu import (
    FeishuCallbackAck,
    FeishuChatType,
    FeishuIngressAudit,
    FeishuIngressDecision,
    FeishuIngressStatus,
    FeishuV2MessageReceiveEnvelope,
)
from imaging_domain.feishu_persistence import (
    FeishuAppBindingRecord,
    FeishuChatBindingRecord,
    FeishuInboundUnitOfWork,
    FeishuInboundUnitOfWorkFactory,
    FeishuIngressDraft,
    FeishuIngressRecord,
)
from imaging_domain.formal_persistence import FormalUnitOfWork, TrustedPrincipalRecord
from imaging_domain.formal_service import submit_formal_message_in_uow
from imaging_domain.persistence import IdempotencyConflictError, RepositoryError

FEISHU_INGRESS_NAMESPACE = UUID("ee4483ec-8ccd-49b1-a15c-3252c26028bd")


def evaluate_feishu_policy(
    event: FeishuV2MessageReceiveEnvelope,
    *,
    app: FeishuAppBindingRecord,
    principal: TrustedPrincipalRecord | None,
    group: FeishuChatBindingRecord | None,
) -> FeishuIngressDecision | None:
    """Return a rejection/ignore decision, or ``None`` when command submission is allowed."""

    sender_decision = evaluate_feishu_sender_policy(event, app=app)
    if sender_decision is not None:
        return sender_decision
    if principal is None:
        return FeishuIngressDecision.UNKNOWN_IDENTITY
    if principal.tenant_id != app.tenant_id:
        return FeishuIngressDecision.CROSS_TENANT
    return evaluate_feishu_group_policy(event, app=app, group=group)


def evaluate_feishu_sender_policy(
    event: FeishuV2MessageReceiveEnvelope,
    *,
    app: FeishuAppBindingRecord,
) -> FeishuIngressDecision | None:
    sender = event.event.sender
    if event.header.tenant_key != app.tenant_key or sender.tenant_key != app.tenant_key:
        return FeishuIngressDecision.CROSS_TENANT
    # Feishu can represent an app's own outbound card/message event as a
    # ``user`` sender.  The configured bot open ID is the authoritative
    # channel identity, so reject it before principal resolution and command
    # submission to prevent the bot from consuming its own delivery.
    if sender.sender_type.value == "bot" or sender.sender_id.open_id == app.bot_open_id:
        return FeishuIngressDecision.BOT_SENDER
    if sender.sender_type.value == "app":
        return FeishuIngressDecision.APP_SENDER
    return None


def evaluate_feishu_group_policy(
    event: FeishuV2MessageReceiveEnvelope,
    *,
    app: FeishuAppBindingRecord,
    group: FeishuChatBindingRecord | None,
) -> FeishuIngressDecision | None:
    message = event.event.message
    if message.chat_type is FeishuChatType.P2P:
        return None
    if group is None or group.tenant_id != app.tenant_id or not group.internal:
        return FeishuIngressDecision.GROUP_NOT_AUTHORIZED
    mentioned = any(
        mention.id.open_id == app.bot_open_id and mention.tenant_key == app.tenant_key
        for mention in message.mentions
    )
    if not mentioned:
        return FeishuIngressDecision.GROUP_NOT_MENTIONED
    return None


class FeishuInboundService:
    """Persist a validated SDK event and submit/reuse one formal command atomically."""

    def __init__(
        self,
        uow_factory: FeishuInboundUnitOfWorkFactory,
        *,
        now: Callable[[], datetime] | None = None,
        after_command_submission: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._now = now or (lambda: datetime.now(UTC))
        self._after_command_submission = after_command_submission

    async def receive(self, event: FeishuV2MessageReceiveEnvelope) -> FeishuCallbackAck:
        draft = _draft_from_event(event, received_at=self._now())
        try:
            async with self._uow_factory() as uow:
                app = await uow.feishu.resolve_app(app_id=event.header.app_id)
                if app is None:
                    draft = replace(
                        draft,
                        message_id=None,
                        message_fingerprint=None,
                    )
                registration = await uow.feishu.register_event(draft=draft)
                if registration.replay:
                    return _replay_ack(registration.record, registration.replay_decision)
                if app is None:
                    return await self._finish_without_command(
                        uow,
                        record=registration.record,
                        tenant_id=None,
                        status=FeishuIngressStatus.REJECTED,
                        decision=FeishuIngressDecision.UNKNOWN_APP,
                    )

                sender = event.event.sender
                message = event.event.message
                sender_decision = evaluate_feishu_sender_policy(event, app=app)
                if sender_decision is not None:
                    return await self._finish_without_command(
                        uow,
                        record=registration.record,
                        tenant_id=app.tenant_id,
                        status=(
                            FeishuIngressStatus.IGNORED
                            if sender_decision
                            in {
                                FeishuIngressDecision.BOT_SENDER,
                                FeishuIngressDecision.APP_SENDER,
                            }
                            else FeishuIngressStatus.REJECTED
                        ),
                        decision=sender_decision,
                    )
                group = (
                    await uow.feishu.resolve_group(app=app, chat_id=message.chat_id)
                    if message.chat_type is FeishuChatType.GROUP
                    else None
                )
                group_decision = evaluate_feishu_group_policy(event, app=app, group=group)
                if group_decision is not None:
                    ignored = group_decision in {
                        FeishuIngressDecision.GROUP_NOT_MENTIONED,
                    }
                    return await self._finish_without_command(
                        uow,
                        record=registration.record,
                        tenant_id=app.tenant_id,
                        status=(
                            FeishuIngressStatus.IGNORED if ignored else FeishuIngressStatus.REJECTED
                        ),
                        decision=group_decision,
                    )
                resolution = await uow.feishu.resolve_principal(
                    app=app,
                    open_id=sender.sender_id.open_id,
                )
                if resolution.decision is not None:
                    return await self._finish_without_command(
                        uow,
                        record=registration.record,
                        tenant_id=app.tenant_id,
                        status=FeishuIngressStatus.REJECTED,
                        decision=resolution.decision,
                    )
                principal = resolution.principal
                if principal is None or resolution.source is None:
                    raise RepositoryError(
                        "FEISHU_IDENTITY_STATE_INVALID",
                        "Feishu identity resolution is inconsistent.",
                    )
                try:
                    content = message.public_text(
                        bot_open_id=(
                            app.bot_open_id if message.chat_type is FeishuChatType.GROUP else None
                        )
                    )
                except ValueError:
                    return await self._finish_without_command(
                        uow,
                        record=registration.record,
                        tenant_id=app.tenant_id,
                        status=FeishuIngressStatus.REJECTED,
                        decision=FeishuIngressDecision.EMPTY_MESSAGE,
                    )
                conversation_id = _conversation_id(event, principal=principal)
                await uow.feishu.ensure_conversation(
                    principal=principal,
                    app_id=app.app_id,
                    chat_id=message.chat_id,
                    chat_type=message.chat_type,
                    conversation_id=conversation_id,
                    title=_conversation_title(message.chat_type, message.chat_id),
                    created_at=self._now(),
                )
                idempotency_key = (
                    "feishu:"
                    + hashlib.sha256(f"{app.app_id}\0{message.message_id}".encode()).hexdigest()
                )
                job, _, _ = await submit_formal_message_in_uow(
                    cast(FormalUnitOfWork, uow),
                    principal=principal,
                    conversation_id=conversation_id,
                    content=content,
                    page_context=None,
                    idempotency_key=idempotency_key,
                    now=self._now(),
                )
                completed = await uow.feishu.mark_decision(
                    ingress_id=registration.record.id,
                    tenant_id=app.tenant_id,
                    status=FeishuIngressStatus.COMMAND_SUBMITTED,
                    decision=FeishuIngressDecision.ACCEPTED,
                    processed_at=self._now(),
                    conversation_id=conversation_id,
                    command_id=job.id,
                    principal_source=resolution.source,
                    content_sha256=hashlib.sha256(content.encode()).hexdigest(),
                )
                if self._after_command_submission is not None:
                    await self._after_command_submission()
                # The callback budget may cancel this hook.  Keep every flushed
                # ingress/command/outbox write inside the UoW until it returns.
                await uow.commit()
                return _command_ack(completed, replayed=False)
        except IdempotencyConflictError:
            return FeishuCallbackAck(
                status="rejected",
                event_id=event.header.event_id,
                message_id=event.event.message.message_id,
                trace_id=draft.trace_id,
                decision=FeishuIngressDecision.IDEMPOTENCY_CONFLICT,
            )

    async def reject_invalid(
        self,
        *,
        event_id: str | None,
        message_id: str | None,
        app_id: str | None,
        tenant_key: str | None,
        decision: FeishuIngressDecision,
        payload_fingerprint: str,
    ) -> FeishuCallbackAck:
        """Persist a redacted invalid-envelope audit when a stable event id exists."""

        trace_id = _trace_id(event_id or payload_fingerprint)
        if event_id is None:
            return FeishuCallbackAck(
                status="rejected",
                trace_id=trace_id,
                decision=decision,
            )
        now = self._now()
        draft = FeishuIngressDraft(
            id=uuid5(FEISHU_INGRESS_NAMESPACE, f"event:{event_id}"),
            event_id=event_id,
            message_id=message_id,
            app_id=app_id or "unknown",
            tenant_key=tenant_key or "unknown",
            sender_open_id=None,
            sender_type=None,
            chat_id=None,
            chat_type=None,
            schema_version=None,
            event_type=None,
            message_type=None,
            content_sha256=None,
            event_fingerprint=payload_fingerprint,
            message_fingerprint=(payload_fingerprint if message_id is not None else None),
            trace_id=trace_id,
            audit=FeishuIngressAudit(invalid_envelope=True).model_dump(
                mode="json", by_alias=True, exclude_none=True
            ),
            received_at=now,
        )
        try:
            async with self._uow_factory() as uow:
                app = await uow.feishu.resolve_app(app_id=draft.app_id)
                if app is None:
                    draft = replace(
                        draft,
                        message_id=None,
                        message_fingerprint=None,
                    )
                registration = await uow.feishu.register_event(draft=draft)
                if registration.replay:
                    return _replay_ack(registration.record, registration.replay_decision)
                completed = await uow.feishu.mark_decision(
                    ingress_id=registration.record.id,
                    tenant_id=(app.tenant_id if app is not None else None),
                    status=FeishuIngressStatus.REJECTED,
                    decision=decision,
                    processed_at=self._now(),
                )
                await uow.commit()
                return FeishuCallbackAck(
                    status="rejected",
                    event_id=completed.event_id,
                    message_id=completed.message_id,
                    trace_id=completed.trace_id,
                    decision=decision,
                )
        except IdempotencyConflictError:
            return FeishuCallbackAck(
                status="rejected",
                event_id=event_id,
                message_id=message_id,
                trace_id=trace_id,
                decision=FeishuIngressDecision.IDEMPOTENCY_CONFLICT,
            )

    async def _finish_without_command(
        self,
        uow: FeishuInboundUnitOfWork,
        *,
        record: FeishuIngressRecord,
        tenant_id: UUID | None,
        status: FeishuIngressStatus,
        decision: FeishuIngressDecision,
    ) -> FeishuCallbackAck:
        completed = await uow.feishu.mark_decision(
            ingress_id=record.id,
            tenant_id=tenant_id,
            status=status,
            decision=decision,
            processed_at=self._now(),
        )
        await uow.commit()
        return FeishuCallbackAck(
            status=("ignored" if status is FeishuIngressStatus.IGNORED else "rejected"),
            event_id=completed.event_id,
            message_id=completed.message_id,
            trace_id=completed.trace_id,
            decision=decision,
        )


def _draft_from_event(
    event: FeishuV2MessageReceiveEnvelope,
    *,
    received_at: datetime,
) -> FeishuIngressDraft:
    event_json = event.model_dump(mode="json", by_alias=True)
    event_fingerprint = _sha256_json(event_json)
    message = event.event.message
    sender = event.event.sender
    message_fingerprint = _sha256_json(
        {
            "appId": event.header.app_id,
            "tenantKey": event.header.tenant_key,
            "senderOpenId": sender.sender_id.open_id,
            "senderTenantKey": sender.tenant_key,
            "senderType": sender.sender_type.value,
            "message": message.model_dump(mode="json"),
        }
    )
    return FeishuIngressDraft(
        id=uuid5(FEISHU_INGRESS_NAMESPACE, f"event:{event.header.event_id}"),
        event_id=event.header.event_id,
        message_id=message.message_id,
        app_id=event.header.app_id,
        tenant_key=event.header.tenant_key,
        sender_open_id=sender.sender_id.open_id,
        sender_type=sender.sender_type.value,
        chat_id=message.chat_id,
        chat_type=message.chat_type.value,
        schema_version=event.schema_,
        event_type=event.header.event_type,
        message_type=message.message_type,
        content_sha256=hashlib.sha256(message.content.encode()).hexdigest(),
        event_fingerprint=event_fingerprint,
        message_fingerprint=message_fingerprint,
        trace_id=_trace_id(event.header.event_id),
        audit=FeishuIngressAudit().model_dump(mode="json", by_alias=True, exclude_none=True),
        received_at=received_at,
    )


def _conversation_id(
    event: FeishuV2MessageReceiveEnvelope,
    *,
    principal: TrustedPrincipalRecord,
) -> UUID:
    message = event.event.message
    stable = (
        f"{principal.tenant_id.hex}\0{event.header.app_id}\0{message.chat_type.value}"
        f"\0{message.chat_id}\0{principal.user_id.hex}"
    )
    return uuid5(FEISHU_INGRESS_NAMESPACE, f"conversation:{stable}")


def _conversation_title(chat_type: FeishuChatType, chat_id: str) -> str:
    label = "Feishu direct" if chat_type is FeishuChatType.P2P else "Feishu group"
    return f"{label} {chat_id[-24:]}"


def _command_ack(record: FeishuIngressRecord, *, replayed: bool) -> FeishuCallbackAck:
    if record.conversation_id is None or record.command_id is None:
        raise RepositoryError(
            "FEISHU_COMMAND_BINDING_MISSING",
            "Feishu command binding is incomplete.",
        )
    return FeishuCallbackAck(
        status="replayed" if replayed else "accepted",
        event_id=record.event_id,
        message_id=record.message_id,
        trace_id=record.trace_id,
        decision=(
            FeishuIngressDecision.MESSAGE_REPLAYED if replayed else FeishuIngressDecision.ACCEPTED
        ),
        conversation_id=str(record.conversation_id),
        command_id=str(record.command_id),
    )


def _replay_ack(
    record: FeishuIngressRecord,
    replay_decision: FeishuIngressDecision | None,
) -> FeishuCallbackAck:
    if record.status is FeishuIngressStatus.COMMAND_SUBMITTED:
        ack = _command_ack(record, replayed=True)
        return ack.model_copy(
            update={"decision": replay_decision or FeishuIngressDecision.EVENT_REPLAYED}
        )
    if record.status is FeishuIngressStatus.RECEIVED:
        raise RepositoryError(
            "FEISHU_INGRESS_INCOMPLETE",
            "Feishu ingress replay has no durable terminal decision.",
            retryable=True,
        )
    return FeishuCallbackAck(
        status=("ignored" if record.status is FeishuIngressStatus.IGNORED else "rejected"),
        event_id=record.event_id,
        message_id=record.message_id,
        trace_id=record.trace_id,
        decision=record.decision or FeishuIngressDecision.INVALID_EVENT,
    )


def _sha256_json(value: Mapping[str, object] | dict[str, object]) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _trace_id(value: str) -> str:
    return "fs-" + hashlib.sha256(value.encode()).hexdigest()[:32]

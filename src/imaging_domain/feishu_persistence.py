"""Persistence ports and immutable values for the Feishu inbound slice."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from contracts.feishu import (
    FeishuChatType,
    FeishuIngressDecision,
    FeishuIngressStatus,
    FeishuPrincipalSource,
)
from imaging_domain.formal_persistence import (
    FormalConversationApiRepository,
    FormalJobRepository,
    TrustedPrincipalRecord,
)


@dataclass(frozen=True, slots=True)
class FeishuAppBindingRecord:
    tenant_id: UUID
    tenant_key: str
    app_id: str
    bot_open_id: str
    audience_mode: str = "mapped_only"
    public_user_id: UUID | None = None
    public_permission_scope_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class FeishuChatBindingRecord:
    tenant_id: UUID
    app_id: str
    chat_id: str
    internal: bool


@dataclass(frozen=True, slots=True)
class FeishuIngressDraft:
    id: UUID
    event_id: str
    message_id: str | None
    app_id: str
    tenant_key: str
    sender_open_id: str | None
    sender_type: str | None
    chat_id: str | None
    chat_type: str | None
    schema_version: str | None
    event_type: str | None
    message_type: str | None
    content_sha256: str | None
    event_fingerprint: str
    message_fingerprint: str | None
    trace_id: str
    audit: dict[str, object]
    received_at: datetime


@dataclass(frozen=True, slots=True)
class FeishuIngressRecord:
    id: UUID
    event_id: str
    message_id: str | None
    tenant_id: UUID | None
    status: FeishuIngressStatus
    decision: FeishuIngressDecision | None
    trace_id: str
    conversation_id: UUID | None
    command_id: UUID | None
    principal_source: FeishuPrincipalSource | None


@dataclass(frozen=True, slots=True)
class FeishuPrincipalResolution:
    """Feishu-only authorization result without changing the formal principal."""

    principal: TrustedPrincipalRecord | None
    source: FeishuPrincipalSource | None
    decision: FeishuIngressDecision | None

    def __post_init__(self) -> None:
        accepted = self.principal is not None
        if accepted != (self.source is not None) or accepted == (self.decision is not None):
            raise ValueError("Feishu principal resolution state is inconsistent")


@dataclass(frozen=True, slots=True)
class FeishuIngressRegistration:
    record: FeishuIngressRecord
    replay: bool
    replay_decision: FeishuIngressDecision | None = None


class FeishuIngressRepository(Protocol):
    async def register_event(
        self,
        *,
        draft: FeishuIngressDraft,
    ) -> FeishuIngressRegistration: ...

    async def resolve_app(self, *, app_id: str) -> FeishuAppBindingRecord | None: ...

    async def resolve_principal(
        self,
        *,
        app: FeishuAppBindingRecord,
        open_id: str,
    ) -> FeishuPrincipalResolution: ...

    async def resolve_group(
        self,
        *,
        app: FeishuAppBindingRecord,
        chat_id: str,
    ) -> FeishuChatBindingRecord | None: ...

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
    ) -> UUID: ...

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
    ) -> FeishuIngressRecord: ...


class FeishuInboundUnitOfWork(Protocol):
    feishu: FeishuIngressRepository
    conversations: FormalConversationApiRepository
    jobs: FormalJobRepository

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    async def add_outbox_event(
        self,
        *,
        event_id: UUID,
        tenant_id: UUID,
        aggregate_type: str,
        aggregate_id: UUID,
        event_type: str,
        payload: dict[str, object],
    ) -> UUID: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class FeishuInboundUnitOfWorkFactory(Protocol):
    def __call__(self) -> FeishuInboundUnitOfWork: ...

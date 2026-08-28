"""Formal API persistence ports independent of SQLAlchemy."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from contracts.domain_v1.conversation import ConversationV1, MessageV1
from contracts.scoring_slice import (
    BaseTierMeasurementV1,
    BaseTierResultV1,
    BaseTierRuleDslV1,
    SourceLocatorV1,
)
from imaging_domain.persistence import JobClaim
from imaging_domain.scoring_source import VerifiedScoringSource


@dataclass(frozen=True, slots=True)
class PrincipalScopeRecord:
    id: UUID
    name: str
    classification_clearance: str


@dataclass(frozen=True, slots=True)
class TrustedPrincipalRecord:
    tenant_id: UUID
    user_id: UUID
    display_name: str
    roles: tuple[str, ...]
    scopes: tuple[PrincipalScopeRecord, ...]

    @property
    def allowed_scope_ids(self) -> frozenset[UUID]:
        return frozenset(item.id for item in self.scopes)


@dataclass(frozen=True, slots=True)
class ConversationPage:
    items: Sequence[ConversationV1]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class JobEnqueueResult:
    id: UUID
    replayed: bool


@dataclass(frozen=True, slots=True)
class JobRecord:
    id: UUID
    tenant_id: UUID
    job_type: str
    payload: dict[str, object]
    status: str
    attempt: int
    max_attempts: int
    error_code: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class PublicEventRecord:
    id: UUID
    tenant_id: UUID
    aggregate_id: UUID
    event_type: str
    payload: dict[str, object]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ScoringAuthorityContext:
    """Authorized, single-source facts required for deterministic scoring."""

    tenant_id: UUID
    permission_scope_id: UUID
    classification: str
    source: SourceLocatorV1
    rule_id: str
    rule_version: str
    rule_hash: str
    rule_dsl: BaseTierRuleDslV1
    rule_source_cell: str
    rule_source_text: str
    measurements: tuple[BaseTierMeasurementV1, ...]


@dataclass(frozen=True, slots=True)
class DifyTurnRecord:
    id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    permission_scope_id: UUID
    conversation_id: UUID
    user_message_id: UUID
    assistant_message_id: UUID
    turn_ref: str
    conversation_ref: str
    classification: str
    status: str
    source_capability: str | None
    query_intent: str | None
    result_id: UUID | None
    run_status_job_id: UUID | None
    provider_conversation_id: str | None
    provider_message_id: str | None
    provider_task_id: str | None


class PrincipalRepository(Protocol):
    async def resolve_local_principal(
        self,
        *,
        tenant_key: str,
        user_key: str,
    ) -> TrustedPrincipalRecord: ...


class FormalConversationApiRepository(Protocol):
    async def create(
        self,
        *,
        tenant_id: UUID,
        conversation: ConversationV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1: ...

    async def get_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1: ...

    async def list_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        limit: int,
        cursor: str | None,
    ) -> ConversationPage: ...

    async def rename_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        title: str,
        expected_row_version: int,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1: ...

    async def archive_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        expected_row_version: int,
        archived_at: datetime,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1: ...

    async def append_message_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        message: MessageV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> MessageV1: ...

    async def get_message_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        message_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> MessageV1: ...

    async def list_messages_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        limit: int,
        cursor: str | None,
    ) -> tuple[Sequence[MessageV1], str | None]: ...


class FormalJobRepository(Protocol):
    async def enqueue_command(
        self,
        *,
        job_id: UUID,
        tenant_id: UUID,
        job_type: str,
        payload: dict[str, object],
        idempotency_key: str,
        priority: int,
        available_at: datetime,
        max_attempts: int,
    ) -> JobEnqueueResult: ...

    async def get(self, *, tenant_id: UUID, job_id: UUID) -> JobRecord: ...

    async def claim_next(
        self,
        *,
        tenant_id: UUID,
        worker_id: str,
        lease_duration: timedelta,
        job_type: str | None = None,
        owner_user_id: UUID | None = None,
    ) -> JobClaim | None: ...

    async def expire_exhausted(
        self,
        *,
        tenant_id: UUID,
        job_type: str | None = None,
        owner_user_id: UUID | None = None,
    ) -> Sequence[JobRecord]: ...

    async def quarantine_unattributed(
        self,
        *,
        tenant_id: UUID,
        job_type: str,
    ) -> Sequence[JobRecord]: ...

    async def finish(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        worker_id: str,
        lease_token: UUID,
        expected_attempt: int,
        succeeded: bool,
        error_code: str | None = None,
    ) -> None: ...

    async def finish_dispatch_outcome_unknown(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        worker_id: str,
        lease_token: UUID,
        expected_attempt: int,
    ) -> None: ...


class PublicEventRepository(Protocol):
    async def list_for_conversation(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        last_event_id: UUID | None,
        limit: int,
    ) -> Sequence[PublicEventRecord]: ...


class FormalScoringRepository(Protocol):
    async def seed_verified_source(
        self,
        *,
        tenant_id: UUID,
        permission_scope_id: UUID,
        classification: str,
        source: VerifiedScoringSource,
        published_at: datetime,
    ) -> None: ...

    async def load_authority_context(
        self,
        *,
        tenant_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        subjects: tuple[str, ...] | None = None,
    ) -> ScoringAuthorityContext | None: ...

    async def create_authoritative_result(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        query_kind: str,
        subjects: tuple[str, ...],
        generated_at: datetime | None = None,
    ) -> BaseTierResultV1: ...

    async def validate_and_save_result(
        self,
        *,
        result: BaseTierResultV1,
        tenant_id: UUID,
        owner_user_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> BaseTierResultV1: ...

    async def get_result_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        result_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> BaseTierResultV1: ...


class DifyTurnRepository(Protocol):
    async def register(
        self,
        *,
        record: DifyTurnRecord,
    ) -> DifyTurnRecord: ...

    async def latest_provider_conversation(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
    ) -> str | None: ...

    async def begin_dispatch(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
    ) -> bool: ...

    async def bind_result(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_ref: str,
        turn_ref: str,
        source_capability: str,
        query_intent: str,
        result_id: UUID,
    ) -> DifyTurnRecord: ...

    async def bind_run_status(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_ref: str,
        turn_ref: str,
        job_id: UUID,
    ) -> DifyTurnRecord: ...

    async def get_for_context(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_ref: str,
        turn_ref: str,
    ) -> DifyTurnRecord: ...

    async def validate_result_binding(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
        source_capability: str,
        query_intent: str,
        result_id: UUID,
    ) -> bool: ...

    async def validate_run_status_binding(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
        job_id: UUID,
    ) -> bool: ...

    async def complete(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
        provider_conversation_id: str,
        provider_message_id: str,
        provider_task_id: str,
    ) -> None: ...

    async def fail(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        conversation_id: UUID,
        turn_ref: str,
    ) -> bool: ...


class FormalUnitOfWork(Protocol):
    principals: PrincipalRepository
    conversations: FormalConversationApiRepository
    jobs: FormalJobRepository
    events: PublicEventRepository
    scoring: FormalScoringRepository
    dify_turns: DifyTurnRepository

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


class FormalUnitOfWorkFactory(Protocol):
    def __call__(self) -> FormalUnitOfWork: ...

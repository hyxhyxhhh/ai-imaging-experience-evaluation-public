"""Persistence ports and values independent of SQLAlchemy and PostgreSQL."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from contracts.domain_v1.conversation import ConversationV1, MessageV1


class RepositoryError(Exception):
    """Stable, sanitized persistence error safe for service-layer handling."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class EntityNotFoundError(RepositoryError):
    def __init__(self) -> None:
        super().__init__("ENTITY_NOT_FOUND", "Resource not found or not accessible.")


class ConcurrentUpdateError(RepositoryError):
    def __init__(self) -> None:
        super().__init__("CONCURRENT_UPDATE", "Resource changed; reload before retrying.")


class IdempotencyConflictError(RepositoryError):
    def __init__(self) -> None:
        super().__init__("IDEMPOTENCY_CONFLICT", "Idempotency key already exists.")


@dataclass(frozen=True, slots=True)
class TenantRecord:
    id: UUID
    tenant_key: str
    name: str
    status: str
    row_version: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: UUID
    tenant_id: UUID
    user_key: str
    display_name: str
    status: str
    row_version: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MessagePage:
    items: Sequence[MessageV1]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class JobClaim:
    id: UUID
    tenant_id: UUID
    job_type: str
    payload: dict[str, object]
    attempt: int
    max_attempts: int
    lease_owner: str
    lease_until: datetime
    lease_token: UUID
    row_version: int


class TenantRepository(Protocol):
    async def get_tenant(self, *, tenant_id: UUID) -> TenantRecord: ...

    async def get_user(self, *, tenant_id: UUID, user_id: UUID) -> UserRecord: ...


class FormalConversationRepository(Protocol):
    async def create(
        self,
        *,
        tenant_id: UUID,
        conversation: ConversationV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1: ...

    async def get(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1: ...

    async def list(
        self,
        *,
        tenant_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        limit: int = 50,
    ) -> Sequence[ConversationV1]: ...

    async def rename(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        title: str,
        expected_row_version: int,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1: ...

    async def archive(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        expected_row_version: int,
        archived_at: datetime,
        allowed_scope_ids: frozenset[UUID],
    ) -> ConversationV1: ...

    async def append_message(
        self,
        *,
        tenant_id: UUID,
        message: MessageV1,
        allowed_scope_ids: frozenset[UUID],
    ) -> MessageV1: ...

    async def list_messages(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        allowed_scope_ids: frozenset[UUID],
        limit: int = 50,
        cursor: str | None = None,
    ) -> MessagePage: ...


class JobRepository(Protocol):
    async def enqueue(
        self,
        *,
        tenant_id: UUID,
        job_type: str,
        payload: dict[str, object],
        idempotency_key: str,
        priority: int,
        available_at: datetime,
        max_attempts: int,
    ) -> UUID: ...

    async def claim_next(
        self,
        *,
        tenant_id: UUID,
        worker_id: str,
        lease_duration: timedelta,
    ) -> JobClaim | None: ...

    async def heartbeat(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        worker_id: str,
        lease_duration: timedelta,
        lease_token: UUID,
        expected_attempt: int,
    ) -> None: ...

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

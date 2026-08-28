"""Small, MySQL-only mappings used to prove first-phase portability assumptions."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.mysql import BINARY, DATETIME, JSON
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class MySQLPocBase(DeclarativeBase):
    """Metadata isolated from the production PostgreSQL metadata."""


class BinaryUUID(TypeDecorator[UUID]):
    """Store canonical UUID values in MySQL BINARY(16), not text or a PG type."""

    impl = BINARY(16)
    cache_ok = True

    def process_bind_param(self, value: UUID | None, dialect: object) -> bytes | None:
        del dialect
        return None if value is None else value.bytes

    def process_result_value(self, value: bytes | None, dialect: object) -> UUID | None:
        del dialect
        return None if value is None else UUID(bytes=value)


def _uuid() -> Mapped[UUID]:
    return mapped_column(BinaryUUID(), primary_key=True, default=uuid4)


class PocRecord(MySQLPocBase):
    __tablename__ = "imaging_ai_poc_records"
    __table_args__ = (
        CheckConstraint("JSON_TYPE(payload) = 'OBJECT'", name="phase1_records_payload_object"),
    )

    id: Mapped[UUID] = _uuid()
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=func.utc_timestamp(6)
    )


class PocJob(MySQLPocBase):
    __tablename__ = "imaging_ai_poc_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running')", name="phase1_jobs_status_allowed"),
    )

    id: Mapped[UUID] = _uuid()
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="queued")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=func.utc_timestamp(6)
    )


class PocUpsert(MySQLPocBase):
    __tablename__ = "imaging_ai_poc_upserts"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False)


class Phase2Tenant(MySQLPocBase):
    __tablename__ = "imaging_ai_phase2_tenants"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'disabled')", name="phase2_tenants_status_allowed"),
    )

    id: Mapped[UUID] = _uuid()
    tenant_key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=func.utc_timestamp(6)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=func.utc_timestamp(6)
    )


class Phase2User(MySQLPocBase):
    __tablename__ = "imaging_ai_phase2_users"
    __table_args__ = (UniqueConstraint("tenant_id", "user_key", name="tenant_user_key"),)

    id: Mapped[UUID] = _uuid()
    tenant_id: Mapped[UUID] = mapped_column(
        BinaryUUID(),
        ForeignKey("imaging_ai_phase2_tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_key: Mapped[str] = mapped_column(String(120), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=func.utc_timestamp(6)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=func.utc_timestamp(6)
    )


class Phase2Job(MySQLPocBase):
    __tablename__ = "imaging_ai_phase2_jobs"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="idempotency_key"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'dead', 'cancelled')",
            name="phase2_jobs_status_allowed",
        ),
        CheckConstraint(
            "attempt >= 0 AND attempt <= max_attempts", name="phase2_jobs_attempt_range"
        ),
    )

    id: Mapped[UUID] = _uuid()
    tenant_id: Mapped[UUID] = mapped_column(
        BinaryUUID(),
        ForeignKey("imaging_ai_phase2_tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    job_type: Mapped[str] = mapped_column(String(120), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="queued")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    available_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(String(120))
    lease_until: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    lease_token: Mapped[UUID | None] = mapped_column(BinaryUUID())
    heartbeat_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(120))
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=func.utc_timestamp(6)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=func.utc_timestamp(6)
    )


class Phase2Conversation(MySQLPocBase):
    """MySQL-only Conversation subset; PostgreSQL mappings remain untouched."""

    __tablename__ = "imaging_ai_phase2_conversations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'archived')",
            name="phase2_conversations_status_allowed",
        ),
        CheckConstraint(
            "source_channel IN ('web', 'feishu')", name="phase2_conversations_channel_allowed"
        ),
        CheckConstraint(
            "classification IN ('S1', 'S2', 'S3', 'S4')",
            name="phase2_conversations_classification_allowed",
        ),
    )

    id: Mapped[UUID] = _uuid()
    tenant_id: Mapped[UUID] = mapped_column(
        BinaryUUID(),
        ForeignKey("imaging_ai_phase2_tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    owner_user_id: Mapped[UUID] = mapped_column(
        BinaryUUID(), ForeignKey("imaging_ai_phase2_users.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    source_channel: Mapped[str] = mapped_column(String(20), nullable=False)
    classification: Mapped[str] = mapped_column(String(2), nullable=False)
    permission_scope_id: Mapped[UUID] = mapped_column(BinaryUUID(), nullable=False)
    last_message_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))


class Phase2ConversationMessage(MySQLPocBase):
    __tablename__ = "imaging_ai_phase2_conversation_messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('user', 'assistant', 'business_event')", name="phase2_messages_role_allowed"
        ),
        CheckConstraint(
            "message_type IN ('user_text', 'assistant_answer', 'business_event')",
            name="phase2_messages_type_allowed",
        ),
        CheckConstraint(
            "status IN ('accepted', 'failed', 'redacted')", name="phase2_messages_status_allowed"
        ),
        CheckConstraint(
            "classification IN ('S1', 'S2', 'S3', 'S4')",
            name="phase2_messages_classification_allowed",
        ),
        CheckConstraint(
            "JSON_TYPE(content_json) = 'OBJECT'",
            name="phase2_messages_content_object",
        ),
    )

    id: Mapped[UUID] = _uuid()
    tenant_id: Mapped[UUID] = mapped_column(
        BinaryUUID(),
        ForeignKey("imaging_ai_phase2_tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    conversation_id: Mapped[UUID] = mapped_column(
        BinaryUUID(),
        ForeignKey("imaging_ai_phase2_conversations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    message_type: Mapped[str] = mapped_column(String(40), nullable=False)
    content_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    classification: Mapped[str] = mapped_column(String(2), nullable=False)
    permission_scope_id: Mapped[UUID] = mapped_column(BinaryUUID(), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)

"""Typed SQLAlchemy mappings for the TASK-003 M0 fact tables."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, ExcludeConstraint
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from database.metadata import SCHEMA_NAME, Base


def _uuid_column() -> Mapped[UUID]:
    return mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class TenantRow(Base):
    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint("status IN ('active','disabled')", name="status_allowed"),
        CheckConstraint("row_version >= 0", name="row_version_nonnegative"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class UserRow(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_users_tenant_id_id"),
        UniqueConstraint("tenant_id", "user_key", name="uq_users_tenant_id_user_key"),
        CheckConstraint("status IN ('active','disabled')", name="status_allowed"),
        CheckConstraint("row_version >= 0", name="row_version_nonnegative"),
        Index("ix_users_tenant_id", "tenant_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    user_key: Mapped[str] = mapped_column(String(120), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class RoleRow(Base):
    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_roles_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_roles_tenant_id_code"),
        CheckConstraint("status IN ('active','disabled')", name="status_allowed"),
        CheckConstraint("row_version >= 0", name="row_version_nonnegative"),
        Index("ix_roles_tenant_id", "tenant_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class PermissionScopeRow(Base):
    __tablename__ = "permission_scopes"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_permission_scopes_tenant_id_id"),
        CheckConstraint(
            "classification_clearance IN ('S1','S2','S3','S4')",
            name="classification_clearance_allowed",
        ),
        CheckConstraint("status IN ('active','disabled')", name="status_allowed"),
        CheckConstraint("row_version >= 0", name="row_version_nonnegative"),
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="valid_range"),
        CheckConstraint("jsonb_typeof(project_ids_json) = 'array'", name="projects_array"),
        CheckConstraint("jsonb_typeof(scenario_ids_json) = 'array'", name="scenarios_array"),
        CheckConstraint("jsonb_typeof(source_ids_json) = 'array'", name="sources_array"),
        CheckConstraint("jsonb_typeof(document_ids_json) = 'array'", name="documents_array"),
        CheckConstraint(
            "NOT jsonb_path_exists(project_ids_json, '$[*] ? (@.type() != \"string\")') AND "
            "NOT jsonb_path_exists(scenario_ids_json, '$[*] ? (@.type() != \"string\")') AND "
            "NOT jsonb_path_exists(source_ids_json, '$[*] ? (@.type() != \"string\")') AND "
            "NOT jsonb_path_exists(document_ids_json, '$[*] ? (@.type() != \"string\")') AND "
            "jsonb_array_length(project_ids_json) <= 500 AND "
            "jsonb_array_length(scenario_ids_json) <= 500 AND "
            "jsonb_array_length(source_ids_json) <= 500 AND "
            "jsonb_array_length(document_ids_json) <= 500",
            name="controlled_identifier_arrays",
        ),
        CheckConstraint(
            "jsonb_array_length(project_ids_json) > 0 OR "
            "jsonb_array_length(scenario_ids_json) > 0 OR "
            "jsonb_array_length(source_ids_json) > 0 OR "
            "jsonb_array_length(document_ids_json) > 0",
            name="not_implicit_public",
        ),
        Index("ix_permission_scopes_tenant_id", "tenant_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    classification_clearance: Mapped[str] = mapped_column(String(2), nullable=False)
    project_ids_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    scenario_ids_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    source_ids_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    document_ids_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class UserRoleRow(Base):
    __tablename__ = "user_roles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_user_roles_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            [f"{SCHEMA_NAME}.users.tenant_id", f"{SCHEMA_NAME}.users.id"],
            ondelete="RESTRICT",
            name="fk_user_roles_tenant_user",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "role_id"],
            [f"{SCHEMA_NAME}.roles.tenant_id", f"{SCHEMA_NAME}.roles.id"],
            ondelete="RESTRICT",
            name="fk_user_roles_tenant_role",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                f"{SCHEMA_NAME}.permission_scopes.tenant_id",
                f"{SCHEMA_NAME}.permission_scopes.id",
            ],
            ondelete="RESTRICT",
            name="fk_user_roles_tenant_scope",
        ),
        CheckConstraint("status IN ('active','revoked')", name="status_allowed"),
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="valid_range"),
        ExcludeConstraint(
            ("tenant_id", "="),
            ("user_id", "="),
            ("role_id", "="),
            ("permission_scope_id", "="),
            (func.tstzrange(text("valid_from"), text("valid_to"), "[)"), "&&"),
            where=text("status = 'active'"),
            using="gist",
            name="ex_user_roles_no_active_overlap",
        ),
        Index("ix_user_roles_tenant_id", "tenant_id"),
        Index("ix_user_roles_user_id", "user_id"),
        Index("ix_user_roles_role_id", "role_id"),
        Index("ix_user_roles_permission_scope_id", "permission_scope_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    role_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    permission_scope_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    created_at: Mapped[datetime] = _created_at()


class ConversationRow(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "owner_user_id"],
            [f"{SCHEMA_NAME}.users.tenant_id", f"{SCHEMA_NAME}.users.id"],
            ondelete="RESTRICT",
            name="fk_conversations_tenant_owner",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                f"{SCHEMA_NAME}.permission_scopes.tenant_id",
                f"{SCHEMA_NAME}.permission_scopes.id",
            ],
            ondelete="RESTRICT",
            name="fk_conversations_tenant_scope",
        ),
        CheckConstraint("status IN ('active','archived')", name="status_allowed"),
        CheckConstraint("source_channel IN ('web','feishu','cli','mcp')", name="channel_allowed"),
        CheckConstraint("classification IN ('S1','S2','S3','S4')", name="classification_allowed"),
        CheckConstraint("row_version >= 0", name="row_version_nonnegative"),
        CheckConstraint(
            "(status = 'active' AND archived_at IS NULL) OR "
            "(status = 'archived' AND archived_at IS NOT NULL)",
            name="archive_state",
        ),
        CheckConstraint("archived_at IS NULL OR archived_at >= created_at", name="archive_time"),
        CheckConstraint(
            "last_message_at IS NULL OR last_message_at >= created_at", name="last_message_time"
        ),
        Index("ix_conversations_tenant_id", "tenant_id"),
        Index("ix_conversations_owner_user_id", "owner_user_id"),
        Index("ix_conversations_permission_scope_id", "permission_scope_id"),
        Index(
            "ix_conversations_tenant_updated",
            "tenant_id",
            text("updated_at DESC"),
            text("id ASC"),
        ),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    source_channel: Mapped[str] = mapped_column(String(20), nullable=False)
    classification: Mapped[str] = mapped_column(String(2), nullable=False)
    permission_scope_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConversationMessageRow(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_conversation_messages_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA_NAME}.conversations.tenant_id", f"{SCHEMA_NAME}.conversations.id"],
            ondelete="RESTRICT",
            name="fk_conversation_messages_tenant_conversation",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                f"{SCHEMA_NAME}.permission_scopes.tenant_id",
                f"{SCHEMA_NAME}.permission_scopes.id",
            ],
            ondelete="RESTRICT",
            name="fk_conversation_messages_tenant_scope",
        ),
        CheckConstraint("role IN ('user','assistant','business_event')", name="role_allowed"),
        CheckConstraint(
            "message_type IN ('user_text','assistant_answer','business_event')",
            name="message_type_allowed",
        ),
        CheckConstraint("status IN ('accepted','failed','redacted')", name="status_allowed"),
        CheckConstraint("classification IN ('S1','S2','S3','S4')", name="classification_allowed"),
        CheckConstraint("jsonb_typeof(content_json) = 'object'", name="content_object"),
        CheckConstraint(
            "(role = 'user' AND message_type = 'user_text' AND "
            "content_json->>'kind' = 'user_text') OR "
            "(role = 'assistant' AND message_type = 'assistant_answer' AND "
            "content_json->>'kind' = 'assistant_answer') OR "
            "(role = 'business_event' AND message_type = 'business_event' AND "
            "content_json->>'kind' = 'business_event')",
            name="role_content_match",
        ),
        Index("ix_conversation_messages_tenant_id", "tenant_id"),
        Index("ix_conversation_messages_conversation_id", "conversation_id"),
        Index("ix_conversation_messages_permission_scope_id", "permission_scope_id"),
        Index(
            "ix_conversation_messages_page",
            "tenant_id",
            "conversation_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    message_type: Mapped[str] = mapped_column(String(40), nullable=False)
    content_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    classification: Mapped[str] = mapped_column(String(2), nullable=False)
    permission_scope_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class JobRow(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_jobs_tenant_id_id"),
        UniqueConstraint("idempotency_key", name="uq_jobs_idempotency_key"),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','dead','cancelled')",
            name="status_allowed",
        ),
        CheckConstraint("attempt >= 0 AND attempt <= max_attempts", name="attempt_range"),
        CheckConstraint("max_attempts > 0", name="max_attempts_positive"),
        CheckConstraint("row_version >= 0", name="row_version_nonnegative"),
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'", name="request_fingerprint_sha256"
        ),
        CheckConstraint(
            "status <> 'running' OR "
            "(lease_owner IS NOT NULL AND lease_until IS NOT NULL AND lease_token IS NOT NULL)",
            name="running_has_lease",
        ),
        Index("ix_jobs_tenant_id", "tenant_id"),
        Index(
            "ix_jobs_claim",
            "tenant_id",
            "status",
            "available_at",
            text("priority DESC"),
            "created_at",
        ),
        Index("ix_jobs_lease_until", "lease_until"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    job_type: Mapped[str] = mapped_column(String(120), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="queued")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(String(120))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(120))
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class OutboxEventRow(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        CheckConstraint("jsonb_typeof(payload_json) = 'object'", name="payload_object"),
        Index("ix_outbox_events_tenant_id", "tenant_id"),
        Index(
            "ix_outbox_events_unpublished",
            "created_at",
            postgresql_where=text("published_at IS NULL"),
        ),
        Index(
            "ix_outbox_events_conversation_replay",
            "tenant_id",
            "aggregate_type",
            "aggregate_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    aggregate_type: Mapped[str] = mapped_column(String(120), nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(160), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = _created_at()
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class FeishuAppBindingRow(Base):
    """Server-owned mapping from a Feishu app to one business tenant."""

    __tablename__ = "feishu_app_bindings"
    __table_args__ = (
        UniqueConstraint("app_id", name="uq_feishu_app_bindings_app_id"),
        UniqueConstraint(
            "tenant_id", "app_id", name="uq_feishu_app_bindings_tenant_app"
        ),
        CheckConstraint("status IN ('active','disabled')", name="status_allowed"),
        CheckConstraint(
            "audience_mode IN ('mapped_only','tenant_s1_public')",
            name="audience_mode_allowed",
        ),
        CheckConstraint(
            "(audience_mode = 'mapped_only' AND public_user_id IS NULL "
            "AND public_permission_scope_id IS NULL) OR "
            "(audience_mode = 'tenant_s1_public' AND public_user_id IS NOT NULL "
            "AND public_permission_scope_id IS NOT NULL)",
            name="audience_binding_valid",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "public_user_id"],
            [f"{SCHEMA_NAME}.users.tenant_id", f"{SCHEMA_NAME}.users.id"],
            ondelete="RESTRICT",
            name="fk_feishu_app_public_tenant_user",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "public_permission_scope_id"],
            [
                f"{SCHEMA_NAME}.permission_scopes.tenant_id",
                f"{SCHEMA_NAME}.permission_scopes.id",
            ],
            ondelete="RESTRICT",
            name="fk_feishu_app_public_tenant_scope",
        ),
        Index("ix_feishu_app_bindings_tenant_id", "tenant_id"),
        Index("ix_feishu_app_bindings_public_user", "tenant_id", "public_user_id"),
        Index(
            "ix_feishu_app_bindings_public_scope",
            "tenant_id",
            "public_permission_scope_id",
        ),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    app_id: Mapped[str] = mapped_column(String(128), nullable=False)
    tenant_key: Mapped[str] = mapped_column(String(128), nullable=False)
    bot_open_id: Mapped[str] = mapped_column(String(128), nullable=False)
    audience_mode: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default="mapped_only"
    )
    public_user_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    public_permission_scope_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class FeishuIdentityBindingRow(Base):
    """Server-owned Feishu open_id to formal user/scope mapping."""

    __tablename__ = "feishu_identity_bindings"
    __table_args__ = (
        UniqueConstraint("app_id", "open_id", name="uq_feishu_identity_app_open"),
        ForeignKeyConstraint(
            ["tenant_id", "app_id"],
            [
                f"{SCHEMA_NAME}.feishu_app_bindings.tenant_id",
                f"{SCHEMA_NAME}.feishu_app_bindings.app_id",
            ],
            ondelete="RESTRICT",
            name="fk_feishu_identity_tenant_app",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            [f"{SCHEMA_NAME}.users.tenant_id", f"{SCHEMA_NAME}.users.id"],
            ondelete="RESTRICT",
            name="fk_feishu_identity_tenant_user",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                f"{SCHEMA_NAME}.permission_scopes.tenant_id",
                f"{SCHEMA_NAME}.permission_scopes.id",
            ],
            ondelete="RESTRICT",
            name="fk_feishu_identity_tenant_scope",
        ),
        CheckConstraint("classification = 'S1'", name="classification_public_only"),
        CheckConstraint("status IN ('active','disabled')", name="status_allowed"),
        Index("ix_feishu_identity_tenant_user", "tenant_id", "user_id"),
        Index(
            "ix_feishu_identity_tenant_scope",
            "tenant_id",
            "permission_scope_id",
        ),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    app_id: Mapped[str] = mapped_column(String(128), nullable=False)
    open_id: Mapped[str] = mapped_column(String(128), nullable=False)
    user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    permission_scope_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    classification: Mapped[str] = mapped_column(String(2), nullable=False, server_default="S1")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class FeishuChatBindingRow(Base):
    """Allowlist proving that a group chat is internal to the mapped tenant."""

    __tablename__ = "feishu_chat_bindings"
    __table_args__ = (
        UniqueConstraint("app_id", "chat_id", name="uq_feishu_chat_app_chat"),
        ForeignKeyConstraint(
            ["tenant_id", "app_id"],
            [
                f"{SCHEMA_NAME}.feishu_app_bindings.tenant_id",
                f"{SCHEMA_NAME}.feishu_app_bindings.app_id",
            ],
            ondelete="RESTRICT",
            name="fk_feishu_chat_tenant_app",
        ),
        CheckConstraint("chat_type = 'group'", name="group_only"),
        CheckConstraint("status IN ('active','disabled')", name="status_allowed"),
        Index("ix_feishu_chat_tenant_id", "tenant_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    app_id: Mapped[str] = mapped_column(String(128), nullable=False)
    chat_id: Mapped[str] = mapped_column(String(128), nullable=False)
    chat_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default="group")
    internal: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class FeishuIngressEventRow(Base):
    """Redacted transport and business-idempotency fact for one inbound message."""

    __tablename__ = "feishu_ingress_events"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_feishu_ingress_event_id"),
        UniqueConstraint("message_id", name="uq_feishu_ingress_message_id"),
        UniqueConstraint("trace_id", name="uq_feishu_ingress_trace_id"),
        UniqueConstraint("tenant_id", "id", name="uq_feishu_ingress_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA_NAME}.conversations.tenant_id", f"{SCHEMA_NAME}.conversations.id"],
            ondelete="RESTRICT",
            name="fk_feishu_ingress_tenant_conversation",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "command_id"],
            [f"{SCHEMA_NAME}.jobs.tenant_id", f"{SCHEMA_NAME}.jobs.id"],
            ondelete="RESTRICT",
            name="fk_feishu_ingress_tenant_command",
        ),
        CheckConstraint(
            "status IN ('received','ignored','rejected','command_submitted')",
            name="status_allowed",
        ),
        CheckConstraint(
            "decision_code IS NULL OR decision_code IN ("
            "'accepted','event_replayed','message_replayed','unknown_app','cross_tenant',"
            "'unknown_identity','identity_not_authorized','bot_sender','app_sender',"
            "'group_not_mentioned',"
            "'group_not_authorized','invalid_event','unsupported_schema',"
            "'unsupported_event_type','unsupported_message_type','empty_message',"
            "'idempotency_conflict')",
            name="decision_allowed",
        ),
        CheckConstraint("event_fingerprint ~ '^[0-9a-f]{64}$'", name="event_hash_valid"),
        CheckConstraint(
            "message_fingerprint IS NULL OR message_fingerprint ~ '^[0-9a-f]{64}$'",
            name="message_hash_valid",
        ),
        CheckConstraint(
            "content_sha256 IS NULL OR content_sha256 ~ '^[0-9a-f]{64}$'",
            name="content_hash_valid",
        ),
        CheckConstraint("jsonb_typeof(audit_json) = 'object'", name="audit_object"),
        CheckConstraint(
            "principal_source IS NULL OR principal_source IN "
            "('explicit_identity','tenant_s1_public')",
            name="principal_source_allowed",
        ),
        CheckConstraint(
            "(status = 'received' AND decision_code IS NULL AND processed_at IS NULL "
            "AND conversation_id IS NULL AND command_id IS NULL "
            "AND principal_source IS NULL AND NOT (audit_json ? 'principalSource')) OR "
            "(status IN ('ignored','rejected') AND decision_code IS NOT NULL "
            "AND processed_at IS NOT NULL AND conversation_id IS NULL AND command_id IS NULL "
            "AND principal_source IS NULL AND NOT (audit_json ? 'principalSource')) OR "
            "(status = 'command_submitted' AND decision_code = 'accepted' "
            "AND processed_at IS NOT NULL AND tenant_id IS NOT NULL "
            "AND conversation_id IS NOT NULL AND command_id IS NOT NULL "
            "AND principal_source IS NOT NULL "
            "AND audit_json ->> 'principalSource' = principal_source)",
            name="state_binding_valid",
        ),
        Index("ix_feishu_ingress_tenant_received", "tenant_id", "received_at"),
        Index("ix_feishu_ingress_app_chat", "app_id", "chat_id", "received_at"),
        Index(
            "ix_feishu_ingress_tenant_conversation",
            "tenant_id",
            "conversation_id",
        ),
        Index("ix_feishu_ingress_tenant_command", "tenant_id", "command_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    message_id: Mapped[str | None] = mapped_column(String(128))
    tenant_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    app_id: Mapped[str] = mapped_column(String(128), nullable=False)
    tenant_key: Mapped[str] = mapped_column(String(128), nullable=False)
    sender_open_id: Mapped[str | None] = mapped_column(String(128))
    sender_type: Mapped[str | None] = mapped_column(String(20))
    chat_id: Mapped[str | None] = mapped_column(String(128))
    chat_type: Mapped[str | None] = mapped_column(String(20))
    schema_version: Mapped[str | None] = mapped_column(String(20))
    event_type: Mapped[str | None] = mapped_column(String(80))
    message_type: Mapped[str | None] = mapped_column(String(40))
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    event_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    message_fingerprint: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default="received")
    decision_code: Mapped[str | None] = mapped_column(String(80))
    trace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    conversation_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    command_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    principal_source: Mapped[str | None] = mapped_column(String(40))
    audit_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FeishuCardDeliveryRow(Base):
    """Reliable, public-only Feishu card delivery fact for one accepted ingress."""

    __tablename__ = "feishu_card_deliveries"
    __table_args__ = (
        UniqueConstraint("ingress_id", name="uq_feishu_card_deliveries_ingress_id"),
        UniqueConstraint("command_id", name="uq_feishu_card_deliveries_command_id"),
        UniqueConstraint(
            "tenant_id", "id", name="uq_feishu_card_deliveries_tenant_id_id"
        ),
        UniqueConstraint(
            "reply_idempotency_key",
            name="uq_feishu_card_deliveries_reply_idempotency_key",
        ),
        UniqueConstraint(
            "card_idempotency_key",
            name="uq_feishu_card_deliveries_card_idempotency_key",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "ingress_id"],
            [
                f"{SCHEMA_NAME}.feishu_ingress_events.tenant_id",
                f"{SCHEMA_NAME}.feishu_ingress_events.id",
            ],
            ondelete="RESTRICT",
            name="fk_feishu_card_deliveries_tenant_ingress",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "command_id"],
            [f"{SCHEMA_NAME}.jobs.tenant_id", f"{SCHEMA_NAME}.jobs.id"],
            ondelete="RESTRICT",
            name="fk_feishu_card_deliveries_tenant_command",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA_NAME}.conversations.tenant_id", f"{SCHEMA_NAME}.conversations.id"],
            ondelete="RESTRICT",
            name="fk_feishu_card_deliveries_tenant_conversation",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "app_id"],
            [
                f"{SCHEMA_NAME}.feishu_app_bindings.tenant_id",
                f"{SCHEMA_NAME}.feishu_app_bindings.app_id",
            ],
            ondelete="RESTRICT",
            name="fk_feishu_card_deliveries_tenant_app",
        ),
        CheckConstraint(
            "stage IN ('queued','understanding','retrieving','validating','composing','final')",
            name="stage_allowed",
        ),
        CheckConstraint("stage_rank BETWEEN 0 AND 5", name="stage_rank_range"),
        CheckConstraint(
            "(stage = 'queued' AND stage_rank = 0) OR "
            "(stage = 'understanding' AND stage_rank = 1) OR "
            "(stage = 'retrieving' AND stage_rank = 2) OR "
            "(stage = 'validating' AND stage_rank = 3) OR "
            "(stage = 'composing' AND stage_rank = 4) OR "
            "(stage = 'final' AND stage_rank = 5)",
            name="stage_rank_matches_stage",
        ),
        CheckConstraint(
            "status IN ('pending','leased','retryable','delivered','terminal')",
            name="status_allowed",
        ),
        CheckConstraint(
            "attempt >= 0 AND attempt <= max_attempts AND max_attempts > 0",
            name="attempt_range",
        ),
        CheckConstraint("projection_version > 0", name="projection_version_positive"),
        CheckConstraint("jsonb_typeof(projection_json) = 'object'", name="projection_object"),
        CheckConstraint(
            "status <> 'leased' OR "
            "(lease_owner IS NOT NULL AND lease_until IS NOT NULL AND lease_token IS NOT NULL)",
            name="leased_has_claim",
        ),
        CheckConstraint(
            "status = 'terminal' OR (terminal_code IS NULL AND terminal_at IS NULL)",
            name="terminal_fields_only_for_terminal",
        ),
        CheckConstraint(
            "status <> 'terminal' OR (terminal_code IS NOT NULL AND terminal_at IS NOT NULL)",
            name="terminal_has_audit",
        ),
        Index("ix_feishu_card_deliveries_tenant_id", "tenant_id"),
        Index(
            "ix_feishu_card_deliveries_claim",
            "status",
            "next_attempt_at",
            "lease_until",
            "created_at",
        ),
        Index(
            "ix_feishu_card_deliveries_conversation",
            "tenant_id",
            "conversation_id",
        ),
        Index(
            "ix_feishu_card_deliveries_tenant_app",
            "tenant_id",
            "app_id",
        ),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    ingress_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    command_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    app_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_message_id: Mapped[str] = mapped_column(String(128), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reply_idempotency_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    card_idempotency_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    stage: Mapped[str] = mapped_column(String(20), nullable=False, server_default="queued")
    stage_rank: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    projection_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    projection_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    last_public_event_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(String(120))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    initial_reply_message_id: Mapped[str | None] = mapped_column(String(160))
    card_message_id: Mapped[str | None] = mapped_column(String(160))
    initial_delivery_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    initial_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terminal_code: Mapped[str | None] = mapped_column(String(120))
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    manual_replay_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class FeishuCardDeliveryAttemptRow(Base):
    """Append-only, credential-free outbound attempt audit."""

    __tablename__ = "feishu_card_delivery_attempts"
    __table_args__ = (
        UniqueConstraint(
            "delivery_id", "attempt", name="uq_feishu_card_delivery_attempts_delivery_attempt"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "delivery_id"],
            [
                f"{SCHEMA_NAME}.feishu_card_deliveries.tenant_id",
                f"{SCHEMA_NAME}.feishu_card_deliveries.id",
            ],
            ondelete="RESTRICT",
            name="fk_feishu_card_delivery_attempts_tenant_delivery",
        ),
        CheckConstraint(
            "operation IN ('initial_reply_and_card','update_card')",
            name="operation_allowed",
        ),
        CheckConstraint("projection_version > 0", name="projection_version_positive"),
        CheckConstraint("attempt > 0", name="attempt_positive"),
        CheckConstraint(
            "outcome IN ('succeeded','retry_scheduled','terminal')",
            name="outcome_allowed",
        ),
        CheckConstraint(
            "(outcome = 'succeeded' AND failure_code IS NULL) OR "
            "(outcome <> 'succeeded' AND failure_code IS NOT NULL)",
            name="outcome_failure_consistent",
        ),
        Index("ix_feishu_card_delivery_attempts_delivery", "delivery_id", "attempt"),
        Index("ix_feishu_card_delivery_attempts_tenant", "tenant_id", "occurred_at"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    delivery_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(40), nullable=False)
    projection_version: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(30), nullable=False)
    failure_code: Mapped[str | None] = mapped_column(String(120))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ScoringSourceRow(Base):
    __tablename__ = "scoring_sources"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_scoring_sources_tenant_id_id"),
        UniqueConstraint("tenant_id", "source_key", name="uq_scoring_sources_tenant_key"),
        ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                f"{SCHEMA_NAME}.permission_scopes.tenant_id",
                f"{SCHEMA_NAME}.permission_scopes.id",
            ],
            ondelete="RESTRICT",
            name="fk_scoring_sources_tenant_scope",
        ),
        CheckConstraint("classification IN ('S1','S2','S3','S4')", name="classification_allowed"),
        CheckConstraint("authority_status = 'department_approved'", name="authority_approved"),
        CheckConstraint("sha256 ~ '^[0-9A-F]{64}$'", name="sha256_upper_hex"),
        Index("ix_scoring_sources_tenant_scope", "tenant_id", "permission_scope_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    permission_scope_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    source_key: Mapped[str] = mapped_column(String(120), nullable=False)
    file_name: Mapped[str] = mapped_column(String(240), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    sheet_name: Mapped[str] = mapped_column(String(160), nullable=False)
    test_case_id: Mapped[str] = mapped_column(String(120), nullable=False)
    authority_status: Mapped[str] = mapped_column(String(40), nullable=False)
    classification: Mapped[str] = mapped_column(String(2), nullable=False)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class ScoringRuleRow(Base):
    __tablename__ = "scoring_rules"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_scoring_rules_tenant_id_id"),
        UniqueConstraint("tenant_id", "rule_key", "version", name="uq_scoring_rules_version"),
        ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            [f"{SCHEMA_NAME}.scoring_sources.tenant_id", f"{SCHEMA_NAME}.scoring_sources.id"],
            ondelete="RESTRICT",
            name="fk_scoring_rules_tenant_source",
        ),
        CheckConstraint(
            "publication_status IN ('published','registered_not_executable')",
            name="publication_status_allowed",
        ),
        CheckConstraint("rule_hash ~ '^[0-9a-f]{64}$'", name="rule_hash_lower_hex"),
        CheckConstraint("jsonb_typeof(dsl_json) = 'object'", name="dsl_object"),
        CheckConstraint(
            "(executable AND publication_status = 'published') OR "
            "((NOT executable) AND publication_status = 'registered_not_executable')",
            name="publication_executable_matrix",
        ),
        Index("ix_scoring_rules_tenant_source", "tenant_id", "source_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    source_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    rule_key: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[str] = mapped_column(String(80), nullable=False)
    source_cell: Mapped[str] = mapped_column(String(16), nullable=False)
    rule_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    publication_status: Mapped[str] = mapped_column(String(40), nullable=False)
    executable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    dsl_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _created_at()


class ScoringMeasurementRow(Base):
    __tablename__ = "scoring_measurements"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_scoring_measurements_tenant_id_id"),
        UniqueConstraint("tenant_id", "measurement_key", name="uq_scoring_measurements_key"),
        ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            [f"{SCHEMA_NAME}.scoring_sources.tenant_id", f"{SCHEMA_NAME}.scoring_sources.id"],
            ondelete="RESTRICT",
            name="fk_scoring_measurements_tenant_source",
        ),
        CheckConstraint(
            "maximum_dropped_frames IS NULL OR maximum_dropped_frames >= 0",
            name="maximum_dropped_frames_nonnegative",
        ),
        CheckConstraint("source_text_hash ~ '^[0-9a-f]{64}$'", name="source_text_hash_lower_hex"),
        Index("ix_scoring_measurements_tenant_subject", "tenant_id", "subject"),
        Index("ix_scoring_measurements_source", "tenant_id", "source_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey(f"{SCHEMA_NAME}.tenants.id", ondelete="RESTRICT")
    )
    source_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    measurement_key: Mapped[str] = mapped_column(String(140), nullable=False)
    subject: Mapped[str] = mapped_column(String(120), nullable=False)
    run_label: Mapped[str] = mapped_column(String(80), nullable=False)
    maximum_dropped_frames: Mapped[int | None] = mapped_column(Integer)
    generic_continuous_drop_count: Mapped[int | None] = mapped_column(Integer)
    source_cell: Mapped[str] = mapped_column(String(16), nullable=False)
    source_text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class ScoringResultRow(Base):
    __tablename__ = "scoring_results"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_scoring_results_tenant_id_id"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_scoring_results_idempotency"),
        ForeignKeyConstraint(
            ["tenant_id", "owner_user_id"],
            [f"{SCHEMA_NAME}.users.tenant_id", f"{SCHEMA_NAME}.users.id"],
            ondelete="RESTRICT",
            name="fk_scoring_results_tenant_owner",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                f"{SCHEMA_NAME}.permission_scopes.tenant_id",
                f"{SCHEMA_NAME}.permission_scopes.id",
            ],
            ondelete="RESTRICT",
            name="fk_scoring_results_tenant_scope",
        ),
        CheckConstraint("classification IN ('S1','S2','S3','S4')", name="classification_allowed"),
        CheckConstraint(
            "query_kind IN ('score','comparison','explanation','quality')",
            name="query_kind_allowed",
        ),
        CheckConstraint("calculation_hash ~ '^[0-9a-f]{64}$'", name="calculation_hash_lower_hex"),
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'", name="request_fingerprint_lower_hex"
        ),
        CheckConstraint("jsonb_typeof(result_json) = 'object'", name="result_object"),
        Index("ix_scoring_results_owner", "tenant_id", "owner_user_id", "created_at"),
        Index("ix_scoring_results_scope", "tenant_id", "permission_scope_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    permission_scope_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    classification: Mapped[str] = mapped_column(String(2), nullable=False)
    query_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    calculation_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = _created_at()


class ScoringEvidenceRow(Base):
    __tablename__ = "scoring_evidence"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "result_id",
            "evidence_key",
            name="uq_scoring_evidence_result_key",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "result_id"],
            [f"{SCHEMA_NAME}.scoring_results.tenant_id", f"{SCHEMA_NAME}.scoring_results.id"],
            ondelete="RESTRICT",
            name="fk_scoring_evidence_tenant_result",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            [f"{SCHEMA_NAME}.scoring_sources.tenant_id", f"{SCHEMA_NAME}.scoring_sources.id"],
            ondelete="RESTRICT",
            name="fk_scoring_evidence_tenant_source",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "rule_id"],
            [f"{SCHEMA_NAME}.scoring_rules.tenant_id", f"{SCHEMA_NAME}.scoring_rules.id"],
            ondelete="RESTRICT",
            name="fk_scoring_evidence_tenant_rule",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "measurement_id"],
            [
                f"{SCHEMA_NAME}.scoring_measurements.tenant_id",
                f"{SCHEMA_NAME}.scoring_measurements.id",
            ],
            ondelete="RESTRICT",
            name="fk_scoring_evidence_tenant_measurement",
        ),
        Index("ix_scoring_evidence_result", "tenant_id", "result_id"),
        Index("ix_scoring_evidence_source", "tenant_id", "source_id"),
        Index("ix_scoring_evidence_rule", "tenant_id", "rule_id"),
        Index("ix_scoring_evidence_measurement", "tenant_id", "measurement_id"),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    result_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    evidence_key: Mapped[str] = mapped_column(String(180), nullable=False)
    source_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    rule_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    measurement_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    locator: Mapped[str] = mapped_column(String(300), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class DifyOrchestrationTurnRow(Base):
    """Auditable local turn binding; never stores Provider raw output or prompts."""

    __tablename__ = "dify_orchestration_turns"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_dify_turns_tenant_id_id"),
        UniqueConstraint("tenant_id", "turn_ref", name="uq_dify_turns_tenant_turn_ref"),
        ForeignKeyConstraint(
            ["tenant_id", "owner_user_id"],
            [f"{SCHEMA_NAME}.users.tenant_id", f"{SCHEMA_NAME}.users.id"],
            ondelete="RESTRICT",
            name="fk_dify_turns_tenant_owner",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "permission_scope_id"],
            [
                f"{SCHEMA_NAME}.permission_scopes.tenant_id",
                f"{SCHEMA_NAME}.permission_scopes.id",
            ],
            ondelete="RESTRICT",
            name="fk_dify_turns_tenant_scope",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA_NAME}.conversations.tenant_id", f"{SCHEMA_NAME}.conversations.id"],
            ondelete="RESTRICT",
            name="fk_dify_turns_tenant_conversation",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "result_id"],
            [f"{SCHEMA_NAME}.scoring_results.tenant_id", f"{SCHEMA_NAME}.scoring_results.id"],
            ondelete="RESTRICT",
            name="fk_dify_turns_tenant_result",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "run_status_job_id"],
            [f"{SCHEMA_NAME}.jobs.tenant_id", f"{SCHEMA_NAME}.jobs.id"],
            ondelete="RESTRICT",
            name="fk_dify_turns_tenant_run_status_job",
        ),
        CheckConstraint("classification IN ('S1','S2','S3','S4')", name="classification_allowed"),
        CheckConstraint(
            "status IN ('pending','dispatching','completed','failed')",
            name="status_allowed",
        ),
        CheckConstraint(
            "(result_id IS NULL AND run_status_job_id IS NULL AND source_capability IS NULL "
            "AND query_intent IS NULL) OR ((result_id IS NOT NULL) <> "
            "(run_status_job_id IS NOT NULL) AND source_capability IS NOT NULL "
            "AND query_intent IS NOT NULL)",
            name="result_binding_complete",
        ),
        CheckConstraint(
            "(status = 'completed' AND provider_conversation_id IS NOT NULL "
            "AND provider_message_id IS NOT NULL AND ((provider_task_id IS NOT NULL "
            "AND provider_task_id_missing_legacy = false) OR (provider_task_id IS NULL "
            "AND provider_task_id_missing_legacy = true))) OR "
            "(status <> 'completed' AND provider_conversation_id IS NULL "
            "AND provider_message_id IS NULL AND provider_task_id IS NULL "
            "AND provider_task_id_missing_legacy = false)",
            name="completed_provider_binding",
        ),
        Index("ix_dify_turns_owner", "tenant_id", "owner_user_id"),
        Index("ix_dify_turns_scope", "tenant_id", "permission_scope_id"),
        Index("ix_dify_turns_conversation", "tenant_id", "conversation_id", "created_at"),
        Index("ix_dify_turns_result", "tenant_id", "result_id"),
        Index("ix_dify_turns_run_status_job", "tenant_id", "run_status_job_id"),
        Index("ix_dify_turns_provider_conversation", "tenant_id", "provider_conversation_id"),
        Index(
            "uq_dify_turns_tenant_provider_message",
            "tenant_id",
            "provider_message_id",
            unique=True,
            postgresql_where=text("provider_message_id IS NOT NULL"),
        ),
        Index(
            "uq_dify_turns_tenant_provider_task",
            "tenant_id",
            "provider_task_id",
            unique=True,
            postgresql_where=text("provider_task_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = _uuid_column()
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    permission_scope_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    user_message_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    assistant_message_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    turn_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    conversation_ref: Mapped[str] = mapped_column(String(42), nullable=False)
    classification: Mapped[str] = mapped_column(String(2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    source_capability: Mapped[str | None] = mapped_column(String(40))
    query_intent: Mapped[str | None] = mapped_column(String(40))
    result_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    run_status_job_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    provider_conversation_id: Mapped[str | None] = mapped_column(String(128))
    provider_message_id: Mapped[str | None] = mapped_column(String(128))
    provider_task_id: Mapped[str | None] = mapped_column(String(128))
    provider_task_id_missing_legacy: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=false(),
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


ALL_MODEL_TYPES = (
    TenantRow,
    UserRow,
    RoleRow,
    PermissionScopeRow,
    UserRoleRow,
    ConversationRow,
    ConversationMessageRow,
    JobRow,
    OutboxEventRow,
    FeishuAppBindingRow,
    FeishuIdentityBindingRow,
    FeishuChatBindingRow,
    FeishuIngressEventRow,
    FeishuCardDeliveryRow,
    FeishuCardDeliveryAttemptRow,
    ScoringSourceRow,
    ScoringRuleRow,
    ScoringMeasurementRow,
    ScoringResultRow,
    ScoringEvidenceRow,
    DifyOrchestrationTurnRow,
)

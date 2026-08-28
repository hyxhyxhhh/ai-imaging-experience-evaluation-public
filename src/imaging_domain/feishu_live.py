"""Credential-free contracts for controlled Feishu provisioning and live evidence."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from types import TracebackType
from typing import Literal, Protocol, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from imaging_domain.formal_failure import is_fixed_formal_error_code

FEISHU_PREFLIGHT_GRANT_CHECK_COUNT = 42
FEISHU_MIGRATION_HEAD = "0010_task011a_public_s1_audience"


class FeishuAudienceMode(StrEnum):
    MAPPED_ONLY = "mapped_only"
    TENANT_S1_PUBLIC = "tenant_s1_public"


class FeishuLiveMode(StrEnum):
    PROVISION = "provision"
    DISABLE = "disable"
    PREFLIGHT = "preflight"
    CONNECTION_SMOKE = "connection-smoke"
    MESSAGE_EVIDENCE = "message-evidence"


class FeishuLiveOutcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"


class FeishuLiveStatusCode(StrEnum):
    PROVISIONED = "FEISHU_PROVISIONED"
    PROVISION_REPLAYED = "FEISHU_PROVISION_REPLAYED"
    PROVISION_FAILED = "FEISHU_PROVISION_FAILED"
    MAPPING_DISABLED = "FEISHU_MAPPING_DISABLED"
    DISABLE_FAILED = "FEISHU_DISABLE_FAILED"
    PREFLIGHT_PASSED = "FEISHU_PREFLIGHT_PASSED"
    PREFLIGHT_FAILED = "FEISHU_PREFLIGHT_FAILED"
    CONNECTION_FAILED = "FEISHU_CONNECTION_FAILED"
    CONNECTION_INCONCLUSIVE = "FEISHU_CONNECTION_INCONCLUSIVE"
    MESSAGE_EVIDENCE_PASSED = "FEISHU_MESSAGE_EVIDENCE_PASSED"
    MESSAGE_EVIDENCE_FAILED = "FEISHU_MESSAGE_EVIDENCE_FAILED"


class FeishuProvisioningError(RuntimeError):
    """A fixed-code provisioning failure that never renders target values."""


def correlation_sha256(*values: str) -> str:
    """Hash canonical values without retaining their plaintext in evidence."""

    payload = json.dumps(values, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def content_sha256(value: str) -> str:
    """Mirror the ingress content hash for an operator challenge message."""

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True, repr=False)
class FeishuProvisioningTarget:
    tenant_id: UUID
    user_id: UUID
    permission_scope_id: UUID
    app_id: str = field(repr=False)
    tenant_key: str = field(repr=False)
    user_open_id: str = field(repr=False)
    bot_open_id: str = field(repr=False)
    group_chat_id: str | None = field(default=None, repr=False)
    audience_mode: FeishuAudienceMode = FeishuAudienceMode.MAPPED_ONLY

    @property
    def public_user_id(self) -> UUID | None:
        return (
            self.user_id
            if self.audience_mode is FeishuAudienceMode.TENANT_S1_PUBLIC
            else None
        )

    @property
    def public_permission_scope_id(self) -> UUID | None:
        return (
            self.permission_scope_id
            if self.audience_mode is FeishuAudienceMode.TENANT_S1_PUBLIC
            else None
        )

    @property
    def target_sha256(self) -> str:
        return correlation_sha256(
            str(self.tenant_id),
            str(self.user_id),
            str(self.permission_scope_id),
            self.app_id,
            self.tenant_key,
            self.user_open_id,
            self.bot_open_id,
            self.group_chat_id or "",
            self.audience_mode.value,
            str(self.public_user_id or ""),
            str(self.public_permission_scope_id or ""),
        )

    @property
    def expected_mapping_count(self) -> int:
        return 3 if self.group_chat_id is not None else 2

    def __repr__(self) -> str:
        return (
            "FeishuProvisioningTarget(identifiers='[REDACTED]', "
            f"target_sha256={self.target_sha256!r})"
        )


@dataclass(frozen=True, slots=True)
class FeishuBindingMutation:
    created_count: int = 0
    reused_count: int = 0
    disabled_count: int = 0

    def add(self, other: FeishuBindingMutation) -> FeishuBindingMutation:
        return FeishuBindingMutation(
            created_count=self.created_count + other.created_count,
            reused_count=self.reused_count + other.reused_count,
            disabled_count=self.disabled_count + other.disabled_count,
        )


@dataclass(frozen=True, slots=True)
class FeishuPreflightSnapshot:
    revision: str | None
    expected_mapping_count: int
    active_mapping_count: int
    grant_check_count: int
    valid_grant_count: int
    internal_target_valid: bool
    runtime_role_matches: bool
    outbound_disabled: bool

    @property
    def passed(self) -> bool:
        return (
            self.revision == FEISHU_MIGRATION_HEAD
            and self.active_mapping_count == self.expected_mapping_count
            and self.grant_check_count == FEISHU_PREFLIGHT_GRANT_CHECK_COUNT
            and self.valid_grant_count == self.grant_check_count
            and self.internal_target_valid
            and self.runtime_role_matches
            and self.outbound_disabled
        )


@dataclass(frozen=True, slots=True)
class FeishuChallengeSnapshot:
    ingress_count: int
    command_count: int
    job_count: int
    job_terminal: bool
    job_succeeded: bool
    job_failed_safely: bool
    delivery_count: int
    initial_card_count: int
    final_delivery_count: int
    attempt_count: int
    attempts_append_only: bool
    message_id_sha256: str | None = None

    @property
    def transport_passed(self) -> bool:
        """Prove accepted ingress through a truthful terminal card, not answer quality."""

        return (
            self.ingress_count == 1
            and self.command_count == 1
            and self.job_count == 1
            and self.job_terminal
            and (self.job_succeeded or self.job_failed_safely)
            and self.delivery_count == 1
            and self.initial_card_count == 1
            and self.final_delivery_count == 1
            and self.attempt_count > 0
            and self.attempts_append_only
            and self.message_id_sha256 is not None
        )

    @property
    def passed(self) -> bool:
        return self.transport_passed


def classify_feishu_job_terminal(
    status: str,
    error_code: str | None,
) -> tuple[bool, bool, bool]:
    """Return terminal/succeeded/safely-failed without exposing the error value."""

    terminal = status in {"succeeded", "failed", "dead"}
    succeeded = status == "succeeded" and error_code is None
    failed_safely = status in {"failed", "dead"} and is_fixed_formal_error_code(
        error_code
    )
    return terminal, succeeded, failed_safely


@dataclass(frozen=True, slots=True)
class FeishuMessageEvidenceSnapshot:
    direct: FeishuChallengeSnapshot
    group: FeishuChallengeSnapshot

    @property
    def passed(self) -> bool:
        return self.direct.passed and self.group.passed


class FeishuLiveEvidenceCounts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_mappings: int = Field(default=0, ge=0)
    active_mappings: int = Field(default=0, ge=0)
    created_mappings: int = Field(default=0, ge=0)
    reused_mappings: int = Field(default=0, ge=0)
    disabled_mappings: int = Field(default=0, ge=0)
    grant_checks: int = Field(default=0, ge=0)
    valid_grants: int = Field(default=0, ge=0)
    direct_ingress: int = Field(default=0, ge=0)
    direct_commands: int = Field(default=0, ge=0)
    direct_jobs: int = Field(default=0, ge=0)
    direct_terminal_jobs: int = Field(default=0, ge=0)
    direct_succeeded_jobs: int = Field(default=0, ge=0)
    direct_failed_jobs: int = Field(default=0, ge=0)
    direct_deliveries: int = Field(default=0, ge=0)
    direct_initial_cards: int = Field(default=0, ge=0)
    direct_final_deliveries: int = Field(default=0, ge=0)
    direct_attempts: int = Field(default=0, ge=0)
    group_ingress: int = Field(default=0, ge=0)
    group_commands: int = Field(default=0, ge=0)
    group_jobs: int = Field(default=0, ge=0)
    group_terminal_jobs: int = Field(default=0, ge=0)
    group_succeeded_jobs: int = Field(default=0, ge=0)
    group_failed_jobs: int = Field(default=0, ge=0)
    group_deliveries: int = Field(default=0, ge=0)
    group_initial_cards: int = Field(default=0, ge=0)
    group_final_deliveries: int = Field(default=0, ge=0)
    group_attempts: int = Field(default=0, ge=0)


class FeishuLiveEvidenceHashes(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    target_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    direct_challenge_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    group_challenge_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    direct_message_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    group_message_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )


class FeishuLiveEvidence(BaseModel):
    """Strict, credential-free live evidence persisted only to ignored storage."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["task011a.feishu-live.v1"] = (
        "task011a.feishu-live.v1"
    )
    mode: FeishuLiveMode
    outcome: FeishuLiveOutcome
    status_code: FeishuLiveStatusCode
    revision: str | None = Field(default=None, pattern=r"^[0-9a-z_]{1,80}$")
    counts: FeishuLiveEvidenceCounts
    hashes: FeishuLiveEvidenceHashes


class FeishuProvisioningRepository(Protocol):
    async def require_internal_target(self, target: FeishuProvisioningTarget) -> None: ...

    async def ensure_app_binding(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation: ...

    async def ensure_identity_binding(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation: ...

    async def ensure_chat_binding(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation: ...

    async def disable_exact_bindings(
        self, target: FeishuProvisioningTarget
    ) -> FeishuBindingMutation: ...

    async def inspect_preflight(
        self,
        target: FeishuProvisioningTarget,
        *,
        runtime_role: str,
        outbound_disabled: bool,
    ) -> FeishuPreflightSnapshot: ...

    async def inspect_messages(
        self,
        target: FeishuProvisioningTarget,
        *,
        direct_challenge_sha256: str,
        group_challenge_sha256: str,
        challenge_not_before: datetime,
    ) -> FeishuMessageEvidenceSnapshot: ...


class FeishuProvisioningUnitOfWork(Protocol):
    provisioning: FeishuProvisioningRepository

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool | None: ...

    async def commit(self) -> None: ...


FeishuProvisioningUnitOfWorkFactory = Callable[[], FeishuProvisioningUnitOfWork]


class FeishuProvisioningService:
    """Coordinates all mapping mutations inside one explicit transaction."""

    def __init__(self, uow_factory: FeishuProvisioningUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def validate_internal_target(self, target: FeishuProvisioningTarget) -> None:
        async with self._uow_factory() as uow:
            await uow.provisioning.require_internal_target(target)

    async def provision(self, target: FeishuProvisioningTarget) -> FeishuBindingMutation:
        async with self._uow_factory() as uow:
            await uow.provisioning.require_internal_target(target)
            result = await uow.provisioning.ensure_app_binding(target)
            result = result.add(await uow.provisioning.ensure_identity_binding(target))
            if target.group_chat_id is not None:
                result = result.add(await uow.provisioning.ensure_chat_binding(target))
            await uow.commit()
            return result

    async def disable(self, target: FeishuProvisioningTarget) -> FeishuBindingMutation:
        async with self._uow_factory() as uow:
            result = await uow.provisioning.disable_exact_bindings(target)
            await uow.commit()
            return result

    async def preflight(
        self,
        target: FeishuProvisioningTarget,
        *,
        runtime_role: str,
        outbound_disabled: bool,
    ) -> FeishuPreflightSnapshot:
        async with self._uow_factory() as uow:
            return await uow.provisioning.inspect_preflight(
                target,
                runtime_role=runtime_role,
                outbound_disabled=outbound_disabled,
            )

    async def message_evidence(
        self,
        target: FeishuProvisioningTarget,
        *,
        direct_challenge_sha256: str,
        group_challenge_sha256: str,
        challenge_not_before: datetime,
    ) -> FeishuMessageEvidenceSnapshot:
        async with self._uow_factory() as uow:
            return await uow.provisioning.inspect_messages(
                target,
                direct_challenge_sha256=direct_challenge_sha256,
                group_challenge_sha256=group_challenge_sha256,
                challenge_not_before=challenge_not_before,
            )

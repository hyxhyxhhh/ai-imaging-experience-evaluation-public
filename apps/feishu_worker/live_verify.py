"""Default-off operator boundary for controlled Feishu live verification."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

import httpx

from apps.feishu_worker.config import (
    FEISHU_WORKER_PROFILE,
    FeishuSecret,
    FeishuWorkerConfigurationError,
    FeishuWorkerSettings,
)
from database.config import DatabaseConfigurationError, DatabaseSettings
from imaging_domain.feishu_live import (
    FeishuAudienceMode,
    FeishuBindingMutation,
    FeishuChallengeSnapshot,
    FeishuLiveEvidence,
    FeishuLiveEvidenceCounts,
    FeishuLiveEvidenceHashes,
    FeishuLiveMode,
    FeishuLiveOutcome,
    FeishuLiveStatusCode,
    FeishuMessageEvidenceSnapshot,
    FeishuPreflightSnapshot,
    FeishuProvisioningError,
    FeishuProvisioningService,
    FeishuProvisioningTarget,
    FeishuProvisioningUnitOfWorkFactory,
    content_sha256,
)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EVIDENCE_DIRECTORY = ROOT / "tests" / "artifacts" / "task011a-live"
EXPECTED_PROFILE_NAME = ".env.task011a.local"
MAX_EVIDENCE_BYTES = 8 * 1024
_APP_ID = re.compile(r"^cli_[A-Za-z0-9_-]{3,120}$")
_OPEN_ID = re.compile(r"^ou_[A-Za-z0-9_-]{3,120}$")
_CHAT_ID = re.compile(r"^oc_[A-Za-z0-9_-]{3,120}$")
_TENANT_KEY = re.compile(r"^[A-Za-z0-9_-]{3,128}$")
_ROLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_NONCE = re.compile(r"^[0-9a-f]{32,64}$")
_EVIDENCE_FILENAMES = {
    FeishuLiveMode.PROVISION: "provision.json",
    FeishuLiveMode.DISABLE: "disable.json",
    FeishuLiveMode.PREFLIGHT: "preflight.json",
    FeishuLiveMode.CONNECTION_SMOKE: "connection-smoke.json",
    FeishuLiveMode.MESSAGE_EVIDENCE: "message-evidence.json",
}
_FORBIDDEN_EVIDENCE_MARKERS = (
    "postgresql+psycopg",
    "tenant_access_token",
    "authorization",
    "bearer ",
    "https://",
    "http://",
    "ou_",
    "oc_",
    "cli_",
)
_TOKEN_URL = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
_BOT_INFO_URL = "https://open.feishu.cn/open-apis/bot/v3/info"


class FeishuLiveConfigurationError(ValueError):
    """Fixed configuration failure that cannot echo profile values."""


class FeishuLiveEvidenceError(RuntimeError):
    """Fixed local evidence persistence failure."""


@dataclass(frozen=True, slots=True, repr=False)
class FeishuLiveTargetInputs:
    tenant_id: UUID
    user_id: UUID
    permission_scope_id: UUID
    app_id: str = field(repr=False)
    tenant_key: str = field(repr=False)
    user_open_id: str = field(repr=False)
    bot_open_id: str | None = field(repr=False)
    group_chat_id: str | None = field(default=None, repr=False)
    audience_mode: FeishuAudienceMode = FeishuAudienceMode.MAPPED_ONLY

    def resolve(self, *, bot_open_id: str | None = None) -> FeishuProvisioningTarget:
        resolved_bot = bot_open_id or self.bot_open_id
        if resolved_bot is None or not _OPEN_ID.fullmatch(resolved_bot):
            raise FeishuLiveConfigurationError("FEISHU_BOT_OPEN_ID_REQUIRED")
        return FeishuProvisioningTarget(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            permission_scope_id=self.permission_scope_id,
            app_id=self.app_id,
            tenant_key=self.tenant_key,
            user_open_id=self.user_open_id,
            bot_open_id=resolved_bot,
            group_chat_id=self.group_chat_id,
            audience_mode=self.audience_mode,
        )

    def __repr__(self) -> str:
        return "FeishuLiveTargetInputs(identifiers='[REDACTED]')"


@dataclass(frozen=True, slots=True)
class FeishuLiveSettings:
    enabled: bool
    mode: FeishuLiveMode
    database: DatabaseSettings | None = field(default=None, repr=False)
    target_inputs: FeishuLiveTargetInputs | None = field(default=None, repr=False)
    runtime_role: str | None = field(default=None, repr=False)
    outbound_enabled: bool = False
    fetch_bot_info: bool = False
    app_secret: FeishuSecret | None = field(default=None, repr=False)
    worker_settings: FeishuWorkerSettings | None = field(default=None, repr=False)
    connection_seconds: float = 5.0
    direct_challenge_sha256: str | None = field(default=None, repr=False)
    group_challenge_sha256: str | None = field(default=None, repr=False)
    challenge_not_before: datetime | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        return (
            "FeishuLiveSettings("
            f"enabled={self.enabled!r}, mode={self.mode.value!r}, "
            "database='[REDACTED]', target_inputs='[REDACTED]', "
            "runtime_role='[REDACTED]', app_secret='[REDACTED]', "
            f"outbound_enabled={self.outbound_enabled!r}, "
            f"fetch_bot_info={self.fetch_bot_info!r}, "
            f"connection_seconds={self.connection_seconds!r})"
        )

    @classmethod
    def from_environment(
        cls,
        mode: FeishuLiveMode,
        environ: Mapping[str, str] | None = None,
        *,
        now_factory: Callable[[], datetime] | None = None,
    ) -> FeishuLiveSettings:
        source = os.environ if environ is None else environ
        if source.get("APP_ENV", "development") != FEISHU_WORKER_PROFILE:
            return cls(enabled=False, mode=mode)
        if not _strict_bool(source, "FEISHU_LIVE_VERIFY_ENABLED", default=False):
            return cls(enabled=False, mode=mode)
        if source.get("FEISHU_LIVE_PROFILE", "") != EXPECTED_PROFILE_NAME:
            raise FeishuLiveConfigurationError("FEISHU_LIVE_PROFILE_INVALID")
        if source.get("FEISHU_LIVE_MODE", "") != mode.value:
            raise FeishuLiveConfigurationError("FEISHU_LIVE_MODE_MISMATCH")

        outbound_enabled = _strict_bool(
            source, "FEISHU_OUTBOUND_ENABLED", default=False
        )
        worker_enabled = _strict_bool(source, "FEISHU_WORKER_ENABLED", default=False)
        if mode in {
            FeishuLiveMode.PROVISION,
            FeishuLiveMode.DISABLE,
        } and (worker_enabled or outbound_enabled):
            raise FeishuLiveConfigurationError("FEISHU_WORKER_MUST_BE_STOPPED")
        if mode in {
            FeishuLiveMode.PREFLIGHT,
            FeishuLiveMode.CONNECTION_SMOKE,
        } and outbound_enabled:
            raise FeishuLiveConfigurationError("FEISHU_OUTBOUND_MUST_BE_DISABLED")
        if mode is FeishuLiveMode.MESSAGE_EVIDENCE and (
            not worker_enabled or not outbound_enabled
        ):
            raise FeishuLiveConfigurationError("FEISHU_MESSAGE_E2E_MUST_BE_ENABLED")

        target_inputs = _target_inputs(
            source,
            require_group=mode is FeishuLiveMode.MESSAGE_EVIDENCE,
        )
        database_variable = (
            "DB_MIGRATION_URL"
            if mode in {FeishuLiveMode.PROVISION, FeishuLiveMode.DISABLE}
            else "DB_URL"
        )
        database = _database_settings(source, database_variable)
        runtime_role: str | None = None
        if mode in {
            FeishuLiveMode.PREFLIGHT,
            FeishuLiveMode.CONNECTION_SMOKE,
            FeishuLiveMode.MESSAGE_EVIDENCE,
        }:
            runtime_role = source.get("DB_RUNTIME_ROLE", "")
            if not _ROLE.fullmatch(runtime_role):
                raise FeishuLiveConfigurationError("DB_RUNTIME_ROLE_INVALID")

        fetch_bot_info = False
        app_secret: FeishuSecret | None = None
        if mode is FeishuLiveMode.PROVISION and target_inputs.bot_open_id is None:
            fetch_bot_info = _strict_bool(
                source, "FEISHU_PROVISION_FETCH_BOT_INFO", default=False
            )
            if not fetch_bot_info:
                raise FeishuLiveConfigurationError("FEISHU_BOT_OPEN_ID_REQUIRED")
            raw_secret = source.get("FEISHU_APP_SECRET", "")
            if len(raw_secret) < 16:
                raise FeishuLiveConfigurationError("FEISHU_APP_SECRET_INVALID")
            app_secret = FeishuSecret(raw_secret)

        worker_settings: FeishuWorkerSettings | None = None
        connection_seconds = 5.0
        if mode in {
            FeishuLiveMode.CONNECTION_SMOKE,
            FeishuLiveMode.MESSAGE_EVIDENCE,
        }:
            if not worker_enabled:
                raise FeishuLiveConfigurationError("FEISHU_WORKER_MUST_BE_ENABLED")
            try:
                worker_settings = FeishuWorkerSettings.from_environment(source)
            except FeishuWorkerConfigurationError:
                raise FeishuLiveConfigurationError("FEISHU_WORKER_CONFIGURATION_INVALID") from None
            connection_seconds = _bounded_float(
                source,
                "FEISHU_CONNECTION_SMOKE_SECONDS",
                default=5.0,
                minimum=1.0,
                maximum=60.0,
            )

        direct_hash: str | None = None
        group_hash: str | None = None
        challenge_not_before: datetime | None = None
        if mode is FeishuLiveMode.MESSAGE_EVIDENCE:
            direct_nonce = source.get("FEISHU_DIRECT_CHALLENGE_NONCE", "")
            group_nonce = source.get("FEISHU_GROUP_CHALLENGE_NONCE", "")
            if not _NONCE.fullmatch(direct_nonce) or not _NONCE.fullmatch(group_nonce):
                raise FeishuLiveConfigurationError("FEISHU_CHALLENGE_NONCE_INVALID")
            if direct_nonce == group_nonce:
                raise FeishuLiveConfigurationError("FEISHU_CHALLENGE_NONCE_REUSED")
            direct_hash = content_sha256(f"TASK011A-LIVE-DIRECT:{direct_nonce}")
            group_hash = content_sha256(f"TASK011A-LIVE-GROUP:{group_nonce}")
            challenge_not_before = _challenge_not_before(
                source,
                now=(now_factory or (lambda: datetime.now(UTC)))(),
            )

        return cls(
            enabled=True,
            mode=mode,
            database=database,
            target_inputs=target_inputs,
            runtime_role=runtime_role,
            outbound_enabled=outbound_enabled,
            fetch_bot_info=fetch_bot_info,
            app_secret=app_secret,
            worker_settings=worker_settings,
            connection_seconds=connection_seconds,
            direct_challenge_sha256=direct_hash,
            group_challenge_sha256=group_hash,
            challenge_not_before=challenge_not_before,
        )

    def require_enabled(
        self,
    ) -> tuple[DatabaseSettings, FeishuLiveTargetInputs]:
        if not self.enabled or self.database is None or self.target_inputs is None:
            raise FeishuLiveConfigurationError("FEISHU_LIVE_VERIFY_DISABLED")
        return self.database, self.target_inputs


class FeishuBotInfoClient(Protocol):
    async def get_bot_open_id(self, *, app_id: str, app_secret: FeishuSecret) -> str: ...


class HttpxFeishuBotInfoClient:
    """Official bot-info path; response bodies and tokens never leave this adapter."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def get_bot_open_id(self, *, app_id: str, app_secret: FeishuSecret) -> str:
        try:
            token_response = await self._client.post(
                _TOKEN_URL,
                json={"app_id": app_id, "app_secret": app_secret.reveal()},
            )
            token_payload = token_response.json()
            token = token_payload.get("tenant_access_token")
            if (
                token_response.status_code != 200
                or token_payload.get("code") != 0
                or not isinstance(token, str)
                or len(token) < 16
            ):
                raise FeishuProvisioningError("FEISHU_BOT_TOKEN_FAILED")
            bot_response = await self._client.get(
                _BOT_INFO_URL,
                headers={"Authorization": f"Bearer {token}"},
            )
            bot_payload = bot_response.json()
            bot = bot_payload.get("bot")
            open_id = bot.get("open_id") if isinstance(bot, dict) else None
            if (
                bot_response.status_code != 200
                or bot_payload.get("code") != 0
                or not isinstance(open_id, str)
                or not _OPEN_ID.fullmatch(open_id)
            ):
                raise FeishuProvisioningError("FEISHU_BOT_INFO_FAILED")
            return open_id
        except FeishuProvisioningError:
            raise
        except Exception:
            raise FeishuProvisioningError("FEISHU_BOT_INFO_FAILED") from None


class SupervisedProcess(Protocol):
    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


@dataclass(frozen=True, slots=True)
class ConnectionSmokeResult:
    outcome: FeishuLiveOutcome
    status_code: FeishuLiveStatusCode


def supervise_connection_smoke(
    process_factory: Callable[[], SupervisedProcess],
    *,
    duration_seconds: float,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> ConnectionSmokeResult:
    """Bound a blocking SDK worker without claiming that liveness means connected."""

    try:
        process = process_factory()
    except Exception:
        return ConnectionSmokeResult(
            FeishuLiveOutcome.FAILED,
            FeishuLiveStatusCode.CONNECTION_FAILED,
        )
    try:
        deadline = monotonic() + duration_seconds
        while monotonic() < deadline:
            if process.poll() is not None:
                _reap_supervised_process(process)
                return ConnectionSmokeResult(
                    FeishuLiveOutcome.FAILED,
                    FeishuLiveStatusCode.CONNECTION_FAILED,
                )
            sleep(min(0.1, max(0.0, deadline - monotonic())))
        if process.poll() is not None:
            _reap_supervised_process(process)
            return ConnectionSmokeResult(
                FeishuLiveOutcome.FAILED,
                FeishuLiveStatusCode.CONNECTION_FAILED,
            )
    except Exception:
        _stop_supervised_process(process)
        return ConnectionSmokeResult(
            FeishuLiveOutcome.FAILED,
            FeishuLiveStatusCode.CONNECTION_FAILED,
        )
    if not _stop_supervised_process(process):
        return ConnectionSmokeResult(
            FeishuLiveOutcome.FAILED,
            FeishuLiveStatusCode.CONNECTION_FAILED,
        )
    return ConnectionSmokeResult(
        FeishuLiveOutcome.INCONCLUSIVE,
        FeishuLiveStatusCode.CONNECTION_INCONCLUSIVE,
    )


class FeishuLiveEvidenceWriter:
    """Atomic bounded writer restricted to one caller-supplied ignored directory."""

    def __init__(
        self,
        directory: Path = DEFAULT_EVIDENCE_DIRECTORY,
        *,
        allowed_root: Path = ROOT,
    ) -> None:
        self._directory = directory
        self._allowed_root = allowed_root

    def write(self, evidence: FeishuLiveEvidence) -> Path:
        self._ensure_safe_directory()
        payload = evidence.model_dump_json(indent=2).encode("utf-8") + b"\n"
        lowered = payload.lower()
        if len(payload) > MAX_EVIDENCE_BYTES or any(
            marker.encode("ascii") in lowered for marker in _FORBIDDEN_EVIDENCE_MARKERS
        ):
            raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_CONTENT_UNSAFE")
        destination = self._directory / _EVIDENCE_FILENAMES[evidence.mode]
        if destination.exists() and destination.is_symlink():
            raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_FILE_UNSAFE")
        temporary = self._directory / f".{destination.name}.tmp"
        try:
            descriptor = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, destination)
            os.chmod(destination, 0o600)
        except (OSError, ValueError):
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_WRITE_FAILED") from None
        return destination

    def _ensure_safe_directory(self) -> None:
        try:
            if self._allowed_root.is_symlink():
                raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_DIRECTORY_UNSAFE")
            allowed_root = self._allowed_root.resolve(strict=True)
            requested = self._directory.absolute()
            if self._allowed_root == ROOT and requested != DEFAULT_EVIDENCE_DIRECTORY.absolute():
                raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_DIRECTORY_UNSAFE")
            requested.relative_to(self._allowed_root.absolute())
            self._directory.resolve(strict=False).relative_to(allowed_root)
            current = requested
            while current != self._allowed_root.absolute():
                if current.exists() and current.is_symlink():
                    raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_DIRECTORY_UNSAFE")
                current = current.parent
            self._directory.mkdir(parents=True, exist_ok=True)
            resolved = self._directory.resolve(strict=True)
            resolved.relative_to(allowed_root)
            if self._directory.is_symlink() or not self._directory.is_dir():
                raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_DIRECTORY_UNSAFE")
        except FeishuLiveEvidenceError:
            raise
        except (OSError, ValueError):
            raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_DIRECTORY_UNSAFE") from None


async def run_live_operation(
    settings: FeishuLiveSettings,
    *,
    uow_factory: FeishuProvisioningUnitOfWorkFactory,
    evidence_writer: FeishuLiveEvidenceWriter,
    bot_info_client: FeishuBotInfoClient | None = None,
    process_factory: Callable[[], SupervisedProcess] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> FeishuLiveEvidence:
    """Run one explicitly selected mode and persist only strict redacted evidence."""

    _, inputs = settings.require_enabled()
    service = FeishuProvisioningService(uow_factory)
    resolved_bot: str | None = None
    if settings.fetch_bot_info:
        if bot_info_client is None or settings.app_secret is None:
            raise FeishuLiveConfigurationError("FEISHU_BOT_INFO_CLIENT_REQUIRED")
        await service.validate_internal_target(
            inputs.resolve(bot_open_id="ou_validation_only")
        )
        resolved_bot = await bot_info_client.get_bot_open_id(
            app_id=inputs.app_id,
            app_secret=settings.app_secret,
        )
    target = inputs.resolve(bot_open_id=resolved_bot)
    try:
        if settings.mode is FeishuLiveMode.PROVISION:
            mutation = await service.provision(target)
            evidence = _provision_evidence(settings.mode, target, mutation)
        elif settings.mode is FeishuLiveMode.DISABLE:
            mutation = await service.disable(target)
            evidence = _disable_evidence(target, mutation)
        elif settings.mode is FeishuLiveMode.PREFLIGHT:
            preflight_snapshot = await service.preflight(
                target,
                runtime_role=_require_runtime_role(settings),
                outbound_disabled=not settings.outbound_enabled,
            )
            evidence = _preflight_evidence(settings.mode, target, preflight_snapshot)
        elif settings.mode is FeishuLiveMode.CONNECTION_SMOKE:
            preflight_snapshot = await service.preflight(
                target,
                runtime_role=_require_runtime_role(settings),
                outbound_disabled=not settings.outbound_enabled,
            )
            if not preflight_snapshot.passed:
                evidence = _preflight_evidence(
                    settings.mode,
                    target,
                    preflight_snapshot,
                )
            elif process_factory is None:
                raise FeishuLiveConfigurationError("FEISHU_PROCESS_FACTORY_REQUIRED")
            else:
                result = supervise_connection_smoke(
                    process_factory,
                    duration_seconds=settings.connection_seconds,
                    monotonic=monotonic,
                    sleep=sleep,
                )
                evidence = _connection_evidence(target, preflight_snapshot, result)
        else:
            direct_hash, group_hash = _require_challenge_hashes(settings)
            challenge_not_before = _require_challenge_not_before(settings)
            message_snapshot = await service.message_evidence(
                target,
                direct_challenge_sha256=direct_hash,
                group_challenge_sha256=group_hash,
                challenge_not_before=challenge_not_before,
            )
            evidence = _message_evidence(
                target,
                message_snapshot,
                direct_hash,
                group_hash,
            )
    except FeishuProvisioningError:
        evidence = _failed_operation_evidence(settings.mode, target)
    evidence_writer.write(evidence)
    return evidence


async def inspect_message_evidence(
    settings: FeishuLiveSettings,
    *,
    uow_factory: FeishuProvisioningUnitOfWorkFactory,
) -> FeishuLiveEvidence:
    """Read one redacted message snapshot without writing or running formal work."""

    if settings.mode is not FeishuLiveMode.MESSAGE_EVIDENCE:
        raise FeishuLiveConfigurationError("FEISHU_LIVE_MODE_MISMATCH")
    _, inputs = settings.require_enabled()
    target = inputs.resolve()
    direct_hash, group_hash = _require_challenge_hashes(settings)
    challenge_not_before = _require_challenge_not_before(settings)
    snapshot = await FeishuProvisioningService(uow_factory).message_evidence(
        target,
        direct_challenge_sha256=direct_hash,
        group_challenge_sha256=group_hash,
        challenge_not_before=challenge_not_before,
    )
    return _message_evidence(target, snapshot, direct_hash, group_hash)


def build_worker_subprocess() -> SupervisedProcess:
    """Start the existing worker with inherited, already-loaded environment only."""

    return subprocess.Popen(
        [sys.executable, str(ROOT / "scripts" / "run_feishu_worker.py")],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _target_inputs(
    source: Mapping[str, str], *, require_group: bool
) -> FeishuLiveTargetInputs:
    try:
        tenant_id = UUID(source.get("FEISHU_INTERNAL_TENANT_ID", ""))
        user_id = UUID(source.get("FEISHU_INTERNAL_USER_ID", ""))
        scope_id = UUID(source.get("FEISHU_INTERNAL_PERMISSION_SCOPE_ID", ""))
    except ValueError:
        raise FeishuLiveConfigurationError("FEISHU_INTERNAL_TARGET_INVALID") from None
    app_id = source.get("FEISHU_APP_ID", "")
    tenant_key = source.get("FEISHU_TENANT_KEY", "")
    user_open_id = source.get("FEISHU_USER_OPEN_ID", "")
    bot_open_id = source.get("FEISHU_BOT_OPEN_ID", "") or None
    group_chat_id = source.get("FEISHU_GROUP_CHAT_ID", "") or None
    audience_mode = (
        FeishuAudienceMode.TENANT_S1_PUBLIC
        if _strict_bool(source, "FEISHU_TENANT_S1_PUBLIC_ENABLED", default=False)
        else FeishuAudienceMode.MAPPED_ONLY
    )
    if (
        not _APP_ID.fullmatch(app_id)
        or not _TENANT_KEY.fullmatch(tenant_key)
        or not _OPEN_ID.fullmatch(user_open_id)
        or (bot_open_id is not None and not _OPEN_ID.fullmatch(bot_open_id))
        or (group_chat_id is not None and not _CHAT_ID.fullmatch(group_chat_id))
        or (require_group and group_chat_id is None)
    ):
        raise FeishuLiveConfigurationError("FEISHU_EXTERNAL_TARGET_INVALID")
    return FeishuLiveTargetInputs(
        tenant_id=tenant_id,
        user_id=user_id,
        permission_scope_id=scope_id,
        app_id=app_id,
        tenant_key=tenant_key,
        user_open_id=user_open_id,
        bot_open_id=bot_open_id,
        group_chat_id=group_chat_id,
        audience_mode=audience_mode,
    )


def _database_settings(
    source: Mapping[str, str], url_variable: str
) -> DatabaseSettings:
    database_url = source.get(url_variable, "")
    if not database_url:
        raise FeishuLiveConfigurationError("FEISHU_DATABASE_CONFIGURATION_INVALID")
    settings = DatabaseSettings(
        url=database_url,
        pool_max=_bounded_int(source, "DB_POOL_MAX", default=5, minimum=1, maximum=50),
        statement_timeout_ms=_bounded_int(
            source,
            "DB_STATEMENT_TIMEOUT_MS",
            default=5_000,
            minimum=1,
            maximum=300_000,
        ),
        ssl_mode=source.get("DB_SSL_MODE", "require"),
    )
    try:
        settings.validate()
    except DatabaseConfigurationError:
        raise FeishuLiveConfigurationError("FEISHU_DATABASE_CONFIGURATION_INVALID") from None
    return settings


def _strict_bool(source: Mapping[str, str], name: str, *, default: bool) -> bool:
    raw = source.get(name)
    if raw is None:
        return default
    if raw.casefold() in {"1", "true", "yes", "on"}:
        return True
    if raw.casefold() in {"0", "false", "no", "off"}:
        return False
    raise FeishuLiveConfigurationError(f"{name}_INVALID")


def _bounded_int(
    source: Mapping[str, str],
    name: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    try:
        value = int(source.get(name, str(default)))
    except ValueError:
        raise FeishuLiveConfigurationError(f"{name}_INVALID") from None
    if not minimum <= value <= maximum:
        raise FeishuLiveConfigurationError(f"{name}_INVALID")
    return value


def _bounded_float(
    source: Mapping[str, str],
    name: str,
    *,
    default: float,
    minimum: float,
    maximum: float,
) -> float:
    try:
        value = float(source.get(name, str(default)))
    except ValueError:
        raise FeishuLiveConfigurationError(f"{name}_INVALID") from None
    if not minimum <= value <= maximum:
        raise FeishuLiveConfigurationError(f"{name}_INVALID")
    return value


def _challenge_not_before(
    source: Mapping[str, str], *, now: datetime
) -> datetime:
    raw = source.get("FEISHU_CHALLENGE_ISSUED_AT", "")
    if not raw.endswith("Z"):
        raise FeishuLiveConfigurationError("FEISHU_CHALLENGE_TIME_INVALID")
    try:
        issued_at = datetime.fromisoformat(raw[:-1] + "+00:00")
    except ValueError:
        raise FeishuLiveConfigurationError("FEISHU_CHALLENGE_TIME_INVALID") from None
    if now.tzinfo is None:
        raise FeishuLiveConfigurationError("FEISHU_CHALLENGE_TIME_INVALID")
    now_utc = now.astimezone(UTC)
    window_seconds = _bounded_int(
        source,
        "FEISHU_CHALLENGE_WINDOW_SECONDS",
        default=300,
        minimum=30,
        maximum=900,
    )
    if (
        issued_at > now_utc + timedelta(seconds=30)
        or issued_at < now_utc - timedelta(seconds=window_seconds)
    ):
        raise FeishuLiveConfigurationError("FEISHU_CHALLENGE_TIME_INVALID")
    return issued_at


def _stop_supervised_process(process: SupervisedProcess) -> bool:
    try:
        process.terminate()
        process.wait(timeout=2.0)
        return True
    except Exception:
        try:
            process.kill()
            process.wait(timeout=2.0)
            return True
        except Exception:
            return False


def _reap_supervised_process(process: SupervisedProcess) -> None:
    with suppress(Exception):
        process.wait(timeout=0.0)


def _base_counts(target: FeishuProvisioningTarget) -> dict[str, int]:
    return {"expected_mappings": target.expected_mapping_count}


def _base_hashes(target: FeishuProvisioningTarget) -> FeishuLiveEvidenceHashes:
    return FeishuLiveEvidenceHashes(target_sha256=target.target_sha256)


def _provision_evidence(
    mode: FeishuLiveMode,
    target: FeishuProvisioningTarget,
    mutation: FeishuBindingMutation,
) -> FeishuLiveEvidence:
    replayed = mutation.created_count == 0
    return FeishuLiveEvidence(
        mode=mode,
        outcome=FeishuLiveOutcome.PASSED,
        status_code=(
            FeishuLiveStatusCode.PROVISION_REPLAYED
            if replayed
            else FeishuLiveStatusCode.PROVISIONED
        ),
        counts=FeishuLiveEvidenceCounts(
            **_base_counts(target),
            created_mappings=mutation.created_count,
            reused_mappings=mutation.reused_count,
        ),
        hashes=_base_hashes(target),
    )


def _disable_evidence(
    target: FeishuProvisioningTarget, mutation: FeishuBindingMutation
) -> FeishuLiveEvidence:
    return FeishuLiveEvidence(
        mode=FeishuLiveMode.DISABLE,
        outcome=FeishuLiveOutcome.PASSED,
        status_code=FeishuLiveStatusCode.MAPPING_DISABLED,
        counts=FeishuLiveEvidenceCounts(
            **_base_counts(target),
            reused_mappings=mutation.reused_count,
            disabled_mappings=mutation.disabled_count,
        ),
        hashes=_base_hashes(target),
    )


def _preflight_evidence(
    mode: FeishuLiveMode,
    target: FeishuProvisioningTarget,
    snapshot: FeishuPreflightSnapshot,
) -> FeishuLiveEvidence:
    return FeishuLiveEvidence(
        mode=mode,
        outcome=(FeishuLiveOutcome.PASSED if snapshot.passed else FeishuLiveOutcome.FAILED),
        status_code=(
            FeishuLiveStatusCode.PREFLIGHT_PASSED
            if snapshot.passed
            else FeishuLiveStatusCode.PREFLIGHT_FAILED
        ),
        revision=snapshot.revision,
        counts=FeishuLiveEvidenceCounts(
            expected_mappings=snapshot.expected_mapping_count,
            active_mappings=snapshot.active_mapping_count,
            grant_checks=snapshot.grant_check_count,
            valid_grants=snapshot.valid_grant_count,
        ),
        hashes=_base_hashes(target),
    )


def _connection_evidence(
    target: FeishuProvisioningTarget,
    snapshot: FeishuPreflightSnapshot,
    result: ConnectionSmokeResult,
) -> FeishuLiveEvidence:
    return FeishuLiveEvidence(
        mode=FeishuLiveMode.CONNECTION_SMOKE,
        outcome=result.outcome,
        status_code=result.status_code,
        revision=snapshot.revision,
        counts=FeishuLiveEvidenceCounts(
            expected_mappings=snapshot.expected_mapping_count,
            active_mappings=snapshot.active_mapping_count,
            grant_checks=snapshot.grant_check_count,
            valid_grants=snapshot.valid_grant_count,
        ),
        hashes=_base_hashes(target),
    )


def _message_evidence(
    target: FeishuProvisioningTarget,
    snapshot: FeishuMessageEvidenceSnapshot,
    direct_hash: str,
    group_hash: str,
) -> FeishuLiveEvidence:
    return FeishuLiveEvidence(
        mode=FeishuLiveMode.MESSAGE_EVIDENCE,
        outcome=(FeishuLiveOutcome.PASSED if snapshot.passed else FeishuLiveOutcome.FAILED),
        status_code=(
            FeishuLiveStatusCode.MESSAGE_EVIDENCE_PASSED
            if snapshot.passed
            else FeishuLiveStatusCode.MESSAGE_EVIDENCE_FAILED
        ),
        counts=FeishuLiveEvidenceCounts(
            expected_mappings=target.expected_mapping_count,
            **_challenge_counts("direct", snapshot.direct),
            **_challenge_counts("group", snapshot.group),
        ),
        hashes=FeishuLiveEvidenceHashes(
            target_sha256=target.target_sha256,
            direct_challenge_sha256=direct_hash,
            group_challenge_sha256=group_hash,
            direct_message_sha256=snapshot.direct.message_id_sha256,
            group_message_sha256=snapshot.group.message_id_sha256,
        ),
    )


def _challenge_counts(prefix: str, snapshot: FeishuChallengeSnapshot) -> dict[str, int]:
    return {
        f"{prefix}_ingress": snapshot.ingress_count,
        f"{prefix}_commands": snapshot.command_count,
        f"{prefix}_jobs": snapshot.job_count,
        f"{prefix}_terminal_jobs": int(snapshot.job_terminal),
        f"{prefix}_succeeded_jobs": int(snapshot.job_succeeded),
        f"{prefix}_failed_jobs": int(snapshot.job_failed_safely),
        f"{prefix}_deliveries": snapshot.delivery_count,
        f"{prefix}_initial_cards": snapshot.initial_card_count,
        f"{prefix}_final_deliveries": snapshot.final_delivery_count,
        f"{prefix}_attempts": snapshot.attempt_count,
    }


def _failed_operation_evidence(
    mode: FeishuLiveMode, target: FeishuProvisioningTarget
) -> FeishuLiveEvidence:
    codes = {
        FeishuLiveMode.PROVISION: FeishuLiveStatusCode.PROVISION_FAILED,
        FeishuLiveMode.DISABLE: FeishuLiveStatusCode.DISABLE_FAILED,
        FeishuLiveMode.PREFLIGHT: FeishuLiveStatusCode.PREFLIGHT_FAILED,
        FeishuLiveMode.CONNECTION_SMOKE: FeishuLiveStatusCode.PREFLIGHT_FAILED,
        FeishuLiveMode.MESSAGE_EVIDENCE: FeishuLiveStatusCode.MESSAGE_EVIDENCE_FAILED,
    }
    return FeishuLiveEvidence(
        mode=mode,
        outcome=FeishuLiveOutcome.FAILED,
        status_code=codes[mode],
        counts=FeishuLiveEvidenceCounts(**_base_counts(target)),
        hashes=_base_hashes(target),
    )


def _require_runtime_role(settings: FeishuLiveSettings) -> str:
    if settings.runtime_role is None:
        raise FeishuLiveConfigurationError("DB_RUNTIME_ROLE_INVALID")
    return settings.runtime_role


def _require_challenge_hashes(settings: FeishuLiveSettings) -> tuple[str, str]:
    if (
        settings.direct_challenge_sha256 is None
        or settings.group_challenge_sha256 is None
    ):
        raise FeishuLiveConfigurationError("FEISHU_CHALLENGE_NONCE_INVALID")
    return settings.direct_challenge_sha256, settings.group_challenge_sha256


def _require_challenge_not_before(settings: FeishuLiveSettings) -> datetime:
    if settings.challenge_not_before is None:
        raise FeishuLiveConfigurationError("FEISHU_CHALLENGE_TIME_INVALID")
    return settings.challenge_not_before


def evidence_exit_code(evidence: FeishuLiveEvidence) -> int:
    if evidence.outcome is FeishuLiveOutcome.PASSED:
        return 0
    if evidence.outcome is FeishuLiveOutcome.INCONCLUSIVE:
        return 3
    return 2


def safe_status_line(evidence: FeishuLiveEvidence) -> str:
    """The CLI emits one fixed code and never an evidence path or identifier."""

    return evidence.status_code.value


def assert_json_is_redacted(payload: str) -> None:
    """Reusable test/runbook guard for externally handled evidence JSON."""

    lowered = payload.casefold()
    if any(marker in lowered for marker in _FORBIDDEN_EVIDENCE_MARKERS):
        raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_CONTENT_UNSAFE")
    parsed: Any = json.loads(payload)
    if not isinstance(parsed, dict):
        raise FeishuLiveEvidenceError("FEISHU_EVIDENCE_CONTENT_UNSAFE")
    FeishuLiveEvidence.model_validate_json(payload)

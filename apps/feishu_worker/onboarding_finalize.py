"""Default-off TASK-011A onboarding finalize boundary."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from apps.feishu_worker.config import FEISHU_WORKER_PROFILE
from apps.feishu_worker.onboarding_state import (
    AtomicProfileUpdater,
    FeishuOnboardingLocalError,
    OnboardingPrivateStore,
    OnboardingProfileSnapshot,
)
from database.task011a_target import (
    TASK011A_ALLOWED_SSL_MODES,
    Task011aDatabaseTarget,
    resolve_task011a_database_ssl_mode,
    validate_task011a_database_target,
)
from imaging_domain.feishu_onboarding import (
    FeishuOnboardingInternalTarget,
    FeishuOnboardingSession,
    FeishuOnboardingState,
)

ROOT = Path(__file__).resolve().parents[2]
TASK003_PROFILE_NAME = ".env.task003.local"
MAX_TASK003_PROFILE_BYTES = 64 * 1024
FINALIZE_IMPORT_PROBE_VARIABLE = "TASK011A_FINALIZE_IMPORT_PROBE"
DB_SSL_RECONCILE_IMPORT_PROBE_VARIABLE = "TASK011A_DB_SSL_RECONCILE_IMPORT_PROBE"
_APP_ID = re.compile(r"^cli_[A-Za-z0-9_-]{3,120}$")
_ASSIGNMENT = re.compile(r"^(?P<key>[A-Z][A-Z0-9_]*)=(?P<value>[^\r\n]*)$")
_INTERPOLATION = re.compile(r"\$\{|\$\(|\$[A-Za-z_]|%[A-Za-z_][A-Za-z0-9_]*%")
_CONTROLLED_TASK003_KEYS = {
    "TEST_DATABASE_MIGRATION_URL": "DB_MIGRATION_URL",
    "TEST_DATABASE_URL": "DB_URL",
    "TEST_DATABASE_RUNTIME_ROLE": "DB_RUNTIME_ROLE",
}
_FINAL_PROFILE_FIELDS = frozenset(
    {
        "APP_ENV",
        "DB_MIGRATION_URL",
        "DB_RUNTIME_ROLE",
        "DB_SSL_MODE",
        "DB_URL",
        "FEISHU_APP_ID",
        "FEISHU_BOT_OPEN_ID",
        "FEISHU_GROUP_CHAT_ID",
        "FEISHU_INTERNAL_PERMISSION_SCOPE_ID",
        "FEISHU_INTERNAL_TENANT_ID",
        "FEISHU_INTERNAL_USER_ID",
        "FEISHU_LIVE_MODE",
        "FEISHU_LIVE_PROFILE",
        "FEISHU_LIVE_VERIFY_ENABLED",
        "FEISHU_ONBOARDING_ENABLED",
        "FEISHU_OUTBOUND_ENABLED",
        "FEISHU_PROVISION_FETCH_BOT_INFO",
        "FEISHU_TENANT_KEY",
        "FEISHU_TENANT_S1_PUBLIC_ENABLED",
        "FEISHU_USER_OPEN_ID",
        "FEISHU_WORKER_ENABLED",
    }
)
_EMPTY_BEFORE_FINALIZE = frozenset(
    {
        "DB_MIGRATION_URL",
        "DB_RUNTIME_ROLE",
        "DB_URL",
        "FEISHU_BOT_OPEN_ID",
        "FEISHU_GROUP_CHAT_ID",
        "FEISHU_INTERNAL_PERMISSION_SCOPE_ID",
        "FEISHU_INTERNAL_TENANT_ID",
        "FEISHU_INTERNAL_USER_ID",
        "FEISHU_TENANT_KEY",
        "FEISHU_USER_OPEN_ID",
    }
)


class FeishuOnboardingFinalizeError(RuntimeError):
    """A fixed-code finalize failure without profile or database values."""


@dataclass(frozen=True, slots=True, repr=False)
class Task003AllowedEnvironment:
    target: Task011aDatabaseTarget = field(repr=False)
    ssl_mode: str = field(repr=False)

    def __post_init__(self) -> None:
        try:
            if self.ssl_mode != resolve_task011a_database_ssl_mode(self.target):
                raise ValueError
        except ValueError:
            raise FeishuOnboardingFinalizeError(
                "FEISHU_TASK003_DATABASE_INVALID"
            ) from None

    def __repr__(self) -> str:
        return "Task003AllowedEnvironment(values='[REDACTED]')"

    def as_environment(self) -> dict[str, str]:
        return {
            "DB_MIGRATION_URL": self.target.migration_url,
            "DB_URL": self.target.runtime_url,
            "DB_RUNTIME_ROLE": self.target.runtime_role,
            "DB_SSL_MODE": self.ssl_mode,
        }


class Task003ProfileResolver:
    """Resolve one fixed original-checkout profile without a caller path."""

    def __init__(
        self,
        *,
        workspace_root: Path = ROOT,
        git_common_dir: Callable[[Path], Path] | None = None,
        is_ignored: Callable[[Path, Path], bool] | None = None,
    ) -> None:
        self._workspace_root = workspace_root
        self._git_common_dir = git_common_dir or _resolved_git_common_dir
        self._is_ignored = is_ignored or _is_git_ignored

    def resolve(self) -> Path:
        try:
            common = self._git_common_dir(self._workspace_root).resolve(strict=True)
        except (OSError, RuntimeError, ValueError):
            raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID") from None
        if common.name != ".git" or not common.is_dir():
            raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")
        original_root = common.parent
        profile = original_root / TASK003_PROFILE_NAME
        _assert_safe_regular_file(profile, maximum=MAX_TASK003_PROFILE_BYTES)
        if not self._is_ignored(original_root, profile):
            raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_NOT_IGNORED")
        return profile


@dataclass(frozen=True, slots=True, repr=False)
class FeishuOnboardingFinalizeSettings:
    enabled: bool
    app_id: str | None = field(default=None, repr=False)
    database: Task011aDatabaseTarget | None = field(default=None, repr=False)
    database_ssl_mode: str | None = field(default=None, repr=False)
    profile_mode: str | None = None

    def __repr__(self) -> str:
        return (
            "FeishuOnboardingFinalizeSettings("
            f"enabled={self.enabled!r}, app_id='[REDACTED]', "
            "database='[REDACTED]', database_ssl_mode='[REDACTED]', "
            "profile_mode='[REDACTED]')"
        )

    @classmethod
    def from_environment(
        cls,
        environ: Mapping[str, str],
        *,
        load_database: bool = True,
    ) -> FeishuOnboardingFinalizeSettings:
        if environ.get("APP_ENV", "") != FEISHU_WORKER_PROFILE:
            return cls(enabled=False)
        if not _strict_bool(environ, "FEISHU_LIVE_VERIFY_ENABLED"):
            return cls(enabled=False)
        if environ.get("FEISHU_LIVE_PROFILE", "") != ".env.task011a.local":
            raise FeishuOnboardingFinalizeError("FEISHU_LIVE_PROFILE_INVALID")
        if not _strict_bool(environ, "FEISHU_ONBOARDING_ENABLED"):
            raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_DISABLED")
        if _strict_bool(environ, "FEISHU_WORKER_ENABLED") or _strict_bool(
            environ, "FEISHU_OUTBOUND_ENABLED"
        ):
            raise FeishuOnboardingFinalizeError("FEISHU_WORKER_MUST_BE_STOPPED")
        profile_mode = environ.get("FEISHU_LIVE_MODE", "")
        if profile_mode not in {"discovery-capture", "provision"}:
            raise FeishuOnboardingFinalizeError("FEISHU_LIVE_MODE_MISMATCH")
        app_id = environ.get("FEISHU_APP_ID", "")
        if not _APP_ID.fullmatch(app_id):
            raise FeishuOnboardingFinalizeError("FEISHU_APP_ID_INVALID")
        if not load_database:
            return cls(
                enabled=True,
                app_id=app_id,
                profile_mode=profile_mode,
            )
        try:
            database = validate_task011a_database_target(
                migration_url=environ.get("DB_MIGRATION_URL", ""),
                runtime_url=environ.get("DB_URL", ""),
                runtime_role=environ.get("DB_RUNTIME_ROLE", ""),
            )
            database_ssl_mode = resolve_task011a_database_ssl_mode(database)
            if environ.get("DB_SSL_MODE", "") != database_ssl_mode:
                raise ValueError
        except ValueError:
            raise FeishuOnboardingFinalizeError(
                "FEISHU_TASK003_DATABASE_INVALID"
            ) from None
        return cls(
            enabled=True,
            app_id=app_id,
            database=database,
            database_ssl_mode=database_ssl_mode,
            profile_mode=profile_mode,
        )

    def require_enabled(self) -> tuple[str, Task011aDatabaseTarget, str]:
        if (
            not self.enabled
            or self.app_id is None
            or self.database is None
            or self.database_ssl_mode is None
        ):
            raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_DISABLED")
        return self.app_id, self.database, self.database_ssl_mode


@dataclass(frozen=True, slots=True, repr=False)
class FeishuOnboardingDbSslReconcileSettings:
    enabled: bool
    app_id: str | None = field(default=None, repr=False)
    database: Task011aDatabaseTarget | None = field(default=None, repr=False)
    database_ssl_mode: str | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        return (
            "FeishuOnboardingDbSslReconcileSettings("
            f"enabled={self.enabled!r}, app_id='[REDACTED]', "
            "database='[REDACTED]', database_ssl_mode='[REDACTED]')"
        )

    @classmethod
    def from_environment(
        cls,
        environ: Mapping[str, str],
        *,
        load_database: bool = True,
    ) -> FeishuOnboardingDbSslReconcileSettings:
        base = FeishuOnboardingFinalizeSettings.from_environment(
            environ,
            load_database=load_database,
        )
        if not base.enabled:
            return cls(enabled=False)
        if base.profile_mode != "provision":
            raise FeishuOnboardingFinalizeError("FEISHU_LIVE_MODE_MISMATCH")
        return cls(
            enabled=True,
            app_id=base.app_id,
            database=base.database,
            database_ssl_mode=base.database_ssl_mode,
        )

    def require_enabled(self) -> tuple[str, Task011aDatabaseTarget, str]:
        if (
            not self.enabled
            or self.app_id is None
            or self.database is None
            or self.database_ssl_mode is None
        ):
            raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_DISABLED")
        return self.app_id, self.database, self.database_ssl_mode


class FeishuOnboardingTargetResolver(Protocol):
    async def resolve_unique_current_s1(self) -> FeishuOnboardingInternalTarget: ...


def load_task003_allowed_environment(
    resolver: Task003ProfileResolver | None = None,
) -> Task003AllowedEnvironment:
    profile = (resolver or Task003ProfileResolver()).resolve()
    payload = _read_safe_file(profile, maximum=MAX_TASK003_PROFILE_BYTES)
    values = _parse_task003_allowlist(payload)
    try:
        target = validate_task011a_database_target(
            migration_url=values["TEST_DATABASE_MIGRATION_URL"],
            runtime_url=values["TEST_DATABASE_URL"],
            runtime_role=values["TEST_DATABASE_RUNTIME_ROLE"],
        )
        ssl_mode = resolve_task011a_database_ssl_mode(target)
    except (KeyError, ValueError):
        raise FeishuOnboardingFinalizeError("FEISHU_TASK003_DATABASE_INVALID") from None
    return Task003AllowedEnvironment(target=target, ssl_mode=ssl_mode)


def assert_db_ssl_reconcile_import_ready(
    settings: FeishuOnboardingDbSslReconcileSettings,
    *,
    store: OnboardingPrivateStore,
    profile_updater: AtomicProfileUpdater,
) -> str:
    if not settings.enabled or settings.app_id is None:
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_DISABLED")
    base = _reconcile_profile_base(settings.app_id)

    def profile_snapshot(finalized_sha256: str) -> OnboardingProfileSnapshot:
        snapshot = profile_updater.snapshot_db_ssl_reconcile(
            finalized_sha256=finalized_sha256,
            fields=_FINAL_PROFILE_FIELDS,
        )
        if (
            not snapshot.matches(base)
            or snapshot.get("DB_SSL_MODE") not in TASK011A_ALLOWED_SSL_MODES
            or any(
                not snapshot.get(field_name)
                for field_name in ("DB_MIGRATION_URL", "DB_URL", "DB_RUNTIME_ROLE")
            )
        ):
            raise FeishuOnboardingFinalizeError(
                "FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED"
            )
        return snapshot

    try:
        return store.assert_db_ssl_reconcile_import_ready(
            expected_app_id=settings.app_id,
            profile_snapshot=profile_snapshot,
        )
    except (FeishuOnboardingFinalizeError, FeishuOnboardingLocalError):
        raise FeishuOnboardingFinalizeError(
            "FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED"
        ) from None


def reconcile_onboarding_db_ssl(
    settings: FeishuOnboardingDbSslReconcileSettings,
    *,
    store: OnboardingPrivateStore,
    profile_updater: AtomicProfileUpdater,
) -> str:
    app_id, database, database_ssl_mode = settings.require_enabled()
    try:
        if database_ssl_mode != resolve_task011a_database_ssl_mode(database):
            raise ValueError
    except ValueError:
        raise FeishuOnboardingFinalizeError(
            "FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED"
        ) from None
    expected_fields = {
        **_reconcile_profile_base(app_id),
        "DB_MIGRATION_URL": database.migration_url,
        "DB_RUNTIME_ROLE": database.runtime_role,
        "DB_URL": database.runtime_url,
    }

    def commit_profile(session: FeishuOnboardingSession) -> str:
        if (
            session.expected_app_id != app_id
            or session.profile_sha256 is None
        ):
            raise FeishuOnboardingFinalizeError(
                "FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED"
            )
        return profile_updater.reconcile_db_ssl_mode(
            finalized_sha256=session.profile_sha256,
            desired_ssl_mode=database_ssl_mode,
            expected_fields=expected_fields,
        )

    try:
        changed = store.reconcile_finalized_profile(profile_commit=commit_profile)
    except (FeishuOnboardingFinalizeError, FeishuOnboardingLocalError):
        raise FeishuOnboardingFinalizeError(
            "FEISHU_ONBOARDING_DB_SSL_RECONCILE_FAILED"
        ) from None
    return (
        "FEISHU_ONBOARDING_DB_SSL_RECONCILED"
        if changed
        else "FEISHU_ONBOARDING_DB_SSL_RECONCILE_REPLAYED"
    )


def _reconcile_profile_base(app_id: str) -> dict[str, str]:
    return {
        "APP_ENV": FEISHU_WORKER_PROFILE,
        "FEISHU_APP_ID": app_id,
        "FEISHU_LIVE_MODE": "provision",
        "FEISHU_LIVE_PROFILE": ".env.task011a.local",
        "FEISHU_LIVE_VERIFY_ENABLED": "true",
        "FEISHU_ONBOARDING_ENABLED": "true",
        "FEISHU_OUTBOUND_ENABLED": "false",
        "FEISHU_WORKER_ENABLED": "false",
    }


async def finalize_onboarding(
    settings: FeishuOnboardingFinalizeSettings,
    *,
    store: OnboardingPrivateStore,
    profile_updater: AtomicProfileUpdater,
    target_resolver: FeishuOnboardingTargetResolver,
    now_factory: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:
    app_id, database, database_ssl_mode = settings.require_enabled()
    now = now_factory()
    try:
        current, _ = store.read_current()
    except FeishuOnboardingLocalError as error:
        if str(error) != "FEISHU_ONBOARDING_RECOVERY_REQUIRED":
            raise FeishuOnboardingFinalizeError(
                "FEISHU_ONBOARDING_FINALIZE_FAILED"
            ) from None
        current = None
    if current is not None and current.state is FeishuOnboardingState.FINALIZED:
        try:
            transition = store.finalize_captured(
                profile_commit=lambda _session: profile_updater.snapshot_sha256(),
                now=now,
            )
        except FeishuOnboardingLocalError:
            raise FeishuOnboardingFinalizeError(
                "FEISHU_ONBOARDING_FINALIZE_FAILED"
            ) from None
        return transition.status_code.value
    if current is not None and current.state is not FeishuOnboardingState.CAPTURED:
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_FAILED")
    expired_profile_replay = False
    if current is not None and now >= current.expires_at:
        try:
            mode = profile_updater.snapshot_fields({"FEISHU_LIVE_MODE"}).get(
                "FEISHU_LIVE_MODE"
            )
        except FeishuOnboardingLocalError:
            raise FeishuOnboardingFinalizeError(
                "FEISHU_ONBOARDING_FINALIZE_FAILED"
            ) from None
        if mode != "provision":
            try:
                transition = store.finalize_captured(
                    profile_commit=lambda _session: "0" * 64,
                    now=now,
                )
            except FeishuOnboardingLocalError:
                raise FeishuOnboardingFinalizeError(
                    "FEISHU_ONBOARDING_FINALIZE_FAILED"
                ) from None
            return transition.status_code.value
        expired_profile_replay = True
    target = await target_resolver.resolve_unique_current_s1()

    def commit_profile(session: FeishuOnboardingSession) -> str:
        return _commit_profile_generation(
            session=session,
            app_id=app_id,
            database=database,
            database_ssl_mode=database_ssl_mode,
            target=target,
            updater=profile_updater,
        )

    try:
        transition = store.finalize_captured(
            profile_commit=commit_profile,
            now=now,
            allow_expired_replay=expired_profile_replay,
        )
    except (FeishuOnboardingFinalizeError, FeishuOnboardingLocalError):
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_FAILED") from None
    return transition.status_code.value


def _commit_profile_generation(
    *,
    session: FeishuOnboardingSession,
    app_id: str,
    database: Task011aDatabaseTarget,
    database_ssl_mode: str,
    target: FeishuOnboardingInternalTarget,
    updater: AtomicProfileUpdater,
) -> str:
    try:
        if database_ssl_mode != resolve_task011a_database_ssl_mode(database):
            raise ValueError
    except ValueError:
        raise FeishuOnboardingFinalizeError(
            "FEISHU_TASK003_DATABASE_INVALID"
        ) from None
    direct = session.direct_capture
    group = session.group_capture
    if (
        session.expected_app_id != app_id
        or direct is None
        or group is None
        or direct.header_tenant_key != direct.sender_tenant_key
        or group.header_tenant_key != group.sender_tenant_key
        or direct.header_tenant_key != group.header_tenant_key
        or direct.sender_open_id != group.sender_open_id
        or group.group_chat_id is None
    ):
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_CAPTURE_INVALID")
    updates = {
        "DB_MIGRATION_URL": database.migration_url,
        "DB_RUNTIME_ROLE": database.runtime_role,
        "DB_SSL_MODE": database_ssl_mode,
        "DB_URL": database.runtime_url,
        "FEISHU_BOT_OPEN_ID": session.expected_bot_open_id,
        "FEISHU_GROUP_CHAT_ID": group.group_chat_id,
        "FEISHU_INTERNAL_PERMISSION_SCOPE_ID": str(target.permission_scope_id),
        "FEISHU_INTERNAL_TENANT_ID": str(target.tenant_id),
        "FEISHU_INTERNAL_USER_ID": str(target.user_id),
        "FEISHU_LIVE_MODE": "provision",
        "FEISHU_ONBOARDING_ENABLED": "true",
        "FEISHU_PROVISION_FETCH_BOT_INFO": "false",
        "FEISHU_TENANT_KEY": direct.header_tenant_key,
        "FEISHU_TENANT_S1_PUBLIC_ENABLED": "true",
        "FEISHU_USER_OPEN_ID": direct.sender_open_id,
    }
    base = {
        "APP_ENV": FEISHU_WORKER_PROFILE,
        "FEISHU_APP_ID": app_id,
        "FEISHU_LIVE_PROFILE": ".env.task011a.local",
        "FEISHU_LIVE_VERIFY_ENABLED": "true",
        "FEISHU_ONBOARDING_ENABLED": "true",
        "FEISHU_OUTBOUND_ENABLED": "false",
        "FEISHU_WORKER_ENABLED": "false",
    }
    snapshot = updater.snapshot_fields(_FINAL_PROFILE_FIELDS)
    expected = {**base, **updates}
    if session.state is FeishuOnboardingState.FINALIZED:
        if (
            not snapshot.matches(expected)
            or snapshot.sha256 != session.profile_sha256
        ):
            raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_MISMATCH")
        return snapshot.sha256
    if session.state is not FeishuOnboardingState.CAPTURED:
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_STATE_INVALID")
    if snapshot.matches(expected):
        return snapshot.sha256
    _assert_pre_finalize_profile(snapshot, base)
    new_sha256 = updater.update(updates, expected_sha256=snapshot.sha256)
    committed = updater.snapshot_fields(_FINAL_PROFILE_FIELDS)
    if committed.sha256 != new_sha256 or not committed.matches(expected):
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_MISMATCH")
    return new_sha256


def _assert_pre_finalize_profile(
    snapshot: OnboardingProfileSnapshot,
    base: Mapping[str, str],
) -> None:
    if not snapshot.matches(base):
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_MISMATCH")
    if snapshot.get("FEISHU_LIVE_MODE") != "discovery-capture":
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_MISMATCH")
    if snapshot.get("FEISHU_PROVISION_FETCH_BOT_INFO") != "true":
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_MISMATCH")
    if snapshot.get("DB_SSL_MODE") not in TASK011A_ALLOWED_SSL_MODES:
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_MISMATCH")
    if any(snapshot.get(field_name) != "" for field_name in _EMPTY_BEFORE_FINALIZE):
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_MISMATCH")
    if snapshot.get("FEISHU_TENANT_S1_PUBLIC_ENABLED") not in {None, "false"}:
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_FINALIZE_MISMATCH")


def _parse_task003_allowlist(payload: bytes) -> dict[str, str]:
    if payload.startswith(b"\xef\xbb\xbf") or len(payload) > MAX_TASK003_PROFILE_BYTES:
        raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")
    try:
        text = payload.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID") from None
    if "\x00" in text or "\r" in text.replace("\r\n", ""):
        raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")
    controlled: dict[str, str] = {}
    for raw in text.splitlines(keepends=True):
        newline = "\r\n" if raw.endswith("\r\n") else "\n" if raw.endswith("\n") else ""
        body = raw[: -len(newline)] if newline else raw
        if not body or body.startswith("#"):
            continue
        match = _ASSIGNMENT.fullmatch(body)
        if match is None:
            raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")
        key = match.group("key")
        value = match.group("value")
        if _value_is_unsafe(value):
            raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")
        if key not in _CONTROLLED_TASK003_KEYS:
            continue
        if key in controlled or not value:
            raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")
        controlled[key] = value
    if set(controlled) != set(_CONTROLLED_TASK003_KEYS):
        raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")
    return controlled


def _value_is_unsafe(value: str) -> bool:
    quoted = value[:1] in {"'", '"'}
    quote_unbalanced = quoted and not value.endswith(value[0])
    return (
        any(ord(character) < 32 for character in value)
        or value.endswith("\\")
        or "'''" in value
        or '\"\"\"' in value
        or quote_unbalanced
        or _INTERPOLATION.search(value) is not None
    )


def _assert_safe_regular_file(path: Path, *, maximum: int) -> None:
    try:
        info = path.lstat()
    except OSError:
        raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID") from None
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _is_reparse_point(info)
        or getattr(info, "st_nlink", 1) != 1
        or info.st_size > maximum
    ):
        raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")


def _read_safe_file(path: Path, *, maximum: int) -> bytes:
    _assert_safe_regular_file(path, maximum=maximum)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = -1
    try:
        descriptor = os.open(path, flags)
        descriptor_info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(descriptor_info.st_mode)
            or _is_reparse_point(descriptor_info)
            or getattr(descriptor_info, "st_nlink", 1) != 1
            or descriptor_info.st_size > maximum
        ):
            raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")
        payload = bytearray()
        while len(payload) <= maximum:
            chunk = os.read(descriptor, min(8192, maximum + 1 - len(payload)))
            if not chunk:
                break
            payload.extend(chunk)
        current = path.lstat()
        if (
            len(payload) > maximum
            or (current.st_dev, current.st_ino)
            != (descriptor_info.st_dev, descriptor_info.st_ino)
        ):
            raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID")
        return bytes(payload)
    except FeishuOnboardingFinalizeError:
        raise
    except OSError:
        raise FeishuOnboardingFinalizeError("FEISHU_TASK003_PROFILE_INVALID") from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _resolved_git_common_dir(workspace_root: Path) -> Path:
    completed = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=workspace_root,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=False,
        timeout=5,
        check=False,
    )
    stdout = completed.stdout
    stderr = completed.stderr
    if (
        completed.returncode != 0
        or not isinstance(stdout, bytes)
        or not isinstance(stderr, bytes)
        or stderr
        or not stdout
        or stdout.startswith(b"\xef\xbb\xbf")
        or b"\x00" in stdout
        or b"\r" in stdout
    ):
        raise RuntimeError("FEISHU_TASK003_PROFILE_INVALID")
    payload = stdout[:-1] if stdout.endswith(b"\n") else stdout
    if not payload or b"\n" in payload:
        raise RuntimeError("FEISHU_TASK003_PROFILE_INVALID")
    try:
        output = payload.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise RuntimeError("FEISHU_TASK003_PROFILE_INVALID") from None
    return Path(output)


def _is_git_ignored(original_root: Path, profile: Path) -> bool:
    if profile.parent != original_root or profile.name != TASK003_PROFILE_NAME:
        return False
    completed = subprocess.run(
        ["git", "check-ignore", "--quiet", "--", TASK003_PROFILE_NAME],
        cwd=original_root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )
    return completed.returncode == 0


def _strict_bool(source: Mapping[str, str], name: str) -> bool:
    value = source.get(name, "false")
    if value not in {"true", "false"}:
        raise FeishuOnboardingFinalizeError("FEISHU_ONBOARDING_CONFIGURATION_INVALID")
    return value == "true"


def _is_reparse_point(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))

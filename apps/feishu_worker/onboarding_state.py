"""Fixed-path private persistence for the offline Feishu onboarding contract."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import stat
import subprocess
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol, cast

from database.task011a_target import TASK011A_ALLOWED_SSL_MODES
from imaging_domain.feishu_onboarding import (
    FeishuDiscoveryCandidate,
    FeishuDiscoveryObservation,
    FeishuOnboardingEvidence,
    FeishuOnboardingMode,
    FeishuOnboardingOutcome,
    FeishuOnboardingRejectionReason,
    FeishuOnboardingSession,
    FeishuOnboardingState,
    FeishuOnboardingStatusCode,
    FeishuOnboardingTransition,
    capture_onboarding_candidate,
    capture_onboarding_observation,
    expire_onboarding_session,
    finalize_onboarding_session,
    onboarding_evidence,
    reject_onboarding_challenge,
)

ROOT = Path(__file__).resolve().parents[2]
PRIVATE_DIRECTORY_NAME = ".task011a-local"
PROFILE_NAME = ".env.task011a.local"
SESSION_FILENAME = "onboarding-session.private.json"
CHALLENGE_FILENAME = "onboarding-challenges.txt"
EVIDENCE_FILENAME = "onboarding-evidence.json"
ONBOARDING_LOCK_FILENAME = "onboarding-session.lock"
ONBOARDING_RECOVERY_FILENAME = "onboarding-session.recovery.json"
SESSION_TEMP_FILENAME = "onboarding-session.tmp"
CHALLENGE_TEMP_FILENAME = "onboarding-challenges.tmp"
EVIDENCE_TEMP_FILENAME = "onboarding-evidence.tmp"
PROFILE_LOCK_FILENAME = "profile-update.lock"
PROFILE_RECOVERY_FILENAME = "profile-update.recovery.json"
PROFILE_TEMP_FILENAME = "profile-update.tmp"
LIVE_SESSION_FILENAME = "live-session.private.json"
LIVE_CHALLENGE_FILENAME = "live-challenges.txt"
LIVE_LOCK_FILENAME = "live-session.lock"
LIVE_RECOVERY_FILENAME = "live-session.recovery.json"
LIVE_SESSION_TEMP_FILENAME = "live-session.tmp"
LIVE_CHALLENGE_TEMP_FILENAME = "live-challenges.tmp"
MAX_PROFILE_BYTES = 16 * 1024
MAX_SESSION_BYTES = 8 * 1024
MAX_CHALLENGE_BYTES = 1024
MAX_EVIDENCE_BYTES = 4 * 1024

PROFILE_UPDATE_FIELDS = frozenset(
    {
        "DB_MIGRATION_URL",
        "DB_RUNTIME_ROLE",
        "DB_SSL_MODE",
        "DB_URL",
        "FEISHU_BOT_OPEN_ID",
        "FEISHU_GROUP_CHAT_ID",
        "FEISHU_INTERNAL_PERMISSION_SCOPE_ID",
        "FEISHU_INTERNAL_TENANT_ID",
        "FEISHU_INTERNAL_USER_ID",
        "FEISHU_LIVE_MODE",
        "FEISHU_ONBOARDING_ENABLED",
        "FEISHU_PROVISION_FETCH_BOT_INFO",
        "FEISHU_TENANT_S1_PUBLIC_ENABLED",
        "FEISHU_TENANT_KEY",
        "FEISHU_USER_OPEN_ID",
    }
)
APPENDABLE_PROFILE_FIELDS = frozenset(
    {"FEISHU_ONBOARDING_ENABLED", "FEISHU_TENANT_S1_PUBLIC_ENABLED"}
)
USER_MANAGED_PROFILE_FIELDS = frozenset({"FEISHU_APP_ID", "FEISHU_APP_SECRET"})
KNOWN_PROFILE_FIELDS = frozenset(
    {
        "APP_ENV",
        "DB_MIGRATION_URL",
        "DB_POOL_MAX",
        "DB_RUNTIME_ROLE",
        "DB_SSL_MODE",
        "DB_STATEMENT_TIMEOUT_MS",
        "DB_URL",
        "FEISHU_APP_ID",
        "FEISHU_APP_SECRET",
        "FEISHU_BATCH_SIZE",
        "FEISHU_BOT_OPEN_ID",
        "FEISHU_CHALLENGE_ISSUED_AT",
        "FEISHU_CHALLENGE_WINDOW_SECONDS",
        "FEISHU_CONNECTION_SMOKE_SECONDS",
        "FEISHU_DIRECT_CHALLENGE_NONCE",
        "FEISHU_GROUP_CHALLENGE_NONCE",
        "FEISHU_GROUP_CHAT_ID",
        "FEISHU_INTERNAL_PERMISSION_SCOPE_ID",
        "FEISHU_INTERNAL_TENANT_ID",
        "FEISHU_INTERNAL_USER_ID",
        "FEISHU_LIVE_MODE",
        "FEISHU_LIVE_PROFILE",
        "FEISHU_LIVE_VERIFY_ENABLED",
        "FEISHU_ONBOARDING_ENABLED",
        "FEISHU_OUTBOUND_ENABLED",
        "FEISHU_POLL_INTERVAL_SECONDS",
        "FEISHU_PROVISION_FETCH_BOT_INFO",
        "FEISHU_TENANT_S1_PUBLIC_ENABLED",
        "FEISHU_TENANT_KEY",
        "FEISHU_USER_OPEN_ID",
        "FEISHU_WORKER_ENABLED",
        "FEISHU_WORKER_ID",
        "FEISHU_WS_CONNECTION_COUNT",
    }
)
_ASSIGNMENT = re.compile(r"^(?P<key>[A-Z][A-Z0-9_]*)=(?P<value>[^\r\n]*)$")
_INTERPOLATION = re.compile(r"\$\{|\$\(|\$[A-Za-z_]|%[A-Za-z_][A-Za-z0-9_]*%")
_FORBIDDEN_PUBLIC_MARKERS = (
    "app_secret",
    "postgresql",
    "tenant_key",
    "open_id",
    "chat_id",
    "message_id",
    "cli_",
    "ou_",
    "oc_",
    "http://",
    "https://",
)


class FeishuOnboardingLocalError(RuntimeError):
    """Fixed-code local persistence failure without paths or content."""


class AclPrincipal(StrEnum):
    CURRENT_USER = "current_user"
    SYSTEM = "system"
    ADMINISTRATORS = "administrators"
    EVERYONE = "everyone"
    USERS = "users"
    AUTHENTICATED_USERS = "authenticated_users"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class AclEntry:
    principal: AclPrincipal
    allow: bool
    can_read: bool
    can_write: bool
    full_control: bool = True
    inherited: bool = False
    access_mask: int = 0
    ace_flags: int = 0


@dataclass(frozen=True, slots=True)
class AclSnapshot:
    owner_is_current_user: bool
    entries: tuple[AclEntry, ...]
    dacl_protected: bool = True
    required_principals: frozenset[AclPrincipal] = frozenset(
        {AclPrincipal.CURRENT_USER}
    )


class AclAdapter(Protocol):
    def secure_create_directory(self, path: Path) -> None: ...

    def secure_create_exclusive(self, path: Path, payload: bytes) -> None: ...

    def secure_acquire_lock(self, path: Path, payload: bytes) -> LockLease: ...

    def reclaim_stale_lock(self, path: Path) -> bool: ...

    def harden_existing(self, path: Path) -> None: ...

    def inspect(self, path: Path) -> AclSnapshot: ...


class LockLease(Protocol):
    def release(self) -> None: ...


class _PosixLockLease:
    def __init__(self, path: Path, descriptor: int) -> None:
        self._path = path
        self._descriptor = descriptor

    def release(self) -> None:
        descriptor, self._descriptor = self._descriptor, -1
        if descriptor < 0:
            return
        self._path.unlink(missing_ok=True)
        os.close(descriptor)


class IgnoreChecker(Protocol):
    def is_ignored(self, path: Path) -> bool: ...


class PlatformAclAdapter:
    """Final-DACL Windows and mode-at-create POSIX filesystem adapter."""

    _FILE_ALL_ACCESS = 0x001F01FF
    _GENERIC_ALL = 0x10000000
    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _FILE_GENERIC_READ = 0x00120089
    _FILE_GENERIC_WRITE = 0x00120116

    def __init__(self, *, windows_adapter: Any | None = None) -> None:
        self._windows_adapter = windows_adapter

    def secure_create_directory(self, path: Path) -> None:
        if os.name == "nt":
            try:
                self._windows().secure_create_directory(path)
            except FileExistsError:
                raise
            except Exception as error:
                raise _local_acl_error(error) from None
            return
        os.mkdir(path, mode=0o700)

    def secure_create_exclusive(self, path: Path, payload: bytes) -> None:
        if os.name == "nt":
            try:
                self._windows().secure_create_exclusive(path, payload)
            except FileExistsError:
                raise
            except Exception as error:
                raise _local_acl_error(error) from None
            return
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            with suppress(OSError):
                os.close(descriptor)
            with suppress(OSError):
                path.unlink(missing_ok=True)
            raise

    def harden_existing(self, path: Path) -> None:
        if os.name == "nt":
            try:
                self._windows().harden_existing(path)
            except Exception as error:
                raise _local_acl_error(error) from None
            return
        try:
            os.chmod(path, 0o700 if path.is_dir() else 0o600)
        except OSError:
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_UNAVAILABLE") from None

    def secure_acquire_lock(self, path: Path, payload: bytes) -> LockLease:
        if os.name == "nt":
            try:
                return cast(
                    LockLease,
                    self._windows().secure_acquire_lock(path, payload),
                )
            except FileExistsError:
                raise
            except Exception as error:
                raise _local_acl_error(error) from None
        fcntl: Any = importlib.import_module("fcntl")

        flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags, 0o600)
        owned_info = os.fstat(descriptor)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            descriptor_info = os.fstat(descriptor)
            path_info = path.lstat()
            if (
                descriptor_info.st_dev != path_info.st_dev
                or descriptor_info.st_ino != path_info.st_ino
                or path_info.st_nlink != 1
            ):
                raise FileExistsError(path.name)
            view = memoryview(payload)
            while view:
                written = os.write(descriptor, view)
                if written <= 0:
                    raise OSError("lock payload write failed")
                view = view[written:]
            os.fsync(descriptor)
            return _PosixLockLease(path, descriptor)
        except FileExistsError:
            with suppress(OSError):
                os.close(descriptor)
            raise
        except Exception:
            with suppress(OSError):
                os.close(descriptor)
            _unlink_if_same_file(path, owned_info)
            raise

    def reclaim_stale_lock(self, path: Path) -> bool:
        if os.name == "nt":
            try:
                return bool(self._windows().reclaim_stale_lock(path))
            except Exception:
                return False
        fcntl: Any = importlib.import_module("fcntl")

        flags = os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            descriptor = os.open(path, flags)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            descriptor_info = os.fstat(descriptor)
            path_info = path.lstat()
            if (
                descriptor_info.st_dev != path_info.st_dev
                or descriptor_info.st_ino != path_info.st_ino
                or path_info.st_nlink != 1
            ):
                return False
            path.unlink()
            return True
        except OSError:
            return False
        finally:
            with suppress(OSError):
                os.close(descriptor)

    def inspect(self, path: Path) -> AclSnapshot:
        if os.name == "nt":
            try:
                inspection = self._windows().inspect(path)
            except Exception as error:
                raise _local_acl_error(error) from None
            known = {
                inspection.current_user_sid: AclPrincipal.CURRENT_USER,
                "S-1-5-18": AclPrincipal.SYSTEM,
                "S-1-5-32-544": AclPrincipal.ADMINISTRATORS,
                "S-1-1-0": AclPrincipal.EVERYONE,
                "S-1-5-32-545": AclPrincipal.USERS,
                "S-1-5-11": AclPrincipal.AUTHENTICATED_USERS,
            }
            entries = tuple(
                AclEntry(
                    principal=known.get(entry.sid, AclPrincipal.OTHER),
                    allow=entry.allow,
                    can_read=bool(
                        entry.access_mask
                        & (self._GENERIC_READ | self._FILE_GENERIC_READ)
                    ),
                    can_write=bool(
                        entry.access_mask
                        & (self._GENERIC_WRITE | self._FILE_GENERIC_WRITE)
                    ),
                    full_control=bool(
                        entry.access_mask & self._GENERIC_ALL
                        or (entry.access_mask & self._FILE_ALL_ACCESS)
                        == self._FILE_ALL_ACCESS
                    ),
                    inherited=bool(entry.ace_flags & 0x10),
                    access_mask=entry.access_mask,
                    ace_flags=entry.ace_flags,
                )
                for entry in inspection.entries
            )
            return AclSnapshot(
                owner_is_current_user=(
                    inspection.owner_sid == inspection.current_user_sid
                ),
                entries=entries,
                dacl_protected=inspection.dacl_protected,
                required_principals=frozenset(
                    {
                        AclPrincipal.CURRENT_USER,
                        AclPrincipal.SYSTEM,
                        AclPrincipal.ADMINISTRATORS,
                    }
                ),
            )
        if not hasattr(os, "getuid"):
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_UNAVAILABLE")
        try:
            info = path.stat()
            mode = stat.S_IMODE(info.st_mode)
            private_mask = 0o077
            return AclSnapshot(
                owner_is_current_user=info.st_uid == os.getuid(),
                entries=(
                    AclEntry(
                        principal=AclPrincipal.CURRENT_USER,
                        allow=True,
                        can_read=bool(mode & stat.S_IRUSR),
                        can_write=bool(mode & stat.S_IWUSR),
                    ),
                    *(
                        (
                            AclEntry(
                                principal=AclPrincipal.OTHER,
                                allow=True,
                                can_read=bool(mode & private_mask),
                                can_write=bool(mode & private_mask),
                                full_control=False,
                                access_mask=mode & private_mask,
                            ),
                        )
                        if mode & private_mask
                        else ()
                    ),
                ),
            )
        except OSError:
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_UNAVAILABLE") from None

    def _windows(self) -> Any:
        if self._windows_adapter is not None:
            return self._windows_adapter
        try:
            from apps.feishu_worker.windows_acl import WindowsPrivateAcl

            self._windows_adapter = WindowsPrivateAcl()
            return self._windows_adapter
        except Exception as error:
            if isinstance(error, FeishuOnboardingLocalError):
                raise
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_UNAVAILABLE") from None


class GitIgnoreChecker:
    """Checks one fixed workspace path without opening its contents."""

    def __init__(self, workspace_root: Path = ROOT) -> None:
        self._workspace_root = workspace_root

    def is_ignored(self, path: Path) -> bool:
        try:
            relative = path.absolute().relative_to(self._workspace_root.absolute())
            completed = subprocess.run(
                ["git", "check-ignore", "--quiet", "--", relative.as_posix()],
                cwd=self._workspace_root,
                capture_output=True,
                text=False,
                timeout=5,
                check=False,
            )
            return completed.returncode == 0 and not completed.stdout and not completed.stderr
        except (OSError, subprocess.SubprocessError, ValueError):
            return False


def _local_acl_error(error: Exception) -> FeishuOnboardingLocalError:
    code = str(error)
    if not re.fullmatch(r"FEISHU_[A-Z0-9_]+", code):
        code = "FEISHU_LOCAL_ACL_UNAVAILABLE"
    return FeishuOnboardingLocalError(code)


@dataclass(frozen=True, slots=True)
class OnboardingLocalPaths:
    workspace_root: Path
    private_directory: Path
    profile: Path

    @classmethod
    def production(cls) -> OnboardingLocalPaths:
        return cls(
            workspace_root=ROOT,
            private_directory=ROOT / PRIVATE_DIRECTORY_NAME,
            profile=ROOT / PROFILE_NAME,
        )

    @classmethod
    def for_test(cls, workspace_root: Path) -> OnboardingLocalPaths:
        """Explicit test seam; production callers cannot supply a path."""

        return cls(
            workspace_root=workspace_root,
            private_directory=workspace_root / PRIVATE_DIRECTORY_NAME,
            profile=workspace_root / PROFILE_NAME,
        )

    @property
    def session(self) -> Path:
        return self.private_directory / SESSION_FILENAME

    @property
    def challenge(self) -> Path:
        return self.private_directory / CHALLENGE_FILENAME

    @property
    def evidence(self) -> Path:
        return self.private_directory / EVIDENCE_FILENAME

    @property
    def onboarding_lock(self) -> Path:
        return self.private_directory / ONBOARDING_LOCK_FILENAME

    @property
    def onboarding_recovery(self) -> Path:
        return self.private_directory / ONBOARDING_RECOVERY_FILENAME

    @property
    def session_temporary(self) -> Path:
        return self.private_directory / SESSION_TEMP_FILENAME

    @property
    def challenge_temporary(self) -> Path:
        return self.private_directory / CHALLENGE_TEMP_FILENAME

    @property
    def evidence_temporary(self) -> Path:
        return self.private_directory / EVIDENCE_TEMP_FILENAME

    @property
    def profile_lock(self) -> Path:
        return self.private_directory / PROFILE_LOCK_FILENAME

    @property
    def profile_recovery(self) -> Path:
        return self.private_directory / PROFILE_RECOVERY_FILENAME

    @property
    def profile_temporary(self) -> Path:
        return self.private_directory / PROFILE_TEMP_FILENAME

    @property
    def live_session(self) -> Path:
        return self.private_directory / LIVE_SESSION_FILENAME

    @property
    def live_challenge(self) -> Path:
        return self.private_directory / LIVE_CHALLENGE_FILENAME

    @property
    def live_lock(self) -> Path:
        return self.private_directory / LIVE_LOCK_FILENAME

    @property
    def live_recovery(self) -> Path:
        return self.private_directory / LIVE_RECOVERY_FILENAME

    @property
    def live_session_temporary(self) -> Path:
        return self.private_directory / LIVE_SESSION_TEMP_FILENAME

    @property
    def live_challenge_temporary(self) -> Path:
        return self.private_directory / LIVE_CHALLENGE_TEMP_FILENAME


class FeishuProfileRecoveryStatus(StrEnum):
    NO_RECOVERY = "FEISHU_PROFILE_NO_RECOVERY"
    COMPLETED = "FEISHU_PROFILE_RECOVERY_COMPLETED"
    DISCARDED = "FEISHU_PROFILE_RECOVERY_DISCARDED"


class FeishuOnboardingRecoveryStatus(StrEnum):
    NO_RECOVERY = "FEISHU_ONBOARDING_NO_RECOVERY"
    RECOVERED = "FEISHU_ONBOARDING_RECOVERED"


@dataclass(frozen=True, slots=True)
class _ParsedProfileLine:
    raw: str
    key: str | None
    value: str | None
    newline: str


@dataclass(frozen=True, slots=True, repr=False)
class OnboardingProfileSnapshot:
    """Selected local profile facts whose repr never exposes their values."""

    sha256: str
    values: tuple[tuple[str, str], ...]

    def __repr__(self) -> str:
        return "OnboardingProfileSnapshot(sha256='[REDACTED]', values='[REDACTED]')"

    def get(self, key: str) -> str | None:
        return dict(self.values).get(key)

    def matches(self, expected: Mapping[str, str]) -> bool:
        actual = dict(self.values)
        return all(actual.get(key) == value for key, value in expected.items())


class OnboardingFileSecurity:
    def __init__(self, paths: OnboardingLocalPaths, acl: AclAdapter) -> None:
        self._paths = paths
        self._acl = acl

    def ensure_private_directory(self) -> None:
        self._assert_within_workspace(self._paths.private_directory)
        self._assert_safe_existing_components(self._paths.private_directory.parent)
        try:
            self._acl.secure_create_directory(self._paths.private_directory)
        except FileExistsError:
            pass
        except (FeishuOnboardingLocalError, OSError):
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_DIRECTORY_UNSAFE") from None
        self.assert_safe_directory(self._paths.private_directory)
        self.assert_private_acl(self._paths.private_directory)

    def harden_existing_profile(self) -> None:
        """Set the fixed profile DACL without opening or reading its content."""

        path = self._paths.profile
        self.assert_safe_file(path)
        before = self._acl.inspect(path)
        if not before.owner_is_current_user:
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_UNSAFE")
        try:
            self._acl.harden_existing(path)
        except (FeishuOnboardingLocalError, OSError):
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_HARDEN_FAILED") from None
        self.assert_safe_file(path)
        self.assert_private_acl(path)

    def assert_safe_directory(self, path: Path) -> None:
        self._assert_within_workspace(path)
        self._assert_safe_existing_components(path)
        try:
            info = path.lstat()
        except OSError:
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_DIRECTORY_UNSAFE") from None
        if (
            not stat.S_ISDIR(info.st_mode)
            or _is_reparse_point(info)
            or (os.name == "nt" and getattr(info, "st_nlink", 1) != 1)
        ):
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_DIRECTORY_UNSAFE")

    def assert_safe_file(self, path: Path, *, allow_missing: bool = False) -> None:
        self._assert_within_workspace(path)
        self._assert_safe_existing_components(path.parent)
        if path.is_symlink():
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_FILE_UNSAFE")
        if not path.exists():
            if allow_missing:
                return
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_FILE_UNSAFE")
        try:
            info = path.lstat()
        except OSError:
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_FILE_UNSAFE") from None
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse_point(info)
            or getattr(info, "st_nlink", 1) != 1
        ):
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_FILE_UNSAFE")

    def assert_private_acl(self, path: Path) -> None:
        snapshot = self._acl.inspect(path)
        if not snapshot.owner_is_current_user or not snapshot.dacl_protected:
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_UNSAFE")
        allowed = {
            AclPrincipal.CURRENT_USER,
            AclPrincipal.SYSTEM,
            AclPrincipal.ADMINISTRATORS,
        }
        granted: set[AclPrincipal] = set()
        for entry in snapshot.entries:
            if entry.inherited or entry.ace_flags != 0 or not entry.allow:
                raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_UNSAFE")
            if not entry.full_control or entry.principal not in allowed:
                raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_UNSAFE")
            granted.add(entry.principal)
        if not snapshot.required_principals.issubset(granted):
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_ACL_UNSAFE")

    def _assert_within_workspace(self, path: Path) -> None:
        try:
            path.absolute().relative_to(self._paths.workspace_root.absolute())
        except ValueError:
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_PATH_UNSAFE") from None

    def _assert_safe_existing_components(self, path: Path) -> None:
        root = self._paths.workspace_root.absolute()
        current = path.absolute()
        try:
            current.relative_to(root)
        except ValueError:
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_PATH_UNSAFE") from None
        try:
            root_info = root.lstat()
        except OSError:
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_PATH_UNSAFE") from None
        if stat.S_ISLNK(root_info.st_mode) or _is_reparse_point(root_info):
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_PATH_UNSAFE")
        while current != root:
            if current.exists():
                try:
                    info = current.lstat()
                except OSError:
                    raise FeishuOnboardingLocalError("FEISHU_LOCAL_PATH_UNSAFE") from None
                if stat.S_ISLNK(info.st_mode) or _is_reparse_point(info):
                    raise FeishuOnboardingLocalError("FEISHU_LOCAL_PATH_UNSAFE")
            current = current.parent


class OnboardingPrivateStore:
    def __init__(
        self,
        *,
        paths: OnboardingLocalPaths | None = None,
        acl: AclAdapter | None = None,
        ignore_checker: IgnoreChecker | None = None,
        replace: Callable[[Path, Path], None] = os.replace,
        now_factory: Callable[[], datetime] | None = None,
    ) -> None:
        self._paths = paths or OnboardingLocalPaths.production()
        self._acl = acl or PlatformAclAdapter()
        self._ignore = ignore_checker or GitIgnoreChecker(self._paths.workspace_root)
        self._security = OnboardingFileSecurity(self._paths, self._acl)
        self._replace = replace
        self._now_factory = now_factory or (lambda: datetime.now(UTC))

    def write_prepared(
        self,
        session: FeishuOnboardingSession,
        evidence: FeishuOnboardingEvidence,
    ) -> None:
        self._prepare_directory()
        _validate_prepared_bundle(session, evidence)
        session_payload = session.model_dump_json(indent=2).encode("utf-8") + b"\n"
        challenge_payload = _render_challenge_display(session)
        evidence_payload = evidence.model_dump_json(indent=2).encode("utf-8") + b"\n"
        if len(session_payload) > MAX_SESSION_BYTES:
            raise FeishuOnboardingLocalError("FEISHU_SESSION_CONTENT_UNSAFE")
        if len(challenge_payload) > MAX_CHALLENGE_BYTES:
            raise FeishuOnboardingLocalError("FEISHU_CHALLENGE_CONTENT_UNSAFE")
        _assert_public_evidence(evidence_payload)
        staged = (
            (
                self._paths.challenge,
                self._paths.challenge_temporary,
                challenge_payload,
            ),
            (
                self._paths.evidence,
                self._paths.evidence_temporary,
                evidence_payload,
            ),
            (
                self._paths.session,
                self._paths.session_temporary,
                session_payload,
            ),
        )
        with self._onboarding_lock():
            self._assert_fresh_prepare(staged)
            replacements = 0
            try:
                for destination, temporary, payload in staged:
                    self._stage_file(destination, temporary, payload)
                self._secure_create(
                    self._paths.onboarding_recovery,
                    _render_onboarding_recovery_marker(),
                )
                # Session is the commit marker and is therefore replaced last.
                for destination, temporary, _ in staged:
                    if destination.exists():
                        raise FeishuOnboardingLocalError(
                            "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
                        )
                    self._replace(temporary, destination)
                    replacements += 1
                    self._security.assert_safe_file(destination)
                    self._security.assert_private_acl(destination)
                self._paths.onboarding_recovery.unlink()
            except (FeishuOnboardingLocalError, OSError) as error:
                _cleanup_paths(temporary for _, temporary, _ in staged)
                if replacements:
                    # Never leave a trusted commit marker for a mixed generation.
                    with suppress(OSError):
                        self._paths.session.unlink(missing_ok=True)
                else:
                    with suppress(OSError):
                        self._paths.onboarding_recovery.unlink(missing_ok=True)
                if isinstance(error, FeishuOnboardingLocalError):
                    raise
                raise FeishuOnboardingLocalError("FEISHU_LOCAL_WRITE_FAILED") from None

    def read_prepared(
        self,
    ) -> tuple[FeishuOnboardingSession, FeishuOnboardingEvidence]:
        """Read only a complete, internally consistent prepared generation."""

        self._prepare_directory()
        with self._onboarding_lock():
            session, evidence = self._read_generation_locked()
            _validate_prepared_bundle(session, evidence)
            return session, evidence

    def read_current(
        self,
    ) -> tuple[FeishuOnboardingSession, FeishuOnboardingEvidence]:
        """Read one complete committed generation of any onboarding state."""

        self._prepare_directory()
        with self._onboarding_lock():
            return self._read_generation_locked()

    def read_status(
        self,
    ) -> tuple[FeishuOnboardingSession, FeishuOnboardingEvidence]:
        """Read status while atomically materializing trusted-clock expiry."""

        return self.expire_if_due(now=self._now_factory())

    def capture_observation(
        self,
        observation: FeishuDiscoveryObservation,
        *,
        now: datetime,
    ) -> FeishuOnboardingTransition:
        """Apply and commit one normalized SDK observation under the session lock."""

        self._prepare_directory()
        with self._onboarding_lock():
            session, _ = self._read_generation_locked()
            transition = capture_onboarding_observation(session, observation, now=now)
            if transition.status_code is FeishuOnboardingStatusCode.STATE_INVALID:
                return transition
            evidence = onboarding_evidence(
                transition,
                mode=FeishuOnboardingMode.DISCOVERY_CAPTURE,
            )
            self._replace_generation_locked(transition.session, evidence)
            return transition

    def capture_candidate(
        self,
        candidate: FeishuDiscoveryCandidate,
        *,
        now: datetime,
    ) -> FeishuOnboardingTransition:
        """Evaluate and commit one matched SDK candidate under the session lock."""

        self._prepare_directory()
        with self._onboarding_lock():
            session, _ = self._read_generation_locked()
            transition = capture_onboarding_candidate(session, candidate, now=now)
            if transition.status_code is FeishuOnboardingStatusCode.STATE_INVALID:
                return transition
            evidence = onboarding_evidence(
                transition,
                mode=FeishuOnboardingMode.DISCOVERY_CAPTURE,
            )
            self._replace_generation_locked(transition.session, evidence)
            return transition

    def finalize_captured(
        self,
        *,
        profile_commit: Callable[[FeishuOnboardingSession], str],
        now: datetime,
        allow_expired_replay: bool = False,
    ) -> FeishuOnboardingTransition:
        """Commit the profile first and the same captured generation last."""

        self._prepare_directory()
        with self._onboarding_lock():
            try:
                session, _ = self._read_generation_locked()
            except FeishuOnboardingLocalError as error:
                if str(error) != "FEISHU_ONBOARDING_RECOVERY_REQUIRED":
                    raise
                return self._resume_finalize_locked(
                    profile_commit=profile_commit,
                )
            if session.state not in {
                FeishuOnboardingState.CAPTURED,
                FeishuOnboardingState.FINALIZED,
            }:
                raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_STATE_INVALID")
            expired_replay = (
                session.state is FeishuOnboardingState.CAPTURED
                and now >= session.expires_at
            )
            if expired_replay and not allow_expired_replay:
                expired = finalize_onboarding_session(
                    session,
                    profile_sha256="0" * 64,
                    now=now,
                )
                evidence = onboarding_evidence(
                    expired,
                    mode=FeishuOnboardingMode.ONBOARDING_FINALIZE,
                )
                self._replace_generation_locked(expired.session, evidence)
                return expired
            profile_sha256 = profile_commit(session)
            transition_now = (
                session.expires_at - timedelta(microseconds=1)
                if expired_replay
                else now
            )
            transition = finalize_onboarding_session(
                session,
                profile_sha256=profile_sha256,
                now=transition_now,
            )
            if transition.status_code is FeishuOnboardingStatusCode.STATE_INVALID:
                raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_STATE_INVALID")
            if transition.status_code is FeishuOnboardingStatusCode.FINALIZE_REPLAYED:
                return transition
            evidence = onboarding_evidence(
                transition,
                mode=FeishuOnboardingMode.ONBOARDING_FINALIZE,
            )
            self._replace_generation_locked(
                transition.session,
                evidence,
                preserve_commit_marker=True,
            )
            return transition

    def assert_finalize_import_ready(
        self,
        *,
        expected_app_id: str,
        now: datetime,
        profile_snapshot: Callable[[], OnboardingProfileSnapshot] | None = None,
    ) -> str:
        """Prove TASK-003 is needed, or prove a DB-free finalized replay."""

        self._prepare_directory()
        with self._onboarding_lock():
            recovery_proposed: FeishuOnboardingSession | None = None
            verified_profile: OnboardingProfileSnapshot | None = None
            try:
                session, _ = self._read_generation_locked()
            except FeishuOnboardingLocalError as error:
                if str(error) != "FEISHU_ONBOARDING_RECOVERY_REQUIRED":
                    raise
                session, recovery_proposed, _ = self._load_finalize_resume_locked()
            if (
                session.state
                not in {
                    FeishuOnboardingState.CAPTURED,
                    FeishuOnboardingState.FINALIZED,
                }
                or session.expected_app_id != expected_app_id
            ):
                raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_STATE_INVALID")
            if recovery_proposed is not None:
                verified_profile = self._finalize_profile_proof(profile_snapshot)
                if (
                    verified_profile.sha256 != recovery_proposed.profile_sha256
                    or verified_profile.values
                    != (("FEISHU_LIVE_MODE", "provision"),)
                ):
                    raise FeishuOnboardingLocalError(
                        "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
                    ) from None
            elif session.state is FeishuOnboardingState.CAPTURED:
                if now >= session.expires_at:
                    raise FeishuOnboardingLocalError(
                        "FEISHU_ONBOARDING_STATE_INVALID"
                    )
                return "FEISHU_ONBOARDING_FINALIZE_IMPORT_READY"

            if session.state is FeishuOnboardingState.FINALIZED:
                if verified_profile is None:
                    verified_profile = self._finalize_profile_proof(profile_snapshot)
                if (
                    session.profile_sha256 is None
                    or verified_profile.sha256 != session.profile_sha256
                    or verified_profile.values
                    != (("FEISHU_LIVE_MODE", "provision"),)
                ):
                    raise FeishuOnboardingLocalError(
                        "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
                    )
                return "FEISHU_ONBOARDING_FINALIZE_REPLAY_READY"
            return "FEISHU_ONBOARDING_FINALIZE_IMPORT_READY"

    def assert_db_ssl_reconcile_import_ready(
        self,
        *,
        expected_app_id: str,
        profile_snapshot: Callable[[str], OnboardingProfileSnapshot],
    ) -> str:
        """Prove one FINALIZED generation needs the fixed TASK-003 allowlist."""

        self._prepare_directory()
        with self._onboarding_lock():
            proposed: FeishuOnboardingSession | None = None
            try:
                committed, _ = self._read_generation_locked()
            except FeishuOnboardingLocalError as error:
                if str(error) != "FEISHU_ONBOARDING_RECOVERY_REQUIRED":
                    raise
                committed, proposed, _ = self._load_finalize_resume_locked()
            if (
                committed.state is not FeishuOnboardingState.FINALIZED
                or committed.expected_app_id != expected_app_id
            ):
                raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_STATE_INVALID")
            expected = proposed or committed
            if (
                expected.state is not FeishuOnboardingState.FINALIZED
                or expected.profile_sha256 is None
            ):
                raise FeishuOnboardingLocalError(
                    "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
                )
            try:
                profile_snapshot(expected.profile_sha256)
            except FeishuOnboardingLocalError:
                raise
            except Exception:
                raise FeishuOnboardingLocalError(
                    "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
                ) from None
            return "FEISHU_ONBOARDING_DB_SSL_RECONCILE_IMPORT_READY"

    def reconcile_finalized_profile(
        self,
        *,
        profile_commit: Callable[[FeishuOnboardingSession], str],
    ) -> bool:
        """Bind one profile-only reconcile to the same FINALIZED generation."""

        self._prepare_directory()
        with self._onboarding_lock():
            try:
                session, _ = self._read_generation_locked()
            except FeishuOnboardingLocalError as error:
                if str(error) != "FEISHU_ONBOARDING_RECOVERY_REQUIRED":
                    raise
                committed, _, _ = self._load_finalize_resume_locked()
                if committed.state is not FeishuOnboardingState.FINALIZED:
                    raise FeishuOnboardingLocalError(
                        "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
                    ) from None
                transition = self._resume_finalize_locked(
                    profile_commit=profile_commit,
                )
                return transition.status_code is FeishuOnboardingStatusCode.FINALIZED
            if (
                session.state is not FeishuOnboardingState.FINALIZED
                or session.profile_sha256 is None
            ):
                raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_STATE_INVALID")
            profile_sha256 = profile_commit(session)
            if profile_sha256 == session.profile_sha256:
                return False
            try:
                proposed = FeishuOnboardingSession.model_validate(
                    {
                        **session.model_dump(mode="python"),
                        "profile_sha256": profile_sha256,
                    }
                )
            except ValueError:
                raise FeishuOnboardingLocalError(
                    "FEISHU_ONBOARDING_STATE_INVALID"
                ) from None
            evidence = onboarding_evidence(
                FeishuOnboardingTransition(
                    session=proposed,
                    status_code=FeishuOnboardingStatusCode.FINALIZED,
                ),
                mode=FeishuOnboardingMode.ONBOARDING_FINALIZE,
            )
            self._replace_generation_locked(
                proposed,
                evidence,
                preserve_commit_marker=True,
            )
            return True

    @staticmethod
    def _finalize_profile_proof(
        profile_snapshot: Callable[[], OnboardingProfileSnapshot] | None,
    ) -> OnboardingProfileSnapshot:
        if profile_snapshot is None:
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_STATE_INVALID")
        try:
            return profile_snapshot()
        except FeishuOnboardingLocalError:
            raise
        except Exception:
            raise FeishuOnboardingLocalError(
                "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
            ) from None

    def _resume_finalize_locked(
        self,
        *,
        profile_commit: Callable[[FeishuOnboardingSession], str],
    ) -> FeishuOnboardingTransition:
        """Resume only a provable profile-first, session-last finalize attempt."""

        committed, proposed, expected_evidence = self._load_finalize_resume_locked()
        profile_sha256 = profile_commit(committed)
        if profile_sha256 != proposed.profile_sha256:
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_RECOVERY_REQUIRED")
        transition = FeishuOnboardingTransition(
            session=proposed,
            status_code=(
                FeishuOnboardingStatusCode.FINALIZE_REPLAYED
                if committed == proposed
                else FeishuOnboardingStatusCode.FINALIZED
            ),
        )
        evidence_payload = expected_evidence.model_dump_json(indent=2).encode("utf-8") + b"\n"
        session_payload = proposed.model_dump_json(indent=2).encode("utf-8") + b"\n"
        try:
            if self._read_evidence_file(self._paths.evidence) != expected_evidence:
                if self._paths.evidence_temporary.exists():
                    self._replace(
                        self._paths.evidence_temporary,
                        self._paths.evidence,
                    )
                else:
                    self._stage_file(
                        self._paths.evidence,
                        self._paths.evidence_temporary,
                        evidence_payload,
                        allow_destination=True,
                    )
                    self._replace(
                        self._paths.evidence_temporary,
                        self._paths.evidence,
                    )
                self._security.assert_safe_file(self._paths.evidence)
                self._security.assert_private_acl(self._paths.evidence)
            elif self._paths.evidence_temporary.exists():
                self._paths.evidence_temporary.unlink()
            if committed != proposed:
                if not self._paths.session_temporary.exists():
                    self._stage_file(
                        self._paths.session,
                        self._paths.session_temporary,
                        session_payload,
                        allow_destination=True,
                    )
                self._replace(
                    self._paths.session_temporary,
                    self._paths.session,
                )
                self._security.assert_safe_file(self._paths.session)
                self._security.assert_private_acl(self._paths.session)
            elif self._paths.session_temporary.exists():
                self._paths.session_temporary.unlink()
            committed_final = FeishuOnboardingSession.model_validate_json(
                _read_bounded(
                    self._paths.session,
                    MAX_SESSION_BYTES,
                    "FEISHU_SESSION_CONTENT_UNSAFE",
                )
            )
            if (
                committed_final != proposed
                or self._read_evidence_file(self._paths.evidence)
                != expected_evidence
            ):
                raise FeishuOnboardingLocalError(
                    "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
                )
            self._paths.onboarding_recovery.unlink()
        except FeishuOnboardingLocalError:
            raise
        except (OSError, ValueError, UnicodeDecodeError):
            raise FeishuOnboardingLocalError(
                "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
            ) from None
        return transition

    def _load_finalize_resume_locked(
        self,
    ) -> tuple[
        FeishuOnboardingSession,
        FeishuOnboardingSession,
        FeishuOnboardingEvidence,
    ]:
        required = (
            self._paths.session,
            self._paths.challenge,
            self._paths.evidence,
            self._paths.onboarding_recovery,
        )
        if not all(path.exists() for path in required):
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_RECOVERY_REQUIRED")
        if self._paths.challenge_temporary.exists():
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_RECOVERY_REQUIRED")
        for path in (
            *required,
            self._paths.evidence_temporary,
            self._paths.session_temporary,
        ):
            if path.exists():
                self._security.assert_safe_file(path)
                self._security.assert_private_acl(path)
        try:
            if _read_bounded(
                self._paths.onboarding_recovery,
                MAX_EVIDENCE_BYTES,
                "FEISHU_ONBOARDING_RECOVERY_REQUIRED",
            ) != _render_onboarding_recovery_marker():
                raise ValueError
            committed = FeishuOnboardingSession.model_validate_json(
                _read_bounded(
                    self._paths.session,
                    MAX_SESSION_BYTES,
                    "FEISHU_SESSION_CONTENT_UNSAFE",
                )
            )
            challenge = _read_bounded(
                self._paths.challenge,
                MAX_CHALLENGE_BYTES,
                "FEISHU_CHALLENGE_CONTENT_UNSAFE",
            )
            if challenge != _render_challenge_display(committed):
                raise ValueError
            official_evidence = self._read_evidence_file(self._paths.evidence)
            staged_evidence = (
                self._read_evidence_file(self._paths.evidence_temporary)
                if self._paths.evidence_temporary.exists()
                else None
            )
            proposed = (
                FeishuOnboardingSession.model_validate_json(
                    _read_bounded(
                        self._paths.session_temporary,
                        MAX_SESSION_BYTES,
                        "FEISHU_SESSION_CONTENT_UNSAFE",
                    )
                )
                if self._paths.session_temporary.exists()
                else None
            )
            final_evidence = next(
                (
                    evidence
                    for evidence in (staged_evidence, official_evidence)
                    if evidence is not None
                    and evidence.mode is FeishuOnboardingMode.ONBOARDING_FINALIZE
                    and evidence.status_code is FeishuOnboardingStatusCode.FINALIZED
                ),
                None,
            )
            if proposed is None:
                if final_evidence is not None:
                    proposed = committed.model_copy(
                        update={
                            "state": FeishuOnboardingState.FINALIZED,
                            "profile_sha256": final_evidence.hashes.profile_sha256,
                        }
                    )
                elif committed.state is FeishuOnboardingState.FINALIZED:
                    proposed = committed
                else:
                    raise ValueError
            if (
                committed.state
                not in {
                    FeishuOnboardingState.CAPTURED,
                    FeishuOnboardingState.FINALIZED,
                }
                or proposed.state is not FeishuOnboardingState.FINALIZED
                or proposed.profile_sha256 is None
            ):
                raise ValueError
            captured_base = proposed.model_copy(
                update={
                    "state": FeishuOnboardingState.CAPTURED,
                    "profile_sha256": None,
                }
            )
            reconciled_base = proposed.model_copy(
                update={"profile_sha256": committed.profile_sha256}
            )
            if committed not in (captured_base, proposed, reconciled_base):
                raise ValueError
            expected_final = onboarding_evidence(
                FeishuOnboardingTransition(
                    session=proposed,
                    status_code=FeishuOnboardingStatusCode.FINALIZED,
                ),
                mode=FeishuOnboardingMode.ONBOARDING_FINALIZE,
            )
            expected_committed = onboarding_evidence(
                FeishuOnboardingTransition(
                    session=committed,
                    status_code=(
                        FeishuOnboardingStatusCode.FINALIZED
                        if committed.state is FeishuOnboardingState.FINALIZED
                        else FeishuOnboardingStatusCode.DISCOVERY_CAPTURED
                    ),
                ),
                mode=(
                    FeishuOnboardingMode.ONBOARDING_FINALIZE
                    if committed.state is FeishuOnboardingState.FINALIZED
                    else FeishuOnboardingMode.DISCOVERY_CAPTURE
                ),
            )
            if official_evidence not in (expected_committed, expected_final):
                raise ValueError
            if staged_evidence is not None and staged_evidence != expected_final:
                raise ValueError
            if final_evidence is None and proposed != committed:
                raise ValueError
        except (ValueError, UnicodeDecodeError):
            raise FeishuOnboardingLocalError(
                "FEISHU_ONBOARDING_RECOVERY_REQUIRED"
            ) from None
        return committed, proposed, expected_final

    def _read_evidence_file(self, path: Path) -> FeishuOnboardingEvidence:
        return FeishuOnboardingEvidence.model_validate_json(
            _read_bounded(
                path,
                MAX_EVIDENCE_BYTES,
                "FEISHU_EVIDENCE_CONTENT_UNSAFE",
            )
        )

    def reject_challenge(
        self,
        reason: FeishuOnboardingRejectionReason,
    ) -> FeishuOnboardingTransition:
        """Commit a matched but unauthorized/invalid challenge as conflict."""

        self._prepare_directory()
        with self._onboarding_lock():
            session, _ = self._read_generation_locked()
            transition = reject_onboarding_challenge(session, reason)
            if transition.status_code is FeishuOnboardingStatusCode.STATE_INVALID:
                return transition
            evidence = onboarding_evidence(
                transition,
                mode=FeishuOnboardingMode.DISCOVERY_CAPTURE,
            )
            self._replace_generation_locked(transition.session, evidence)
            return transition

    def expire_if_due(
        self,
        *,
        now: datetime,
        reclaim_stale_lock: bool = False,
    ) -> tuple[FeishuOnboardingSession, FeishuOnboardingEvidence]:
        """Commit an expired terminal generation when its trusted window elapsed."""

        self._prepare_directory()
        if reclaim_stale_lock:
            _reclaim_stale_lock(
                path=self._paths.onboarding_lock,
                security=self._security,
                acl=self._acl,
                locked_code="FEISHU_ONBOARDING_LOCKED",
            )
        with self._onboarding_lock():
            session, evidence = self._read_generation_locked()
            transition = expire_onboarding_session(session, now=now)
            if transition.status_code is not FeishuOnboardingStatusCode.DISCOVERY_EXPIRED:
                return session, evidence
            if session.state is not FeishuOnboardingState.EXPIRED:
                evidence = onboarding_evidence(
                    transition,
                    mode=FeishuOnboardingMode.DISCOVERY_CAPTURE,
                )
                self._replace_generation_locked(transition.session, evidence)
            return transition.session, evidence

    def recover(
        self,
        *,
        expired_captured_profile_updater: AtomicProfileUpdater | None = None,
    ) -> FeishuOnboardingRecoveryStatus:
        """Explicitly discard an incomplete generation; never guess a winner."""

        self._prepare_directory()
        _reclaim_stale_lock(
            path=self._paths.onboarding_lock,
            security=self._security,
            acl=self._acl,
            locked_code="FEISHU_ONBOARDING_LOCKED",
        )
        with self._onboarding_lock():
            official = (
                self._paths.session,
                self._paths.challenge,
                self._paths.evidence,
            )
            transient = (
                self._paths.onboarding_recovery,
                self._paths.session_temporary,
                self._paths.challenge_temporary,
                self._paths.evidence_temporary,
            )
            if self._paths.onboarding_recovery.exists():
                try:
                    self._load_finalize_resume_locked()
                except FeishuOnboardingLocalError:
                    pass
                else:
                    return FeishuOnboardingRecoveryStatus.NO_RECOVERY
            complete_generation = all(path.exists() for path in official) and not any(
                path.exists() for path in transient
            )
            if complete_generation:
                session, _ = self._read_generation_locked()
                if session.state is FeishuOnboardingState.FINALIZED:
                    return FeishuOnboardingRecoveryStatus.NO_RECOVERY
                if session.state is FeishuOnboardingState.CAPTURED:
                    if self._now_factory() < session.expires_at:
                        return FeishuOnboardingRecoveryStatus.NO_RECOVERY
                    if expired_captured_profile_updater is None:
                        return FeishuOnboardingRecoveryStatus.NO_RECOVERY
                    return expired_captured_profile_updater.guard_expired_captured_recovery(
                        lambda: self._discard_recovery_generation_locked(
                            (*official, *transient)
                        )
                    )
                recoverable_terminal = session.state in {
                    FeishuOnboardingState.CONFLICT,
                    FeishuOnboardingState.EXPIRED,
                }
                recoverable_expiry = (
                    session.state
                    in {
                        FeishuOnboardingState.PREPARED,
                        FeishuOnboardingState.CAPTURING,
                    }
                    and self._now_factory() >= session.expires_at
                )
                if not recoverable_terminal and not recoverable_expiry:
                    return FeishuOnboardingRecoveryStatus.NO_RECOVERY
            if not any(path.exists() for path in (*official, *transient)):
                return FeishuOnboardingRecoveryStatus.NO_RECOVERY
            return self._discard_recovery_generation_locked((*official, *transient))

    def _discard_recovery_generation_locked(
        self,
        paths: tuple[Path, ...],
    ) -> FeishuOnboardingRecoveryStatus:
        for path in paths:
            if path.exists():
                self._security.assert_safe_file(path)
                self._security.assert_private_acl(path)
        _cleanup_paths(paths)
        if any(path.exists() for path in paths):
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_RECOVERY_FAILED")
        return FeishuOnboardingRecoveryStatus.RECOVERED

    def _read_generation_locked(
        self,
    ) -> tuple[FeishuOnboardingSession, FeishuOnboardingEvidence]:
        transient = (
            self._paths.onboarding_recovery,
            self._paths.session_temporary,
            self._paths.challenge_temporary,
            self._paths.evidence_temporary,
        )
        if any(path.exists() for path in transient):
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_RECOVERY_REQUIRED")
        official = (self._paths.session, self._paths.challenge, self._paths.evidence)
        if not all(path.exists() for path in official):
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_STATE_INCOMPLETE")
        for path in official:
            self._security.assert_safe_file(path)
            self._security.assert_private_acl(path)
        try:
            session = FeishuOnboardingSession.model_validate_json(
                _read_bounded(
                    self._paths.session,
                    MAX_SESSION_BYTES,
                    "FEISHU_SESSION_CONTENT_UNSAFE",
                )
            )
            evidence = FeishuOnboardingEvidence.model_validate_json(
                _read_bounded(
                    self._paths.evidence,
                    MAX_EVIDENCE_BYTES,
                    "FEISHU_EVIDENCE_CONTENT_UNSAFE",
                )
            )
            challenge = _read_bounded(
                self._paths.challenge,
                MAX_CHALLENGE_BYTES,
                "FEISHU_CHALLENGE_CONTENT_UNSAFE",
            )
            expected = onboarding_evidence(
                FeishuOnboardingTransition(
                    session=session,
                    status_code=evidence.status_code,
                    rejection_reason=evidence.rejection_reason,
                ),
                mode=evidence.mode,
            )
        except (ValueError, UnicodeDecodeError):
            raise FeishuOnboardingLocalError(
                "FEISHU_ONBOARDING_STATE_INCONSISTENT"
            ) from None
        if evidence != expected:
            raise FeishuOnboardingLocalError("FEISHU_EVIDENCE_CONTENT_UNSAFE")
        if challenge != _render_challenge_display(session):
            raise FeishuOnboardingLocalError(
                "FEISHU_ONBOARDING_STATE_INCONSISTENT"
            )
        return session, evidence

    def _replace_generation_locked(
        self,
        session: FeishuOnboardingSession,
        evidence: FeishuOnboardingEvidence,
        *,
        preserve_commit_marker: bool = False,
    ) -> None:
        session_payload = session.model_dump_json(indent=2).encode("utf-8") + b"\n"
        evidence_payload = evidence.model_dump_json(indent=2).encode("utf-8") + b"\n"
        if len(session_payload) > MAX_SESSION_BYTES:
            raise FeishuOnboardingLocalError("FEISHU_SESSION_CONTENT_UNSAFE")
        _assert_public_evidence(evidence_payload)
        staged = (
            (self._paths.evidence, self._paths.evidence_temporary, evidence_payload),
            (self._paths.session, self._paths.session_temporary, session_payload),
        )
        if self._paths.onboarding_recovery.exists() or any(
            temporary.exists() for _, temporary, _ in staged
        ):
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_RECOVERY_REQUIRED")
        replacements = 0
        try:
            for destination, temporary, payload in staged:
                self._stage_file(
                    destination,
                    temporary,
                    payload,
                    allow_destination=True,
                )
            self._secure_create(
                self._paths.onboarding_recovery,
                _render_onboarding_recovery_marker(),
            )
            # Evidence first, private session commit marker last.
            for destination, temporary, _ in staged:
                self._replace(temporary, destination)
                replacements += 1
                self._security.assert_safe_file(destination)
                self._security.assert_private_acl(destination)
            self._paths.onboarding_recovery.unlink()
        except (FeishuOnboardingLocalError, OSError) as error:
            recovery_is_durable = self._paths.onboarding_recovery.exists()
            if not (preserve_commit_marker and recovery_is_durable):
                _cleanup_paths(temporary for _, temporary, _ in staged)
                if replacements:
                    with suppress(OSError):
                        self._paths.session.unlink(missing_ok=True)
                else:
                    with suppress(OSError):
                        self._paths.onboarding_recovery.unlink(missing_ok=True)
            if isinstance(error, FeishuOnboardingLocalError):
                raise
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_WRITE_FAILED") from None

    def _prepare_directory(self) -> None:
        self._security.ensure_private_directory()
        if not self._ignore.is_ignored(self._paths.private_directory):
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_DIRECTORY_NOT_IGNORED")

    def _stage_file(
        self,
        destination: Path,
        temporary: Path,
        payload: bytes,
        *,
        allow_destination: bool = False,
    ) -> None:
        self._security.assert_safe_file(destination, allow_missing=True)
        if (destination.exists() and not allow_destination) or temporary.exists():
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_RECOVERY_REQUIRED")
        try:
            self._secure_create(temporary, payload)
        except FeishuOnboardingLocalError:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise
        except OSError:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise FeishuOnboardingLocalError("FEISHU_LOCAL_WRITE_FAILED") from None

    def _assert_fresh_prepare(
        self,
        staged: tuple[tuple[Path, Path, bytes], ...],
    ) -> None:
        official = (self._paths.session, self._paths.challenge, self._paths.evidence)
        transient = (
            self._paths.onboarding_recovery,
            *(temporary for _, temporary, _ in staged),
        )
        if any(path.exists() for path in (*official, *transient)):
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_RECOVERY_REQUIRED")

    def _secure_create(self, path: Path, payload: bytes) -> None:
        self._security.assert_safe_file(path, allow_missing=True)
        if path.exists():
            raise FileExistsError(path.name)
        try:
            self._acl.secure_create_exclusive(path, payload)
            self._security.assert_safe_file(path)
            self._security.assert_private_acl(path)
        except FileExistsError:
            raise
        except Exception:
            with suppress(OSError):
                path.unlink(missing_ok=True)
            raise

    @contextmanager
    def _onboarding_lock(self) -> Iterator[None]:
        try:
            lease = self._acl.secure_acquire_lock(self._paths.onboarding_lock, b"")
        except FileExistsError:
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_LOCKED") from None
        except FeishuOnboardingLocalError:
            raise
        except Exception:
            raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_LOCKED") from None
        try:
            self._security.assert_safe_file(self._paths.onboarding_lock)
            self._security.assert_private_acl(self._paths.onboarding_lock)
            yield
        finally:
            with suppress(OSError):
                lease.release()


class AtomicProfileUpdater:
    def __init__(
        self,
        *,
        paths: OnboardingLocalPaths | None = None,
        acl: AclAdapter | None = None,
        ignore_checker: IgnoreChecker | None = None,
        replace: Callable[[Path, Path], None] = os.replace,
    ) -> None:
        self._paths = paths or OnboardingLocalPaths.production()
        self._acl = acl or PlatformAclAdapter()
        self._ignore = ignore_checker or GitIgnoreChecker(self._paths.workspace_root)
        self._security = OnboardingFileSecurity(self._paths, self._acl)
        self._replace = replace

    def snapshot_sha256(self) -> str:
        self._prepare_paths()
        content = self._read_profile()
        return hashlib.sha256(content).hexdigest()

    def snapshot_fields(self, fields: Iterable[str]) -> OnboardingProfileSnapshot:
        requested = frozenset(fields)
        if not requested or not requested.issubset(KNOWN_PROFILE_FIELDS):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_UPDATE_FIELDS_INVALID")
        self._prepare_paths()
        content = self._read_profile()
        values = {
            line.key: line.value
            for line in _parse_profile(content)
            if line.key in requested and line.value is not None
        }
        return OnboardingProfileSnapshot(
            sha256=hashlib.sha256(content).hexdigest(),
            values=tuple(sorted(values.items())),
        )

    def snapshot_db_ssl_reconcile(
        self,
        *,
        finalized_sha256: str,
        fields: Iterable[str],
    ) -> OnboardingProfileSnapshot:
        """Prove a FINALIZED profile or its DB_SSL_MODE-only successor."""

        requested = frozenset(fields)
        if not requested or not requested.issubset(KNOWN_PROFILE_FIELDS):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_UPDATE_FIELDS_INVALID")
        self._prepare_paths()
        with self._profile_lock():
            self._assert_no_profile_recovery_locked()
            content = self._read_profile()
            current_sha256 = hashlib.sha256(content).hexdigest()
            if current_sha256 != finalized_sha256 and not _db_ssl_predecessor_matches(
                content,
                finalized_sha256,
            ):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            values = {
                line.key: line.value
                for line in _parse_profile(content)
                if line.key in requested and line.value is not None
            }
            return OnboardingProfileSnapshot(
                sha256=current_sha256,
                values=tuple(sorted(values.items())),
            )

    def reconcile_db_ssl_mode(
        self,
        *,
        finalized_sha256: str,
        desired_ssl_mode: str,
        expected_fields: Mapping[str, str],
    ) -> str:
        """CAS one DB_SSL_MODE change or prove its exact profile-first replay."""

        if (
            desired_ssl_mode not in TASK011A_ALLOWED_SSL_MODES
            or "DB_SSL_MODE" in expected_fields
            or any(key not in KNOWN_PROFILE_FIELDS for key in expected_fields)
        ):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_UPDATE_FIELDS_INVALID")
        self._prepare_paths()
        with self._profile_lock():
            self._assert_no_profile_recovery_locked()
            original = self._read_profile()
            parsed = _parse_profile(original)
            values = {
                line.key: line.value
                for line in parsed
                if line.key is not None and line.value is not None
            }
            if any(values.get(key) != value for key, value in expected_fields.items()):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            current_mode = values.get("DB_SSL_MODE")
            if current_mode not in TASK011A_ALLOWED_SSL_MODES:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            current_sha256 = hashlib.sha256(original).hexdigest()
            if current_sha256 != finalized_sha256:
                if (
                    current_mode != desired_ssl_mode
                    or not _db_ssl_predecessor_matches(original, finalized_sha256)
                ):
                    raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
                return current_sha256
            if current_mode == desired_ssl_mode:
                return current_sha256
            rendered = _render_updated_profile(
                original,
                {"DB_SSL_MODE": desired_ssl_mode},
            )
            return self._replace_profile_locked(original, rendered)

    def guard_expired_captured_recovery(
        self,
        operation: Callable[[], FeishuOnboardingRecoveryStatus],
    ) -> FeishuOnboardingRecoveryStatus:
        """Run one re-arm while profile mode is locked to discovery-capture."""

        self._prepare_paths()
        with self._profile_lock():
            if (
                self._paths.profile_recovery.exists()
                or self._paths.profile_temporary.exists()
            ):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_RECOVERY_REQUIRED")
            snapshot = self.snapshot_fields({"FEISHU_LIVE_MODE"})
            if snapshot.values != (("FEISHU_LIVE_MODE", "discovery-capture"),):
                return FeishuOnboardingRecoveryStatus.NO_RECOVERY
            return operation()

    def update(self, updates: Mapping[str, str], *, expected_sha256: str) -> str:
        if not updates or any(key not in PROFILE_UPDATE_FIELDS for key in updates):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_UPDATE_FIELDS_INVALID")
        self._prepare_paths()
        with self._profile_lock():
            if (
                self._paths.profile_recovery.exists()
                or self._paths.profile_temporary.exists()
            ):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_RECOVERY_REQUIRED")
            original = self._read_profile()
            old_hash = hashlib.sha256(original).hexdigest()
            if old_hash != expected_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            rendered = _render_updated_profile(original, updates)
            return self._replace_profile_locked(original, rendered)

    def prepare_live_preflight(
        self,
        *,
        expected_sha256: str,
        finalized_sha256: str,
        expected_fields: Mapping[str, str],
    ) -> bool:
        """Atomically transition provision to preflight or prove an exact replay."""

        if (
            not expected_fields
            or "FEISHU_LIVE_MODE" in expected_fields
            or any(key not in KNOWN_PROFILE_FIELDS for key in expected_fields)
            or len(finalized_sha256) != 64
            or any(
                character not in "0123456789abcdef"
                for character in finalized_sha256
            )
        ):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_UPDATE_FIELDS_INVALID")
        self._prepare_paths()
        with self._profile_lock():
            self._assert_no_profile_recovery_locked()
            original = self._read_profile()
            current_sha256 = hashlib.sha256(original).hexdigest()
            if current_sha256 != expected_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            values = {
                line.key: line.value
                for line in _parse_profile(original)
                if line.key is not None and line.value is not None
            }
            if any(values.get(key) != value for key, value in expected_fields.items()):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            mode = values.get("FEISHU_LIVE_MODE")
            if mode == "preflight":
                predecessor = _render_updated_profile(
                    original,
                    {"FEISHU_LIVE_MODE": "provision"},
                )
                if hashlib.sha256(predecessor).hexdigest() != finalized_sha256:
                    raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
                return False
            if mode != "provision":
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            if current_sha256 != finalized_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            rendered = _render_updated_profile(
                original,
                {"FEISHU_LIVE_MODE": "preflight"},
            )
            self._replace_profile_locked(original, rendered)
            return True

    def prepare_live_connection_smoke(
        self,
        *,
        expected_sha256: str,
        finalized_sha256: str,
        expected_fields: Mapping[str, str],
    ) -> bool:
        """Atomically enable connection smoke or prove its exact replay."""

        phase_fields = {"FEISHU_LIVE_MODE", "FEISHU_WORKER_ENABLED"}
        if (
            not expected_fields
            or phase_fields & expected_fields.keys()
            or any(key not in KNOWN_PROFILE_FIELDS for key in expected_fields)
            or len(finalized_sha256) != 64
            or any(
                character not in "0123456789abcdef"
                for character in finalized_sha256
            )
        ):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_UPDATE_FIELDS_INVALID")
        self._prepare_paths()
        with self._profile_lock():
            self._assert_no_profile_recovery_locked()
            original = self._read_profile()
            current_sha256 = hashlib.sha256(original).hexdigest()
            if current_sha256 != expected_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            values = {
                line.key: line.value
                for line in _parse_profile(original)
                if line.key is not None and line.value is not None
            }
            if any(values.get(key) != value for key, value in expected_fields.items()):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            mode = values.get("FEISHU_LIVE_MODE")
            worker_enabled = values.get("FEISHU_WORKER_ENABLED")
            outbound_enabled = values.get("FEISHU_OUTBOUND_ENABLED")
            if outbound_enabled != "false":
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            if mode == "connection-smoke" and worker_enabled == "true":
                predecessor = _render_updated_profile(
                    original,
                    {
                        "FEISHU_LIVE_MODE": "provision",
                        "FEISHU_WORKER_ENABLED": "false",
                    },
                )
                if hashlib.sha256(predecessor).hexdigest() != finalized_sha256:
                    raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
                return False
            if mode != "preflight" or worker_enabled != "false":
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            predecessor = _render_updated_profile(
                original,
                {"FEISHU_LIVE_MODE": "provision"},
            )
            if hashlib.sha256(predecessor).hexdigest() != finalized_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            rendered = _render_updated_profile(
                original,
                {
                    "FEISHU_LIVE_MODE": "connection-smoke",
                    "FEISHU_WORKER_ENABLED": "true",
                },
            )
            self._replace_profile_locked(original, rendered)
            return True

    def prepare_live_message_e2e(
        self,
        *,
        expected_sha256: str,
        finalized_sha256: str,
        expected_fields: Mapping[str, str],
        predecessor_challenge_fields: Mapping[str, str],
        target_fields: Mapping[str, str],
        before_replace: Callable[[str], None] | None = None,
    ) -> tuple[bool, str]:
        """Atomically enable message E2E or prove an exact private-session replay."""

        phase_fields = {
            "FEISHU_LIVE_MODE",
            "FEISHU_WORKER_ENABLED",
            "FEISHU_OUTBOUND_ENABLED",
            "FEISHU_DIRECT_CHALLENGE_NONCE",
            "FEISHU_GROUP_CHALLENGE_NONCE",
            "FEISHU_CHALLENGE_ISSUED_AT",
            "FEISHU_CHALLENGE_WINDOW_SECONDS",
        }
        if (
            not expected_fields
            or phase_fields & expected_fields.keys()
            or set(predecessor_challenge_fields) != phase_fields - {
                "FEISHU_LIVE_MODE",
                "FEISHU_WORKER_ENABLED",
                "FEISHU_OUTBOUND_ENABLED",
            }
            or set(target_fields) != phase_fields
            or any(key not in KNOWN_PROFILE_FIELDS for key in expected_fields)
            or len(finalized_sha256) != 64
            or any(character not in "0123456789abcdef" for character in finalized_sha256)
        ):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_UPDATE_FIELDS_INVALID")
        self._prepare_paths()
        with self._profile_lock():
            self._assert_no_profile_recovery_locked()
            original = self._read_profile()
            current_sha256 = hashlib.sha256(original).hexdigest()
            if current_sha256 != expected_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            values = {
                line.key: line.value
                for line in _parse_profile(original)
                if line.key is not None and line.value is not None
            }
            if any(values.get(key) != value for key, value in expected_fields.items()):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            phase = (
                values.get("FEISHU_LIVE_MODE"),
                values.get("FEISHU_WORKER_ENABLED"),
                values.get("FEISHU_OUTBOUND_ENABLED"),
            )
            if phase == ("message-evidence", "true", "true"):
                if any(values.get(key) != value for key, value in target_fields.items()):
                    raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
                predecessor = _render_updated_profile(
                    original,
                    {
                        **predecessor_challenge_fields,
                        "FEISHU_LIVE_MODE": "provision",
                        "FEISHU_WORKER_ENABLED": "false",
                        "FEISHU_OUTBOUND_ENABLED": "false",
                    },
                )
                if hashlib.sha256(predecessor).hexdigest() != finalized_sha256:
                    raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
                return False, current_sha256
            if phase != ("connection-smoke", "true", "false"):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            predecessor = _render_updated_profile(
                original,
                {
                    "FEISHU_LIVE_MODE": "provision",
                    "FEISHU_WORKER_ENABLED": "false",
                },
            )
            if hashlib.sha256(predecessor).hexdigest() != finalized_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            rendered = _render_updated_profile(original, target_fields)
            new_sha256 = hashlib.sha256(rendered).hexdigest()
            if before_replace is not None:
                before_replace(new_sha256)
            replaced_sha256 = self._replace_profile_locked(original, rendered)
            if replaced_sha256 != new_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            return True, replaced_sha256

    def rollback_live_message_e2e(
        self,
        *,
        expected_sha256: str,
        finalized_sha256: str,
        expected_fields: Mapping[str, str],
        predecessor_challenge_fields: Mapping[str, str],
        target_fields: Mapping[str, str] | None,
    ) -> tuple[bool, str]:
        """Atomically disable outbound and restore the proven connection-smoke phase."""

        phase_fields = {
            "FEISHU_LIVE_MODE",
            "FEISHU_WORKER_ENABLED",
            "FEISHU_OUTBOUND_ENABLED",
            "FEISHU_DIRECT_CHALLENGE_NONCE",
            "FEISHU_GROUP_CHALLENGE_NONCE",
            "FEISHU_CHALLENGE_ISSUED_AT",
            "FEISHU_CHALLENGE_WINDOW_SECONDS",
        }
        if (
            not expected_fields
            or phase_fields & expected_fields.keys()
            or set(predecessor_challenge_fields) != phase_fields
            - {
                "FEISHU_LIVE_MODE",
                "FEISHU_WORKER_ENABLED",
                "FEISHU_OUTBOUND_ENABLED",
            }
            or (target_fields is not None and set(target_fields) != phase_fields)
            or any(key not in KNOWN_PROFILE_FIELDS for key in expected_fields)
            or len(finalized_sha256) != 64
        ):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_UPDATE_FIELDS_INVALID")
        self._prepare_paths()
        with self._profile_lock():
            self._assert_no_profile_recovery_locked()
            original = self._read_profile()
            current_sha256 = hashlib.sha256(original).hexdigest()
            if current_sha256 != expected_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            values = {
                line.key: line.value
                for line in _parse_profile(original)
                if line.key is not None and line.value is not None
            }
            if any(values.get(key) != value for key, value in expected_fields.items()):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            phase = (
                values.get("FEISHU_LIVE_MODE"),
                values.get("FEISHU_WORKER_ENABLED"),
                values.get("FEISHU_OUTBOUND_ENABLED"),
            )
            if phase == ("connection-smoke", "true", "false"):
                if any(
                    values.get(key) != value
                    for key, value in predecessor_challenge_fields.items()
                ):
                    raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
                finalized = _render_updated_profile(
                    original,
                    {
                        "FEISHU_LIVE_MODE": "provision",
                        "FEISHU_WORKER_ENABLED": "false",
                    },
                )
                if hashlib.sha256(finalized).hexdigest() != finalized_sha256:
                    raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
                return False, current_sha256
            if phase != ("message-evidence", "true", "true") or target_fields is None:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            if any(values.get(key) != value for key, value in target_fields.items()):
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            restored = _render_updated_profile(
                original,
                {
                    **predecessor_challenge_fields,
                    "FEISHU_LIVE_MODE": "connection-smoke",
                    "FEISHU_WORKER_ENABLED": "true",
                    "FEISHU_OUTBOUND_ENABLED": "false",
                },
            )
            finalized = _render_updated_profile(
                restored,
                {
                    "FEISHU_LIVE_MODE": "provision",
                    "FEISHU_WORKER_ENABLED": "false",
                },
            )
            if hashlib.sha256(finalized).hexdigest() != finalized_sha256:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_CHANGED")
            return True, self._replace_profile_locked(original, restored)

    def recover(self) -> FeishuProfileRecoveryStatus:
        self._prepare_paths()
        _reclaim_stale_lock(
            path=self._paths.profile_lock,
            security=self._security,
            acl=self._acl,
            locked_code="FEISHU_PROFILE_LOCKED",
        )
        with self._profile_lock():
            recovery_exists = self._paths.profile_recovery.exists()
            temporary_exists = self._paths.profile_temporary.exists()
            if not recovery_exists and not temporary_exists:
                return FeishuProfileRecoveryStatus.NO_RECOVERY
            if not recovery_exists:
                # The fixed update order creates the temp before the journal and
                # never replaces the profile before the journal exists.  Once the
                # OS lock is exclusively reacquired, this orphan cannot represent
                # an applied profile generation and is safe to discard unread.
                self._security.assert_safe_file(self._paths.profile_temporary)
                self._security.assert_private_acl(self._paths.profile_temporary)
                self._paths.profile_temporary.unlink()
                return FeishuProfileRecoveryStatus.DISCARDED
            self._security.assert_safe_file(self._paths.profile_recovery)
            self._security.assert_private_acl(self._paths.profile_recovery)
            journal = _parse_recovery_journal(
                _read_bounded(
                    self._paths.profile_recovery,
                    512,
                    "FEISHU_PROFILE_RECOVERY_CONFLICT",
                )
            )
            current_hash = hashlib.sha256(self._read_profile()).hexdigest()
            temporary_hash: str | None = None
            if temporary_exists:
                self._security.assert_safe_file(self._paths.profile_temporary)
                self._security.assert_private_acl(self._paths.profile_temporary)
                temporary_content = _read_bounded(
                    self._paths.profile_temporary,
                    MAX_PROFILE_BYTES,
                    "FEISHU_PROFILE_RECOVERY_CONFLICT",
                )
                _parse_profile(temporary_content)
                temporary_hash = hashlib.sha256(temporary_content).hexdigest()
            if current_hash == journal["new_sha256"]:
                status = FeishuProfileRecoveryStatus.COMPLETED
            elif (
                current_hash == journal["old_sha256"]
                and temporary_hash == journal["new_sha256"]
            ):
                status = FeishuProfileRecoveryStatus.DISCARDED
            else:
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_RECOVERY_CONFLICT")
            self._paths.profile_temporary.unlink(missing_ok=True)
            self._paths.profile_recovery.unlink()
            return status

    def _prepare_paths(self) -> None:
        self._security.ensure_private_directory()
        directory_ignored = self._ignore.is_ignored(self._paths.private_directory)
        profile_ignored = self._ignore.is_ignored(self._paths.profile)
        if not directory_ignored or not profile_ignored:
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_NOT_IGNORED")
        self._security.assert_safe_file(self._paths.profile)
        self._security.assert_private_acl(self._paths.profile)

    def _assert_no_profile_recovery_locked(self) -> None:
        if (
            self._paths.profile_recovery.exists()
            or self._paths.profile_temporary.exists()
        ):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_RECOVERY_REQUIRED")

    def _replace_profile_locked(self, original: bytes, rendered: bytes) -> str:
        old_hash = hashlib.sha256(original).hexdigest()
        new_hash = hashlib.sha256(rendered).hexdigest()
        journal = _render_recovery_journal(old_hash=old_hash, new_hash=new_hash)
        replaced = False
        try:
            self._secure_create(self._paths.profile_temporary, rendered)
            self._security.assert_safe_file(self._paths.profile_temporary)
            self._security.assert_private_acl(self._paths.profile_temporary)
            self._secure_create(self._paths.profile_recovery, journal)
            self._replace(self._paths.profile_temporary, self._paths.profile)
            replaced = True
            self._security.assert_safe_file(self._paths.profile)
            self._security.assert_private_acl(self._paths.profile)
            self._paths.profile_recovery.unlink()
        except FeishuOnboardingLocalError:
            if not replaced:
                self._cleanup_failed_update()
            raise
        except OSError:
            if not replaced:
                self._cleanup_failed_update()
                raise FeishuOnboardingLocalError("FEISHU_PROFILE_WRITE_FAILED") from None
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_RECOVERY_REQUIRED") from None
        return new_hash

    def _read_profile(self) -> bytes:
        self._security.assert_safe_file(self._paths.profile)
        self._security.assert_private_acl(self._paths.profile)
        content = _read_bounded(
            self._paths.profile,
            MAX_PROFILE_BYTES,
            "FEISHU_PROFILE_CONTENT_UNSAFE",
        )
        _parse_profile(content)
        return content

    @contextmanager
    def _profile_lock(self) -> Iterator[None]:
        try:
            lease = self._acl.secure_acquire_lock(self._paths.profile_lock, b"")
        except FileExistsError:
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_LOCKED") from None
        except FeishuOnboardingLocalError:
            raise
        except Exception:
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_LOCKED") from None
        try:
            self._security.assert_safe_file(self._paths.profile_lock)
            self._security.assert_private_acl(self._paths.profile_lock)
            yield
        finally:
            with suppress(OSError):
                lease.release()

    def _secure_create(self, path: Path, payload: bytes) -> None:
        self._security.assert_safe_file(path, allow_missing=True)
        if path.exists():
            raise FileExistsError(path.name)
        try:
            self._acl.secure_create_exclusive(path, payload)
            self._security.assert_safe_file(path)
            self._security.assert_private_acl(path)
        except FileExistsError:
            raise
        except Exception:
            with suppress(OSError):
                path.unlink(missing_ok=True)
            raise

    def _cleanup_failed_update(self) -> None:
        with suppress(OSError):
            self._paths.profile_temporary.unlink(missing_ok=True)
        with suppress(OSError):
            self._paths.profile_recovery.unlink(missing_ok=True)


def _reclaim_stale_lock(
    *,
    path: Path,
    security: OnboardingFileSecurity,
    acl: AclAdapter,
    locked_code: str,
) -> None:
    if not path.exists():
        return
    security.assert_safe_file(path)
    security.assert_private_acl(path)
    if not acl.reclaim_stale_lock(path):
        raise FeishuOnboardingLocalError(locked_code)


def _render_challenge_display(session: FeishuOnboardingSession) -> bytes:
    content = (
        "TASK-011A Feishu onboarding challenges (local, short-lived)\n"
        f"expires_at={session.expires_at.isoformat().replace('+00:00', 'Z')}\n"
        f"direct={session.direct_challenge}\n"
        f"group={session.group_challenge}\n"
    )
    return content.encode("utf-8")


def _validate_prepared_bundle(
    session: FeishuOnboardingSession,
    evidence: FeishuOnboardingEvidence,
) -> None:
    if (
        session.state is not FeishuOnboardingState.PREPARED
        or evidence.mode is not FeishuOnboardingMode.DISCOVERY_PREPARE
        or evidence.status_code is not FeishuOnboardingStatusCode.DISCOVERY_READY
        or evidence.outcome is not FeishuOnboardingOutcome.PASSED
    ):
        raise FeishuOnboardingLocalError("FEISHU_ONBOARDING_PREPARE_INPUT_INVALID")
    try:
        expected_evidence = onboarding_evidence(
            FeishuOnboardingTransition(
                session=session,
                status_code=FeishuOnboardingStatusCode.DISCOVERY_READY,
            ),
            mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
        )
    except ValueError:
        raise FeishuOnboardingLocalError(
            "FEISHU_ONBOARDING_PREPARE_INPUT_INVALID"
        ) from None
    if evidence != expected_evidence:
        raise FeishuOnboardingLocalError("FEISHU_EVIDENCE_CONTENT_UNSAFE")


def _render_onboarding_recovery_marker() -> bytes:
    return (
        b'{"schema_version":"task011a.onboarding-recovery.v1",'
        b'"status_code":"FEISHU_ONBOARDING_RECOVERY_REQUIRED"}\n'
    )


def _assert_public_evidence(payload: bytes) -> None:
    lowered = payload.lower()
    if len(payload) > MAX_EVIDENCE_BYTES or any(
        marker.encode("ascii") in lowered for marker in _FORBIDDEN_PUBLIC_MARKERS
    ):
        raise FeishuOnboardingLocalError("FEISHU_EVIDENCE_CONTENT_UNSAFE")


def _db_ssl_predecessor_matches(content: bytes, expected_sha256: str) -> bool:
    try:
        values = {
            line.key: line.value
            for line in _parse_profile(content)
            if line.key is not None and line.value is not None
        }
        if values.get("DB_SSL_MODE") not in TASK011A_ALLOWED_SSL_MODES:
            return False
        return any(
            hashlib.sha256(
                _render_updated_profile(content, {"DB_SSL_MODE": mode})
            ).hexdigest()
            == expected_sha256
            for mode in TASK011A_ALLOWED_SSL_MODES
        )
    except FeishuOnboardingLocalError:
        return False


def _render_updated_profile(content: bytes, updates: Mapping[str, str]) -> bytes:
    lines = _parse_profile(content)
    missing = set(updates)
    rendered: list[str] = []
    for line in lines:
        key = line.key
        if key is not None and key in updates:
            value = updates[key]
            _validate_profile_value(value)
            rendered.append(f"{key}={value}{line.newline}")
            missing.remove(key)
        else:
            rendered.append(line.raw)
    non_appendable = missing - APPENDABLE_PROFILE_FIELDS
    if non_appendable:
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_MANAGED_FIELD_MISSING")
    if missing:
        if content and not (content.endswith(b"\n") or content.endswith(b"\r\n")):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_MANAGED_FIELD_MISSING")
        newline = next((line.newline for line in lines if line.newline), "\n")
        for key in sorted(missing):
            value = updates[key]
            _validate_profile_value(value)
            rendered.append(f"{key}={value}{newline}")
    encoded = "".join(rendered).encode("utf-8")
    if len(encoded) > MAX_PROFILE_BYTES:
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_CONTENT_UNSAFE")
    return encoded


def _parse_profile(content: bytes) -> list[_ParsedProfileLine]:
    if len(content) > MAX_PROFILE_BYTES or content.startswith(b"\xef\xbb\xbf"):
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_CONTENT_UNSAFE")
    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_CONTENT_UNSAFE") from None
    if "\x00" in text or "\r" in text.replace("\r\n", ""):
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_CONTENT_UNSAFE")
    parsed: list[_ParsedProfileLine] = []
    seen: set[str] = set()
    for raw in text.splitlines(keepends=True):
        newline = "\r\n" if raw.endswith("\r\n") else "\n" if raw.endswith("\n") else ""
        body = raw[: -len(newline)] if newline else raw
        if not body or body.startswith("#"):
            parsed.append(_ParsedProfileLine(raw=raw, key=None, value=None, newline=newline))
            continue
        match = _ASSIGNMENT.fullmatch(body)
        if match is None:
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_GRAMMAR_INVALID")
        key = match.group("key")
        value = match.group("value")
        if key in seen:
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_DUPLICATE_KEY")
        if (key.startswith("FEISHU_") or key.startswith("DB_") or key == "APP_ENV") and (
            key not in KNOWN_PROFILE_FIELDS
        ):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_MANAGED_KEY_UNKNOWN")
        _validate_profile_value(value)
        seen.add(key)
        parsed.append(_ParsedProfileLine(raw=raw, key=key, value=value, newline=newline))
    if not USER_MANAGED_PROFILE_FIELDS.issubset(seen):
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_USER_FIELD_MISSING")
    return parsed


def _validate_profile_value(value: str) -> None:
    if (
        any(ord(character) < 32 for character in value)
        or value.endswith("\\")
        or "'''" in value
        or '"""' in value
        or _INTERPOLATION.search(value)
    ):
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_VALUE_UNSAFE")


def _cleanup_paths(paths: Iterable[Path]) -> None:
    for path in paths:
        with suppress(OSError):
            path.unlink(missing_ok=True)


def _unlink_if_same_file(path: Path, expected: os.stat_result) -> None:
    try:
        current = path.lstat()
        if (current.st_dev, current.st_ino) == (expected.st_dev, expected.st_ino):
            path.unlink()
    except OSError:
        return


def _read_bounded(path: Path, maximum: int, code: str) -> bytes:
    try:
        if path.stat().st_size > maximum:
            raise FeishuOnboardingLocalError(code)
        content = path.read_bytes()
    except FeishuOnboardingLocalError:
        raise
    except OSError:
        raise FeishuOnboardingLocalError(code) from None
    if len(content) > maximum:
        raise FeishuOnboardingLocalError(code)
    return content


def _render_recovery_journal(*, old_hash: str, new_hash: str) -> bytes:
    return (
        json.dumps(
            {
                "schema_version": "task011a.profile-recovery.v1",
                "old_sha256": old_hash,
                "new_sha256": new_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("ascii")


def _parse_recovery_journal(content: bytes) -> dict[str, str]:
    try:
        payload = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_RECOVERY_CONFLICT") from None
    if not isinstance(payload, dict) or set(payload) != {
        "schema_version",
        "old_sha256",
        "new_sha256",
    }:
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_RECOVERY_CONFLICT")
    if payload.get("schema_version") != "task011a.profile-recovery.v1":
        raise FeishuOnboardingLocalError("FEISHU_PROFILE_RECOVERY_CONFLICT")
    for key in ("old_sha256", "new_sha256"):
        value = payload.get(key)
        if not isinstance(value, str) or len(value) != 64 or any(
            character not in "0123456789abcdef" for character in value
        ):
            raise FeishuOnboardingLocalError("FEISHU_PROFILE_RECOVERY_CONFLICT")
    return {"old_sha256": payload["old_sha256"], "new_sha256": payload["new_sha256"]}


def _is_reparse_point(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attributes & reparse_flag)

"""Fail-closed environment configuration for the independent Feishu worker."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import SplitResult, parse_qs, urlsplit

from database.config import DATABASE_SSL_MODES, DatabaseSettings

FEISHU_WORKER_PROFILE = "feishu_worker"
FEISHU_WORKER_MYSQL_RUNTIME_PROFILE = "feishu_worker_mysql_runtime"
FEISHU_MAX_CONNECTIONS = 50
_APP_ID = re.compile(r"^cli_[A-Za-z0-9_-]{3,120}$")
_WORKER_ID = re.compile(r"^[A-Za-z0-9_-]{1,120}$")


class FeishuWorkerConfigurationError(ValueError):
    """A fixed configuration failure that never includes credential values."""


@dataclass(frozen=True, slots=True)
class FeishuSecret:
    """Minimal secret wrapper whose text representations are always redacted."""

    _value: str = field(repr=False)

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "FeishuSecret('[REDACTED]')"

    def __str__(self) -> str:
        return "[REDACTED]"


@dataclass(frozen=True, slots=True)
class FeishuWorkerSettings:
    """Settings are credential-free unless both worker gates are enabled."""

    enabled: bool = False
    outbound_enabled: bool = False
    app_id: str | None = None
    app_secret: FeishuSecret | None = field(default=None, repr=False)
    database: DatabaseSettings | None = field(default=None, repr=False)
    mysql_runtime_url: str | None = field(default=None, repr=False)
    mysql_company_test_approved: bool = False
    configured_connection_count: int = 0
    poll_interval_seconds: float = 0.5
    batch_size: int = 20
    worker_id: str = "feishu-worker"

    def __repr__(self) -> str:
        return (
            "FeishuWorkerSettings("
            f"enabled={self.enabled!r}, outbound_enabled={self.outbound_enabled!r}, "
            f"app_id={self.app_id!r}, app_secret='[REDACTED]', "
            "database='[REDACTED]', mysql_runtime_url='[REDACTED]', "
            f"configured_connection_count={self.configured_connection_count!r}, "
            f"poll_interval_seconds={self.poll_interval_seconds!r}, "
            f"batch_size={self.batch_size!r}, worker_id={self.worker_id!r})"
        )

    @classmethod
    def from_environment(
        cls,
        environ: Mapping[str, str] | None = None,
    ) -> FeishuWorkerSettings:
        source = os.environ if environ is None else environ
        profile = source.get("APP_ENV", "development")
        if profile not in {FEISHU_WORKER_PROFILE, FEISHU_WORKER_MYSQL_RUNTIME_PROFILE}:
            return cls()
        if not _strict_bool(source, "FEISHU_WORKER_ENABLED", default=False):
            return cls()

        app_id = source.get("FEISHU_APP_ID", "")
        app_secret = source.get("FEISHU_APP_SECRET", "")
        database_url = source.get("DB_URL", "")
        if not _APP_ID.fullmatch(app_id):
            raise FeishuWorkerConfigurationError("FEISHU_APP_ID is missing or invalid")
        if len(app_secret) < 16:
            raise FeishuWorkerConfigurationError("FEISHU_APP_SECRET is missing or invalid")
        database: DatabaseSettings | None = None
        mysql_runtime_url: str | None = None
        mysql_company_test_approved = False
        if profile == FEISHU_WORKER_MYSQL_RUNTIME_PROFILE:
            mysql_runtime_url = source.get("MYSQL_RUNTIME_URL", "").strip()
            parsed = urlsplit(mysql_runtime_url)
            mysql_company_test_approved = _company_mysql_target_matches(source, parsed)
            if (
                parsed.scheme != "mysql+aiomysql"
                or (parsed.hostname != "127.0.0.1" and not mysql_company_test_approved)
                or not parsed.path.strip("/")
            ):
                raise FeishuWorkerConfigurationError("MYSQL_RUNTIME_URL is invalid")
        else:
            try:
                database = _database_settings(source, database_url=database_url)
            except FeishuWorkerConfigurationError:
                raise
            except (TypeError, ValueError):
                raise FeishuWorkerConfigurationError("DB_URL or DB_SSL_MODE is invalid") from None
        configured_connections = _bounded_int(
            source,
            "FEISHU_WS_CONNECTION_COUNT",
            default=1,
            minimum=1,
            maximum=FEISHU_MAX_CONNECTIONS,
        )
        poll_interval = _bounded_float(
            source,
            "FEISHU_POLL_INTERVAL_SECONDS",
            default=0.5,
            minimum=0.05,
            maximum=60.0,
        )
        batch_size = _bounded_int(
            source,
            "FEISHU_BATCH_SIZE",
            default=20,
            minimum=1,
            maximum=100,
        )
        worker_id = source.get("FEISHU_WORKER_ID", "feishu-worker")
        if not _WORKER_ID.fullmatch(worker_id):
            raise FeishuWorkerConfigurationError("FEISHU_WORKER_ID is invalid")
        return cls(
            enabled=True,
            outbound_enabled=_strict_bool(
                source,
                "FEISHU_OUTBOUND_ENABLED",
                default=False,
            ),
            app_id=app_id,
            app_secret=FeishuSecret(app_secret),
            database=database,
            mysql_runtime_url=mysql_runtime_url,
            mysql_company_test_approved=mysql_company_test_approved,
            configured_connection_count=configured_connections,
            poll_interval_seconds=poll_interval,
            batch_size=batch_size,
            worker_id=worker_id,
        )

    def require_enabled(self) -> tuple[str, FeishuSecret]:
        if (
            not self.enabled
            or self.app_id is None
            or self.app_secret is None
            or (self.database is None and self.mysql_runtime_url is None)
        ):
            raise FeishuWorkerConfigurationError("FEISHU_WORKER_DISABLED")
        return self.app_id, self.app_secret

    @property
    def persistence_backend(self) -> str:
        return "mysql_runtime" if self.mysql_runtime_url is not None else "postgresql"


def _strict_bool(
    source: Mapping[str, str],
    name: str,
    *,
    default: bool,
) -> bool:
    raw = source.get(name)
    if raw is None:
        return default
    normalized = raw.casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise FeishuWorkerConfigurationError(f"{name} must be an explicit boolean")


def _company_mysql_target_matches(source: Mapping[str, str], parsed: SplitResult) -> bool:
    if source.get("MYSQL_COMPANY_TEST_APPROVED") != "YES":
        return False
    expected_host = source.get("MYSQL_COMPANY_TEST_HOST", "").strip()
    expected_port = source.get("MYSQL_COMPANY_TEST_PORT", "").strip()
    expected_database = source.get("MYSQL_COMPANY_TEST_DATABASE", "").strip()
    try:
        port = str(parsed.port or 3306)
        database = parsed.path.strip("/")
        host = parsed.hostname or ""
    except (AttributeError, ValueError):
        return False
    return bool(
        expected_host
        and expected_port
        and expected_database
        and host.casefold() == expected_host.casefold()
        and port == expected_port
        and database == expected_database
    )


def _bounded_int(
    source: Mapping[str, str],
    name: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    raw = source.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise FeishuWorkerConfigurationError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise FeishuWorkerConfigurationError(f"{name} is outside the allowed range")
    return value


def _bounded_float(
    source: Mapping[str, str],
    name: str,
    *,
    default: float,
    minimum: float,
    maximum: float,
) -> float:
    raw = source.get(name, str(default))
    try:
        value = float(raw)
    except ValueError as exc:
        raise FeishuWorkerConfigurationError(f"{name} must be numeric") from exc
    if not minimum <= value <= maximum:
        raise FeishuWorkerConfigurationError(f"{name} is outside the allowed range")
    return value


def _database_settings(
    source: Mapping[str, str],
    *,
    database_url: str,
) -> DatabaseSettings:
    if not database_url:
        raise FeishuWorkerConfigurationError("DB_URL is required for the Feishu worker")
    pool_max = _bounded_int(
        source,
        "DB_POOL_MAX",
        default=5,
        minimum=1,
        maximum=50,
    )
    statement_timeout = _bounded_int(
        source,
        "DB_STATEMENT_TIMEOUT_MS",
        default=5_000,
        minimum=1,
        maximum=300_000,
    )
    ssl_mode = source.get("DB_SSL_MODE", "require")
    parsed = urlsplit(database_url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    if (
        parsed.scheme != "postgresql+psycopg"
        or not parsed.hostname
        or not parsed.path.strip("/")
        or ssl_mode not in DATABASE_SSL_MODES
        or set(query).difference({"sslmode"})
        or len(query.get("sslmode", [])) > 1
        or (query.get("sslmode") and query["sslmode"][0] != ssl_mode)
    ):
        raise FeishuWorkerConfigurationError("DB_URL or DB_SSL_MODE is invalid")
    return DatabaseSettings(
        url=database_url,
        pool_max=pool_max,
        statement_timeout_ms=statement_timeout,
        ssl_mode=ssl_mode,
    )

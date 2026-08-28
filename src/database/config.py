"""Explicit PostgreSQL configuration loading with no import-time environment access."""

import os
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

DATABASE_SSL_MODES = frozenset(
    {"disable", "prefer", "require", "verify-ca", "verify-full"}
)


class DatabaseConfigurationError(ValueError):
    """Configuration error whose message never contains a connection URL."""


@dataclass(frozen=True, slots=True)
class DatabaseSettings:
    url: str
    pool_max: int = 5
    statement_timeout_ms: int = 5_000
    ssl_mode: str = "require"

    @classmethod
    def from_environment(cls, *, url_variable: str = "DB_URL") -> "DatabaseSettings":
        url = os.environ.get(url_variable, "")
        if not url:
            raise DatabaseConfigurationError(f"{url_variable} is required for this profile")
        pool_max = _positive_int("DB_POOL_MAX", default=5, maximum=50)
        statement_timeout = _positive_int("DB_STATEMENT_TIMEOUT_MS", default=5_000, maximum=300_000)
        settings = cls(
            url=url,
            pool_max=pool_max,
            statement_timeout_ms=statement_timeout,
            ssl_mode=os.environ.get("DB_SSL_MODE", "require"),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        parsed = urlsplit(self.url)
        if parsed.scheme != "postgresql+psycopg":
            raise DatabaseConfigurationError("database URL must use postgresql+psycopg")
        if not parsed.hostname or not parsed.path.strip("/"):
            raise DatabaseConfigurationError("database URL requires host and database name")
        if self.ssl_mode not in DATABASE_SSL_MODES:
            raise DatabaseConfigurationError("DB_SSL_MODE is unsupported")
        query = parse_qs(parsed.query, keep_blank_values=True)
        if set(query) - {"sslmode"} or len(query.get("sslmode", [])) > 1:
            raise DatabaseConfigurationError("database URL has unsupported query parameters")
        if query.get("sslmode") and query["sslmode"][0] != self.ssl_mode:
            raise DatabaseConfigurationError("database URL sslmode conflicts with DB_SSL_MODE")

    def __repr__(self) -> str:
        return (
            "DatabaseSettings(url='[REDACTED]', "
            f"pool_max={self.pool_max}, statement_timeout_ms={self.statement_timeout_ms}, "
            f"ssl_mode={self.ssl_mode!r})"
        )


def _positive_int(name: str, *, default: int, maximum: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise DatabaseConfigurationError(f"{name} must be an integer") from exc
    if not 1 <= value <= maximum:
        raise DatabaseConfigurationError(f"{name} is outside the allowed range")
    return value

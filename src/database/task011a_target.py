"""Shared fail-closed target rules for the TASK-011A controlled test database."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from ipaddress import AddressValueError, IPv4Address
from urllib.parse import parse_qsl, urlsplit

from database.config import DATABASE_SSL_MODES

TASK011A_EXPECTED_HOST = "127.0.0.1"
TASK011A_EXPECTED_DATABASE = "imaging_business_test"
TASK011A_ALLOWED_SSL_MODES = DATABASE_SSL_MODES
_ROLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


class Task011aDatabaseTargetError(ValueError):
    """A fixed-code target failure that never contains a connection value."""


@dataclass(frozen=True, slots=True)
class Task011aDatabaseTarget:
    migration_url: str = field(repr=False)
    runtime_url: str = field(repr=False)
    runtime_role: str = field(repr=False)

    def __repr__(self) -> str:
        return (
            "Task011aDatabaseTarget(migration_url='[REDACTED]', "
            "runtime_url='[REDACTED]', runtime_role='[REDACTED]')"
        )


def validate_task011a_database_url(value: str) -> str:
    """Return an exact controlled URL after applying the migration-gate rules."""

    parsed = urlsplit(value)
    try:
        query = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
        _port = parsed.port
    except ValueError:
        raise Task011aDatabaseTargetError(
            "TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED"
        ) from None
    query_allowed = not query or (
        len(query) == 1
        and query[0][0] == "sslmode"
        and query[0][1] in TASK011A_ALLOWED_SSL_MODES
    )
    if (
        parsed.scheme != "postgresql+psycopg"
        or parsed.hostname != TASK011A_EXPECTED_HOST
        or parsed.path.strip("/") != TASK011A_EXPECTED_DATABASE
        or not query_allowed
        or bool(parsed.fragment)
    ):
        raise Task011aDatabaseTargetError(
            "TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED"
        )
    return value


def validate_task011a_runtime_role(value: str) -> str:
    if not _ROLE_PATTERN.fullmatch(value):
        raise Task011aDatabaseTargetError(
            "TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED"
        )
    return value


def validate_task011a_connected_target(
    database_name: object,
    server_address: object,
) -> None:
    """Validate values returned by current_database() and host(inet_server_addr())."""

    try:
        address = IPv4Address("" if server_address is None else str(server_address))
    except AddressValueError:
        address = None
    if (
        database_name != TASK011A_EXPECTED_DATABASE
        or address != IPv4Address(TASK011A_EXPECTED_HOST)
    ):
        raise Task011aDatabaseTargetError(
            "TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED"
        )


def validate_task011a_database_target(
    *,
    migration_url: str,
    runtime_url: str,
    runtime_role: str,
) -> Task011aDatabaseTarget:
    return Task011aDatabaseTarget(
        migration_url=validate_task011a_database_url(migration_url),
        runtime_url=validate_task011a_database_url(runtime_url),
        runtime_role=validate_task011a_runtime_role(runtime_role),
    )


def task011a_effective_ssl_mode(value: str) -> str:
    """Return the validated URL's explicit sslmode, or the controlled default."""

    validated = validate_task011a_database_url(value)
    query = parse_qsl(urlsplit(validated).query, keep_blank_values=True)
    return query[0][1] if query else "require"


def resolve_task011a_database_ssl_mode(target: Task011aDatabaseTarget) -> str:
    """Require migration and runtime targets to use one effective SSL mode."""

    migration_mode = task011a_effective_ssl_mode(target.migration_url)
    runtime_mode = task011a_effective_ssl_mode(target.runtime_url)
    if migration_mode != runtime_mode:
        raise Task011aDatabaseTargetError(
            "TASK011A_CONTROLLED_TEST_DATABASE_REQUIRED"
        )
    return migration_mode

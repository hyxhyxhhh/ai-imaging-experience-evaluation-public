"""Shared primitives for the formal contracts v1 namespace."""

import json
from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, Field, JsonValue

from contracts.base import CamelModel

CONTRACT_SCHEMA_VERSION = "contracts.v1"
MAX_CONTRACT_BYTES = 128_000

Identifier = Annotated[
    str,
    Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"),
]
ShortCode = Annotated[
    str,
    Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"),
]
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
PermissionScopeId = Identifier


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must include a timezone offset")
    return value.astimezone(UTC)


AwareDatetime = Annotated[datetime, AfterValidator(_aware)]


def reject_private_reasoning_markup(value: str) -> str:
    """Reject provider-private reasoning markers from persistable public text."""

    normalized = value.casefold()
    if "<think" in normalized or "</think>" in normalized:
        raise ValueError("public text cannot contain private reasoning markup")
    return value


class ContractV1Model(CamelModel):
    """Base for formal v1 contracts; Demo DTOs intentionally do not inherit it."""


def canonical_json_bytes(value: object) -> bytes:
    """Return deterministic UTF-8 JSON bytes used by size and integrity gates."""

    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def validate_json_size(
    value: JsonValue | dict[str, JsonValue] | list[JsonValue],
    *,
    maximum: int = MAX_CONTRACT_BYTES,
) -> None:
    if len(canonical_json_bytes(value)) > maximum:
        raise ValueError(f"contract JSON exceeds {maximum} bytes")

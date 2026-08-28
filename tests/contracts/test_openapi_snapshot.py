"""OpenAPI is a checked-in bridge from Pydantic to generated TypeScript types."""

import json
from pathlib import Path
from typing import Any, cast

from apps.api.formal_app import create_formal_openapi_app
from scripts.export_openapi import render_openapi

OPENAPI_PATH = Path("apps/web/openapi.json")


def test_checked_in_openapi_matches_fastapi_contract() -> None:
    checked_in_bytes = OPENAPI_PATH.read_bytes()
    assert checked_in_bytes == render_openapi()
    assert checked_in_bytes.endswith(b"\n")
    assert b"\r" not in checked_in_bytes
    checked_in = cast(dict[str, Any], json.loads(checked_in_bytes))
    assert checked_in == create_formal_openapi_app().openapi(), (
        "OpenAPI snapshot is stale; run `uv run python scripts/export_openapi.py` "
        "and regenerate frontend types."
    )

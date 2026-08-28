"""Generate the offline-only seven-tool OpenAPI artifact."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps.api.dify_tool_app import create_dify_tool_openapi_app  # noqa: E402

OUTPUT = ROOT / "docs" / "api" / "dify-tools.openapi.json"


def render_dify_tool_openapi() -> bytes:
    document = create_dify_tool_openapi_app().openapi()
    document.pop("servers", None)
    document["x-runtime-openapi-exposed"] = False
    return (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def main() -> int:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_bytes(render_dify_tool_openapi())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

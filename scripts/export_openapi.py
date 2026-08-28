"""Export the FastAPI OpenAPI contract for deterministic frontend generation."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.formal_app import create_formal_openapi_app  # noqa: E402

OUTPUT = ROOT / "apps" / "web" / "openapi.json"


def render_openapi() -> bytes:
    document = create_formal_openapi_app().openapi()
    return (
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def main() -> None:
    OUTPUT.write_bytes(
        render_openapi(),
    )


if __name__ == "__main__":
    main()

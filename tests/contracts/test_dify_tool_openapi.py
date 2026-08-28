"""The offline Dify Tool contract is deterministic and runtime-safe."""

import json
from pathlib import Path

from apps.api.dify_tool_routes import DIFY_TOOL_PATHS
from scripts.export_dify_tool_openapi import render_dify_tool_openapi

ARTIFACT = Path("docs/api/dify-tools.openapi.json")


def test_dify_tool_openapi_is_deterministic_and_tracked() -> None:
    first = render_dify_tool_openapi()
    second = render_dify_tool_openapi()

    assert first == second
    assert ARTIFACT.read_bytes() == first


def test_dify_tool_openapi_has_only_seven_secured_posts_and_no_runtime_server() -> None:
    document = json.loads(render_dify_tool_openapi())

    assert set(document["paths"]) == set(DIFY_TOOL_PATHS)
    assert all(set(path_item) == {"post"} for path_item in document["paths"].values())
    assert all(
        path_item["post"]["security"] == [{"DifyToolBearer": []}]
        for path_item in document["paths"].values()
    )
    assert document["components"]["securitySchemes"]["DifyToolBearer"] == {
        "description": "独立于 Dify App Key 和浏览器凭据的服务端工具 Bearer token。",
        "scheme": "bearer",
        "type": "http",
    }
    assert document["x-runtime-openapi-exposed"] is False
    assert "servers" not in document
    serialized = json.dumps(document, ensure_ascii=False).casefold()
    for forbidden in (
        "dify-service.example.com",
        "dify.example.com",
        "authorization: bearer",
        "local_mvp_auth_token",
        "dify_api_key",
        "synthetic",
        "83/100",
    ):
        assert forbidden not in serialized

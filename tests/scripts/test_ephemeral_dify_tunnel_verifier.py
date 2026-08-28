"""Offline, side-effect-free tests for the TASK-005C tunnel verifier."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from scripts import verify_ephemeral_dify_tunnel as verifier

TOKEN = "t" * 40
PUBLIC_URL = "https://safe-fixture.trycloudflare.com"


def _write_live_state(path: Path, **overrides: object) -> None:
    state: dict[str, object] = {
        "createdAt": "2026-08-10T00:00:00+00:00",
        "executable": "C:/tools/cloudflared.exe",
        "pid": 4321,
        "publicUrl": PUBLIC_URL,
        "target": verifier.TARGET,
    }
    state.update(overrides)
    path.write_text(json.dumps(state), encoding="utf-8")


def _client(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(transport=handler, timeout=0.1)


def test_tool_url_boundary_requires_clean_base_and_single_leading_slash() -> None:
    path = verifier.TOOL_PATHS[0]
    combined = verifier.compose_tool_url(PUBLIC_URL, path)
    assert combined == PUBLIC_URL + path
    assert "//" not in combined.partition("://")[2]

    for base_url, tool_path in (
        (PUBLIC_URL + "/", path),
        (PUBLIC_URL, path.removeprefix("/")),
        (PUBLIC_URL, "/" + path),
        (PUBLIC_URL, path.replace("/dify-tools/", "//dify-tools/")),
        (PUBLIC_URL, path + "?query=forbidden"),
    ):
        with pytest.raises(
            verifier.VerificationFailure,
            match="TOOL_URL_BOUNDARY_INVALID",
        ):
            verifier.compose_tool_url(base_url, tool_path)


def _write_revoked_state(path: Path) -> None:
    path.write_text(
        json.dumps({"publicUrl": PUBLIC_URL, "target": verifier.TARGET}),
        encoding="utf-8",
    )


class _UnreadableBody(httpx.SyncByteStream):
    def __init__(self) -> None:
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        raise AssertionError("revocation verifier must not read the response body")

    def close(self) -> None:
        self.closed = True


def test_live_verifier_uses_only_wrong_token_route_probes(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    _write_live_state(state_path)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path in verifier.TOOL_PATHS and request.method == "POST":
            assert request.headers["authorization"] != f"Bearer {TOKEN}"
            assert "origin" not in request.headers
            assert request.content == b"{}"
            return httpx.Response(401, headers={"Cache-Control": "no-store"})
        return httpx.Response(404)

    with _client(httpx.MockTransport(handler)) as client:
        verifier.verify_live(
            state_path=state_path,
            token=TOKEN,
            client=client,
            process_matches=lambda state: state.pid == 4321,
        )
    assert [request.url.path for request in requests if request.method == "POST"] == [
        *verifier.TOOL_PATHS,
        *verifier.DENIED_PATHS,
    ]
    assert [request.url.path for request in requests if request.method == "GET"] == list(
        verifier.DENIED_PATHS
    )


@pytest.mark.parametrize(
    ("state_override", "error_code"),
    [
        ({"publicUrl": "https://attacker.example"}, "TUNNEL_STATE_INVALID"),
        ({"target": "http://127.0.0.1:8000"}, "TUNNEL_STATE_INVALID"),
        ({"executable": "C:/tools/python.exe"}, "TUNNEL_STATE_INVALID"),
        ({"pid": 0}, "TUNNEL_STATE_INVALID"),
    ],
)
def test_live_verifier_rejects_bad_state_without_network(
    tmp_path: Path,
    state_override: dict[str, object],
    error_code: str,
) -> None:
    state_path = tmp_path / "state.json"
    _write_live_state(state_path, **state_override)
    with pytest.raises(verifier.VerificationFailure, match=error_code):
        verifier.verify_live(
            state_path=state_path,
            token=TOKEN,
            process_matches=lambda _state: True,
        )


def test_live_verifier_fails_closed_for_missing_state_and_process_mismatch(
    tmp_path: Path,
) -> None:
    with pytest.raises(verifier.VerificationFailure, match="TUNNEL_STATE_MISSING"):
        verifier.verify_live(state_path=tmp_path / "missing.json", token=TOKEN)
    state_path = tmp_path / "state.json"
    _write_live_state(state_path)
    with pytest.raises(verifier.VerificationFailure, match="TUNNEL_PROCESS_MISMATCH"):
        verifier.verify_live(
            state_path=state_path,
            token=TOKEN,
            process_matches=lambda _state: False,
        )


@pytest.mark.parametrize(
    ("tool_status", "cache_control", "expected"),
    [
        (404, "no-store", "TOOL_ROUTE_BOUNDARY_INVALID"),
        (401, "public", "TOOL_CACHE_BOUNDARY_INVALID"),
    ],
)
def test_live_verifier_detects_wrong_route_or_cache_boundary(
    tmp_path: Path,
    tool_status: int,
    cache_control: str,
    expected: str,
) -> None:
    state_path = tmp_path / "state.json"
    _write_live_state(state_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in verifier.TOOL_PATHS:
            return httpx.Response(tool_status, headers={"Cache-Control": cache_control})
        return httpx.Response(404)

    with _client(httpx.MockTransport(handler)) as client, pytest.raises(
        verifier.VerificationFailure, match=expected
    ):
        verifier.verify_live(
            state_path=state_path,
            token=TOKEN,
            client=client,
            process_matches=lambda _state: True,
        )


def test_live_verifier_rejects_exposed_denied_route(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    _write_live_state(state_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in verifier.TOOL_PATHS:
            return httpx.Response(401, headers={"Cache-Control": "no-store"})
        return httpx.Response(200)

    with _client(httpx.MockTransport(handler)) as client, pytest.raises(
        verifier.VerificationFailure, match="NON_TOOL_ROUTE_EXPOSED"
    ):
        verifier.verify_live(
            state_path=state_path,
            token=TOKEN,
            client=client,
            process_matches=lambda _state: True,
        )


def test_live_verifier_rejects_proxy_that_authenticates_non_tool_posts(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "state.json"
    _write_live_state(state_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(401, headers={"Cache-Control": "no-store"})
        return httpx.Response(404)

    with _client(httpx.MockTransport(handler)) as client, pytest.raises(
        verifier.VerificationFailure, match="NON_TOOL_ROUTE_EXPOSED"
    ):
        verifier.verify_live(
            state_path=state_path,
            token=TOKEN,
            client=client,
            process_matches=lambda _state: True,
        )


def test_live_verifier_maps_timeout_to_redacted_error(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    _write_live_state(state_path)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("sensitive upstream detail", request=request)

    with _client(httpx.MockTransport(handler)) as client, pytest.raises(
        verifier.VerificationFailure
    ) as raised:
        verifier.verify_live(
            state_path=state_path,
            token=TOKEN,
            client=client,
            process_matches=lambda _state: True,
        )
    assert raised.value.code == "TUNNEL_PROBE_TIMEOUT"
    assert "sensitive" not in str(raised.value)
    assert PUBLIC_URL not in str(raised.value)


def test_stopped_verifier_accepts_only_strict_cloudflare_no_origin_530(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "revoked.json"
    _write_revoked_state(state_path)
    body = _UnreadableBody()

    def revoked(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            530,
            headers={
                "Server": "Cloudflare",
                "Cache-Control": "max-age=0, no-store",
                "Content-Type": "text/html; charset=UTF-8",
            },
            stream=body,
        )

    with _client(httpx.MockTransport(revoked)) as client:
        verifier.verify_stopped(state_path=state_path, client=client)
    assert body.closed is True


@pytest.mark.parametrize(
    "headers",
    [
        {"Cache-Control": "no-store", "Content-Type": "text/html"},
        {
            "Server": "origin",
            "Cache-Control": "no-store",
            "Content-Type": "text/html",
        },
        {
            "Server": "cloudflare, origin",
            "Cache-Control": "no-store",
            "Content-Type": "text/html",
        },
        {"Server": "cloudflare", "Content-Type": "text/html"},
        {
            "Server": "cloudflare",
            "Cache-Control": "x-no-store",
            "Content-Type": "text/html",
        },
        {
            "Server": "cloudflare",
            "Cache-Control": "no-store=forged",
            "Content-Type": "text/html",
        },
        {"Server": "cloudflare", "Cache-Control": "no-store"},
        {
            "Server": "cloudflare",
            "Cache-Control": "no-store",
            "Content-Type": "application/json",
        },
    ],
)
def test_stopped_verifier_rejects_530_with_missing_or_spoofed_metadata(
    tmp_path: Path,
    headers: dict[str, str],
) -> None:
    state_path = tmp_path / "revoked.json"
    _write_revoked_state(state_path)

    with _client(
        httpx.MockTransport(lambda _request: httpx.Response(530, headers=headers))
    ) as client, pytest.raises(
        verifier.VerificationFailure, match="REVOKED_TUNNEL_STILL_REACHABLE"
    ):
        verifier.verify_stopped(state_path=state_path, client=client)


@pytest.mark.parametrize("status", [401, 404, 500, 503])
def test_stopped_verifier_rejects_non_530_even_with_cloudflare_headers(
    tmp_path: Path,
    status: int,
) -> None:
    state_path = tmp_path / "revoked.json"
    _write_revoked_state(state_path)
    headers = {
        "Server": "cloudflare",
        "Cache-Control": "no-store",
        "Content-Type": "text/html",
    }

    with _client(
        httpx.MockTransport(
            lambda _request: httpx.Response(status, headers=headers)
        )
    ) as client, pytest.raises(
        verifier.VerificationFailure, match="REVOKED_TUNNEL_STILL_REACHABLE"
    ):
        verifier.verify_stopped(state_path=state_path, client=client)


@pytest.mark.parametrize("error_kind", ["network", "timeout"])
def test_stopped_verifier_preserves_unreachable_success(
    tmp_path: Path,
    error_kind: str,
) -> None:
    state_path = tmp_path / "revoked.json"
    _write_revoked_state(state_path)

    def unreachable(request: httpx.Request) -> httpx.Response:
        if error_kind == "network":
            raise httpx.ConnectError("sensitive network detail", request=request)
        raise httpx.ReadTimeout("sensitive timeout detail", request=request)

    with _client(httpx.MockTransport(unreachable)) as client:
        verifier.verify_stopped(state_path=state_path, client=client)


def test_cli_output_never_contains_url_or_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(verifier, "STATE_PATH", tmp_path / "missing.json")
    monkeypatch.setenv("DIFY_TOOL_API_TOKEN", TOKEN)
    assert verifier.main([]) == 2
    output = capsys.readouterr().out
    assert TOKEN not in output
    assert "https://" not in output

"""Verify the ignored TASK-005C quick-tunnel state without exposing secrets.

The live probe deliberately uses an invalid Bearer token. A 401 response proves
that each allowlisted POST route reaches the isolated ingress without executing
any business capability or writing PostgreSQL facts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / "artifacts" / "task-005c"
STATE_PATH = STATE_DIR / "tunnel-state.json"
REVOKED_STATE_PATH = STATE_DIR / "revoked-tunnel-state.json"
TARGET = "http://127.0.0.1:8040"
URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com\Z")
TOOL_PATHS = (
    "/api/v1/dify-tools/context_read",
    "/api/v1/dify-tools/run_analyze",
    "/api/v1/dify-tools/score_query",
    "/api/v1/dify-tools/comparison_query",
    "/api/v1/dify-tools/score_explain",
    "/api/v1/dify-tools/quality_query",
    "/api/v1/dify-tools/report_facts",
)
DENIED_PATHS = (
    "/health",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/api/v1/health/live",
    "/api/v1/conversations",
    "/chat",
    "/arbitrary-route",
)
REVOKED_EDGE_STATUS = 530
REVOKED_EDGE_SERVER = "cloudflare"
REVOKED_EDGE_CONTENT_TYPE = "text/html"
LIVE_VERIFICATION_PASSED = (
    "TASK-005C tunnel boundary verification passed; no URL or token was emitted."
)


@dataclass(frozen=True)
class TunnelState:
    public_url: str
    executable: Path
    pid: int
    target: str


class VerificationFailure(RuntimeError):
    """A stable failure that is safe to expose to an operator."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def verify_live(
    *,
    state_path: Path = STATE_PATH,
    token: str,
    client: httpx.Client | None = None,
    process_matches: Callable[[TunnelState], bool] | None = None,
) -> None:
    state = _read_live_state(state_path)
    if not _valid_token(token):
        raise VerificationFailure("TOKEN_CONFIGURATION_INVALID")
    if not (process_matches or _process_matches)(state):
        raise VerificationFailure("TUNNEL_PROCESS_MISMATCH")
    owned_client = client is None
    active_client = client or httpx.Client(timeout=httpx.Timeout(3.0))
    invalid_token = "invalid-" + hashlib.sha256(token.encode("utf-8")).hexdigest()
    headers = {
        "Authorization": f"Bearer {invalid_token}",
        "Content-Type": "application/json",
        "Content-Encoding": "identity",
    }
    try:
        for path in TOOL_PATHS:
            response = active_client.post(
                compose_tool_url(state.public_url, path),
                headers=headers,
                content=b"{}",
            )
            if response.status_code != 401:
                raise VerificationFailure("TOOL_ROUTE_BOUNDARY_INVALID")
            if response.headers.get("cache-control", "").casefold() != "no-store":
                raise VerificationFailure("TOOL_CACHE_BOUNDARY_INVALID")
        for path in DENIED_PATHS:
            for method in ("GET", "POST"):
                response = active_client.request(
                    method,
                    compose_tool_url(state.public_url, path),
                    headers=headers if method == "POST" else None,
                    content=b"{}" if method == "POST" else None,
                )
                if response.status_code != 404:
                    raise VerificationFailure("NON_TOOL_ROUTE_EXPOSED")
    except httpx.TimeoutException as error:
        raise VerificationFailure("TUNNEL_PROBE_TIMEOUT") from error
    except httpx.HTTPError as error:
        raise VerificationFailure("TUNNEL_PROBE_FAILED") from error
    finally:
        if owned_client:
            close = getattr(active_client, "close", None)
            if callable(close):
                close()


def verify_stopped(
    *,
    state_path: Path = REVOKED_STATE_PATH,
    client: httpx.Client | None = None,
) -> None:
    raw = _read_json_object(state_path, "REVOKED_STATE_MISSING")
    public_url = raw.get("publicUrl")
    target = raw.get("target")
    if not isinstance(public_url, str) or not URL_PATTERN.fullmatch(public_url):
        raise VerificationFailure("REVOKED_STATE_INVALID")
    if target != TARGET:
        raise VerificationFailure("REVOKED_TARGET_INVALID")
    owned_client = client is None
    active_client = client or httpx.Client(timeout=httpx.Timeout(3.0))
    try:
        with active_client.stream(
            "POST",
            compose_tool_url(public_url, TOOL_PATHS[0]),
            headers={"Authorization": "Bearer invalid-revocation-probe"},
            content=b"{}",
        ) as response:
            if _is_cloudflare_revoked_response(response):
                return
    except (httpx.TimeoutException, httpx.NetworkError):
        return
    finally:
        if owned_client:
            close = getattr(active_client, "close", None)
            if callable(close):
                close()
    raise VerificationFailure("REVOKED_TUNNEL_STILL_REACHABLE")


def _is_cloudflare_revoked_response(response: httpx.Response) -> bool:
    server = response.headers.get("server", "").strip().casefold()
    content_type = (
        response.headers.get("content-type", "").partition(";")[0].strip().casefold()
    )
    cache_directives = {
        directive.strip().casefold()
        for directive in response.headers.get("cache-control", "").split(",")
        if directive.strip()
    }
    return (
        response.status_code == REVOKED_EDGE_STATUS
        and server == REVOKED_EDGE_SERVER
        and content_type == REVOKED_EDGE_CONTENT_TYPE
        and "no-store" in cache_directives
    )


def compose_tool_url(base_url: str, tool_path: str) -> str:
    """Compose one approved URL without tolerating a host/path double slash."""

    if (
        not URL_PATTERN.fullmatch(base_url)
        or base_url.endswith("/")
        or not tool_path.startswith("/")
        or tool_path.startswith("//")
        or "//" in tool_path[1:]
        or any(marker in tool_path for marker in ("?", "#", "\\", "\x00"))
    ):
        raise VerificationFailure("TOOL_URL_BOUNDARY_INVALID")
    combined = base_url + tool_path
    scheme, separator, authority_and_path = combined.partition("://")
    if scheme != "https" or separator != "://" or "//" in authority_and_path:
        raise VerificationFailure("TOOL_URL_BOUNDARY_INVALID")
    return combined


def _read_live_state(path: Path) -> TunnelState:
    raw = _read_json_object(path, "TUNNEL_STATE_MISSING")
    allowed = {"createdAt", "executable", "pid", "publicUrl", "target"}
    if set(raw) != allowed:
        raise VerificationFailure("TUNNEL_STATE_INVALID")
    public_url = raw.get("publicUrl")
    executable = raw.get("executable")
    pid = raw.get("pid")
    target = raw.get("target")
    if (
        not isinstance(public_url, str)
        or not URL_PATTERN.fullmatch(public_url)
        or not isinstance(executable, str)
        or Path(executable).name.casefold() not in {"cloudflared", "cloudflared.exe"}
        or not isinstance(pid, int)
        or isinstance(pid, bool)
        or pid <= 0
        or target != TARGET
    ):
        raise VerificationFailure("TUNNEL_STATE_INVALID")
    return TunnelState(
        public_url=public_url,
        executable=Path(executable).resolve(),
        pid=pid,
        target=target,
    )


def _read_json_object(path: Path, missing_code: str) -> dict[str, object]:
    if not path.is_file():
        raise VerificationFailure(missing_code)
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise VerificationFailure("TUNNEL_STATE_INVALID") from error
    if not isinstance(raw, dict):
        raise VerificationFailure("TUNNEL_STATE_INVALID")
    return raw


def _valid_token(token: str) -> bool:
    return len(token.encode("utf-8")) >= 32 and "\r" not in token and "\n" not in token


def _process_matches(state: TunnelState) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(state.pid, 0)
        except OSError:
            return False
        return True
    inspected = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            (
                "$p=Get-CimInstance Win32_Process -Filter 'ProcessId="
                f"{state.pid}' -ErrorAction SilentlyContinue; "
                "if($p){$p | Select-Object ExecutablePath,CommandLine "
                "| ConvertTo-Json -Compress}"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=3,
    )
    if inspected.returncode != 0 or not inspected.stdout.strip():
        return False
    try:
        process_info = json.loads(inspected.stdout)
    except json.JSONDecodeError:
        return False
    actual_path = process_info.get("ExecutablePath")
    command_line = process_info.get("CommandLine")
    return (
        isinstance(actual_path, str)
        and Path(actual_path).resolve() == state.executable
        and isinstance(command_line, str)
        and state.target in command_line
        and " tunnel " in f" {command_line.casefold()} "
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the isolated TASK-005C tunnel.")
    parser.add_argument("--expect-stopped", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.expect_stopped:
            verify_stopped(state_path=REVOKED_STATE_PATH)
        else:
            verify_live(
                state_path=STATE_PATH,
                token=os.environ.get("DIFY_TOOL_API_TOKEN", ""),
            )
    except VerificationFailure as error:
        print(f"TASK-005C tunnel verification failed: {error.code}")
        return 2
    print(LIVE_VERIFICATION_PASSED)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Launch the formal API and same-origin Web proxy with one server-only token."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = ROOT / "apps" / "web"
VITE_ENTRY = WEB_ROOT / "node_modules" / "vite" / "bin" / "vite.js"
WORKSPACE_PROFILES = frozenset({"local_mvp", "local_mvp_dify"})


def _workspace_profile_allowed(profile: str | None) -> bool:
    return profile in WORKSPACE_PROFILES


def _web_environment(source: dict[str, str], *, api_port: str) -> dict[str, str]:
    """Keep database/provider credentials out of the Node proxy process."""
    blocked_prefixes = (
        "DB_",
        "TEST_DATABASE_",
        "DIFY_",
        "TRANAI_",
        "AWS_",
        "AZURE_",
        "OPENAI_",
    )
    blocked_fragments = ("PASSWORD", "SECRET", "PRIVATE_KEY", "API_KEY")
    filtered = {
        key: value
        for key, value in source.items()
        if not key.upper().startswith(blocked_prefixes)
        and not any(fragment in key.upper() for fragment in blocked_fragments)
        and key != "LOCAL_MVP_AUTH_TOKEN"
    }
    filtered["LOCAL_MVP_AUTH_TOKEN"] = source["LOCAL_MVP_AUTH_TOKEN"]
    filtered["FORMAL_API_PORT"] = api_port
    return filtered


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main() -> int:
    environment = os.environ.copy()
    token = environment.get("LOCAL_MVP_AUTH_TOKEN", "")
    api_port = environment.get("LOCAL_MVP_PORT", "8000")
    if not _workspace_profile_allowed(environment.get("APP_ENV")) or len(token) < 32:
        print("Local MVP workspace blocked: explicit profile and server token required.")
        return 2
    if not api_port.isdecimal() or not 1 <= int(api_port) <= 65_535:
        print("Local MVP workspace blocked: API port is invalid.")
        return 2
    node = shutil.which("node.exe") or shutil.which("node")
    if node is None or not VITE_ENTRY.is_file():
        print("Local MVP workspace blocked: frozen Web dependencies are unavailable.")
        return 2

    bootstrap = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "bootstrap_local_mvp.py")],
        cwd=ROOT,
        env=environment,
        check=False,
    )
    if bootstrap.returncode != 0:
        return bootstrap.returncode

    api_process = subprocess.Popen(
        [sys.executable, str(ROOT / "scripts" / "run_local_mvp.py")],
        cwd=ROOT,
        env=environment,
    )
    web_process = subprocess.Popen(
        [node, str(VITE_ENTRY), "--host", "127.0.0.1", "--port", "5173"],
        cwd=WEB_ROOT,
        env=_web_environment(environment, api_port=api_port),
    )
    print("Formal API and Web proxy started on loopback.")
    print("Web: http://127.0.0.1:5173/chat")
    print(f"API: http://127.0.0.1:{api_port}/api/v1/health/ready")
    try:
        while True:
            api_code = api_process.poll()
            web_code = web_process.poll()
            if api_code is not None or web_code is not None:
                return api_code if api_code is not None else (web_code or 0)
            try:
                api_process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                continue
    except KeyboardInterrupt:
        return 0
    finally:
        _stop(web_process)
        _stop(api_process)


if __name__ == "__main__":
    raise SystemExit(main())

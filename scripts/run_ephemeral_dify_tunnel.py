"""Start an official cloudflared quick tunnel for the loopback-only Tool ingress.

The public URL and logs are written only below ignored ``artifacts/task-005c`` and
are never printed. This script does not start the Tool ingress itself.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / "artifacts" / "task-005c"
STATE_PATH = STATE_DIR / "tunnel-state.json"
LOG_PATH = STATE_DIR / "cloudflared.log"
TARGET = "http://127.0.0.1:8040"
TUNNEL_PROTOCOL = "http2"
URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def main() -> int:
    executable = shutil.which("cloudflared")
    if executable is None:
        print("cloudflared is not installed; use the official Cloudflare distribution.")
        return 2
    if STATE_PATH.exists():
        print("Tunnel state already exists; stop and revoke it before starting another.")
        return 2
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    creation_flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    with LOG_PATH.open("w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            [
                executable,
                "tunnel",
                "--url",
                TARGET,
                "--protocol",
                TUNNEL_PROTOCOL,
                "--no-autoupdate",
                "--loglevel",
                "info",
                "--logfile",
                str(LOG_PATH),
            ],
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            creationflags=creation_flags,
        )
    public_url: str | None = None
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and process.poll() is None:
        time.sleep(0.2)
        if LOG_PATH.exists():
            match = URL_PATTERN.search(LOG_PATH.read_text(encoding="utf-8", errors="ignore"))
            if match is not None:
                public_url = match.group(0)
                break
    if public_url is None:
        process.terminate()
        process.wait(timeout=10)
        print("Tunnel did not become ready; inspect the ignored local log.")
        return 3
    state = {
        "createdAt": datetime.now(UTC).isoformat(),
        "executable": str(Path(executable).resolve()),
        "pid": process.pid,
        "publicUrl": public_url,
        "target": TARGET,
    }
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    STATE_PATH.with_name("revoked-tunnel-state.json").unlink(missing_ok=True)
    if sys.platform != "win32":
        os.chmod(STATE_PATH, 0o600)
    print("Tunnel is ready; URL is stored only in the ignored TASK-005C state file.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

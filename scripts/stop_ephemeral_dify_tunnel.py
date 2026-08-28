"""Revoke the exact TASK-005C cloudflared process and remove local state."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / "artifacts" / "task-005c"
STATE_PATH = STATE_DIR / "tunnel-state.json"
LOG_PATH = STATE_DIR / "cloudflared.log"


def main() -> int:
    if not STATE_PATH.exists():
        print("No TASK-005C tunnel state exists.")
        return 0
    raw = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    pid = raw.get("pid")
    executable = raw.get("executable")
    target = raw.get("target")
    if (
        not isinstance(pid, int)
        or pid <= 0
        or not isinstance(executable, str)
        or Path(executable).name.casefold() not in {"cloudflared", "cloudflared.exe"}
        or target != "http://127.0.0.1:8040"
    ):
        print("Tunnel state failed validation; no process was stopped.")
        return 2
    try:
        if sys.platform == "win32":
            inspected = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    (
                        "$p=Get-CimInstance Win32_Process -Filter 'ProcessId="
                        f"{pid}' -ErrorAction SilentlyContinue; "
                        "if($p){$p | Select-Object ExecutablePath,CommandLine "
                        "| ConvertTo-Json -Compress}"
                    ),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if inspected.returncode != 0:
                print("Tunnel process identity could not be verified; state was retained.")
                return 3
            if not inspected.stdout.strip():
                if not _remove_local_state(raw):
                    return 3
                print("Recorded tunnel process is no longer running; local state was removed.")
                return 0
            process_info = json.loads(inspected.stdout)
            actual_path = process_info.get("ExecutablePath")
            command_line = process_info.get("CommandLine")
            if (
                not isinstance(actual_path, str)
                or Path(actual_path).resolve() != Path(executable).resolve()
                or not isinstance(command_line, str)
                or "http://127.0.0.1:8040" not in command_line
            ):
                print("PID no longer belongs to the recorded tunnel; no process was stopped.")
                return 2
            completed = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                check=False,
                capture_output=True,
                text=True,
            )
            if completed.returncode not in {0, 128}:
                print("Tunnel process could not be revoked; state was retained.")
                return 3
        else:
            os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    if not _remove_local_state(raw):
        return 3
    print("TASK-005C tunnel was revoked and ignored local state was removed.")
    return 0


def _remove_local_state(raw: dict[str, object]) -> bool:
    for attempt in range(20):
        try:
            LOG_PATH.unlink(missing_ok=True)
            break
        except PermissionError:
            if attempt == 19:
                print("Tunnel log is still locked; state was retained for a safe retry.")
                return False
            time.sleep(0.1)
    _write_revoked_state(raw)
    STATE_PATH.unlink(missing_ok=True)
    return True


def _write_revoked_state(raw: dict[str, object]) -> None:
    public_url = raw.get("publicUrl")
    target = raw.get("target")
    if not isinstance(public_url, str) or not isinstance(target, str):
        return
    revoked_state_path = STATE_PATH.with_name("revoked-tunnel-state.json")
    revoked_state_path.write_text(
        json.dumps(
            {
                "publicUrl": public_url,
                "revokedAt": datetime.now(UTC).isoformat(),
                "target": target,
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    if sys.platform != "win32":
        os.chmod(revoked_state_path, 0o600)


if __name__ == "__main__":
    raise SystemExit(main())

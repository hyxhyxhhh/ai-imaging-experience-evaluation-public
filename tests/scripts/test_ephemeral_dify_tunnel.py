"""Fail-closed lifecycle tests for the optional TASK-005C tunnel helper."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TextIO, cast

import pytest

from scripts import run_ephemeral_dify_tunnel as start_tunnel
from scripts import stop_ephemeral_dify_tunnel as stop_tunnel


def test_start_fails_closed_without_official_cloudflared(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(start_tunnel, "STATE_DIR", tmp_path)
    monkeypatch.setattr(start_tunnel, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(shutil, "which", lambda _: None)

    assert start_tunnel.main() == 2
    assert not (tmp_path / "state.json").exists()


def test_start_forces_http2_for_enterprise_network_compatibility(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "cloudflared.log"
    executable = tmp_path / "cloudflared.exe"
    captured: list[str] = []

    class FakeProcess:
        pid = 4242

        @staticmethod
        def poll() -> None:
            return None

    def fake_popen(command: list[str], **kwargs: object) -> FakeProcess:
        captured.extend(command)
        stdout = cast(TextIO, kwargs["stdout"])
        stdout.write("https://synthetic-tunnel.trycloudflare.com\n")
        stdout.flush()
        return FakeProcess()

    monkeypatch.setattr(start_tunnel, "STATE_DIR", tmp_path)
    monkeypatch.setattr(start_tunnel, "STATE_PATH", state_path)
    monkeypatch.setattr(start_tunnel, "LOG_PATH", log_path)
    monkeypatch.setattr(shutil, "which", lambda _: str(executable))
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    assert start_tunnel.main() == 0
    assert captured[captured.index("--protocol") + 1] == "http2"
    assert state_path.exists()


def test_stop_never_kills_unverified_or_reused_windows_pid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "cloudflared.log"
    executable = tmp_path / "cloudflared.exe"
    state_path.write_text(
        json.dumps(
            {
                "pid": 4242,
                "executable": str(executable),
                "target": "http://127.0.0.1:8040",
            }
        ),
        encoding="utf-8",
    )
    log_path.write_text("ignored local log", encoding="utf-8")
    monkeypatch.setattr(stop_tunnel, "STATE_PATH", state_path)
    monkeypatch.setattr(stop_tunnel, "LOG_PATH", log_path)
    monkeypatch.setattr(sys, "platform", "win32")
    calls: list[list[str]] = []

    def no_process(command: list[str], **_: object) -> SimpleNamespace:
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", no_process)

    assert stop_tunnel.main() == 0
    assert len(calls) == 1
    assert calls[0][0] == "powershell.exe"
    assert not state_path.exists()
    assert not log_path.exists()


def test_stop_retains_state_when_pid_identity_does_not_match(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "cloudflared.log"
    executable = tmp_path / "cloudflared.exe"
    state_path.write_text(
        json.dumps(
            {
                "pid": 4343,
                "executable": str(executable),
                "target": "http://127.0.0.1:8040",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(stop_tunnel, "STATE_PATH", state_path)
    monkeypatch.setattr(stop_tunnel, "LOG_PATH", log_path)
    monkeypatch.setattr(sys, "platform", "win32")

    def reused_process(_: list[str], **__: object) -> SimpleNamespace:
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "ExecutablePath": str(tmp_path / "other.exe"),
                    "CommandLine": "other.exe --serve",
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", reused_process)

    assert stop_tunnel.main() == 2
    assert state_path.exists()


def test_stop_forces_verified_windows_process_and_removes_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "cloudflared.log"
    executable = tmp_path / "cloudflared.exe"
    state_path.write_text(
        json.dumps(
            {
                "pid": 4545,
                "executable": str(executable),
                "target": "http://127.0.0.1:8040",
            }
        ),
        encoding="utf-8",
    )
    log_path.write_text("ignored local log", encoding="utf-8")
    monkeypatch.setattr(stop_tunnel, "STATE_PATH", state_path)
    monkeypatch.setattr(stop_tunnel, "LOG_PATH", log_path)
    monkeypatch.setattr(sys, "platform", "win32")
    calls: list[list[str]] = []

    def verified_then_killed(command: list[str], **_: object) -> SimpleNamespace:
        calls.append(command)
        if command[0] == "powershell.exe":
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(
                    {
                        "ExecutablePath": str(executable),
                        "CommandLine": (
                            "cloudflared.exe tunnel --url http://127.0.0.1:8040"
                        ),
                    }
                ),
                stderr="",
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", verified_then_killed)

    assert stop_tunnel.main() == 0
    assert calls[1] == ["taskkill", "/PID", "4545", "/T", "/F"]
    assert not state_path.exists()
    assert not log_path.exists()


def test_stop_retains_state_when_log_is_still_locked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "cloudflared.log"
    executable = tmp_path / "cloudflared.exe"
    state_path.write_text(
        json.dumps(
            {
                "pid": 4646,
                "executable": str(executable),
                "target": "http://127.0.0.1:8040",
            }
        ),
        encoding="utf-8",
    )
    log_path.write_text("ignored local log", encoding="utf-8")
    monkeypatch.setattr(stop_tunnel, "STATE_PATH", state_path)
    monkeypatch.setattr(stop_tunnel, "LOG_PATH", log_path)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout="", stderr=""
        ),
    )
    monkeypatch.setattr(
        Path,
        "unlink",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(PermissionError),
    )
    monkeypatch.setattr("scripts.stop_ephemeral_dify_tunnel.time.sleep", lambda _: None)

    assert stop_tunnel.main() == 3
    assert state_path.exists()

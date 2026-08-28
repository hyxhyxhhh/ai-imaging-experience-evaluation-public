"""Two-phase process-restart smoke for the loopback formal API."""

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any, cast

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE = ROOT / "tmp" / "task004" / "restart-smoke.json"
PORT = int(os.environ.get("LOCAL_MVP_PORT", "8000"))
if not 1 <= PORT <= 65_535:
    raise RuntimeError("LOCAL_MVP_PORT is invalid")
BASE_URL = f"http://127.0.0.1:{PORT}"


def _client() -> httpx.Client:
    token = os.environ.get("LOCAL_MVP_AUTH_TOKEN", "")
    if len(token) < 32:
        raise RuntimeError("LOCAL_MVP_AUTH_TOKEN is not configured")
    return httpx.Client(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {token}"},
        timeout=5.0,
    )


def _checked_state_path(raw: str) -> Path:
    path = Path(raw).resolve()
    allowed = (ROOT / "tmp" / "task004").resolve()
    if not path.is_relative_to(allowed):
        raise RuntimeError("smoke state must remain under tmp/task004")
    return path


def _require(response: httpx.Response, status_code: int) -> dict[str, Any]:
    if response.status_code != status_code:
        raise RuntimeError(f"formal API smoke failed with HTTP {response.status_code}")
    return cast(dict[str, Any], response.json())


def create_phase(state_path: Path, *, idempotency_key: str) -> None:
    with _client() as client:
        ready = _require(client.get("/api/v1/health/ready"), 200)
        if ready.get("status") != "ready":
            raise RuntimeError("formal API is not ready")
        conversation = _require(
            client.post("/api/v1/conversations", json={"title": "Restart smoke"}), 201
        )["conversation"]
        conversation_id = conversation["id"]
        content = "Verify recoverable local MVP persistence"
        accepted = _require(
            client.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                headers={"Idempotency-Key": idempotency_key},
                json={"content": content},
            ),
            202,
        )
        command = _wait_for_terminal(client, accepted["statusUrl"])
        if command["status"] != "succeeded":
            raise RuntimeError("formal message command did not succeed")
        messages = _require(
            client.get(f"/api/v1/conversations/{conversation_id}/messages"), 200
        )
        events = client.get(f"/api/v1/conversations/{conversation_id}/events")
        if len(messages["items"]) != 2 or events.status_code != 200:
            raise RuntimeError("formal persisted resources are incomplete")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "conversationId": conversation_id,
                "commandId": accepted["commandId"],
                "content": content,
                "idempotencyKey": idempotency_key,
            },
            separators=(",", ":"),
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    print("Formal API pre-restart smoke passed.")


def restart_phase(state_path: Path) -> None:
    state = cast(dict[str, str], json.loads(state_path.read_text(encoding="utf-8")))
    conversation_id = state["conversationId"]
    with _client() as client:
        _require(client.get(f"/api/v1/conversations/{conversation_id}"), 200)
        messages = _require(
            client.get(f"/api/v1/conversations/{conversation_id}/messages"), 200
        )
        replay = _require(
            client.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                headers={"Idempotency-Key": state["idempotencyKey"]},
                json={"content": state["content"]},
            ),
            202,
        )
    if (
        len(messages["items"]) != 2
        or replay["idempotentReplay"] is not True
        or replay["commandId"] != state["commandId"]
    ):
        raise RuntimeError("formal API persistence or idempotency did not survive restart")
    print("Formal API post-restart smoke passed.")


def _wait_for_terminal(client: httpx.Client, status_url: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        command = _require(client.get(status_url), 200)
        if command["status"] in {"succeeded", "failed", "dead", "cancelled"}:
            return command
        time.sleep(0.1)
    raise RuntimeError("formal message command did not reach a terminal state")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("create", "restart"))
    parser.add_argument("--state-file", default=str(DEFAULT_STATE))
    parser.add_argument(
        "--idempotency-key",
        default="task004-process-restart-smoke",
        help="Synthetic key for the create phase; the saved state drives restart replay.",
    )
    arguments = parser.parse_args()
    state_path = _checked_state_path(arguments.state_file)
    if arguments.phase == "create":
        create_phase(state_path, idempotency_key=arguments.idempotency_key)
    else:
        restart_phase(state_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

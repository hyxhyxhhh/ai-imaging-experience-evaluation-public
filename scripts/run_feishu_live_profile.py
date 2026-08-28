"""Run the fixed TASK-011A local live profile phase transition."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.feishu_worker.live_e2e import (
        MESSAGE_E2E_DEMO_PREPARE_FAILED,
        MESSAGE_E2E_DEMO_READY,
        MESSAGE_E2E_DEMO_REPLAYED,
        MESSAGE_E2E_PREPARE_FAILED,
        MESSAGE_E2E_READY,
        MESSAGE_E2E_REPLAYED,
        MESSAGE_E2E_ROLLBACK_FAILED,
        MESSAGE_E2E_ROLLBACK_READY,
        MESSAGE_E2E_ROLLBACK_REPLAYED,
        PREPARE_MESSAGE_E2E_COMMAND,
        PREPARE_MESSAGE_E2E_DEMO_COMMAND,
        ROLLBACK_MESSAGE_E2E_COMMAND,
    )
    from apps.feishu_worker.live_profile import (
        PREPARE_CONNECTION_SMOKE_COMMAND,
        PREPARE_PREFLIGHT_COMMAND,
        PROFILE_CONNECTION_SMOKE_FAILED,
        PROFILE_CONNECTION_SMOKE_READY,
        PROFILE_CONNECTION_SMOKE_REPLAYED,
        PROFILE_PREFLIGHT_FAILED,
        PROFILE_PREFLIGHT_READY,
        PROFILE_PREFLIGHT_REPLAYED,
        FeishuLiveProfileTransitionError,
        launch_live_profile_transition,
        prepare_connection_smoke_profile,
        prepare_message_e2e_demo_profile,
        prepare_message_e2e_profile,
        prepare_preflight_profile,
        rollback_message_e2e_profile,
    )

    arguments = sys.argv[1:] if argv is None else argv
    operations: dict[str, tuple[Callable[[], str], str, str, str]] = {
        PREPARE_PREFLIGHT_COMMAND: (
            prepare_preflight_profile,
            PROFILE_PREFLIGHT_READY,
            PROFILE_PREFLIGHT_REPLAYED,
            PROFILE_PREFLIGHT_FAILED,
        ),
        PREPARE_CONNECTION_SMOKE_COMMAND: (
            prepare_connection_smoke_profile,
            PROFILE_CONNECTION_SMOKE_READY,
            PROFILE_CONNECTION_SMOKE_REPLAYED,
            PROFILE_CONNECTION_SMOKE_FAILED,
        ),
        PREPARE_MESSAGE_E2E_COMMAND: (
            prepare_message_e2e_profile,
            MESSAGE_E2E_READY,
            MESSAGE_E2E_REPLAYED,
            MESSAGE_E2E_PREPARE_FAILED,
        ),
        PREPARE_MESSAGE_E2E_DEMO_COMMAND: (
            prepare_message_e2e_demo_profile,
            MESSAGE_E2E_DEMO_READY,
            MESSAGE_E2E_DEMO_REPLAYED,
            MESSAGE_E2E_DEMO_PREPARE_FAILED,
        ),
        ROLLBACK_MESSAGE_E2E_COMMAND: (
            rollback_message_e2e_profile,
            MESSAGE_E2E_ROLLBACK_READY,
            MESSAGE_E2E_ROLLBACK_REPLAYED,
            MESSAGE_E2E_ROLLBACK_FAILED,
        ),
    }
    if len(arguments) == 2 and arguments[0] == "--inner" and arguments[1] in operations:
        operation, ready_status, replayed_status, failed_status = operations[arguments[1]]
        try:
            status = operation()
        except FeishuLiveProfileTransitionError:
            status = failed_status
        except Exception:
            status = failed_status
        if status not in {ready_status, replayed_status}:
            status = failed_status
        print(status)
        return 0 if status != failed_status else 2
    if len(arguments) != 1 or arguments[0] not in operations:
        print(PROFILE_PREFLIGHT_FAILED)
        return 2
    command = arguments[0]
    _, ready_status, replayed_status, failed_status = operations[command]
    try:
        result = launch_live_profile_transition(command)
    except Exception:
        print(failed_status)
        return 2
    if result.exit_code != 0 or result.status_code not in {
        ready_status,
        replayed_status,
    }:
        print(failed_status)
        return 2
    print(result.status_code)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())

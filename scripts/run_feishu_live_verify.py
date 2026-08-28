"""Launch the live verifier with the one approved ignored profile path."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from apps.feishu_worker.live_launcher import launch_live_verifier

    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print("FEISHU_LIVE_MODE_REQUIRED")
        return 2
    result = launch_live_verifier(arguments[0])
    print(result.status_code)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())

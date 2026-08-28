"""Internal Windows gate: do not spawn the target until its Job is attached."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) < 2 or arguments[0] != "--":
        return 2
    try:
        if sys.stdin.buffer.read(1) != b"1":
            return 2
        process = subprocess.Popen(
            arguments[1:],
            stdin=subprocess.DEVNULL,
            shell=False,
        )
        return process.wait()
    except BaseException:
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

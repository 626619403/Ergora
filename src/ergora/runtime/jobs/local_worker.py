"""Dedicated process owner for one bounded local command."""

import json
import os
import signal
import sys
import time
from pathlib import Path

from ergora.runtime import processes


def publish(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def main() -> None:
    request = json.load(sys.stdin)
    root = Path(request["directory"])
    deadline = request["deadline"]
    stop_reason = None

    def stopped():
        nonlocal stop_reason
        if stop_reason is None:
            if (root / "cancel").exists():
                stop_reason = "cancelled"
            elif time.monotonic() >= deadline:
                stop_reason = "timed_out"
        return stop_reason is not None

    supervised = sys.platform == "linux"
    if supervised:

        def stop(signum, frame):
            nonlocal stop_reason
            stop_reason = stop_reason or "cancelled"

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        publish(root / "owner.json", processes.identity(os.getpid()))
    result = processes.run(
        request["command"],
        Path(request["cwd"]),
        root / "output",
        None,
        deadline=None if supervised else deadline,
        supervised=supervised,
        record_lifecycle=supervised,
        stop_requested=stopped,
    )
    if result["status"] == "cancelled" and stop_reason:
        result["status"] = stop_reason
    publish(root / "result.json", result)


if __name__ == "__main__":
    main()

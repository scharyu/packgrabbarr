#!/usr/bin/env python3
"""
Dual-purpose heartbeat / healthcheck helper.

Import it to emit beats (`beat()`) from the long-running process, or run it
as a script — the Docker HEALTHCHECK entrypoint — to check the last beat is
still fresh, which proves the main loop is actually iterating, not just
that the process is alive.
"""
import os
import sys
import time

HEARTBEAT_FILE = os.environ.get("HEARTBEAT_FILE", "/tmp/heartbeat")
HEARTBEAT_MAX_AGE = float(os.environ.get("HEARTBEAT_MAX_AGE", "120"))


def beat(path: str = HEARTBEAT_FILE) -> None:
    """Atomically record the current time as the latest heartbeat."""
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        f.write(str(time.time()))
    os.replace(tmp, path)


def _is_fresh(path: str = HEARTBEAT_FILE, max_age: float = HEARTBEAT_MAX_AGE) -> bool:
    try:
        with open(path) as f:
            last = float(f.read().strip())
    except (OSError, ValueError):
        return False
    return (time.time() - last) <= max_age


if __name__ == "__main__":
    sys.exit(0 if _is_fresh() else 1)

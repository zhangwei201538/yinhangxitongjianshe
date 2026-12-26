"""Readiness probe for scheduler process liveness and recent iteration success."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    proc = Path("/proc/1")
    try:
        cmdline = [part.decode("utf-8", "ignore") for part in (proc / "cmdline").read_bytes().split(b"\0") if part]
        state = (proc / "stat").read_text(encoding="utf-8").rsplit(")", 1)[1].lstrip().split()[0]
        heartbeat = Path(os.getenv("OPS_SCHEDULER_HEARTBEAT_FILE", "/tmp/aether-scheduler-heartbeat"))
        max_age = max(15, int(os.getenv("OPS_COLLECT_INTERVAL", "5")) * 3)
        now = time.time()
        fresh = now - heartbeat.stat().st_mtime <= max_age
        payload = json.loads(heartbeat.read_text(encoding="utf-8"))
        last_attempt = float(payload["last_attempt_at"])
        last_success = float(payload["last_success_at"])
        failures = int(payload["consecutive_failures"])
        failure_limit = max(1, int(os.getenv("OPS_SCHEDULER_MAX_CONSECUTIVE_FAILURES", "3")))
    except (OSError, ValueError, IndexError, KeyError, TypeError, json.JSONDecodeError):
        return 1
    process_ok = bool(cmdline) and "python" in cmdline[0].lower() and "-m" in cmdline and "backend.scheduler" in cmdline
    attempts_fresh = 0 <= now - last_attempt <= max_age
    success_fresh = 0 <= now - last_success <= max_age
    healthy = process_ok and state not in ("Z", "X") and fresh and attempts_fresh and success_fresh
    return 0 if healthy and failures < failure_limit else 1


if __name__ == "__main__":
    sys.exit(main())

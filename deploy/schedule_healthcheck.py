"""Compose liveness probe for the dedicated scheduler process.

The scheduler writes a heartbeat file after every successful or failed monitor
iteration. A healthy probe needs both a live PID 1 scheduler process and a fresh
heartbeat; fatal process hangs and wedged event loops fail closed.
"""
from __future__ import annotations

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
        fresh = time.time() - heartbeat.stat().st_mtime <= max_age
    except (OSError, ValueError, IndexError):
        return 1
    process_ok = bool(cmdline) and "python" in cmdline[0].lower() and "-m" in cmdline and "backend.scheduler" in cmdline
    return 0 if process_ok and state not in ("Z", "X") and fresh else 1


if __name__ == "__main__":
    sys.exit(main())

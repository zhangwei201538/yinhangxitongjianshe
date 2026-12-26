"""Unit checks for scheduler heartbeat and process liveness probe."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from deploy import schedule_healthcheck


def test_scheduler_healthcheck_requires_fresh_heartbeat(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "cmdline").write_bytes(b"python\x00-m\x00backend.scheduler\x00")
    (proc / "stat").write_text("1 (python) S 0 0 0 0 0 0 0 0 0 0 0", encoding="utf-8")
    heartbeat = tmp_path / "heartbeat"
    now = int(time.time())
    heartbeat.write_text(
        json.dumps({"last_attempt_at": now, "last_success_at": now, "consecutive_failures": 0}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        schedule_healthcheck,
        "Path",
        lambda value: proc if str(value) == "/proc/1" else Path(value),
    )
    monkeypatch.setenv("OPS_SCHEDULER_HEARTBEAT_FILE", str(heartbeat))
    monkeypatch.setenv("OPS_COLLECT_INTERVAL", "5")
    assert schedule_healthcheck.main() == 0

    old_time = int(time.time()) - 60
    heartbeat.write_text(
        json.dumps(
            {"last_attempt_at": old_time, "last_success_at": old_time, "consecutive_failures": 4}
        ),
        encoding="utf-8",
    )
    old = heartbeat.stat().st_mtime - 60
    os.utime(heartbeat, (old, old))
    assert schedule_healthcheck.main() == 1

    fresh = int(time.time())
    heartbeat.write_text(
        json.dumps({"last_attempt_at": fresh, "last_success_at": fresh, "consecutive_failures": 3}),
        encoding="utf-8",
    )
    os.utime(heartbeat, None)
    assert schedule_healthcheck.main() == 1

    heartbeat.write_text(
        json.dumps({"last_attempt_at": fresh, "last_success_at": fresh, "consecutive_failures": 2}),
        encoding="utf-8",
    )
    assert schedule_healthcheck.main() == 0

    heartbeat.write_text(
        json.dumps(
            {"last_attempt_at": fresh, "last_success_at": fresh - 60, "consecutive_failures": 1}
        ),
        encoding="utf-8",
    )
    assert schedule_healthcheck.main() == 1

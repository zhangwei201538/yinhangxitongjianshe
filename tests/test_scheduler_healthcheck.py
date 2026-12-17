"""Unit checks for scheduler heartbeat and process liveness probe."""
from __future__ import annotations

from deploy import schedule_healthcheck


def test_scheduler_healthcheck_requires_fresh_heartbeat(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "cmdline").write_bytes(b"python\x00-m\x00backend.scheduler\x00")
    (proc / "stat").write_text("1 (python) S 0 0 0 0 0 0 0 0 0 0 0", encoding="utf-8")
    heartbeat = tmp_path / "heartbeat"
    heartbeat.write_text("1", encoding="utf-8")

    class FakePath:
        def __init__(self, value):
            self.value = str(value)

        def __truediv__(self, part):
            return FakePath(proc / part)

        def read_bytes(self):
            return (proc / "cmdline").read_bytes()

        def read_text(self, **kwargs):
            return (proc / "stat").read_text(encoding="utf-8")

        def stat(self):
            return heartbeat.stat()

    monkeypatch.setattr(schedule_healthcheck, "Path", lambda value: FakePath(value))
    monkeypatch.setenv("OPS_SCHEDULER_HEARTBEAT_FILE", str(heartbeat))
    monkeypatch.setenv("OPS_COLLECT_INTERVAL", "5")
    assert schedule_healthcheck.main() == 0

    heartbeat.write_text("1", encoding="utf-8")
    old = heartbeat.stat().st_mtime - 60
    import os

    os.utime(heartbeat, (old, old))
    assert schedule_healthcheck.main() == 1

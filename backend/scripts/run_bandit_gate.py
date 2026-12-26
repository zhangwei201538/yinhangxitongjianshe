#!/usr/bin/env python3
"""Run Bandit with the triaged POSIX baseline on any host platform."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    baseline = json.loads((ROOT / "bandit-baseline.json").read_text(encoding="utf-8"))
    for result in baseline.get("results", []):
        result["filename"] = result["filename"].replace("/", os.sep)
    metrics = baseline.get("metrics", {})
    baseline["metrics"] = {
        (key.replace("/", os.sep) if key != "_totals" else key): value
        for key, value in metrics.items()
    }
    with tempfile.TemporaryDirectory(prefix="aether-bandit-") as directory:
        path = Path(directory) / "baseline.json"
        path.write_text(json.dumps(baseline), encoding="utf-8")
        environment = os.environ.copy()
        # Stevedore writes an entry-point cache during Bandit startup. Keep it
        # inside the same disposable directory so read-only user cache paths
        # cannot send Windows tempfile creation into its retry loop.
        cache_root = Path(directory) / "cache"
        environment["LOCALAPPDATA"] = str(cache_root)
        environment["XDG_CACHE_HOME"] = str(cache_root)
        command = [
            sys.executable,
            "-m",
            "bandit",
            "-q",
            "-r",
            "backend",
            "-ll",
            "--baseline",
            str(path),
        ]
        return subprocess.run(command, cwd=ROOT, check=False, env=environment).returncode


if __name__ == "__main__":
    raise SystemExit(main())

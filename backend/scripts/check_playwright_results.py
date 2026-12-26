#!/usr/bin/env python3
"""Fail CI unless a real Playwright JSON report has passes and no failures/skips."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def evaluate(path: Path) -> tuple[dict[str, int], list[str]]:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {}, [f"invalid Playwright JSON report: {type(exc).__name__}"]
    stats = report.get("stats")
    if not isinstance(stats, dict):
        return {}, ["Playwright stats object is missing"]
    try:
        result = {
            "passed": int(stats.get("expected", 0)),
            "failed": int(stats.get("unexpected", 0)),
            "flaky": int(stats.get("flaky", 0)),
            "skipped": int(stats.get("skipped", 0)),
        }
    except (TypeError, ValueError):
        return {}, ["Playwright stats contain non-integer counters"]
    errors = []
    if result["passed"] <= 0:
        errors.append("no passing Playwright tests")
    for key in ("failed", "flaky", "skipped"):
        if result[key] != 0:
            errors.append(f"unexpected {key}={result[key]}")
    return result, errors


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check_playwright_results.py REPORT.json", file=sys.stderr)
        return 64
    result, errors = evaluate(Path(argv[1]))
    print(json.dumps({"playwright": result, "errors": errors}, sort_keys=True))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

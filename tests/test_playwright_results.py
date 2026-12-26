"""Playwright CI result parser rejects false-green reports."""
from __future__ import annotations

import json

import pytest

from backend.scripts.check_playwright_results import evaluate


def write_report(tmp_path, **stats):
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"stats": stats}), encoding="utf-8")
    return path


def test_real_passed_report_is_green(tmp_path):
    result, errors = evaluate(write_report(tmp_path, expected=38, unexpected=0, flaky=0, skipped=0))
    assert result["passed"] == 38
    assert errors == []


@pytest.mark.parametrize(
    "stats",
    [
        {"expected": 0, "unexpected": 0, "flaky": 0, "skipped": 0},
        {"expected": 30, "unexpected": 1, "flaky": 0, "skipped": 0},
        {"expected": 30, "unexpected": 0, "flaky": 1, "skipped": 0},
        {"expected": 30, "unexpected": 0, "flaky": 0, "skipped": 1},
    ],
)
def test_failed_flaky_skipped_or_zero_pass_are_not_green(tmp_path, stats):
    _result, errors = evaluate(write_report(tmp_path, **stats))
    assert errors


def test_missing_or_invalid_report_is_not_green(tmp_path):
    assert evaluate(tmp_path / "missing.json")[1]
    path = tmp_path / "invalid.json"
    path.write_text("not-json", encoding="utf-8")
    assert evaluate(path)[1]
    assert evaluate(write_report(tmp_path))[1]

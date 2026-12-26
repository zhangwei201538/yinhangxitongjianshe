#!/usr/bin/env python3
"""Enforce monotonic Ruff, mypy and triaged-Bandit quality budgets."""
from __future__ import annotations

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    budget = json.loads((ROOT / ".github" / "quality-ratchet.json").read_text(encoding="utf-8"))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    per_file = project["tool"]["ruff"]["lint"]["per-file-ignores"]
    mypy_files = project["tool"]["mypy"]["files"]
    baseline = json.loads((ROOT / "bandit-baseline.json").read_text(encoding="utf-8"))
    results = baseline.get("results", [])
    rule_files = {f"{row['test_id']}:{row['filename']}" for row in results}
    allowed = set(budget["bandit_rule_file_allowlist"])
    actual = {
        "ruff_per_file_entries": len(per_file),
        "ruff_single_rule_exemptions": sum(len(rules) for rules in per_file.values()),
        "mypy_files": len(mypy_files),
        "bandit_results": len(results),
    }
    errors = []
    if actual["ruff_per_file_entries"] > budget["ruff_per_file_entries_max"]:
        errors.append("Ruff per-file entries increased")
    if actual["ruff_single_rule_exemptions"] > budget["ruff_single_rule_exemptions_max"]:
        errors.append("Ruff single-rule exemptions increased")
    if actual["mypy_files"] < budget["mypy_files_min"]:
        errors.append("mypy module list regressed")
    if actual["bandit_results"] > budget["bandit_results_max"]:
        errors.append("Bandit baseline increased")
    if not rule_files.issubset(allowed):
        errors.append(f"Untriaged Bandit rule/file entries: {sorted(rule_files - allowed)}")
    print(json.dumps({"ratchet": actual, "errors": errors}, sort_keys=True))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())

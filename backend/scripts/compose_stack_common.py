"""Shared Compose paths, subsystem identities and check-result reporting."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_RELATIVE = {
    "standalone": Path("docker-compose.yml"),
    "ha": Path("deploy/prod/docker-compose.ha.yml"),
}
DOCKERFILE_RELATIVE = Path("deploy/Dockerfile")


class CheckStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    WARN = "WARN"
    UNCONFIGURED = "UNCONFIGURED"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str = ""


def exit_code(results: Sequence[CheckResult]) -> int:
    """FAIL dominates; an incomplete (UNCONFIGURED) run is distinct from failure."""
    statuses = {result.status for result in results}
    if CheckStatus.FAIL in statuses:
        return 1
    if CheckStatus.UNCONFIGURED in statuses:
        return 2
    return 0


def format_report(results: Sequence[CheckResult], *, mode: str, dry_run: bool) -> str:
    phase = "dry-run（离线，不访问网络/Docker）" if dry_run else "live"
    lines = [f"AETHER-OPS Compose 验收 mode={mode} phase={phase}"]
    for result in results:
        suffix = f": {result.detail}" if result.detail else ""
        lines.append(f"[{result.status.value}] {result.name}{suffix}")
    counts = Counter(result.status.value for result in results)
    lines.append(
        "汇总: "
        f"PASS={counts.get('PASS', 0)} FAIL={counts.get('FAIL', 0)} "
        f"WARN={counts.get('WARN', 0)} UNCONFIGURED={counts.get('UNCONFIGURED', 0)} "
        f"exit={exit_code(results)}"
    )
    return "\n".join(lines)


_SUBSYSTEM_ORDER = (
    ("aam", "aam-portal", "bank-aam-portal", "aam.localhost", 0),
    ("dev", "dev-release-hub", "bank-dev-release-hub", "dev.localhost", 1),
    ("audit", "release-audit", "bank-release-audit", "audit.localhost", 2),
    ("infra", "infra-ops", "bank-infra-ops", "infra.localhost", 3),
    ("obs", "obs-collab", "bank-observability-collab", "obs.localhost", 4),
    ("itsm", "itsm-hub", "bank-itsm-service-hub", "itsm.localhost", 5),
)
BASE_SUBSYSTEM_SERVICES = tuple(item[1] for item in _SUBSYSTEM_ORDER)
SUBSYSTEM_KEYS = tuple(item[0] for item in _SUBSYSTEM_ORDER)
SUBSYSTEM_BY_KEY = {item[0]: item for item in _SUBSYSTEM_ORDER}
SUBSYSTEM_ALIASES: dict[str, str] = {
    **{item[0]: item[0] for item in _SUBSYSTEM_ORDER},
    **{item[1]: item[0] for item in _SUBSYSTEM_ORDER},
    **{item[2]: item[0] for item in _SUBSYSTEM_ORDER},
    **{item[3]: item[0] for item in _SUBSYSTEM_ORDER},
}

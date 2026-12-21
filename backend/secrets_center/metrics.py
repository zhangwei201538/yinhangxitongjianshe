"""Prometheus samples for D-52 (database-derived, no per-process state).

Metric definitions:
  * ``aether_secret_expires_seconds{kind,environment}`` (gauge): minimum seconds until
    ``expires_at`` among non-revoked/non-disabled ledger rows of that kind/environment.
    Negative values mean the earliest row in that group is already overdue.
  * ``aether_secret_expired_total`` (gauge): current number of non-revoked/non-disabled
    ledger rows whose ``expires_at <= now`` (or status is ``expired``).
  * ``aether_secret_verify_fail_total`` (counter): number of ``verify`` access events whose
    result is ``failed`` (monotonic over the append-only ``secrets_access_events`` table).

Root wires ``render_secret_metrics_lines(db)`` into
``backend/services/monitor_service.py:get_prometheus_metrics_bytes`` (append lines before
joining). Callers may also consume ``get_secret_metric_samples(db, now)`` directly.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.secrets_center.models import SecretsAsset
from backend.secrets_center.service import INACTIVE_STATUSES, count_verified_failures, to_naive_utc

EXPIRES_SECONDS = "aether_secret_expires_seconds"
EXPIRED_TOTAL = "aether_secret_expired_total"
VERIFY_FAIL_TOTAL = "aether_secret_verify_fail_total"

_HELP = {
    EXPIRES_SECONDS: (
        "Minimum seconds until expiry per credential/certificate kind and environment (negative = overdue)"
    ),
    EXPIRED_TOTAL: "Current number of expired credential/certificate ledger assets",
    VERIFY_FAIL_TOTAL: "Total failed read-only verifications recorded in the secrets ledger",
}


def _escape_label(value: object) -> str:
    return str(value or "").replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def get_secret_metric_samples(db: Optional[Session] = None, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Return ``[{name, type, help, labels, value}]`` samples computed from the database."""
    current = to_naive_utc(now) or utc_now()
    owns_db = db is None
    session: Session
    if db is None:
        from backend.core.database import SessionLocal

        session = SessionLocal()
    else:
        session = db
    try:
        rows = (
            session.query(SecretsAsset.kind, SecretsAsset.environment, SecretsAsset.expires_at, SecretsAsset.status)
            .filter(SecretsAsset.status.notin_(INACTIVE_STATUSES))
            .all()
        )
        groups: Dict[tuple[str, str], float] = {}
        expired = 0
        for kind, environment, expires_at, status in rows:
            if status == "expired" or (expires_at is not None and expires_at <= current):
                expired += 1
            if expires_at is None:
                continue
            remaining = (expires_at - current).total_seconds()
            key = (str(kind), str(environment))
            if key not in groups or remaining < groups[key]:
                groups[key] = remaining
        samples: List[Dict[str, Any]] = []
        for kind, environment in sorted(groups):
            samples.append(
                {
                    "name": EXPIRES_SECONDS,
                    "type": "gauge",
                    "help": _HELP[EXPIRES_SECONDS],
                    "labels": {"kind": kind, "environment": environment},
                    "value": round(float(groups[(kind, environment)]), 3),
                }
            )
        samples.append(
            {
                "name": EXPIRED_TOTAL,
                "type": "gauge",
                "help": _HELP[EXPIRED_TOTAL],
                "labels": {},
                "value": int(expired),
            }
        )
        samples.append(
            {
                "name": VERIFY_FAIL_TOTAL,
                "type": "counter",
                "help": _HELP[VERIFY_FAIL_TOTAL],
                "labels": {},
                "value": int(count_verified_failures(session)),
            }
        )
        return samples
    finally:
        if owns_db:
            session.close()


def render_secret_metrics_lines(db: Optional[Session] = None, now: Optional[datetime] = None) -> List[str]:
    """Render samples as Prometheus text-exposition lines (HELP/TYPE emitted once per metric)."""
    samples = get_secret_metric_samples(db, now)
    lines: List[str] = []
    emitted: set[str] = set()
    for sample in samples:
        name = str(sample["name"])
        if name not in emitted:
            lines.append(f"# HELP {name} {sample['help']}")
            lines.append(f"# TYPE {name} {sample['type']}")
            emitted.add(name)
        labels = sample.get("labels") or {}
        if labels:
            label_text = ",".join(f'{key}="{_escape_label(value)}"' for key, value in labels.items())
            rendered_labels = "{" + label_text + "}"
        else:
            rendered_labels = ""
        value = float(sample["value"])
        if sample["type"] == "counter" or name == EXPIRED_TOTAL:
            rendered_value = str(int(value))
        else:
            rendered_value = f"{value:.4f}"
        lines.append(f"{name}{rendered_labels} {rendered_value}")
    return lines

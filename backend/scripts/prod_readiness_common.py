"""Shared readiness-report constants and result construction helpers."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

SCHEMA_VERSION = 1
FORMATS = ("json", "markdown")
READY_STATUSES = frozenset({"pass", "configured"})
UNRESOLVED_STATUSES = frozenset({"fail", "warn", "unconfigured"})
STATUS_KEYS = ("pass", "configured", "warn", "fail", "unconfigured")
DEMO_CHECK_ID = "demo.residue"
DEMO_UNRESOLVED_STATUSES = frozenset({"warn", "fail", "unconfigured"})


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _exception_summary(exc: BaseException) -> str:
    message = " ".join(str(exc).split())[:240]
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def _check(
    check_id: str,
    group: str,
    title: str,
    status: str,
    message: str,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": check_id,
        "group": group,
        "title": title,
        "status": status,
        "message": message,
        "details": dict(details or {}),
    }

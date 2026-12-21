"""Expiry scan for the D-52 secrets ledger: T-30 / T-7 / T-1 alerts with dedup.

Reuses the existing alert model (``AlertEvent``), the existing notification dispatch path
(``alert_service.dispatch_notification``) and the tamper-evident audit chain. Dedup key is
``(asset id, expires_at, milestone)`` encoded in ``AlertEvent.rule_name`` — moving the
expiry date yields new alerts, while repeated scans at the same milestone do not duplicate.

The scan is a pure callable: ``run_secret_expiry_scan(now=...)``. Wiring it into the
leader-only scheduler loop and exporting the metrics on ``/metrics`` is the root task.
"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.models import AlertEvent, NotificationChannel
from backend.secrets_center.models import SecretsAsset
from backend.secrets_center.service import (
    INACTIVE_STATUSES,
    add_access_event,
    evidence_digest,
    iso_z,
    record_secret_audit,
    to_naive_utc,
)
from backend.services import alert_service

SCAN_ACTOR = "system:secret-expiry-scan"
MILESTONES: Tuple[Tuple[str, int], ...] = (("T-1", 1), ("T-7", 7), ("T-30", 30))
SEVERITY_BY_MILESTONE = {"T-30": "info", "T-7": "warning", "T-1": "critical"}
_EPOCH = datetime(1970, 1, 1)
_SCAN_LOCK = threading.Lock()


def milestone_for(remaining_seconds: float) -> Optional[str]:
    """Map remaining lifetime to the most urgent applicable milestone (or None)."""
    for name, days in MILESTONES:
        if remaining_seconds <= days * 86400:
            return name
    return None


def alert_dedup_key(asset: SecretsAsset, milestone: str) -> str:
    expiry = asset.expires_at or _EPOCH
    epoch = int((expiry - _EPOCH).total_seconds())
    return f"secret_expiry:{asset.id}:{milestone}:{epoch}"


def _alert_fields(asset: SecretsAsset, milestone: str, remaining_seconds: float) -> Tuple[str, str, str]:
    days_left = remaining_seconds / 86400.0
    severity = SEVERITY_BY_MILESTONE[milestone]
    if remaining_seconds <= 0:
        timing = f"已过期（到期时间 {iso_z(asset.expires_at)}）"
    else:
        timing = f"将在 {iso_z(asset.expires_at)} 到期，剩余约 {days_left:.1f} 天"
    title = f"[{severity.upper()}] 凭据/证书到期提醒 {asset.name}（{milestone}）"
    message = (
        f"凭据台账资产: {asset.name}（id={asset.id}）\n"
        f"类型: {asset.kind}，环境: {asset.environment}，负责方: {asset.owner or '未登记'}\n"
        f"到期: {timing}；提醒档位: {milestone}\n"
        "处置: 请按轮换计划更新凭据/证书，并在台账中登记新版本与到期时间。"
    )
    return severity, title[:2000], message[:4000]


def _dispatch_all_channels(db: Session, title: str, message: str) -> Tuple[str, List[Dict[str, Any]], int]:
    """Send through every enabled notification channel via the shared alert dispatcher."""
    channels = (
        db.query(NotificationChannel)
        .filter(NotificationChannel.enabled == True)  # noqa: E712
        .order_by(NotificationChannel.id.asc())
        .all()
    )
    entries: List[str] = []
    records: List[Dict[str, Any]] = []
    failures = 0
    for channel in channels:
        try:
            ok, info = alert_service.dispatch_notification(channel, title, message)
        except Exception as exc:  # noqa: BLE001 - one broken channel must not abort the scan
            ok, info = False, f"发送异常（{type(exc).__name__}）"
        entries.append(f"{channel.name}(OK)" if ok else f"{channel.name}(FAIL)[{info}]")
        records.append({"channel_id": channel.id, "channel": channel.name, "ok": bool(ok), "info": str(info)})
        if not ok:
            failures += 1
    status = "已分发: " + (", ".join(entries) if entries else "仅站内告警")
    return status, records, failures


def run_secret_expiry_scan(
    now: Optional[datetime] = None,
    db: Optional[Session] = None,
    *,
    actor: str = SCAN_ACTOR,
    client_ip: str = "scheduler",
) -> Dict[str, Any]:
    """Scan ledger expiries, mark overdue rows expired, and raise deduped T-30/T-7/T-1 alerts.

    ``now`` may be aware or naive; it is normalized to naive UTC. When ``db`` is omitted the
    shared ``SessionLocal`` is used and closed before returning. Returns a statistics dict:
    ``checked_at, scanned, milestones, alerts_created, deduped, newly_expired, expired_total,
    dispatches, dispatch_failures``.
    """
    current = to_naive_utc(now) or utc_now()
    owns_db = db is None
    session: Session
    if db is None:
        from backend.core.database import SessionLocal

        session = SessionLocal()
    else:
        session = db

    stats: Dict[str, Any] = {
        "checked_at": iso_z(current),
        "scanned": 0,
        "milestones": {"T-30": 0, "T-7": 0, "T-1": 0},
        "alerts_created": 0,
        "deduped": 0,
        "newly_expired": 0,
        "expired_total": 0,
        "dispatches": [],
        "dispatch_failures": 0,
    }
    try:
        with _SCAN_LOCK:
            assets = (
                session.query(SecretsAsset)
                .filter(SecretsAsset.expires_at.isnot(None), SecretsAsset.status.notin_(INACTIVE_STATUSES))
                .order_by(SecretsAsset.id.asc())
                .all()
            )
            pending: List[Tuple[AlertEvent, SecretsAsset, str, float, str, str]] = []
            seen_keys: set[str] = set()
            for asset in assets:
                stats["scanned"] += 1
                expires_at = asset.expires_at
                if expires_at is None:
                    continue
                remaining = (expires_at - current).total_seconds()
                if remaining <= 0:
                    stats["expired_total"] += 1
                    if asset.status != "expired":
                        asset.status = "expired"
                        stats["newly_expired"] += 1
                milestone = milestone_for(remaining)
                if milestone is None:
                    continue
                key = alert_dedup_key(asset, milestone)
                if key in seen_keys or session.query(AlertEvent.id).filter(AlertEvent.rule_name == key).first():
                    stats["deduped"] += 1
                    continue
                seen_keys.add(key)
                severity, title, message = _alert_fields(asset, milestone, remaining)
                event = AlertEvent(
                    rule_id=None,
                    rule_name=key,
                    asset_id=None,
                    hostname=asset.name[:128],
                    severity=severity,
                    metric="secret_expiry_days",
                    current_value=round(max(remaining, 0.0) / 86400.0, 2),
                    threshold=float(dict(MILESTONES)[milestone]),
                    message=message,
                    status="firing",
                    dispatch_status="",
                    fired_at=current,
                )
                session.add(event)
                session.flush()
                pending.append((event, asset, milestone, remaining, title, message))
                stats["milestones"][milestone] += 1
            session.commit()

            # External delivery happens after the alert rows are durable and outside a write tx.
            for event, asset, milestone, _remaining, title, message in pending:
                dispatch_status, records, failures = _dispatch_all_channels(session, title, message)
                event.dispatch_status = dispatch_status
                stats["dispatches"].extend({"event_id": event.id, **record} for record in records)
                stats["dispatch_failures"] += failures
                stats["alerts_created"] += 1
                add_access_event(
                    session,
                    asset_id=asset.id,
                    actor=actor,
                    action="expiry_alert",
                    result=milestone,
                    digest=evidence_digest(
                        "expiry_alert",
                        asset.id,
                        asset.kind,
                        asset.environment,
                        iso_z(asset.expires_at),
                        milestone,
                        iso_z(current),
                        dispatch_status,
                    ),
                    created_at=current,
                )
            session.commit()

            detail = (
                f"scanned={stats['scanned']}, alerts_created={stats['alerts_created']}, "
                f"deduped={stats['deduped']}, newly_expired={stats['newly_expired']}, "
                f"expired_total={stats['expired_total']}, milestones={stats['milestones']}, "
                f"dispatch_failures={stats['dispatch_failures']}"
            )
            try:
                record_secret_audit(
                    session,
                    actor=actor,
                    action="expiry_scan",
                    target="secrets_assets",
                    detail=detail,
                    client_ip=client_ip,
                )
            except Exception as exc:
                # Do not roll back already-raised alerts because the audit sink failed;
                # surface the failure to the scheduler through the stats payload.
                session.rollback()
                stats["audit_error"] = type(exc).__name__
        return stats
    finally:
        if owns_db:
            session.close()


__all__ = [
    "SCAN_ACTOR",
    "alert_dedup_key",
    "milestone_for",
    "run_secret_expiry_scan",
]

"""Durable alert outbox delivery, retry, and event-closure primitives.

The caller injects the channel transport so ``alert_service`` remains the compatible
public facade and tests never need a real external notification endpoint.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta
from typing import Callable, Optional, Sequence

from sqlalchemy import and_, or_
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.models import AlertEvent, AlertRule, NotificationChannel, NotificationOutbox

logger = logging.getLogger("uvicorn.error")

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_RETRY_BASE_SECONDS = 5.0
DEFAULT_RETRY_MAX_SECONDS = 300.0
DEFAULT_CLAIM_TIMEOUT_SECONDS = 300.0
DEFAULT_BATCH_SIZE = 200
ACTIVE_EVENT_STATUSES = ("firing", "acknowledged")
Dispatch = Callable[[NotificationChannel, str, str], tuple[bool, str]]


def enqueue_event_notifications(
    db: Session,
    event: AlertEvent,
    channels: Sequence[NotificationChannel],
    *,
    title: str,
    message: str,
    kind: str = "trigger",
    now: Optional[datetime] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> int:
    """Create one durable work item per channel, tolerating concurrent enqueue races."""
    if kind not in ("trigger", "resolved"):
        raise ValueError(f"未知通知类型: {kind}")
    current = now or utc_now()
    created = 0
    for channel in channels:
        if not channel.enabled:
            continue
        values = {
            "event_id": event.id,
            "channel_id": channel.id,
            "kind": kind,
            "channel_name": channel.name,
            "title": title[:2000],
            "message": message,
            "status": "pending",
            "attempts": 0,
            "max_attempts": max_attempts,
            "next_attempt_at": current,
            "last_attempt_at": None,
            "delivered_at": None,
            "last_error": "",
            "claim_token": None,
            "created_at": current,
            "updated_at": current,
        }
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            statement = postgresql_insert(NotificationOutbox)
        else:
            statement = sqlite_insert(NotificationOutbox)
        statement = statement.values(**values).on_conflict_do_nothing(
            index_elements=["event_id", "channel_id", "kind"]
        )
        result = db.execute(statement)
        created += int(result.rowcount or 0)
    if kind == "trigger":
        has_entries = db.query(NotificationOutbox.id).filter(NotificationOutbox.event_id == event.id).first()
        if has_entries is None and not event.dispatch_status:
            event.dispatch_status = "已分发: 仅站内告警"
    # D-88 additive hook: fan out subscription-matched work after the legacy outbox
    # insert succeeds. It never changes ``created`` or the legacy exception semantics.
    try:
        from backend.notification_center.service import fanout_alert_event

        with db.begin_nested():
            fanout_alert_event(
                db,
                event,
                kind=kind,
                title=title,
                message=message,
                now=current,
                max_attempts=max_attempts,
            )
    except Exception:  # noqa: BLE001 - new module failures must not break legacy enqueue/recovery
        logger.warning(
            "通知中心 fanout 已跳过 event=%s kind=%s", getattr(event, "id", "?"), kind, exc_info=True
        )
    return created


def cancel_event_outbox(
    db: Session,
    event_id: int,
    *,
    kind: Optional[str] = None,
    reason: str,
    now: Optional[datetime] = None,
) -> int:
    current = now or utc_now()
    query = db.query(NotificationOutbox).filter(
        NotificationOutbox.event_id == event_id,
        NotificationOutbox.status.in_(["pending", "sending"]),
    )
    if kind is not None:
        query = query.filter(NotificationOutbox.kind == kind)
    return query.update(
        {
            NotificationOutbox.status: "cancelled",
            NotificationOutbox.claim_token: None,
            NotificationOutbox.next_attempt_at: current,
            NotificationOutbox.updated_at: current,
            NotificationOutbox.last_error: reason,
        },
        synchronize_session="fetch",
    )


def close_alert_rule_events(
    db: Session,
    rule: AlertRule,
    *,
    reason: str,
    now: Optional[datetime] = None,
) -> int:
    """Close active events when a rule is disabled/deleted and stop queued escalation delivery."""
    current = now or utc_now()
    events = (
        db.query(AlertEvent)
        .filter(AlertEvent.rule_id == rule.id, AlertEvent.status.in_(ACTIVE_EVENT_STATUSES))
        .all()
    )
    for event in events:
        event.status = "resolved"
        event.resolved_at = current
        event.message = f"{event.message} [已关闭: {reason}]"
        cancel_event_outbox(db, event.id, reason=reason, now=current)
    return len(events)


def resolve_secret_expiry_events(
    db: Session,
    asset_id: int,
    *,
    reason: str,
    now: Optional[datetime] = None,
) -> int:
    """Resolve every old expiry milestone for an asset without inventing a synthetic rule."""
    current = now or utc_now()
    events = (
        db.query(AlertEvent)
        .filter(
            AlertEvent.rule_id.is_(None),
            AlertEvent.metric == "secret_expiry_days",
            AlertEvent.rule_name.like(f"secret_expiry:{int(asset_id)}:%"),
            AlertEvent.status.in_(ACTIVE_EVENT_STATUSES),
        )
        .all()
    )
    for event in events:
        event.status = "resolved"
        event.resolved_at = current
        event.message = f"{event.message} [已关闭: {reason}]"
        cancel_event_outbox(db, event.id, reason=reason, now=current)
    return len(events)


def has_successful_trigger(db: Session, event: AlertEvent) -> bool:
    delivered = (
        db.query(NotificationOutbox.id)
        .filter(
            NotificationOutbox.event_id == event.id,
            NotificationOutbox.kind == "trigger",
            NotificationOutbox.status == "delivered",
        )
        .first()
    )
    return delivered is not None or "(OK)" in (event.dispatch_status or "")


def _outbox_entry_label(entry: NotificationOutbox) -> str:
    if entry.status == "delivered":
        return f"{entry.channel_name}(OK)"
    if entry.status == "cancelled":
        return f"{entry.channel_name}(CANCELLED)"
    if entry.attempts == 0:
        return f"{entry.channel_name}(PENDING)"
    return f"{entry.channel_name}(FAIL)[{entry.last_error or '发送失败'}]"


def refresh_event_delivery_status(db: Session, event: AlertEvent) -> None:
    """Project durable delivery state into the legacy display field without losing old history."""
    existing = event.dispatch_status or ""
    trigger_entries = (
        db.query(NotificationOutbox)
        .filter(NotificationOutbox.event_id == event.id, NotificationOutbox.kind == "trigger")
        .order_by(NotificationOutbox.channel_id.asc())
        .all()
    )
    resolve_entries = (
        db.query(NotificationOutbox)
        .filter(NotificationOutbox.event_id == event.id, NotificationOutbox.kind == "resolved")
        .order_by(NotificationOutbox.channel_id.asc())
        .all()
    )
    old_trigger = existing.split("；恢复通知:", 1)[0].strip("；")
    old_resolve = ""
    if "；恢复通知:" in existing:
        old_resolve = "恢复通知:" + existing.split("；恢复通知:", 1)[1]
    elif existing.startswith("恢复通知:"):
        old_resolve = existing
        old_trigger = ""
    trigger_line = (
        "已分发: " + ", ".join(_outbox_entry_label(row) for row in trigger_entries)
        if trigger_entries
        else old_trigger or "已分发: 仅站内告警"
    )
    resolve_line = (
        "恢复通知: " + ", ".join(_outbox_entry_label(row) for row in resolve_entries)
        if resolve_entries
        else old_resolve
    )
    event.dispatch_status = trigger_line + (f"；{resolve_line}" if resolve_line else "")


def _outbox_backoff_seconds(attempts: int, base_seconds: float, max_seconds: float) -> float:
    exponent = max(0, int(attempts) - 1)
    return min(base_seconds * (2**exponent), max_seconds)


def _outbox_delivery_still_valid(db: Session, entry: NotificationOutbox) -> tuple[bool, str]:
    event = db.get(AlertEvent, entry.event_id)
    channel = db.get(NotificationChannel, entry.channel_id)
    if event is None or channel is None or not channel.enabled:
        return False, "事件或通知渠道已删除/停用"
    if entry.kind == "trigger" and event.status not in ACTIVE_EVENT_STATUSES:
        return False, "事件已关闭，取消过期触发通知"
    if entry.kind == "resolved" and event.status != "resolved":
        return False, "事件尚未关闭，取消恢复通知"
    return True, ""


def _safe_dispatch_error(exc: Exception) -> str:
    return f"发送失败（{type(exc).__name__}）"


def process_notification_outbox(
    db: Session,
    *,
    dispatch: Dispatch,
    now: Optional[datetime] = None,
    retry_base_seconds: float = DEFAULT_RETRY_BASE_SECONDS,
    retry_max_seconds: float = DEFAULT_RETRY_MAX_SECONDS,
    claim_timeout_seconds: float = DEFAULT_CLAIM_TIMEOUT_SECONDS,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> list[dict]:
    """Atomically claim due rows, send outside a transaction, and persist bounded retry state."""
    current = now or utc_now()
    stale_before = current - timedelta(seconds=claim_timeout_seconds)
    due_filter = or_(
        and_(NotificationOutbox.status == "pending", NotificationOutbox.next_attempt_at <= current),
        and_(NotificationOutbox.status == "sending", NotificationOutbox.updated_at <= stale_before),
    )
    candidate_ids = [
        row[0]
        for row in (
            db.query(NotificationOutbox.id)
            .filter(due_filter)
            .order_by(NotificationOutbox.next_attempt_at.asc(), NotificationOutbox.id.asc())
            .limit(batch_size)
            .all()
        )
    ]
    records: list[dict] = []
    for entry_id in candidate_ids:
        entry = db.get(NotificationOutbox, entry_id)
        if entry is None:
            continue
        valid, invalid_reason = _outbox_delivery_still_valid(db, entry)
        if not valid:
            entry.status = "cancelled"
            entry.last_error = invalid_reason
            entry.claim_token = None
            entry.updated_at = current
            event = db.get(AlertEvent, entry.event_id)
            if event is not None:
                refresh_event_delivery_status(db, event)
            db.commit()
            continue

        token = secrets.token_urlsafe(24)
        claimed = (
            db.query(NotificationOutbox)
            .filter(NotificationOutbox.id == entry_id, due_filter)
            .update(
                {
                    NotificationOutbox.status: "sending",
                    NotificationOutbox.attempts: NotificationOutbox.attempts + 1,
                    NotificationOutbox.last_attempt_at: current,
                    NotificationOutbox.next_attempt_at: current + timedelta(seconds=claim_timeout_seconds),
                    NotificationOutbox.claim_token: token,
                    NotificationOutbox.updated_at: current,
                },
                synchronize_session="fetch",
            )
        )
        if claimed != 1:
            db.rollback()
            continue
        db.commit()
        entry = db.get(NotificationOutbox, entry_id)
        channel = db.get(NotificationChannel, entry.channel_id)
        try:
            ok, info = dispatch(channel, entry.title, entry.message)
        except Exception as exc:  # noqa: BLE001 - transport failures are durable per-channel state
            ok, info = False, _safe_dispatch_error(exc)
        info = str(info)
        final_status = "delivered" if ok else ("exhausted" if entry.attempts >= entry.max_attempts else "pending")
        backoff = _outbox_backoff_seconds(entry.attempts, retry_base_seconds, retry_max_seconds)
        next_attempt = current if ok else current + timedelta(seconds=backoff)
        updated = (
            db.query(NotificationOutbox)
            .filter(NotificationOutbox.id == entry_id, NotificationOutbox.claim_token == token)
            .update(
                {
                    NotificationOutbox.status: final_status,
                    NotificationOutbox.next_attempt_at: next_attempt,
                    NotificationOutbox.delivered_at: current if ok else None,
                    NotificationOutbox.last_error: info,
                    NotificationOutbox.claim_token: None,
                    NotificationOutbox.updated_at: current,
                },
                synchronize_session="fetch",
            )
        )
        if updated != 1:
            db.rollback()
            logger.error("通知 outbox 领取状态已变化 id=%s", entry_id)
            continue
        event = db.get(AlertEvent, entry.event_id)
        if event is not None:
            refresh_event_delivery_status(db, event)
        db.commit()
        records.append(
            {
                "event_id": entry.event_id,
                "channel_id": entry.channel_id,
                "channel": entry.channel_name,
                "kind": entry.kind,
                "ok": bool(ok),
                "info": info,
                "attempts": entry.attempts,
                "status": final_status,
            }
        )
    # ORM refreshes above may open a read transaction on the caller's session.
    db.commit()
    return records

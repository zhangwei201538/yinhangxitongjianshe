"""Notification-center domain logic: subscriptions, preferences, routing and fan-out."""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Iterable, Optional, Sequence, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import or_
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id, normalize_correlation_id
from backend.core.redaction import redact_sensitive_text
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import (
    AlertEvent,
    NotificationChannel,
    NotificationOutbox,
    User,
)
from backend.notification_center.models import (
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDigest,
    NotificationOncallAgent,
    NotificationPreference,
    NotificationSubscription,
)
from backend.services.audit_service import record_audit

DTO_SCHEMA_VERSION = "1.0"
VALID_CHANNELS = ("inbox", "email", "dingtalk", "wecom", "feishu", "webhook", "sms")
VALID_DELIVERY_MODES = ("immediate", "digest")
VALID_SEVERITIES = ("info", "warning", "critical")
VALID_DIGEST_FREQUENCIES = ("daily", "hourly", "weekly")
DEFAULT_MAX_ATTEMPTS = 3

_EVENT_TYPE_RE = re.compile(r"^(?:\*|[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*(?:\.\*)?)$")
_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class NotificationError(Exception):
    """Base class for domain errors mapped by the router."""


class NotificationNotFoundError(NotificationError):
    pass


class NotificationConflictError(NotificationError):
    pass


class NotificationValidationError(NotificationError):
    pass


class NotificationForbiddenError(NotificationError):
    pass


def new_correlation_id(raw: Optional[str] = None) -> str:
    return normalize_correlation_id(raw if raw is not None else get_correlation_id())


def as_utc_naive(value: Optional[datetime | str]) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(text)
        except ValueError as exc:
            raise NotificationValidationError("时间格式无效，需为 ISO-8601") from exc
    if not isinstance(value, datetime):
        raise NotificationValidationError("时间格式无效，需为 ISO-8601")
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def current_utc(now: Optional[datetime] = None) -> datetime:
    converted = as_utc_naive(now)
    return converted if converted is not None else utc_now()


def _is_admin(actor: User) -> bool:
    return (actor.role or "") in {"admin", "sys_admin"}


def _require_admin(actor: User) -> None:
    if not _is_admin(actor):
        raise NotificationForbiddenError("权限不足：该操作需要 admin 角色")


def _safe_error_text(value: object, limit: int = 2000) -> str:
    return redact_sensitive_text("" if value is None else str(value))[:limit]


# ---------------------------------------------------------------------------
# Validation and time-zone helpers
# ---------------------------------------------------------------------------


def normalize_event_type(value: str) -> str:
    normalized = str(value or "").strip().lower()
    if len(normalized) > 64 or not _EVENT_TYPE_RE.fullmatch(normalized):
        raise NotificationValidationError(
            "event_type 需为 `*`、`alert.*` 或点分事件名（如 alert.firing）"
        )
    return normalized


def normalize_min_severity(value: str) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in VALID_SEVERITIES:
        raise NotificationValidationError("min_severity 仅支持 info/warning/critical")
    return normalized


def canonical_alert_severity(value: object) -> str:
    raw = str(value or "").strip().lower()
    if raw in {"critical", "high", "p1", "sev1"}:
        return "critical"
    if raw in {"warning", "medium", "p2", "sev2"}:
        return "warning"
    if raw in {"info", "low", "p3", "p4", "sev3", "sev4"}:
        return "info"
    if raw in VALID_SEVERITIES:
        return raw
    return "warning"


def severity_rank(value: object) -> int:
    return {"info": 1, "warning": 2, "critical": 3}[canonical_alert_severity(value)]


def normalize_channels(channels: Iterable[str]) -> list[str]:
    if isinstance(channels, (str, bytes)) or not isinstance(channels, Iterable):
        raise NotificationValidationError("channels 需为渠道名数组")
    normalized: list[str] = []
    for raw in channels:
        channel = str(raw or "").strip().lower()
        if channel not in VALID_CHANNELS:
            raise NotificationValidationError(
                f"不支持的渠道 `{channel or '空'}`；可选: {', '.join(VALID_CHANNELS)}"
            )
        if channel not in normalized:
            normalized.append(channel)
    if not normalized:
        raise NotificationValidationError("channels 至少包含一个渠道")
    return normalized


def normalize_delivery_mode(value: str) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in VALID_DELIVERY_MODES:
        raise NotificationValidationError("delivery_mode 仅支持 immediate/digest")
    return normalized


def normalize_timezone(value: str) -> str:
    name = str(value or "").strip() or "UTC"
    if len(name) > 64:
        raise NotificationValidationError("timezone 过长")
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise NotificationValidationError("timezone 必须是有效的 IANA 时区") from exc
    return name


def _normalize_hhmm(value: Optional[str], *, field: str, required: bool) -> Optional[str]:
    if value is None or str(value).strip() == "":
        if required:
            raise NotificationValidationError(f"{field} 在免打扰启用时必填，格式 HH:MM")
        return None
    normalized = str(value).strip()
    if not _HHMM_RE.fullmatch(normalized):
        raise NotificationValidationError(f"{field} 需为 HH:MM（24 小时制）")
    return normalized


def _minutes(hhmm: str) -> int:
    hour, minute = hhmm.split(":", 1)
    return int(hour) * 60 + int(minute)


def _now_local(pref_or_none: Optional[NotificationPreference], current: datetime) -> datetime:
    timezone_name = getattr(pref_or_none, "timezone", None) or "UTC"
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        tz = UTC  # type: ignore[assignment]
    return current.replace(tzinfo=UTC).astimezone(tz)


def in_dnd(preferences: Optional[NotificationPreference], now: Optional[datetime]) -> bool:
    """True when ``now`` (UTC) falls in the recipient's local DND window (end exclusive)."""
    if preferences is None or not preferences.dnd_enabled:
        return False
    start = preferences.dnd_start
    end = preferences.dnd_end
    if not start or not end:
        return False
    current = current_utc(now)
    local_now = _now_local(preferences, current)
    minute_now = local_now.hour * 60 + local_now.minute
    start_min = _minutes(start)
    end_min = _minutes(end)
    if start_min == end_min:
        return True
    if start_min < end_min:
        return start_min <= minute_now < end_min
    return minute_now >= start_min or minute_now < end_min


def _local_aware_to_utc_naive(tz: ZoneInfo, day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=tz).astimezone(UTC).replace(tzinfo=None)


def dnd_end_utc(preferences: Optional[NotificationPreference], now: Optional[datetime]) -> datetime:
    """Return the next UTC instant at which an active DND window ends."""
    current = current_utc(now)
    if preferences is None or not preferences.dnd_enabled or not preferences.dnd_start or not preferences.dnd_end:
        return current
    tz = ZoneInfo(preferences.timezone or "UTC")
    local_now = _now_local(preferences, current)
    minute_now = local_now.hour * 60 + local_now.minute
    start_min = _minutes(preferences.dnd_start)
    end_min = _minutes(preferences.dnd_end)
    end_hour, end_minute = (int(part) for part in preferences.dnd_end.split(":", 1))
    end_time = time(end_hour, end_minute)
    if start_min == end_min:
        return current + timedelta(days=1)
    if start_min < end_min:
        target_day = local_now.date()
    elif minute_now >= start_min:
        target_day = local_now.date() + timedelta(days=1)
    else:
        target_day = local_now.date()
    return _local_aware_to_utc_naive(tz, target_day, end_time)


def digest_window_for(
    preferences: Optional[NotificationPreference], now: Optional[datetime]
) -> tuple[datetime, datetime]:
    """Return the latest completed digest window ``(start, end)`` in UTC for this user."""
    current = current_utc(now)
    tz_name = getattr(preferences, "timezone", None) or "UTC"
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = UTC  # type: ignore[assignment]
    local_now = current.replace(tzinfo=UTC).astimezone(tz)
    wall = local_now.replace(tzinfo=None)
    frequency = getattr(preferences, "digest_frequency", None) or "daily"
    configured_hour = getattr(preferences, "digest_hour", None)
    hour = int(cast(int, configured_hour)) if configured_hour is not None else 9
    configured_minute = getattr(preferences, "digest_minute", None)
    minute = int(cast(int, configured_minute)) if configured_minute is not None else 0
    at = time(hour, minute)
    if frequency == "hourly":
        end = datetime.combine(wall.date(), time(wall.hour, minute))
        if end > wall:
            end -= timedelta(hours=1)
        start = end - timedelta(hours=1)
    elif frequency == "weekly":
        monday = wall.date() - timedelta(days=wall.weekday())
        end = datetime.combine(monday, at)
        if end > wall:
            end -= timedelta(days=7)
        start = end - timedelta(days=7)
    else:
        end = datetime.combine(wall.date(), at)
        if end > wall:
            end -= timedelta(days=1)
        start = end - timedelta(days=1)
    end_utc = _local_aware_to_utc_naive(tz, end.date(), end.time())
    start_utc = _local_aware_to_utc_naive(tz, start.date(), start.time())
    return start_utc, end_utc


def digest_dedupe_key(username: str, frequency: str, window_end: datetime) -> str:
    return f"digest:v1:{username}:{frequency}:{window_end.isoformat(timespec='seconds')}"


def event_type_matches(subscribed: str, event_type: str) -> bool:
    if subscribed == "*" or subscribed == event_type:
        return True
    if subscribed.endswith(".*"):
        return event_type.startswith(subscribed[:-1])
    return False


def _event_type_specificity(subscribed: str) -> int:
    if subscribed == "*":
        return 1
    if subscribed.endswith(".*"):
        return 2
    return 3


def make_delivery_dedupe_key(
    *, event_id: int, event_type: str, kind: str, principal: str, channel: str
) -> str:
    # The final recipient is deliberately excluded: a replay after an on-call routing
    # change must not create a second logical notification for the same principal.
    return json.dumps(
        ["v1", "alert", int(event_id), event_type, kind, principal, channel],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def delivery_principal(row: NotificationDelivery) -> str:
    try:
        parsed = json.loads(row.dedupe_key)
        if isinstance(parsed, list) and len(parsed) >= 6 and parsed[0] == "v1":
            return str(parsed[5])
    except (TypeError, ValueError, json.JSONDecodeError):
        pass
    return row.recipient


def default_preference(username: str) -> NotificationPreference:
    return NotificationPreference(
        username=username,
        timezone="UTC",
        dnd_enabled=False,
        dnd_start=None,
        dnd_end=None,
        digest_enabled=True,
        digest_frequency="daily",
        digest_hour=9,
        digest_minute=0,
    )


def get_preference(db: Session, username: str) -> NotificationPreference:
    row = db.query(NotificationPreference).filter(NotificationPreference.username == username).first()
    return row if row is not None else default_preference(username)


def active_oncall_agent(db: Session, principal: str, now: datetime) -> Optional[str]:
    row = (
        db.query(NotificationOncallAgent)
        .join(User, User.username == NotificationOncallAgent.agent_username)
        .filter(
            NotificationOncallAgent.principal_username == principal,
            NotificationOncallAgent.enabled == True,  # noqa: E712
            NotificationOncallAgent.starts_at <= now,
            NotificationOncallAgent.ends_at > now,
            User.is_active == True,  # noqa: E712
        )
        .order_by(NotificationOncallAgent.starts_at.desc(), NotificationOncallAgent.id.desc())
        .first()
    )
    return row.agent_username if row is not None else None


def _resolve_recipient(db: Session, principal: str, now: datetime) -> str:
    agent = active_oncall_agent(db, principal, now)
    if agent and agent != principal:
        return agent
    return principal


# ---------------------------------------------------------------------------
# Explicit DTO serializers (no claim_token or raw transport secrets)
# ---------------------------------------------------------------------------


def _base_dto(cid: str) -> dict[str, Any]:
    return {"schema_version": DTO_SCHEMA_VERSION, "correlation_id": cid}


def serialize_subscription(row: NotificationSubscription, cid: str) -> dict[str, Any]:
    try:
        channels = json.loads(row.channels_json or "[]")
        if not isinstance(channels, list):
            channels = []
    except (TypeError, ValueError, json.JSONDecodeError):
        channels = []
    return {
        **_base_dto(cid),
        "id": int(row.id),
        "username": row.username,
        "event_type": row.event_type,
        "min_severity": row.min_severity,
        "channels": [str(item) for item in channels],
        "delivery_mode": row.delivery_mode,
        "enabled": bool(row.enabled),
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def serialize_preference(row: NotificationPreference, cid: str) -> dict[str, Any]:
    return {
        **_base_dto(cid),
        "id": int(row.id) if row.id is not None else None,
        "username": row.username,
        "timezone": row.timezone or "UTC",
        "dnd_enabled": bool(row.dnd_enabled),
        "dnd_start": row.dnd_start,
        "dnd_end": row.dnd_end,
        "digest_enabled": bool(row.digest_enabled),
        "digest_frequency": row.digest_frequency or "daily",
        "digest_hour": int(row.digest_hour if row.digest_hour is not None else 9),
        "digest_minute": int(row.digest_minute if row.digest_minute is not None else 0),
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def serialize_oncall(row: NotificationOncallAgent, cid: str) -> dict[str, Any]:
    return {
        **_base_dto(cid),
        "id": int(row.id),
        "principal_username": row.principal_username,
        "agent_username": row.agent_username,
        "starts_at": utc_iso_z(row.starts_at),
        "ends_at": utc_iso_z(row.ends_at),
        "enabled": bool(row.enabled),
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def serialize_delivery(row: NotificationDelivery, cid: str) -> dict[str, Any]:
    principal = delivery_principal(row)
    return {
        **_base_dto(cid),
        "id": int(row.id),
        "alert_event_id": row.alert_event_id,
        "source_outbox_id": row.source_outbox_id,
        "event_type": row.event_type,
        "severity": row.severity,
        "recipient": row.recipient,
        "principal_username": principal,
        "on_call_routed": principal != row.recipient,
        "channel": row.channel,
        "title": row.title,
        "message": _safe_error_text(row.message, limit=4000),
        "status": row.status,
        "delivery_mode": row.delivery_mode,
        "dedupe_key": row.dedupe_key,
        "correlation_id": row.correlation_id or cid,
        "attempts": int(row.attempts or 0),
        "max_attempts": int(row.max_attempts or 0),
        "next_attempt_at": utc_iso_z(row.next_attempt_at),
        "last_error": _safe_error_text(row.last_error, limit=1000),
        "digest_id": row.digest_id,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
        "delivered_at": utc_iso_z(row.delivered_at),
    }


def serialize_attempt(row: NotificationDeliveryAttempt, cid: str) -> dict[str, Any]:
    return {
        **_base_dto(cid),
        "id": int(row.id),
        "delivery_id": int(row.delivery_id),
        "attempt_no": int(row.attempt_no),
        "channel": row.channel,
        "status": row.status,
        "error": _safe_error_text(row.error, limit=1000),
        "correlation_id": row.correlation_id or cid,
        "attempted_at": utc_iso_z(row.attempted_at),
    }


def serialize_digest(row: NotificationDigest, cid: str) -> dict[str, Any]:
    return {
        **_base_dto(cid),
        "id": int(row.id),
        "username": row.username,
        "window_start": utc_iso_z(row.window_start),
        "window_end": utc_iso_z(row.window_end),
        "scheduled_for": utc_iso_z(row.scheduled_for),
        "status": row.status,
        "item_count": int(row.item_count or 0),
        "attempts": int(row.attempts or 0),
        "max_attempts": int(row.max_attempts or 0),
        "last_error": _safe_error_text(row.last_error, limit=1000),
        "correlation_id": row.correlation_id or cid,
        "dedupe_key": row.dedupe_key,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
        "sent_at": utc_iso_z(row.sent_at),
    }


# ---------------------------------------------------------------------------
# Audited CRUD
# ---------------------------------------------------------------------------


def list_subscriptions(db: Session, *, actor: User, username: Optional[str] = None) -> list[NotificationSubscription]:
    query = db.query(NotificationSubscription)
    if username:
        if username != actor.username and not _is_admin(actor):
            raise NotificationForbiddenError("用户只能查看自己的订阅")
        query = query.filter(NotificationSubscription.username == username)
    elif not _is_admin(actor):
        query = query.filter(NotificationSubscription.username == actor.username)
    return query.order_by(NotificationSubscription.username.asc(), NotificationSubscription.id.asc()).all()


def _ensure_user_exists(db: Session, username: str) -> None:
    if db.query(User.id).filter(User.username == username).first() is None:
        raise NotificationValidationError(f"用户不存在: {username}")


def create_subscription(
    db: Session,
    *,
    actor: User,
    event_type: str,
    channels: Sequence[str],
    min_severity: str = "info",
    delivery_mode: str = "immediate",
    enabled: bool = True,
    username: Optional[str] = None,
    correlation_id: Optional[str] = None,
) -> NotificationSubscription:
    cid = new_correlation_id(correlation_id)
    target = str(username or actor.username).strip()
    if target != actor.username and not _is_admin(actor):
        raise NotificationForbiddenError("用户只能为自己创建订阅")
    _ensure_user_exists(db, target)
    normalized_event = normalize_event_type(event_type)
    normalized_channels = normalize_channels(channels)
    severity = normalize_min_severity(min_severity)
    mode = normalize_delivery_mode(delivery_mode)
    now = utc_now()
    row = NotificationSubscription(
        username=target,
        event_type=normalized_event,
        min_severity=severity,
        channels_json=json.dumps(normalized_channels, ensure_ascii=False),
        delivery_mode=mode,
        enabled=bool(enabled),
        created_by=actor.username,
        created_at=now,
        updated_at=now,
    )
    try:
        db.add(row)
        db.flush()
        record_audit(
            db,
            username=actor.username,
            module="NOTIFICATIONS",
            action="SUBSCRIPTION_CREATE",
            target=f"notification_subscription:{row.id}",
            detail=json.dumps(
                {
                    "username": target,
                    "event_type": normalized_event,
                    "min_severity": severity,
                    "channels": normalized_channels,
                    "delivery_mode": mode,
                    "enabled": bool(enabled),
                },
                ensure_ascii=False,
            ),
            correlation_id=cid,
            commit=False,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise NotificationConflictError("该用户已存在相同 event_type 的订阅") from exc
    except NotificationError:
        db.rollback()
        raise
    db.refresh(row)
    return row


_SUBSCRIPTION_FIELDS = {"username", "event_type", "min_severity", "channels", "delivery_mode", "enabled"}


def update_subscription(
    db: Session,
    *,
    actor: User,
    subscription_id: int,
    changes: dict[str, Any],
    correlation_id: Optional[str] = None,
) -> NotificationSubscription:
    cid = new_correlation_id(correlation_id)
    row = db.get(NotificationSubscription, subscription_id)
    if row is None:
        raise NotificationNotFoundError("订阅不存在")
    if row.username != actor.username and not _is_admin(actor):
        raise NotificationForbiddenError("用户只能修改自己的订阅")
    unknown = set(changes) - _SUBSCRIPTION_FIELDS
    if unknown:
        raise NotificationValidationError(f"不支持的订阅字段: {', '.join(sorted(unknown))}")
    new_username = row.username
    new_event_type = row.event_type
    new_min_severity = row.min_severity
    new_channels_json = row.channels_json
    new_delivery_mode = row.delivery_mode
    new_enabled = bool(row.enabled)
    if "username" in changes:
        new_username = str(changes["username"] or "").strip()
        if not new_username:
            raise NotificationValidationError("username 不能为空")
        if new_username != row.username and not _is_admin(actor):
            raise NotificationForbiddenError("仅 admin 可把订阅转交给其他用户")
        if new_username != row.username:
            _ensure_user_exists(db, new_username)
    if "event_type" in changes:
        new_event_type = normalize_event_type(changes["event_type"])
    if "min_severity" in changes:
        new_min_severity = normalize_min_severity(changes["min_severity"])
    if "channels" in changes:
        channels = normalize_channels(changes["channels"])
        new_channels_json = json.dumps(channels, ensure_ascii=False)
    if "delivery_mode" in changes:
        new_delivery_mode = normalize_delivery_mode(changes["delivery_mode"])
    if "enabled" in changes:
        if not isinstance(changes["enabled"], bool):
            raise NotificationValidationError("enabled 需为布尔值")
        new_enabled = changes["enabled"]
    row.username = new_username
    row.event_type = new_event_type
    row.min_severity = new_min_severity
    row.channels_json = new_channels_json
    row.delivery_mode = new_delivery_mode
    row.enabled = new_enabled
    row.updated_at = utc_now()
    try:
        db.flush()
        record_audit(
            db,
            username=actor.username,
            module="NOTIFICATIONS",
            action="SUBSCRIPTION_UPDATE",
            target=f"notification_subscription:{row.id}",
            detail=json.dumps(
                {
                    "username": row.username,
                    "event_type": row.event_type,
                    "changed_fields": sorted(changes.keys()),
                },
                ensure_ascii=False,
            ),
            correlation_id=cid,
            commit=False,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise NotificationConflictError("该用户已存在相同 event_type 的订阅") from exc
    except NotificationError:
        db.rollback()
        raise
    db.refresh(row)
    return row


def delete_subscription(
    db: Session,
    *,
    actor: User,
    subscription_id: int,
    correlation_id: Optional[str] = None,
) -> None:
    cid = new_correlation_id(correlation_id)
    row = db.get(NotificationSubscription, subscription_id)
    if row is None:
        raise NotificationNotFoundError("订阅不存在")
    if row.username != actor.username and not _is_admin(actor):
        raise NotificationForbiddenError("用户只能删除自己的订阅")
    snapshot = f"{row.username}:{row.event_type}"
    db.delete(row)
    db.flush()
    record_audit(
        db,
        username=actor.username,
        module="NOTIFICATIONS",
        action="SUBSCRIPTION_DELETE",
        target=f"notification_subscription:{subscription_id}",
        detail=json.dumps({"subscription": snapshot}, ensure_ascii=False),
        correlation_id=cid,
        commit=False,
    )
    db.commit()


_PREFERENCE_FIELDS = {
    "timezone",
    "dnd_enabled",
    "dnd_start",
    "dnd_end",
    "digest_enabled",
    "digest_frequency",
    "digest_hour",
    "digest_minute",
}


def update_preferences(
    db: Session,
    *,
    actor: User,
    changes: dict[str, Any],
    correlation_id: Optional[str] = None,
) -> NotificationPreference:
    cid = new_correlation_id(correlation_id)
    unknown = set(changes) - _PREFERENCE_FIELDS
    if unknown:
        raise NotificationValidationError(f"不支持的偏好字段: {', '.join(sorted(unknown))}")
    row = db.query(NotificationPreference).filter(NotificationPreference.username == actor.username).first()
    created = row is None
    if row is None:
        row = default_preference(actor.username)
    timezone_name = normalize_timezone(changes.get("timezone", row.timezone or "UTC"))
    dnd_enabled = changes.get("dnd_enabled", bool(row.dnd_enabled))
    if not isinstance(dnd_enabled, bool):
        raise NotificationValidationError("dnd_enabled 需为布尔值")
    raw_start = changes.get("dnd_start", row.dnd_start)
    raw_end = changes.get("dnd_end", row.dnd_end)
    dnd_start = _normalize_hhmm(raw_start, field="dnd_start", required=dnd_enabled)
    dnd_end = _normalize_hhmm(raw_end, field="dnd_end", required=dnd_enabled)
    if dnd_enabled and dnd_start == dnd_end:
        raise NotificationValidationError("免打扰开始与结束时间不能相同")
    digest_enabled = changes.get("digest_enabled", bool(row.digest_enabled))
    if not isinstance(digest_enabled, bool):
        raise NotificationValidationError("digest_enabled 需为布尔值")
    frequency = str(changes.get("digest_frequency", row.digest_frequency or "daily")).strip().lower()
    if frequency not in VALID_DIGEST_FREQUENCIES:
        raise NotificationValidationError("digest_frequency 仅支持 daily/hourly/weekly")
    digest_hour = changes.get("digest_hour", row.digest_hour if row.digest_hour is not None else 9)
    digest_minute = changes.get("digest_minute", row.digest_minute if row.digest_minute is not None else 0)
    if isinstance(digest_hour, bool) or not isinstance(digest_hour, int) or not 0 <= digest_hour <= 23:
        raise NotificationValidationError("digest_hour 需为 0..23 的整数")
    if isinstance(digest_minute, bool) or not isinstance(digest_minute, int) or not 0 <= digest_minute <= 59:
        raise NotificationValidationError("digest_minute 需为 0..59 的整数")
    now = utc_now()
    row.timezone = timezone_name
    row.dnd_enabled = dnd_enabled
    row.dnd_start = dnd_start
    row.dnd_end = dnd_end
    row.digest_enabled = digest_enabled
    row.digest_frequency = frequency
    row.digest_hour = digest_hour
    row.digest_minute = digest_minute
    row.updated_at = now
    if created:
        row.created_at = now
        db.add(row)
    try:
        db.flush()
        record_audit(
            db,
            username=actor.username,
            module="NOTIFICATIONS",
            action="PREFERENCE_UPDATE",
            target=f"notification_preferences:{actor.username}",
            detail=json.dumps(
                {
                    "changed_fields": sorted(changes.keys()),
                    "timezone": row.timezone,
                    "dnd_enabled": row.dnd_enabled,
                    "digest_enabled": row.digest_enabled,
                    "digest_frequency": row.digest_frequency,
                    "digest_hour": row.digest_hour,
                    "digest_minute": row.digest_minute,
                },
                ensure_ascii=False,
            ),
            correlation_id=cid,
            commit=False,
        )
        db.commit()
    except NotificationError:
        db.rollback()
        raise
    db.refresh(row)
    return row


def list_oncall(db: Session, *, actor: User) -> list[NotificationOncallAgent]:
    query = db.query(NotificationOncallAgent)
    if not _is_admin(actor):
        query = query.filter(
            or_(
                NotificationOncallAgent.principal_username == actor.username,
                NotificationOncallAgent.agent_username == actor.username,
            )
        )
    return query.order_by(NotificationOncallAgent.id.desc()).all()


_ONCALL_FIELDS = {"principal_username", "agent_username", "starts_at", "ends_at", "enabled"}


def _validate_oncall_usernames(db: Session, principal: str, agent: str) -> None:
    if not principal or not agent:
        raise NotificationValidationError("principal_username 与 agent_username 必填")
    if len(principal) > 64 or len(agent) > 64:
        raise NotificationValidationError("用户名过长")
    _ensure_user_exists(db, principal)
    agent_row = db.query(User).filter(User.username == agent).first()
    if agent_row is None or not bool(agent_row.is_active):
        raise NotificationValidationError("代理用户不存在或未启用")


def create_oncall(
    db: Session,
    *,
    actor: User,
    principal_username: str,
    agent_username: str,
    starts_at: datetime | str,
    ends_at: datetime | str,
    enabled: bool = True,
    correlation_id: Optional[str] = None,
) -> NotificationOncallAgent:
    cid = new_correlation_id(correlation_id)
    _require_admin(actor)
    principal = str(principal_username or "").strip()
    agent = str(agent_username or "").strip()
    _validate_oncall_usernames(db, principal, agent)
    start = as_utc_naive(starts_at)
    end = as_utc_naive(ends_at)
    if start is None or end is None or start >= end:
        raise NotificationValidationError("值班代理时间窗需满足 starts_at < ends_at")
    now = utc_now()
    row = NotificationOncallAgent(
        principal_username=principal,
        agent_username=agent,
        starts_at=start,
        ends_at=end,
        enabled=bool(enabled),
        created_by=actor.username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        username=actor.username,
        module="NOTIFICATIONS",
        action="ONCALL_CREATE",
        target=f"notification_oncall_agent:{row.id}",
        detail=json.dumps(
            {
                "principal_username": principal,
                "agent_username": agent,
                "starts_at": utc_iso_z(start),
                "ends_at": utc_iso_z(end),
                "enabled": bool(enabled),
            },
            ensure_ascii=False,
        ),
        correlation_id=cid,
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return row


def update_oncall(
    db: Session,
    *,
    actor: User,
    oncall_id: int,
    changes: dict[str, Any],
    correlation_id: Optional[str] = None,
) -> NotificationOncallAgent:
    cid = new_correlation_id(correlation_id)
    _require_admin(actor)
    row = db.get(NotificationOncallAgent, oncall_id)
    if row is None:
        raise NotificationNotFoundError("值班代理配置不存在")
    unknown = set(changes) - _ONCALL_FIELDS
    if unknown:
        raise NotificationValidationError(f"不支持的值班代理字段: {', '.join(sorted(unknown))}")
    principal = str(changes.get("principal_username", row.principal_username)).strip()
    agent = str(changes.get("agent_username", row.agent_username)).strip()
    _validate_oncall_usernames(db, principal, agent)
    starts = as_utc_naive(changes.get("starts_at", row.starts_at))
    ends = as_utc_naive(changes.get("ends_at", row.ends_at))
    if starts is None or ends is None or starts >= ends:
        raise NotificationValidationError("值班代理时间窗需满足 starts_at < ends_at")
    enabled = changes.get("enabled", bool(row.enabled))
    if not isinstance(enabled, bool):
        raise NotificationValidationError("enabled 需为布尔值")
    row.principal_username = principal
    row.agent_username = agent
    row.starts_at = starts
    row.ends_at = ends
    row.enabled = enabled
    row.updated_at = utc_now()
    db.flush()
    record_audit(
        db,
        username=actor.username,
        module="NOTIFICATIONS",
        action="ONCALL_UPDATE",
        target=f"notification_oncall_agent:{row.id}",
        detail=json.dumps({"changed_fields": sorted(changes.keys())}, ensure_ascii=False),
        correlation_id=cid,
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return row


def delete_oncall(
    db: Session,
    *,
    actor: User,
    oncall_id: int,
    correlation_id: Optional[str] = None,
) -> None:
    cid = new_correlation_id(correlation_id)
    _require_admin(actor)
    row = db.get(NotificationOncallAgent, oncall_id)
    if row is None:
        raise NotificationNotFoundError("值班代理配置不存在")
    db.delete(row)
    db.flush()
    record_audit(
        db,
        username=actor.username,
        module="NOTIFICATIONS",
        action="ONCALL_DELETE",
        target=f"notification_oncall_agent:{oncall_id}",
        detail=json.dumps({"changed_fields": ["deleted"]}, ensure_ascii=False),
        correlation_id=cid,
        commit=False,
    )
    db.commit()


def list_deliveries(
    db: Session,
    *,
    actor: User,
    recipient: Optional[str] = None,
    status: Optional[str] = None,
    event_type: Optional[str] = None,
    channel: Optional[str] = None,
    digest_id: Optional[int] = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[NotificationDelivery], int]:
    query = db.query(NotificationDelivery)
    if _is_admin(actor):
        if recipient:
            query = query.filter(NotificationDelivery.recipient == recipient)
    else:
        if recipient and recipient != actor.username:
            raise NotificationForbiddenError("用户只能查看自己的投递记录")
        query = query.filter(NotificationDelivery.recipient == actor.username)
    if status:
        if status not in {"pending", "digesting", "delivered", "failed", "cancelled"}:
            raise NotificationValidationError("非法投递状态")
        query = query.filter(NotificationDelivery.status == status)
    if event_type:
        query = query.filter(NotificationDelivery.event_type == event_type)
    if channel:
        query = query.filter(NotificationDelivery.channel == channel)
    if digest_id is not None:
        query = query.filter(NotificationDelivery.digest_id == digest_id)
    total = query.count()
    rows = (
        query.order_by(NotificationDelivery.created_at.desc(), NotificationDelivery.id.desc())
        .offset(max(0, offset))
        .limit(max(1, min(limit, 500)))
        .all()
    )
    return rows, total


def list_delivery_attempts(
    db: Session, *, actor: User, delivery_id: int
) -> list[NotificationDeliveryAttempt]:
    delivery = db.get(NotificationDelivery, delivery_id)
    if delivery is None:
        raise NotificationNotFoundError("投递记录不存在")
    if delivery.recipient != actor.username and not _is_admin(actor):
        raise NotificationForbiddenError("用户只能查看自己的投递尝试")
    return (
        db.query(NotificationDeliveryAttempt)
        .filter(NotificationDeliveryAttempt.delivery_id == delivery_id)
        .order_by(NotificationDeliveryAttempt.attempt_no.asc(), NotificationDeliveryAttempt.id.asc())
        .all()
    )


def list_digests(
    db: Session,
    *,
    actor: User,
    username: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[NotificationDigest], int]:
    query = db.query(NotificationDigest)
    if _is_admin(actor):
        if username:
            query = query.filter(NotificationDigest.username == username)
    else:
        if username and username != actor.username:
            raise NotificationForbiddenError("用户只能查看自己的摘要")
        query = query.filter(NotificationDigest.username == actor.username)
    if status:
        if status not in {"pending", "ready", "sent", "failed"}:
            raise NotificationValidationError("非法摘要状态")
        query = query.filter(NotificationDigest.status == status)
    total = query.count()
    rows = (
        query.order_by(NotificationDigest.scheduled_for.desc(), NotificationDigest.id.desc())
        .offset(max(0, offset))
        .limit(max(1, min(limit, 500)))
        .all()
    )
    return rows, total


# ---------------------------------------------------------------------------
# Alert enqueue compatibility hook: fan-out subscriptions into durable deliveries
# ---------------------------------------------------------------------------


def _source_outbox_ids(db: Session, event_id: int, kind: str) -> dict[str, int]:
    rows = (
        db.query(NotificationOutbox, NotificationChannel)
        .outerjoin(NotificationChannel, NotificationChannel.id == NotificationOutbox.channel_id)
        .filter(NotificationOutbox.event_id == event_id, NotificationOutbox.kind == kind)
        .order_by(NotificationOutbox.id.asc())
        .all()
    )
    mapping: dict[str, int] = {}
    for outbox, channel in rows:
        candidates = [str(outbox.channel_name or "").strip().lower()]
        if channel is not None and channel.channel_type:
            candidates.append(str(channel.channel_type).strip().lower())
        for name in candidates:
            if name and name not in mapping:
                mapping[name] = int(outbox.id)
    return mapping


def fanout_alert_event(
    db: Session,
    event: AlertEvent,
    *,
    kind: str,
    title: str,
    message: str,
    now: Optional[datetime] = None,
    correlation_id: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> int:
    """Persist subscription-matched deliveries. Does not commit; callers own the transaction."""
    if event.id is None:
        return 0
    if kind not in ("trigger", "resolved"):
        raise ValueError(f"未知通知类型: {kind}")
    current = current_utc(now)
    cid = new_correlation_id(correlation_id)
    event_type = "alert.firing" if kind == "trigger" else "alert.resolved"
    severity = canonical_alert_severity(getattr(event, "severity", None))
    event_rank = severity_rank(severity)
    subs = (
        db.query(NotificationSubscription)
        .filter(NotificationSubscription.enabled == True)  # noqa: E712
        .order_by(NotificationSubscription.id.asc())
        .all()
    )
    choices: dict[tuple[str, str], tuple[int, str]] = {}
    for sub in subs:
        if not event_type_matches(sub.event_type, event_type):
            continue
        if event_rank < severity_rank(sub.min_severity):
            continue
        try:
            subscribed_channels = json.loads(sub.channels_json or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(subscribed_channels, list):
            continue
        specificity = _event_type_specificity(sub.event_type)
        for raw_channel in subscribed_channels:
            channel = str(raw_channel or "").strip().lower()
            if channel not in VALID_CHANNELS:
                continue
            key = (sub.username, channel)
            previous = choices.get(key)
            if previous is None or specificity > previous[0]:
                choices[key] = (specificity, normalize_delivery_mode(sub.delivery_mode))
    if not choices:
        return 0
    outbox_map = _source_outbox_ids(db, int(event.id), kind)
    preference_cache: dict[str, NotificationPreference] = {}
    recipient_cache: dict[str, str] = {}
    dialect = db.get_bind().dialect.name
    created = 0
    for (principal, channel), (_specificity, subscription_mode) in sorted(choices.items()):
        if principal not in recipient_cache:
            recipient_cache[principal] = _resolve_recipient(db, principal, current)
        recipient = recipient_cache[principal]
        if recipient not in preference_cache:
            preference_cache[recipient] = get_preference(db, recipient)
        preferences = preference_cache[recipient]
        effective_mode = subscription_mode
        if effective_mode == "digest" and not preferences.digest_enabled:
            effective_mode = "immediate"
        if in_dnd(preferences, current):
            if preferences.digest_enabled:
                effective_mode = "digest"
                status = "digesting"
                next_attempt = current
            else:
                effective_mode = "immediate"
                status = "pending"
                next_attempt = dnd_end_utc(preferences, current)
        elif effective_mode == "digest":
            status = "digesting"
            next_attempt = current
        else:
            effective_mode = "immediate"
            status = "pending"
            next_attempt = current
        dedupe_key = make_delivery_dedupe_key(
            event_id=int(event.id),
            event_type=event_type,
            kind=kind,
            principal=principal,
            channel=channel,
        )
        values = {
            "alert_event_id": int(event.id),
            "source_outbox_id": outbox_map.get(channel),
            "event_type": event_type,
            "severity": severity,
            "recipient": recipient,
            "channel": channel,
            "title": str(title or "")[:2000],
            "message": str(message or ""),
            "status": status,
            "delivery_mode": effective_mode,
            "dedupe_key": dedupe_key,
            "correlation_id": cid,
            "attempts": 0,
            "max_attempts": int(max_attempts),
            "next_attempt_at": next_attempt,
            "claim_token": None,
            "last_error": "",
            "digest_id": None,
            "created_at": current,
            "updated_at": current,
            "delivered_at": None,
        }
        statement = (
            postgresql_insert(NotificationDelivery)
            if dialect == "postgresql"
            else sqlite_insert(NotificationDelivery)
        )
        statement = statement.values(**values).on_conflict_do_nothing(index_elements=["dedupe_key"])
        result = db.execute(statement)
        created += int(getattr(result, "rowcount", 0) or 0)
    return created


def resolve_preference_for_recipient(db: Session, recipient: str) -> NotificationPreference:
    return get_preference(db, recipient)


def recipient_timezone_now(preferences: NotificationPreference, now: Optional[datetime]) -> datetime:
    return _now_local(preferences, current_utc(now))


def new_delivery_claim_token() -> str:
    return uuid.uuid4().hex + uuid.uuid4().hex


__all__ = [
    "DEFAULT_MAX_ATTEMPTS",
    "DTO_SCHEMA_VERSION",
    "NotificationConflictError",
    "NotificationError",
    "NotificationForbiddenError",
    "NotificationNotFoundError",
    "NotificationValidationError",
    "VALID_CHANNELS",
    "VALID_DELIVERY_MODES",
    "VALID_DIGEST_FREQUENCIES",
    "VALID_SEVERITIES",
    "active_oncall_agent",
    "canonical_alert_severity",
    "create_oncall",
    "create_subscription",
    "current_utc",
    "default_preference",
    "delete_oncall",
    "delete_subscription",
    "delivery_principal",
    "digest_dedupe_key",
    "digest_window_for",
    "dnd_end_utc",
    "event_type_matches",
    "fanout_alert_event",
    "get_preference",
    "in_dnd",
    "list_deliveries",
    "list_delivery_attempts",
    "list_digests",
    "list_oncall",
    "list_subscriptions",
    "make_delivery_dedupe_key",
    "new_correlation_id",
    "normalize_channels",
    "normalize_delivery_mode",
    "normalize_event_type",
    "normalize_min_severity",
    "normalize_timezone",
    "recipient_timezone_now",
    "resolve_preference_for_recipient",
    "serialize_attempt",
    "serialize_delivery",
    "serialize_digest",
    "serialize_oncall",
    "serialize_preference",
    "serialize_subscription",
    "update_oncall",
    "update_preferences",
    "update_subscription",
]

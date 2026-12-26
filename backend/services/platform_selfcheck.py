"""Leader-only platform self-monitoring, notifications and Prometheus samples.

The scheduler persists one small JSON snapshot in the shared uploads root. API workers
render metrics from that snapshot plus live disk/backup markers, so metrics do not rely
on process-local gauges. Platform alerts use the existing notification dispatchers but
only channels explicitly opted in with ``platform_alerts: true``.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import NotificationChannel
from backend.services.alert_service import dispatch_notification
from backend.services.storage_usage import disk_usage_snapshot

logger = logging.getLogger("aether.platform_selfcheck")

SELFCHECK_STATE_FILENAME = "platform_selfcheck_state.json"
BACKUP_STATE_FILENAME = "backup_state.json"
BACKUP_MAX_AGE_SECONDS = 25 * 3600
SELFCHECK_STALE_MULTIPLIER = 2
_WRITE_LOCK = threading.Lock()

PROBE_LABELS = {
    "database": "数据库往返",
    "redis": "Redis 连通",
    "disk": "数据盘水位",
    "audit_chain": "审计哈希链",
    "scheduler_lease": "调度租约",
    "backup": "备份新鲜度",
}


def selfcheck_state_path() -> Path:
    return Path(settings.UPLOAD_DIR) / SELFCHECK_STATE_FILENAME


def backup_state_path() -> Path:
    return Path(settings.UPLOAD_DIR) / BACKUP_STATE_FILENAME


def _as_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _parse_utc(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return _as_naive_utc(parsed)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def read_selfcheck_state(path: Path | str | None = None) -> Optional[dict[str, Any]]:
    target = Path(path) if path is not None else selfcheck_state_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def read_backup_state(path: Path | str | None = None) -> Optional[dict[str, Any]]:
    target = Path(path) if path is not None else backup_state_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _probe(status: str, detail: str, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"status": status, "detail": detail}
    result.update(extra)
    return result


def probe_database(db: Optional[Session]) -> dict[str, Any]:
    if db is None:
        return _probe("failed", "database_session_unavailable")
    try:
        value = db.execute(text("SELECT 1")).scalar_one()
        if int(value) != 1:
            return _probe("failed", "unexpected_roundtrip_result")
        return _probe("ok", "SELECT 1")
    except Exception as exc:  # noqa: BLE001 - probe must report failures, not raise
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return _probe("failed", f"roundtrip_failed:{type(exc).__name__}")


def probe_redis() -> dict[str, Any]:
    if not (settings.REDIS_URL or "").strip():
        return _probe("unconfigured", "OPS_REDIS_URL 未配置")
    try:
        from backend.core.state_store import get_redis_client

        client = get_redis_client()
        if client is None:
            return _probe("failed", "redis_client_unavailable")
        pong = client.ping()
        if pong is True or pong == b"PONG":
            return _probe("ok", "PING")
        return _probe("failed", "unexpected_ping_response")
    except Exception as exc:  # noqa: BLE001
        return _probe("failed", f"ping_failed:{type(exc).__name__}")


def probe_disk(warn_percent: Optional[float] = None, *, path: Path | str | None = None) -> dict[str, Any]:
    threshold = float(settings.PLATFORM_DISK_WARN_PERCENT if warn_percent is None else warn_percent)
    try:
        snapshot = disk_usage_snapshot(path)
    except OSError as exc:
        return _probe("failed", f"disk_usage_failed:{type(exc).__name__}")
    used_percent = float(snapshot["used_percent"])
    status = "failed" if used_percent >= threshold else "ok"
    detail = f"used_percent={used_percent:.4f} threshold={threshold:g}"
    return _probe(
        status,
        detail,
        used_percent=used_percent,
        free_bytes=int(snapshot["free_bytes"]),
        total_bytes=int(snapshot["total_bytes"]),
    )


def probe_audit(db: Optional[Session]) -> dict[str, Any]:
    if db is None:
        return _probe("failed", "audit_db_unavailable")
    try:
        from backend.services.audit_service import verify_audit_chain

        report = verify_audit_chain(db)
    except Exception as exc:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return _probe("failed", f"verify_failed:{type(exc).__name__}")
    ok = bool(report.get("ok"))
    return _probe(
        "ok" if ok else "failed",
        "ok" if ok else f"first_break_id={report.get('first_break_id')}",
        checked=int(report.get("checked") or 0),
        first_break_id=report.get("first_break_id"),
    )


def probe_lease(lease_ok: Optional[bool]) -> dict[str, Any]:
    if lease_ok is None:
        return _probe("unconfigured", "未注入调度租约状态")
    if lease_ok:
        return _probe("ok", "leader_lease_held")
    return _probe("failed", "leader_lease_not_held")


def evaluate_backup_freshness(payload: Optional[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Pure boundary logic for the 25-hour backup freshness contract.

    Exactly 25 hours is still acceptable ("超过 25 小时" is strictly greater). A missing
    marker is ``unconfigured``; a corrupt marker or future timestamp is a failure.
    """
    current = _as_naive_utc(now)
    if payload is None:
        return _probe("unconfigured", "backup_state.json 不存在或不可读")
    raw = payload.get("last_success_at")
    succeeded = _parse_utc(raw)
    if succeeded is None:
        return _probe("failed", "last_success_at 缺失或格式无效")
    age = (current - succeeded).total_seconds()
    if age < -300:
        return _probe("failed", "last_success_at 晚于当前时间（时钟异常）", age_seconds=age)
    age = max(0.0, age)
    if age > BACKUP_MAX_AGE_SECONDS:
        return _probe(
            "failed",
            f"backup_stale:age_seconds={int(age)} > {BACKUP_MAX_AGE_SECONDS}",
            age_seconds=round(age, 3),
            last_success_at=utc_iso_z(succeeded),
        )
    return _probe(
        "ok",
        f"age_seconds={int(age)} <= {BACKUP_MAX_AGE_SECONDS}",
        age_seconds=round(age, 3),
        last_success_at=utc_iso_z(succeeded),
    )


def probe_backup(now: datetime, *, path: Path | str | None = None) -> dict[str, Any]:
    payload = read_backup_state(path)
    return evaluate_backup_freshness(payload, now)


def _channel_config(channel: NotificationChannel) -> dict[str, Any]:
    raw = channel.config_json
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def platform_alert_channels(db: Optional[Session]) -> list[NotificationChannel]:
    """Return only enabled channels that explicitly opted in to platform alerts."""
    if db is None:
        return []
    try:
        candidates = (
            db.query(NotificationChannel)
            .filter(NotificationChannel.enabled == True)  # noqa: E712
            .order_by(NotificationChannel.id.asc())
            .all()
        )
    except Exception:  # noqa: BLE001 - configuration lookup must not crash monitoring
        logger.exception("[SELFCHECK] 读取 platform_alerts 渠道失败")
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return []
    return [channel for channel in candidates if _channel_config(channel).get("platform_alerts") is True]


def _dispatch_platform_alerts(
    db: Optional[Session],
    probes: dict[str, dict[str, Any]],
    previous: dict[str, Any],
    now: datetime,
) -> dict[str, Any]:
    active: dict[str, Any] = {}
    previous_active = previous.get("alerts") if isinstance(previous, dict) else None
    if isinstance(previous_active, dict):
        for key, value in previous_active.items():
            if isinstance(key, str) and isinstance(value, dict) and value.get("status") == "firing":
                active[key] = value

    channels = platform_alert_channels(db)
    channel_by_id = {int(channel.id): channel for channel in channels if channel.id is not None}
    failing = {f"platform_selfcheck:{name}" for name, result in probes.items() if result.get("status") == "failed"}
    stamp = utc_iso_z(now)

    for key in sorted(failing):
        if key in active:
            continue  # dedup: one firing notification per uninterrupted failure
        name = key.rsplit(":", 1)[-1]
        result = probes.get(name, {})
        title = f"[平台告警] 自检失败: {PROBE_LABELS.get(name, name)}"
        message = (
            f"dedup_key: {key}\n"
            f"探针: {name}\n"
            f"状态: {result.get('status')}\n"
            f"详情: {result.get('detail', '')}\n"
            f"检查时间: {stamp}"
        )
        notified_ids: list[int] = []
        outcomes: list[str] = []
        for channel in channels:
            try:
                ok, info = dispatch_notification(channel, title, message)
            except Exception as exc:  # noqa: BLE001
                ok, info = False, type(exc).__name__
            outcomes.append(f"{channel.name}({'OK' if ok else 'FAIL'})")
            if ok and channel.id is not None:
                notified_ids.append(int(channel.id))
                logger.warning("[SELFCHECK] 已发送平台告警 key=%s channel=%s", key, channel.name)
            elif not ok:
                logger.error("[SELFCHECK] 平台告警发送失败 key=%s channel=%s detail=%s", key, channel.name, info)
        active[key] = {
            "status": "firing",
            "probe": name,
            "fired_at": stamp,
            "notified_channel_ids": notified_ids,
            "dispatch_status": ", ".join(outcomes) if outcomes else "无 platform_alerts 渠道",
        }

    for key in sorted(list(active)):
        if key in failing:
            continue
        entry = active.pop(key)
        notified_ids = {int(cid) for cid in entry.get("notified_channel_ids", []) if isinstance(cid, int)}
        if not notified_ids:
            # Mirrors the alert-engine rule: no successful trigger delivery -> no recovery notice.
            continue
        name = entry.get("probe") or key.rsplit(":", 1)[-1]
        title = f"[已恢复] 平台自检: {PROBE_LABELS.get(name, name)}"
        message = (
            f"dedup_key: {key}\n"
            f"探针: {name}\n"
            f"当前状态: {probes.get(name, {}).get('status', 'unknown')}\n"
            f"触发时间: {entry.get('fired_at', '')}\n"
            f"恢复时间: {stamp}"
        )
        for channel_id in sorted(notified_ids):
            channel = channel_by_id.get(channel_id)
            if channel is None:
                continue  # channel disabled/deleted since trigger
            if _channel_config(channel).get("notify_on_resolve", True) is False:
                continue
            try:
                ok, info = dispatch_notification(channel, title, message)
            except Exception as exc:  # noqa: BLE001
                ok, info = False, type(exc).__name__
            if ok:
                logger.info("[SELFCHECK] 已发送平台恢复通知 key=%s channel=%s", key, channel.name)
            else:
                logger.error("[SELFCHECK] 平台恢复通知失败 key=%s channel=%s detail=%s", key, channel.name, info)
    return active


def run_platform_selfcheck(
    *,
    db: Optional[Session] = None,
    now: Optional[datetime] = None,
    lease_ok: Optional[bool] = None,
    state_path: Path | str | None = None,
    backup_path: Path | str | None = None,
    disk_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run all probes once, dedup/notify, persist the snapshot and return it."""
    current = _as_naive_utc(now) if now is not None else utc_now()
    owns_db = db is None
    if db is None:
        try:
            from backend.core.database import SessionLocal

            db = SessionLocal()
        except Exception:  # noqa: BLE001
            db = None
    previous = read_selfcheck_state(state_path) or {}
    try:
        probes: dict[str, dict[str, Any]] = {}
        probes["database"] = probe_database(db)
        probes["redis"] = probe_redis()
        probes["disk"] = probe_disk(path=disk_path)
        probes["audit_chain"] = probe_audit(db)
        probes["scheduler_lease"] = probe_lease(lease_ok)
        probes["backup"] = probe_backup(current, path=backup_path)
        alerts = _dispatch_platform_alerts(db, probes, previous, current)
        state: dict[str, Any] = {
            "schema_version": 1,
            "checked_at": utc_iso_z(current),
            "ok": all(result.get("status") != "failed" for result in probes.values()),
            "probes": probes,
            "alerts": alerts,
        }
        try:
            with _WRITE_LOCK:
                _atomic_write_json(Path(state_path) if state_path is not None else selfcheck_state_path(), state)
        except OSError:
            logger.exception("[SELFCHECK] 写入自检快照失败")
        return state
    finally:
        if owns_db and db is not None:
            try:
                db.close()
            except Exception:  # noqa: BLE001
                pass


def _metric_lines(
    name: str, help_text: str, samples: list[str], *, metric_type: str = "gauge"
) -> list[str]:
    return [f"# HELP {name} {help_text}", f"# TYPE {name} {metric_type}", *samples]


def render_platform_selfcheck_metrics(now: Optional[datetime] = None) -> list[str]:
    """Render persisted self-check health plus live disk/backup gauges for /metrics."""
    current = _as_naive_utc(now) if now is not None else utc_now()
    state = read_selfcheck_state() or {}
    probes = state.get("probes") if isinstance(state.get("probes"), dict) else {}
    checked_at = _parse_utc(state.get("checked_at"))
    stale_after = max(120, int(settings.PLATFORM_SELFCHECK_INTERVAL_SECONDS) * SELFCHECK_STALE_MULTIPLIER)
    state_age = (current - checked_at).total_seconds() if checked_at is not None else None
    fresh = state_age is not None and 0 <= state_age <= stale_after
    up = 1 if state.get("ok") is True and fresh else 0
    audit_probe = probes.get("audit_chain") if isinstance(probes.get("audit_chain"), dict) else {}
    audit_ok = 1 if audit_probe.get("status") == "ok" else 0
    lines = _metric_lines(
        "aether_platform_selfcheck_up",
        "Platform self-check health (1=all probes ok or honestly unconfigured, 0=failed or never run)",
        [f"aether_platform_selfcheck_up {up}"],
    )
    lines += _metric_lines(
        "aether_audit_chain_ok",
        "Latest platform self-check audit hash chain verification result",
        [f"aether_audit_chain_ok {audit_ok}"],
    )
    lines += _metric_lines(
        "aether_platform_selfcheck_age_seconds",
        "Age of the latest scheduler self-check snapshot (absent when no valid snapshot exists)",
        [f"aether_platform_selfcheck_age_seconds {state_age:.3f}"] if state_age is not None else [],
    )
    try:
        snapshot = disk_usage_snapshot()
        free_value = int(snapshot["free_bytes"])
        used_percent = float(snapshot["used_percent"])
    except OSError:
        free_value = 0
        used_percent = 100.0
    lines += _metric_lines(
        "aether_platform_disk_free_bytes",
        "Free bytes on the filesystem backing the shared upload data directory",
        [f'aether_platform_disk_free_bytes{{dir="uploads"}} {free_value}'],
    )
    lines += _metric_lines(
        "aether_platform_disk_used_percent",
        "Used percentage of the filesystem backing the shared upload data directory",
        [f'aether_platform_disk_used_percent{{dir="uploads"}} {used_percent:.4f}'],
    )
    backup = evaluate_backup_freshness(read_backup_state(), current)
    backup_samples: list[str] = []
    if backup.get("status") in {"ok", "failed"} and "age_seconds" in backup:
        age_value = max(0.0, float(backup["age_seconds"]))
        backup_samples.append(f"aether_backup_age_seconds {age_value:.3f}")
    lines += _metric_lines(
        "aether_backup_age_seconds",
        "Seconds since the last successful paired database+uploads backup (absent until a valid marker exists)",
        backup_samples,
    )
    backup_ok = backup.get("status") in {"ok", "failed"} and "age_seconds" in backup
    lines += _metric_lines(
        "aether_backup_marker_present",
        "Whether a valid backup marker with a successful recovery-set timestamp exists",
        [f"aether_backup_marker_present {1 if backup_ok else 0}"],
    )
    heartbeat_path = Path(settings.UPLOAD_DIR) / "scheduler_health.json"
    scheduler_up = 0
    scheduler_failures = 0
    try:
        heartbeat = json.loads(heartbeat_path.read_text(encoding="utf-8"))
        heartbeat_age = current.timestamp() - float(heartbeat["last_success_at"])
        scheduler_failures = int(heartbeat["consecutive_failures"])
        max_age = max(15, int(settings.COLLECT_INTERVAL_SECONDS) * 3)
        scheduler_up = int(0 <= heartbeat_age <= max_age and scheduler_failures < 3)
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        pass
    lines += _metric_lines(
        "aether_scheduler_loop_up",
        "Recent scheduler iteration success and bounded consecutive failures",
        [f"aether_scheduler_loop_up {scheduler_up}"],
    )
    lines += _metric_lines(
        "aether_scheduler_consecutive_failures",
        "Consecutive scheduler monitor iteration failures",
        [f"aether_scheduler_consecutive_failures {scheduler_failures}"],
    )
    return lines

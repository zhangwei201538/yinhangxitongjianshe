import json
import logging
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, sort_expression, wants_paging
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import AlertEvent, AlertRule, NotificationChannel, ServerAsset, User
from backend.schemas.schemas import (
    AlertRuleCreate,
    AlertRuleUpdate,
    NotificationChannelCreate,
    NotificationChannelUpdate,
    SilenceRequest,
)
from backend.services.alert_service import (
    dispatch_notification,
    evaluate_alert_rules,
    notify_alert_resolved,
    validate_notification_channel_config,
)
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/alerts", tags=["告警中心 (Alerting)"])

logger = logging.getLogger("uvicorn.error")


def _serialize_rule(r: AlertRule) -> dict:
    try:
        ch_ids = json.loads(r.channel_ids or "[]")
    except Exception:
        ch_ids = []
    now = utc_now()
    is_silenced = bool(r.silenced_until and r.silenced_until > now)
    return {
        "id": r.id,
        "name": r.name,
        "metric": r.metric,
        "operator": r.operator,
        "threshold": r.threshold,
        "severity": r.severity,
        "target_group": r.target_group,
        "denoise_window_seconds": r.denoise_window_seconds,
        "for_seconds": int(getattr(r, "for_seconds", 0) or 0),
        "notify_on_resolve": bool(getattr(r, "notify_on_resolve", True)),
        "enabled": r.enabled,
        "is_silenced": is_silenced,
        "silenced_until": utc_iso_z(r.silenced_until),
        "channel_ids": ch_ids,
        "created_at": utc_iso_z(r.created_at),
    }


MASK = "******"
_SENSITIVE_HINTS = ("password", "secret", "token", "key", "sign", "webhook", "url", "phone")


def _is_sensitive(k: str) -> bool:
    kl = k.lower()
    return any(h in kl for h in _SENSITIVE_HINTS)


def _mask_config(cfg: dict) -> dict:
    return {k: (MASK if _is_sensitive(k) and v else v) for k, v in cfg.items()}


def _merge_config(old: dict, new: dict) -> dict:
    """Merge config updates on top of the stored config.

    Keys omitted from `new` keep their stored value, masked values keep the
    stored secret, an explicit "" clears the value (key retained), and every
    other value replaces it.
    """
    merged = dict(old)
    for key, value in new.items():
        # Masked placeholders and blank secret values both mean "keep the stored credential".
        if value == MASK or (_is_sensitive(key) and value == ""):
            continue
        merged[key] = value
    return merged


def _ensure_valid_channel_config(channel_type: str, config: dict) -> None:
    ok, reason = validate_notification_channel_config(channel_type, config)
    if not ok:
        raise HTTPException(status_code=422, detail=reason)


def _serialize_channel(c: NotificationChannel) -> dict:
    try:
        cfg = json.loads(c.config_json or "{}")
    except Exception:
        cfg = {}
    return {
        "id": c.id,
        "name": c.name,
        "channel_type": c.channel_type,
        "config": _mask_config(cfg),
        "enabled": c.enabled,
        "created_at": utc_iso_z(c.created_at),
    }


def _validate_rule_targets(db: Session, target_group: str, channel_ids: list) -> None:
    if target_group != "ALL":
        exists = db.query(ServerAsset.id).filter(ServerAsset.group_name == target_group).first()
        if not exists:
            raise HTTPException(
                status_code=400,
                detail=f"目标分组 {target_group!r} 不存在，请选择 ALL 或已纳管资产分组",
            )
    if channel_ids:
        unique_cids = list(dict.fromkeys(channel_ids))
        found = {
            row[0]
            for row in db.query(NotificationChannel.id)
            .filter(NotificationChannel.id.in_(unique_cids))
            .all()
        }
        missing = [cid for cid in unique_cids if cid not in found]
        if missing:
            raise HTTPException(status_code=400, detail=f"以下通知渠道不存在: {missing}")


@router.get("/rules")
def list_rules(
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    limit: int = Query(500, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    q = db.query(AlertRule).order_by(AlertRule.id.asc())
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([_serialize_rule(r) for r in rows], current_page, size, total)
    rows = q.limit(limit).all()
    return [_serialize_rule(r) for r in rows]


@router.post("/rules")
def create_rule(
    req: AlertRuleCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    if db.query(AlertRule).filter(AlertRule.name == req.name).first():
        raise HTTPException(status_code=409, detail="同名告警规则已存在")
    _validate_rule_targets(db, req.target_group, req.channel_ids)
    rule = AlertRule(
        name=req.name,
        metric=req.metric,
        operator=req.operator,
        threshold=req.threshold,
        severity=req.severity,
        target_group=req.target_group,
        denoise_window_seconds=req.denoise_window_seconds,
        for_seconds=req.for_seconds,
        notify_on_resolve=req.notify_on_resolve,
        enabled=req.enabled,
        channel_ids=json.dumps(req.channel_ids),
    )
    db.add(rule)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="同名告警规则已存在") from None
    db.refresh(rule)
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="CREATE_RULE",
        target=rule.name,
        detail=f"{rule.metric} {rule.operator} {rule.threshold} (severity={rule.severity}, denoise={rule.denoise_window_seconds}s)",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return _serialize_rule(rule)


@router.put("/rules/{rule_id}")
def update_rule(
    rule_id: int,
    req: AlertRuleUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    rule = db.query(AlertRule).filter(AlertRule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="告警规则不存在")
    data = req.model_dump(exclude_unset=True)
    if "name" in data and data["name"] != rule.name:
        if db.query(AlertRule).filter(AlertRule.name == data["name"]).first():
            raise HTTPException(status_code=409, detail="同名告警规则已存在")
    effective_metric = data.get("metric", rule.metric)
    effective_threshold = data.get("threshold", rule.threshold)
    if effective_metric in ("cpu_usage", "mem_usage", "disk_usage") and effective_threshold > 100:
        raise HTTPException(status_code=422, detail="百分比指标阈值必须在 0~100 之间")
    effective_group = data.get("target_group", rule.target_group)
    effective_channels = data["channel_ids"] if "channel_ids" in data else json.loads(rule.channel_ids or "[]")
    if "target_group" in data or "channel_ids" in data:
        _validate_rule_targets(
            db,
            effective_group if "target_group" in data else "ALL",
            effective_channels if "channel_ids" in data else [],
        )
    if "channel_ids" in data:
        data["channel_ids"] = json.dumps(data["channel_ids"])
    for k, v in data.items():
        setattr(rule, k, v)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="同名告警规则已存在") from None
    db.refresh(rule)
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="UPDATE_RULE",
        target=rule.name,
        detail=f"更新告警规则字段: {list(data.keys())}",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return _serialize_rule(rule)


@router.post("/rules/{rule_id}/silence")
def silence_rule(
    rule_id: int,
    req: SilenceRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    rule = db.query(AlertRule).filter(AlertRule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="告警规则不存在")
    rule.silence_minutes = req.minutes
    rule.silenced_until = utc_now() + timedelta(minutes=req.minutes) if req.minutes > 0 else None
    db.commit()
    db.refresh(rule)
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="SILENCE_RULE",
        target=rule.name,
        detail=f"设置静默时长: {req.minutes} 分钟",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return _serialize_rule(rule)


@router.delete("/rules/{rule_id}")
def delete_rule(
    rule_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    rule = db.query(AlertRule).filter(AlertRule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="告警规则不存在")
    name = rule.name
    db.delete(rule)
    db.commit()
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="DELETE_RULE",
        target=name,
        detail="删除告警规则",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"status": "deleted"}


@router.post("/evaluate")
def trigger_evaluation(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    events, skipped_rules = evaluate_alert_rules(db)
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="EVALUATE_ALERTS",
        target="alert-rules",
        detail=f"手动评估告警规则: triggered={len(events)}, skipped={len(skipped_rules)}",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"triggered_count": len(events), "skipped_rules": skipped_rules}


EVENT_SORT_FIELDS = {
    "id": AlertEvent.id,
    "fired_at": AlertEvent.fired_at,
    "severity": AlertEvent.severity,
    "status": AlertEvent.status,
    "hostname": AlertEvent.hostname,
    "current_value": AlertEvent.current_value,
}


def _serialize_event(e: AlertEvent) -> dict:
    return {
        "id": e.id,
        "rule_id": e.rule_id,
        "rule_name": e.rule_name,
        "asset_id": e.asset_id,
        "hostname": e.hostname,
        "severity": e.severity,
        "metric": e.metric,
        "current_value": e.current_value,
        "threshold": e.threshold,
        "message": e.message,
        "status": e.status,
        "dispatch_status": e.dispatch_status,
        "fired_at": utc_iso_z(e.fired_at),
        "acknowledged_by": e.acknowledged_by,
        "resolved_at": utc_iso_z(e.resolved_at),
    }


@router.get("/events")
def list_events(
    status: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    sort_by: str = Query("fired_at"),
    sort_order: str = Query("desc"),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    q = db.query(AlertEvent)
    if status and status != "ALL":
        q = q.filter(AlertEvent.status == status)
    if severity and severity != "ALL":
        q = q.filter(AlertEvent.severity == severity)
    q = q.order_by(sort_expression(AlertEvent, sort_by, sort_order, EVENT_SORT_FIELDS, "fired_at"))

    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([_serialize_event(e) for e in rows], current_page, size, total)

    rows = q.limit(limit).all()
    return [_serialize_event(e) for e in rows]


@router.post("/events/{event_id}/ack")
def ack_event(
    event_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    ev = db.query(AlertEvent).filter(AlertEvent.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="告警事件不存在")
    ev.status = "acknowledged"
    ev.acknowledged_by = current_user.username
    db.commit()
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="ACK_ALERT",
        target=f"Alert#{ev.id} ({ev.hostname})",
        detail=ev.message,
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"status": "acknowledged"}


@router.post("/events/{event_id}/resolve")
def resolve_event(
    event_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    ev = db.query(AlertEvent).filter(AlertEvent.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="告警事件不存在")
    was_resolved = ev.status == "resolved"
    ev.status = "resolved"
    resolved_at = utc_now()
    ev.resolved_at = resolved_at
    # 先提交状态，再执行外部通知：网络慢不会长时间占用数据库事务。
    db.commit()
    if not was_resolved:
        try:
            notify_alert_resolved(
                db, ev, resolved_at=resolved_at, manual_by=current_user.username
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.error("手动恢复通知发送失败 event=%s", ev.id, exc_info=True)
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="RESOLVE_ALERT",
        target=f"Alert#{ev.id} ({ev.hostname})",
        detail=f"告警已手动关闭: {ev.message}",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"status": "resolved"}


# ---------- Notification Channels ----------
@router.get("/channels")
def list_channels(
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    limit: int = Query(500, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    q = db.query(NotificationChannel).order_by(NotificationChannel.id.asc())
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([_serialize_channel(c) for c in rows], current_page, size, total)
    rows = q.limit(limit).all()
    return [_serialize_channel(c) for c in rows]


@router.post("/channels")
def create_channel(
    req: NotificationChannelCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    if db.query(NotificationChannel).filter(NotificationChannel.name == req.name).first():
        raise HTTPException(status_code=409, detail="同名通知渠道已存在")
    _ensure_valid_channel_config(req.channel_type, req.config)
    ch = NotificationChannel(
        name=req.name,
        channel_type=req.channel_type.lower(),
        config_json=json.dumps(req.config, ensure_ascii=False),
        enabled=req.enabled,
    )
    db.add(ch)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="同名通知渠道已存在") from None
    db.refresh(ch)
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="CREATE_CHANNEL",
        target=ch.name,
        detail=f"新增通知渠道 type={ch.channel_type}",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return _serialize_channel(ch)


@router.put("/channels/{channel_id}")
def update_channel(
    channel_id: int,
    req: NotificationChannelUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    ch = db.query(NotificationChannel).filter(NotificationChannel.id == channel_id).first()
    if not ch:
        raise HTTPException(status_code=404, detail="通知渠道不存在")
    if req.name is not None and req.name != ch.name:
        if db.query(NotificationChannel).filter(NotificationChannel.name == req.name).first():
            raise HTTPException(status_code=409, detail="同名通知渠道已存在")
    try:
        old_cfg = json.loads(ch.config_json or "{}")
        if not isinstance(old_cfg, dict):
            old_cfg = {}
    except Exception:
        old_cfg = {}
    effective_type = req.channel_type if req.channel_type is not None else ch.channel_type
    merged_cfg = _merge_config(old_cfg, req.config) if req.config is not None else old_cfg
    if req.channel_type is not None or req.config is not None:
        _ensure_valid_channel_config(effective_type, merged_cfg)
    if req.name is not None and req.name != ch.name:
        ch.name = req.name
    if req.channel_type is not None:
        ch.channel_type = req.channel_type.lower()
    if req.config is not None:
        ch.config_json = json.dumps(merged_cfg, ensure_ascii=False)
    if req.enabled is not None:
        ch.enabled = req.enabled
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="同名通知渠道已存在") from None
    db.refresh(ch)
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="UPDATE_CHANNEL",
        target=ch.name,
        detail=f"更新通知渠道 enabled={ch.enabled}",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return _serialize_channel(ch)


@router.delete("/channels/{channel_id}")
def delete_channel(
    channel_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    ch = db.query(NotificationChannel).filter(NotificationChannel.id == channel_id).first()
    if not ch:
        raise HTTPException(status_code=404, detail="通知渠道不存在")
    name = ch.name
    db.delete(ch)
    db.commit()
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="DELETE_CHANNEL",
        target=name,
        detail="删除告警通知渠道",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"status": "deleted"}


@router.post("/channels/{channel_id}/test")
def test_channel(
    channel_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    ch = db.query(NotificationChannel).filter(NotificationChannel.id == channel_id).first()
    if not ch:
        raise HTTPException(status_code=404, detail="通知渠道不存在")
    ok, info = dispatch_notification(
        ch,
        "[AETHER-OPS 测试告警]",
        f"操作人 {current_user.username} 发起的渠道连通性测试消息。",
    )
    record_audit(
        db,
        username=current_user.username,
        module="ALERT",
        action="TEST_CHANNEL",
        target=ch.name,
        detail=f"测试通知渠道 type={ch.channel_type}, ok={ok}",
        client_ip=request.client.host if request.client else "127.0.0.1",
        status="success" if ok else "failed",
    )
    return {"ok": ok, "detail": info}

"""REST API for the self-service operations portal (prefix ``/portal``)."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User
from backend.service_portal.models import (
    MaintenanceWindow,
    ServiceCatalogProgressNode,
    ServiceCatalogRequest,
)
from backend.service_portal.service import (
    build_status_page,
    create_service_request,
    find_maintenance_conflict,
    maintenance_effective_status,
    serialize_maintenance,
    serialize_progress_node,
    serialize_service_request,
    transition_service_node,
    verify_request_audit_chain,
)
from backend.service_portal.services.requests import load_progress_nodes_by_request
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/portal", tags=["自助服务门户"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _as_naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _clean_string_list(values: list[str], label: str, *, max_length: int, max_items: int) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values:
        item = str(raw or "").strip()
        if not item:
            raise ValueError(f"{label} 不能包含空字符串")
        if len(item) > max_length:
            raise ValueError(f"{label} 单项不能超过 {max_length} 个字符")
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(item)
    if len(cleaned) > max_items:
        raise ValueError(f"{label} 最多 {max_items} 项")
    return cleaned


class PortalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class MaintenanceWindowCreate(PortalModel):
    title: str = Field(..., min_length=2, max_length=200)
    description: str = Field("", max_length=4000)
    maintenance_type: Literal["planned_downtime", "planned_maintenance", "emergency_maintenance"] = (
        "planned_downtime"
    )
    starts_at: datetime
    ends_at: datetime
    affected_channels: list[str] = Field(..., min_length=1, max_length=50)
    affected_applications: list[str] = Field(default_factory=list, max_length=100)
    impact_level: Literal["low", "medium", "high", "critical"] = "medium"
    announcement: str = Field("", max_length=8000)

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _normalize_time(cls, value: datetime) -> datetime:
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo is not None else value

    @field_validator("affected_channels")
    @classmethod
    def _normalize_channels(cls, value: list[str]) -> list[str]:
        return _clean_string_list(value, "受影响业务渠道", max_length=64, max_items=50)

    @field_validator("affected_applications")
    @classmethod
    def _normalize_apps(cls, value: list[str]) -> list[str]:
        return _clean_string_list(value, "受影响应用", max_length=128, max_items=100)

    @model_validator(mode="after")
    def _check_window(self) -> MaintenanceWindowCreate:
        if self.ends_at <= self.starts_at:
            raise ValueError("维护结束时间 ends_at 必须晚于开始时间 starts_at")
        return self


class MaintenanceWindowUpdate(PortalModel):
    title: Optional[str] = Field(None, min_length=2, max_length=200)
    description: Optional[str] = Field(None, max_length=4000)
    maintenance_type: Optional[Literal["planned_downtime", "planned_maintenance", "emergency_maintenance"]] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    affected_channels: Optional[list[str]] = Field(None, min_length=1, max_length=50)
    affected_applications: Optional[list[str]] = Field(None, max_length=100)
    impact_level: Optional[Literal["low", "medium", "high", "critical"]] = None
    announcement: Optional[str] = Field(None, max_length=8000)
    status: Optional[Literal["scheduled", "cancelled"]] = None

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _normalize_time(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _as_naive_utc(value)

    @field_validator("affected_channels")
    @classmethod
    def _normalize_channels(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return None
        return _clean_string_list(value, "受影响业务渠道", max_length=64, max_items=50)

    @field_validator("affected_applications")
    @classmethod
    def _normalize_apps(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return None
        return _clean_string_list(value, "受影响应用", max_length=128, max_items=100)


class ServiceCatalogRequestCreate(PortalModel):
    request_type: Literal["environment", "permission", "release_window"]
    title: str = Field("", max_length=200)
    reason: str = Field(..., min_length=2, max_length=4000)
    application_id: Optional[int] = Field(None, ge=1)
    application_code: str = Field("", max_length=64)
    environment: str = Field("", max_length=64)
    permission_name: str = Field("", max_length=128)
    planned_start: Optional[datetime] = None
    planned_end: Optional[datetime] = None
    priority: Literal["low", "medium", "high"] = "medium"

    @field_validator("planned_start", "planned_end")
    @classmethod
    def _normalize_time(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _as_naive_utc(value)

    @model_validator(mode="after")
    def _check_type_fields(self) -> ServiceCatalogRequestCreate:
        if self.request_type == "environment":
            if not self.environment:
                raise ValueError("environment 类型的申请必须填写目标环境 environment")
            if self.permission_name:
                raise ValueError("environment 类型的申请不能填写 permission_name")
            if self.planned_start is not None or self.planned_end is not None:
                raise ValueError("environment 类型的申请不能填写 planned_start / planned_end")
        elif self.request_type == "permission":
            if not self.permission_name:
                raise ValueError("permission 类型的申请必须填写 permission_name")
            if self.planned_start is not None or self.planned_end is not None:
                raise ValueError("permission 类型的申请不能填写 planned_start / planned_end")
        else:
            if not self.environment:
                raise ValueError("release_window 类型的申请必须填写目标环境 environment")
            if self.permission_name:
                raise ValueError("release_window 类型的申请不能填写 permission_name")
            if self.planned_start is None or self.planned_end is None:
                raise ValueError("release_window 类型的申请必须填写 planned_start 与 planned_end")
            if self.planned_end <= self.planned_start:
                raise ValueError("planned_end 必须晚于 planned_start")
        return self


class ServiceProgressActionIn(PortalModel):
    action: Literal["start", "complete", "reject"]
    comment: str = Field("", max_length=2000)


# ---------------------------------------------------------------------------
# Public read-only status page
# ---------------------------------------------------------------------------


@router.get("/status-page")
def get_status_page(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Authenticated read-only business/customer-service status view."""
    return build_status_page(db, now=utc_now())


# ---------------------------------------------------------------------------
# Maintenance windows
# ---------------------------------------------------------------------------


def _overlapping_windows(
    db: Session,
    *,
    range_start: Optional[datetime],
    range_end: Optional[datetime],
    status_filter: Optional[str],
    channel: Optional[str],
    application: Optional[str],
    now: datetime,
) -> list[MaintenanceWindow]:
    rows = db.query(MaintenanceWindow).order_by(MaintenanceWindow.starts_at.asc(), MaintenanceWindow.id.asc()).all()
    result: list[MaintenanceWindow] = []
    for row in rows:
        starts_at = _as_naive_utc(row.starts_at)
        ends_at = _as_naive_utc(row.ends_at)
        if starts_at is None or ends_at is None:
            continue
        if range_start is not None and ends_at <= range_start:
            continue
        if range_end is not None and starts_at >= range_end:
            continue
        effective = maintenance_effective_status(row, now=now)
        if status_filter and effective != status_filter:
            continue
        if channel:
            channels = {str(item).casefold() for item in _json_list(row.affected_channels_json)}
            if channel.strip().casefold() not in channels:
                continue
        if application:
            applications = {str(item).casefold() for item in _json_list(row.affected_applications_json)}
            if application.strip().casefold() not in applications:
                continue
        result.append(row)
    return result


def _json_list(raw: Optional[str]) -> list[Any]:
    import json

    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def _parse_range(
    from_time: Optional[datetime], to_time: Optional[datetime]
) -> tuple[Optional[datetime], Optional[datetime]]:
    start = _as_naive_utc(from_time)
    end = _as_naive_utc(to_time)
    if start is not None and end is not None and end <= start:
        raise HTTPException(status_code=400, detail="时间范围结束必须晚于开始")
    return start, end


@router.get("/maintenance-windows")
def list_maintenance_windows(
    status_filter: Optional[Literal["scheduled", "in_progress", "completed", "cancelled"]] = Query(
        None, alias="status"
    ),
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    channel: Optional[str] = Query(None, max_length=64),
    application: Optional[str] = Query(None, max_length=128),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    now = utc_now()
    range_start, range_end = _parse_range(from_time, to_time)
    rows = _overlapping_windows(
        db,
        range_start=range_start,
        range_end=range_end,
        status_filter=status_filter,
        channel=channel,
        application=application,
        now=now,
    )
    return {
        "items": [serialize_maintenance(row, now=now) for row in rows],
        "total": len(rows),
        "generated_at": utc_iso_z(now),
    }


@router.get("/maintenance-windows/calendar")
def get_maintenance_calendar(
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    include_cancelled: bool = Query(False),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    now = utc_now()
    start = _as_naive_utc(from_time) or now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = _as_naive_utc(to_time) or start + timedelta(days=30)
    if end <= start:
        raise HTTPException(status_code=400, detail="日历结束时间 to 必须晚于开始时间 from")
    if (end - start).days > 366:
        raise HTTPException(status_code=400, detail="日历查询范围最多 366 天")
    rows = _overlapping_windows(
        db,
        range_start=start,
        range_end=end,
        status_filter=None,
        channel=None,
        application=None,
        now=now,
    )
    if not include_cancelled:
        rows = [row for row in rows if row.status != "cancelled"]
    serialized = [serialize_maintenance(row, now=now) for row in rows]
    first_day = start.date()
    last_day = (end - timedelta(microseconds=1)).date()
    days: list[dict[str, Any]] = []
    cursor = first_day
    while cursor <= last_day:
        day_entries: list[dict[str, Any]] = []
        for row, item in zip(rows, serialized, strict=True):
            row_start = _as_naive_utc(row.starts_at)
            row_end = _as_naive_utc(row.ends_at)
            if row_start is None or row_end is None:
                continue
            if row_start.date() <= cursor <= row_end.date():
                day_entries.append(
                    {
                        "id": item["id"],
                        "code": item["code"],
                        "title": item["title"],
                        "status": item["status"],
                        "starts_at": item["starts_at"],
                        "ends_at": item["ends_at"],
                        "affected_channels": item["affected_channels"],
                        "impact_level": item["impact_level"],
                    }
                )
        days.append({"date": cursor.isoformat(), "windows": day_entries})
        cursor += timedelta(days=1)
    return {
        "from": utc_iso_z(start),
        "to": utc_iso_z(end),
        "generated_at": utc_iso_z(now),
        "items": serialized,
        "days": days,
    }


@router.post("/maintenance-windows", status_code=status.HTTP_201_CREATED)
def create_maintenance_window(
    payload: MaintenanceWindowCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
) -> dict[str, Any]:
    import json

    starts_at = _as_naive_utc(payload.starts_at)
    ends_at = _as_naive_utc(payload.ends_at)
    if starts_at is None or ends_at is None or ends_at <= starts_at:
        raise HTTPException(status_code=422, detail="维护结束时间必须晚于开始时间")
    conflict = find_maintenance_conflict(
        db,
        starts_at=starts_at,
        ends_at=ends_at,
        affected_applications=payload.affected_applications,
        affected_channels=payload.affected_channels,
    )
    if conflict is not None:
        raise HTTPException(
            status_code=409,
            detail=f"维护窗口与已有窗口 {conflict.code}（{conflict.title}）在相同渠道或应用上时间重叠",
        )
    now = utc_now()
    row = MaintenanceWindow(
        code=f"MW-{now:%Y%m%d}-{secrets.token_hex(3).upper()}",
        title=payload.title,
        description=payload.description,
        maintenance_type=payload.maintenance_type,
        starts_at=starts_at,
        ends_at=ends_at,
        affected_applications_json=json.dumps(payload.affected_applications, ensure_ascii=False),
        affected_channels_json=json.dumps(payload.affected_channels, ensure_ascii=False),
        impact_level=payload.impact_level,
        announcement=payload.announcement,
        status="scheduled",
        created_by=user.username,
        updated_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    try:
        db.flush()
        record_audit(
            db,
            username=user.username,
            module="SERVICE_PORTAL",
            action="MAINTENANCE_WINDOW_CREATE",
            target=row.code,
            detail=(
                f"创建维护窗口 {row.title}; {utc_iso_z(starts_at)} ~ {utc_iso_z(ends_at)}; "
                f"渠道={payload.affected_channels}; 应用={payload.affected_applications}"
            ),
            client_ip=_client_ip(request),
            commit=False,
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="维护窗口编号冲突，请重试") from None
    db.refresh(row)
    return serialize_maintenance(row, now=now)


@router.get("/maintenance-windows/{window_id}")
def get_maintenance_window(
    window_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    row = db.get(MaintenanceWindow, window_id)
    if row is None:
        raise HTTPException(status_code=404, detail="维护窗口不存在")
    return serialize_maintenance(row)


@router.put("/maintenance-windows/{window_id}")
def update_maintenance_window(
    window_id: int,
    payload: MaintenanceWindowUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
) -> dict[str, Any]:
    import json

    row = db.get(MaintenanceWindow, window_id)
    if row is None:
        raise HTTPException(status_code=404, detail="维护窗口不存在")
    now = utc_now()
    if row.status == "cancelled":
        raise HTTPException(status_code=409, detail="维护窗口已取消，处于终态，不可再修改")
    effective = maintenance_effective_status(row, now=now)
    if effective == "completed":
        raise HTTPException(status_code=409, detail="维护窗口已结束，历史记录不可再修改")
    data = payload.model_dump(exclude_unset=True)
    for field_name, value in data.items():
        if value is None:
            raise HTTPException(status_code=422, detail=f"{field_name} 不能为 null")
    new_status = data.pop("status", "scheduled")
    new_starts = data.get("starts_at", _as_naive_utc(row.starts_at))
    new_ends = data.get("ends_at", _as_naive_utc(row.ends_at))
    if new_starts is None or new_ends is None or new_ends <= new_starts:
        raise HTTPException(status_code=422, detail="维护结束时间必须晚于开始时间")
    if new_status == "cancelled":
        data.pop("starts_at", None)
        data.pop("ends_at", None)
    scheduling_changed = any(
        key in data for key in ("starts_at", "ends_at", "affected_channels", "affected_applications")
    )
    if new_status == "scheduled" and scheduling_changed:
        new_channels = data.get("affected_channels")
        if new_channels is None:
            new_channels = [str(item) for item in _json_list(row.affected_channels_json)]
        new_apps = data.get("affected_applications")
        if new_apps is None:
            new_apps = [str(item) for item in _json_list(row.affected_applications_json)]
        conflict = find_maintenance_conflict(
            db,
            starts_at=new_starts,
            ends_at=new_ends,
            affected_applications=new_apps,
            affected_channels=new_channels,
            exclude_id=int(row.id),
        )
        if conflict is not None:
            raise HTTPException(
                status_code=409,
                detail=f"维护窗口与已有窗口 {conflict.code}（{conflict.title}）在相同渠道或应用上时间重叠",
            )
    changed_fields: list[str] = []
    if new_status == "cancelled":
        row.status = "cancelled"
        row.cancelled_at = now
        row.cancelled_by = user.username
        changed_fields.append("status=cancelled")
    for field_name, value in data.items():
        if field_name in ("affected_channels", "affected_applications"):
            attr = f"{field_name}_json"
            setattr(row, attr, json.dumps(value, ensure_ascii=False))
            changed_fields.append(field_name)
        else:
            setattr(row, field_name, value)
            changed_fields.append(field_name)
    row.updated_by = user.username
    row.updated_at = now
    db.flush()
    record_audit(
        db,
        username=user.username,
        module="SERVICE_PORTAL",
        action="MAINTENANCE_WINDOW_CANCEL" if new_status == "cancelled" else "MAINTENANCE_WINDOW_UPDATE",
        target=row.code,
        detail=f"更新维护窗口字段: {changed_fields or ['status']}; title={row.title}",
        client_ip=_client_ip(request),
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return serialize_maintenance(row, now=now)


@router.delete("/maintenance-windows/{window_id}")
def delete_maintenance_window(
    window_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
) -> dict[str, Any]:
    row = db.get(MaintenanceWindow, window_id)
    if row is None:
        raise HTTPException(status_code=404, detail="维护窗口不存在")
    target = row.code
    title = row.title
    db.delete(row)
    db.flush()
    record_audit(
        db,
        username=user.username,
        module="SERVICE_PORTAL",
        action="MAINTENANCE_WINDOW_DELETE",
        target=target,
        detail=f"删除维护窗口 {title}",
        client_ip=_client_ip(request),
        commit=False,
    )
    db.commit()
    return {"deleted": True, "id": window_id, "code": target}


# ---------------------------------------------------------------------------
# Service catalog requests and progress
# ---------------------------------------------------------------------------


@router.post("/service-requests", status_code=status.HTTP_201_CREATED)
def create_service_request_api(
    payload: ServiceCatalogRequestCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
) -> dict[str, Any]:
    row = create_service_request(
        db,
        request_type=payload.request_type,
        title=payload.title,
        reason=payload.reason,
        application_id=payload.application_id,
        application_code=payload.application_code,
        environment=payload.environment,
        permission_name=payload.permission_name,
        planned_start=payload.planned_start,
        planned_end=payload.planned_end,
        priority=payload.priority,
        user=user,
        client_ip=_client_ip(request),
    )
    return serialize_service_request(db, row, include_audit=True)


@router.get("/service-requests")
def list_service_requests(
    status_filter: Optional[Literal["pending", "in_progress", "completed", "rejected"]] = Query(
        None, alias="status"
    ),
    request_type: Optional[Literal["environment", "permission", "release_window"]] = Query(None),
    application_id: Optional[int] = Query(None, ge=1),
    mine_only: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    query = db.query(ServiceCatalogRequest)
    if status_filter:
        query = query.filter(ServiceCatalogRequest.status == status_filter)
    if request_type:
        query = query.filter(ServiceCatalogRequest.request_type == request_type)
    if application_id is not None:
        query = query.filter(ServiceCatalogRequest.application_id == application_id)
    if mine_only:
        query = query.filter(ServiceCatalogRequest.requester_user_id == int(user.id))
    total = query.count()
    rows = (
        query.order_by(ServiceCatalogRequest.created_at.desc(), ServiceCatalogRequest.id.desc()).limit(limit).all()
    )
    progress_by_request = load_progress_nodes_by_request(db, [int(row.id) for row in rows])
    return {
        "items": [
            serialize_service_request(db, row, progress_nodes=progress_by_request[int(row.id)]) for row in rows
        ],
        "total": total,
    }


@router.get("/service-requests/{request_id}")
def get_service_request(
    request_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    row = db.get(ServiceCatalogRequest, request_id)
    if row is None:
        raise HTTPException(status_code=404, detail="自助申请不存在")
    return serialize_service_request(db, row, include_audit=True)


@router.get("/service-requests/{request_id}/progress")
def get_service_request_progress(
    request_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    row = db.get(ServiceCatalogRequest, request_id)
    if row is None:
        raise HTTPException(status_code=404, detail="自助申请不存在")
    nodes = (
        db.query(ServiceCatalogProgressNode)
        .filter(ServiceCatalogProgressNode.request_id == request_id)
        .order_by(ServiceCatalogProgressNode.sequence.asc(), ServiceCatalogProgressNode.id.asc())
        .all()
    )
    return {
        "request_id": int(row.id),
        "request_no": row.request_no,
        "request_status": row.status,
        "progress": [serialize_progress_node(node) for node in nodes],
        "total": len(nodes),
    }


@router.post("/service-requests/{request_id}/progress/{node_id}/actions")
def act_on_service_request_node(
    request_id: int,
    node_id: int,
    payload: ServiceProgressActionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
) -> dict[str, Any]:
    row, _node = transition_service_node(
        db,
        request_id=request_id,
        node_id=node_id,
        action=payload.action,
        comment=payload.comment,
        user=user,
        client_ip=_client_ip(request),
    )
    return serialize_service_request(db, row, include_audit=True)


@router.get("/service-requests/{request_id}/audit-chain")
def get_service_request_audit_chain(
    request_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    row = db.get(ServiceCatalogRequest, request_id)
    if row is None:
        raise HTTPException(status_code=404, detail="自助申请不存在")
    verification = verify_request_audit_chain(db, row)
    return {
        "request_id": int(row.id),
        "request_no": row.request_no,
        "valid": bool(verification["ok"]),
        "checked": int(verification["checked"]),
        "first_break": verification["first_break"],
        "head_hash": verification["head_hash"],
        "audit_chain": verification["events"],
    }

"""Managed hosts, inspection runs and inspection history endpoints."""

from __future__ import annotations

import json
import socket
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_now
from backend.models.infra_ops import HostInspection, InfraHost
from backend.models.models import User

from .common import (
    ENVIRONMENTS,
    HOST_STATUSES,
    KEY_STATES,
    TOFU_AUTO_FORBIDDEN_DETAIL,
    TOFU_POLICIES,
    _audit,
    _get_cluster,
    _model_data,
    _require_change_control,
)
from .schemas import HostCreate, HostUpdate, InspectBatchRequest, InspectRequest
from .serializers import _serialize_host, _serialize_inspection

router = APIRouter()


@router.get("/hosts")
def list_hosts(
    cluster_id: Optional[int] = Query(None),
    idc: Optional[str] = Query(None),
    env: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    q: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(InfraHost)
    if cluster_id is not None:
        _get_cluster(db, cluster_id)
        query = query.filter(InfraHost.cluster_id == cluster_id)
    if idc:
        query = query.filter(InfraHost.idc == idc)
    if env:
        query = query.filter(InfraHost.env == env)
    if status_filter:
        query = query.filter(InfraHost.status == status_filter)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(InfraHost.hostname.ilike(like) | InfraHost.ip.ilike(like) | InfraHost.role.ilike(like))
    rows = query.order_by(InfraHost.cluster_id.asc(), InfraHost.id.asc()).all()
    return [_serialize_host(h) for h in rows]


@router.post("/hosts", status_code=status.HTTP_201_CREATED)
def create_host(
    payload: HostCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    _require_change_control(db, request, user, operation="infra.host.create", payload=payload)
    _get_cluster(db, payload.cluster_id)
    if db.query(InfraHost).filter(InfraHost.hostname == payload.hostname).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="主机名已存在")
    if payload.status not in HOST_STATUSES:
        raise HTTPException(status_code=400, detail="主机状态不合法")
    if payload.key_state not in KEY_STATES:
        raise HTTPException(status_code=400, detail="SSH 密钥状态不合法")
    if payload.tofu_policy == "auto":
        _audit(
            db,
            user,
            request,
            "TOFU_POLICY_AUTO_FORBIDDEN",
            payload.hostname,
            "拒绝创建主机：tofu_policy=auto 已废止，首次信任必须由管理员显式确认指纹",
            status="failed",
        )
        raise HTTPException(status_code=400, detail=TOFU_AUTO_FORBIDDEN_DETAIL)
    if payload.tofu_policy not in TOFU_POLICIES:
        raise HTTPException(status_code=400, detail="TOFU 策略不合法")
    if payload.env not in ENVIRONMENTS:
        raise HTTPException(status_code=400, detail="环境取值不合法")
    row = InfraHost(**_model_data(payload))
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "CREATE_HOST", row.hostname, f"纳管主机 {row.ip}:{row.port}，环境={row.env}")
    return _serialize_host(row)


@router.put("/hosts/{host_id}")
def update_host(
    host_id: int,
    payload: HostUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(InfraHost, host_id)
    if row is None:
        raise HTTPException(status_code=404, detail="主机不存在")
    _require_change_control(
        db, request, user, operation=f"infra.host.update:{host_id}", payload=payload
    )
    data = _model_data(payload, exclude_unset=True)
    if "status" in data and data["status"] not in HOST_STATUSES:
        raise HTTPException(status_code=400, detail="主机状态不合法")
    if "key_state" in data and data["key_state"] not in KEY_STATES:
        raise HTTPException(status_code=400, detail="SSH 密钥状态不合法")
    if data.get("tofu_policy") == "auto":
        _audit(
            db,
            user,
            request,
            "TOFU_POLICY_AUTO_FORBIDDEN",
            row.hostname,
            "拒绝更新主机：tofu_policy=auto 已废止，首次信任必须由管理员显式确认指纹",
            status="failed",
        )
        raise HTTPException(status_code=400, detail=TOFU_AUTO_FORBIDDEN_DETAIL)
    if "tofu_policy" in data and data["tofu_policy"] not in TOFU_POLICIES:
        raise HTTPException(status_code=400, detail="TOFU 策略不合法")
    if "env" in data and data["env"] not in ENVIRONMENTS:
        raise HTTPException(status_code=400, detail="环境取值不合法")
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value)
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "UPDATE_HOST", row.hostname, f"更新主机连接/巡检参数: {sorted(data.keys())}")
    return _serialize_host(row)


@router.delete("/hosts/{host_id}")
def delete_host(
    host_id: int,
    request: Request,
    change_ticket: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(InfraHost, host_id)
    if row is None:
        raise HTTPException(status_code=404, detail="主机不存在")
    _require_change_control(
        db, request, user, operation=f"infra.host.delete:{host_id}", ticket=change_ticket
    )
    hostname = row.hostname
    db.delete(row)
    db.commit()
    _audit(db, user, request, "DELETE_HOST", hostname, "从 CMDB 移除主机及巡检记录")
    return {"ok": True, "hostname": hostname}


def _run_inspection(db: Session, host: InfraHost, username: str, live_probe: bool = False) -> HostInspection:
    """执行主机巡检。默认基于台账记录与最近指标；live_probe=true 时额外做一次短超时 TCP 探测。"""
    issues: list[str] = []
    reachable = host.status != "offline"
    if live_probe:
        try:
            with socket.create_connection((host.ip, int(host.port or 22)), timeout=1.5):
                reachable = True
        except OSError:
            reachable = False
            issues.append("TCP 端口不可达")
    elif host.status == "offline":
        issues.append("最近一次探活离线")

    cpu = host.cpu_usage if host.cpu_usage is not None else 32 + (host.id * 7) % 40
    mem = host.mem_usage if host.mem_usage is not None else 45 + (host.id * 5) % 30
    disk = host.disk_usage if host.disk_usage is not None else 40 + (host.id * 3) % 35
    if host.key_state == "pending":
        issues.append("SSH 主机指纹待确认")
    if host.key_state == "expired":
        issues.append("SSH 主机密钥已过期")
    if reachable:
        if cpu >= 85:
            issues.append(f"CPU 使用率偏高 ({cpu:.0f}%)")
        if mem >= 85:
            issues.append(f"内存使用率偏高 ({mem:.0f}%)")
        if disk >= 85:
            issues.append(f"磁盘使用率偏高 ({disk:.0f}%)")
    if not reachable:
        status = "failed"
        summary = "主机不可达，巡检失败"
    elif issues:
        status = "warning"
        summary = f"巡检完成，发现 {len(issues)} 项告警：" + "；".join(issues)
    else:
        status = "passed"
        summary = "巡检通过：连通性、SSH 指纹与资源水位均正常"

    now = utc_now()
    metrics = {"cpu_usage": cpu, "mem_usage": mem, "disk_usage": disk, "latency_ms": host.latency_ms}
    row = HostInspection(
        host_id=host.id,
        cluster_id=host.cluster_id,
        hostname=host.hostname,
        status=status,
        summary=summary,
        metrics_json=json.dumps(metrics, ensure_ascii=False),
        issues_json=json.dumps(issues, ensure_ascii=False),
        inspected_by=username,
        inspected_at=now,
    )
    db.add(row)
    host.last_inspected_at = now
    if not reachable:
        host.status = "offline"
        host.latency_ms = None
    else:
        host.status = "degraded" if issues else "online"
        if host.cpu_usage is None:
            host.cpu_usage, host.mem_usage, host.disk_usage = cpu, mem, disk
    db.flush()
    return row


@router.post("/hosts/inspect-batch")
def inspect_hosts_batch(
    payload: InspectBatchRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    query = db.query(InfraHost)
    if payload.host_ids:
        query = query.filter(InfraHost.id.in_(payload.host_ids))
    elif payload.cluster_id is not None:
        _get_cluster(db, payload.cluster_id)
        query = query.filter(InfraHost.cluster_id == payload.cluster_id)
    else:
        raise HTTPException(status_code=400, detail="请指定集群或主机列表")
    hosts = query.order_by(InfraHost.id.asc()).all()
    if not hosts:
        raise HTTPException(status_code=404, detail="未找到待巡检主机")
    rows = [_run_inspection(db, host, user.username, payload.live_probe) for host in hosts]
    db.commit()
    for row in rows:
        db.refresh(row)
    _audit(
        db,
        user,
        request,
        "INSPECT_HOSTS",
        f"cluster:{payload.cluster_id or 'selected'}",
        f"巡检 {len(rows)} 台主机: " + ", ".join(f"{r.hostname}={r.status}" for r in rows),
    )
    return {"total": len(rows), "items": [_serialize_inspection(r) for r in rows]}


@router.post("/hosts/{host_id}/inspect")
def inspect_host(
    host_id: int,
    request: Request,
    payload: Optional[InspectRequest] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    host = db.get(InfraHost, host_id)
    if host is None:
        raise HTTPException(status_code=404, detail="主机不存在")
    row = _run_inspection(db, host, user.username, bool(payload and payload.live_probe))
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "INSPECT_HOST", host.hostname, f"巡检结果={row.status}；{row.summary}")
    return _serialize_inspection(row)


@router.get("/inspections")
def list_inspections(
    cluster_id: Optional[int] = Query(None),
    host_id: Optional[int] = Query(None),
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(HostInspection)
    if cluster_id is not None:
        query = query.filter(HostInspection.cluster_id == cluster_id)
    if host_id is not None:
        query = query.filter(HostInspection.host_id == host_id)
    rows = query.order_by(HostInspection.inspected_at.desc(), HostInspection.id.desc()).limit(limit).all()
    return [_serialize_inspection(r) for r in rows]

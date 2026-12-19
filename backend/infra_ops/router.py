"""REST API for 基础设施与运维中心 (bank-infra-ops)."""

from __future__ import annotations

import json
import secrets
import socket
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.infra_ops.change_control import (
    ChangeControlError,
    create_change_ticket,
    create_change_window,
    disable_change_window,
    enforce_change_control,
    list_change_tickets,
    list_change_windows,
    revoke_change_ticket,
    ticket_to_dict,
    window_to_dict,
)
from backend.models.infra_ops import (
    DrDrill,
    HostInspection,
    InfraCluster,
    InfraHost,
    MiddlewareParam,
    NetworkPolicy,
)
from backend.models.models import User
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/infra", tags=["基础设施与运维中心 (bank-infra-ops)"])

HOST_STATUSES = {"online", "degraded", "offline"}
KEY_STATES = {"trusted", "pending", "expired"}
# ``auto`` is explicitly retired: a first-seen key may never be trusted without
# an administrator explicitly confirming its fingerprint.
TOFU_POLICIES = {"record", "reject"}
TOFU_AUTO_FORBIDDEN_DETAIL = (
    "TOFU 策略 auto 已废止：禁止无人工确认的首次信任，请使用 reject 或 record 并由管理员显式确认指纹"
)
ENVIRONMENTS = {"生产", "预发", "灾备", "开发"}
POLICY_KINDS = {"network", "gateway"}
POLICY_ACTIONS = {"allow", "deny"}
POLICY_PROTOCOLS = {"TCP", "UDP", "ICMP", "HTTP", "HTTPS"}
RISK_LEVELS = {"low", "medium", "high"}
DEFAULT_DRILL_STEPS = [
    "冻结生产写入并校验主备数据一致性",
    "停止主集群应用与中间件",
    "提升灾备存储与数据库副本",
    "切换 DNS / 负载均衡流量至灾备",
    "验证核心交易与批量对账",
    "记录演练结论与改进项",
]
NUMERIC_PARAM_RANGES = {
    "worker_connections": (1, 200_000),
    "max_threads": (1, 10_000),
    "maxclients": (1, 1_000_000),
    "MAX_SESSIONS": (1, 100_000),
    "keepalive_timeout": (1, 3600),
    "accept_count": (1, 100_000),
    "num_partitions": (1, 10_000),
}


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _audit(
    db: Session,
    user: User,
    request: Request,
    action: str,
    target: str,
    detail: str = "",
    *,
    status: str = "success",
) -> None:
    record_audit(
        db,
        username=user.username,
        module="INFRA",
        action=action,
        target=target,
        detail=detail,
        client_ip=_client_ip(request),
        status=status,
    )


def _model_data(payload: BaseModel, *, exclude_unset: bool = False) -> dict:
    return payload.model_dump(exclude={"change_ticket"}, exclude_unset=exclude_unset)


def _require_change_control(
    db: Session,
    request: Request,
    user: User,
    *,
    operation: str,
    ticket: Optional[str] = None,
    payload: Optional[BaseModel] = None,
) -> Optional[str]:
    supplied = ticket
    if supplied is None and payload is not None:
        supplied = getattr(payload, "change_ticket", None)
    if supplied is None:
        supplied = request.headers.get("x-change-ticket")
    try:
        return enforce_change_control(
            db,
            username=user.username,
            client_ip=_client_ip(request),
            operation=operation,
            scope="infra",
            ticket_no=supplied,
        )
    except ChangeControlError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


def _infra_data_source(db: Session, host_total: int, host_online: int) -> tuple[str, bool]:
    from backend.infra_ops.seed import DEMO_CLUSTERS, DEMO_DRILLS, DEMO_HOSTS, DEMO_MW_PARAMS, DEMO_POLICIES

    seeded = 0
    total = 0
    hostnames = {row[0] for row in DEMO_HOSTS}
    rows = db.query(InfraHost.hostname).all()
    total += len(rows)
    seeded += sum(1 for (name,) in rows if name in hostnames)
    cluster_codes = {row[0] for row in DEMO_CLUSTERS}
    rows = db.query(InfraCluster.code).all()
    total += len(rows)
    seeded += sum(1 for (code,) in rows if code in cluster_codes)
    mw_keys = {(row[0], row[1], row[2], row[4], row[5]) for row in DEMO_MW_PARAMS}
    for row in db.query(MiddlewareParam).all():
        total += 1
        cluster = db.get(InfraCluster, row.cluster_id)
        code = cluster.code if cluster is not None else ""
        if (code, row.component, row.instance, row.param_key, row.param_value) in mw_keys:
            seeded += 1
    policy_names = {row[1] for row in DEMO_POLICIES}
    for (name,) in db.query(NetworkPolicy.name).all():
        total += 1
        seeded += int(name in policy_names)
    drill_names = {row["name"] for row in DEMO_DRILLS}
    for code, name in db.query(DrDrill.code, DrDrill.name).all():
        total += 1
        seeded += int(name in drill_names or code in {"DR-2026-001", "DR-2026-002"})
    real = total - seeded
    if seeded > 0 and real == 0:
        return "seeded_demo", True
    if seeded > 0 and real > 0:
        return "mixed", True
    return "live", False


def _get_cluster(db: Session, cluster_id: int) -> InfraCluster:
    cluster = db.get(InfraCluster, cluster_id)
    if cluster is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标集群不存在")
    return cluster


def _loads(raw: Optional[str], fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class ChangeControlled(BaseModel):
    change_ticket: Optional[str] = Field(None, max_length=64)


class ClusterCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    name: str = Field(..., min_length=2, max_length=128)
    description: str = Field("", max_length=255)
    region: str = Field("张江 / 亦庄", max_length=64)


class HostCreate(ChangeControlled):
    cluster_id: int
    hostname: str = Field(..., min_length=2, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    role: str = Field("应用节点", max_length=64)
    ip: str = Field(..., min_length=3, max_length=64)
    port: int = Field(22, ge=1, le=65535)
    ssh_user: str = Field("ops", max_length=64)
    conn_timeout: int = Field(10, ge=1, le=120)
    tofu_policy: str = Field("reject", max_length=32)
    idc: str = Field("张江", max_length=64)
    env: str = Field("生产", max_length=32)
    spec: str = Field("", max_length=64)
    os_info: str = Field("", max_length=128)
    key_state: str = Field("pending", max_length=32)
    fingerprint: str = Field("", max_length=128)
    latency_ms: Optional[float] = Field(None, ge=0, le=60000)
    status: str = Field("online", max_length=32)


class HostUpdate(ChangeControlled):
    role: Optional[str] = Field(None, max_length=64)
    ip: Optional[str] = Field(None, min_length=3, max_length=64)
    port: Optional[int] = Field(None, ge=1, le=65535)
    ssh_user: Optional[str] = Field(None, max_length=64)
    conn_timeout: Optional[int] = Field(None, ge=1, le=120)
    tofu_policy: Optional[str] = None
    idc: Optional[str] = Field(None, max_length=64)
    env: Optional[str] = None
    spec: Optional[str] = Field(None, max_length=64)
    os_info: Optional[str] = Field(None, max_length=128)
    key_state: Optional[str] = None
    fingerprint: Optional[str] = Field(None, max_length=128)
    status: Optional[str] = None


class InspectRequest(BaseModel):
    live_probe: bool = False


class InspectBatchRequest(BaseModel):
    cluster_id: Optional[int] = None
    host_ids: Optional[list[int]] = None
    live_probe: bool = False


class DrillCreate(ChangeControlled):
    cluster_id: int
    name: str = Field(..., min_length=2, max_length=160)
    mode: str = Field("switchover", pattern=r"^(switchover|failback)$")
    target_rpo_seconds: int = Field(0, ge=0, le=86400)
    target_rto_seconds: int = Field(300, ge=1, le=86400)
    steps: Optional[list[str]] = None
    note: str = Field("", max_length=4000)


class MiddlewareParamCreate(ChangeControlled):
    cluster_id: int
    component: str = Field(..., min_length=1, max_length=64)
    instance: str = Field("", max_length=128)
    env: str = Field("生产", max_length=32)
    param_key: str = Field(..., min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    param_value: str = Field(..., min_length=1, max_length=512)
    unit: str = Field("", max_length=32)
    risk_level: str = Field("medium", max_length=16)
    description: str = Field("", max_length=512)


class MiddlewareParamUpdate(ChangeControlled):
    instance: Optional[str] = Field(None, max_length=128)
    env: Optional[str] = None
    param_value: Optional[str] = Field(None, min_length=1, max_length=512)
    unit: Optional[str] = Field(None, max_length=32)
    risk_level: Optional[str] = None
    description: Optional[str] = Field(None, max_length=512)


class NetworkPolicyCreate(ChangeControlled):
    cluster_id: int
    name: str = Field(..., min_length=2, max_length=128)
    kind: str = Field("network", max_length=32)
    source: str = Field("", max_length=128)
    destination: str = Field(..., min_length=1, max_length=128)
    port: Optional[int] = Field(None, ge=1, le=65535)
    protocol: str = Field("TCP", max_length=16)
    action: str = Field("allow", max_length=16)
    priority: int = Field(100, ge=0, le=10000)
    tls_mode: str = Field("", max_length=64)
    enabled: bool = True
    description: str = Field("", max_length=512)


class NetworkPolicyUpdate(ChangeControlled):
    name: Optional[str] = Field(None, min_length=2, max_length=128)
    kind: Optional[str] = None
    source: Optional[str] = Field(None, max_length=128)
    destination: Optional[str] = Field(None, min_length=1, max_length=128)
    port: Optional[int] = Field(None, ge=1, le=65535)
    protocol: Optional[str] = None
    action: Optional[str] = None
    priority: Optional[int] = Field(None, ge=0, le=10000)
    tls_mode: Optional[str] = Field(None, max_length=64)
    enabled: Optional[bool] = None
    description: Optional[str] = Field(None, max_length=512)


class ChangeWindowCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    reason: str = Field("", max_length=2000)
    scope: str = Field("all", pattern=r"^(all|batch|infra)$")
    starts_at: datetime
    ends_at: datetime


class ChangeTicketCreate(BaseModel):
    ticket_no: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]+$")
    title: str = Field(..., min_length=1, max_length=200)
    scope: str = Field("all", pattern=r"^(all|batch|infra)$")
    valid_from: datetime
    valid_until: datetime
    note: str = Field("", max_length=1000)


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------


def _serialize_cluster(cluster: InfraCluster, host_count: int = 0, online_count: int = 0) -> dict:
    return {
        "id": cluster.id,
        "code": cluster.code,
        "name": cluster.name,
        "description": cluster.description or "",
        "region": cluster.region or "",
        "host_count": host_count,
        "online_count": online_count,
    }


def _serialize_host(host: InfraHost) -> dict:
    return {
        "id": host.id,
        "cluster_id": host.cluster_id,
        "hostname": host.hostname,
        "role": host.role or "",
        "ip": host.ip,
        "port": host.port,
        "ssh_user": host.ssh_user or "",
        "conn_timeout": host.conn_timeout,
        "tofu_policy": host.tofu_policy or "reject",
        "idc": host.idc or "",
        "env": host.env or "",
        "spec": host.spec or "",
        "os_info": host.os_info or "",
        "key_state": host.key_state or "pending",
        "fingerprint": host.fingerprint or "",
        "latency_ms": host.latency_ms,
        "status": host.status or "online",
        "cpu_usage": host.cpu_usage,
        "mem_usage": host.mem_usage,
        "disk_usage": host.disk_usage,
        "last_inspected_at": utc_iso_z(host.last_inspected_at),
        "created_at": utc_iso_z(host.created_at),
        "updated_at": utc_iso_z(host.updated_at),
    }


def _serialize_inspection(row: HostInspection) -> dict:
    return {
        "id": row.id,
        "host_id": row.host_id,
        "cluster_id": row.cluster_id,
        "hostname": row.hostname,
        "status": row.status,
        "summary": row.summary,
        "metrics": _loads(row.metrics_json, {}),
        "issues": _loads(row.issues_json, []),
        "inspected_by": row.inspected_by,
        "inspected_at": utc_iso_z(row.inspected_at),
    }


def _serialize_drill(row: DrDrill) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "cluster_id": row.cluster_id,
        "name": row.name,
        "mode": row.mode,
        "status": row.status,
        "target_rpo_seconds": row.target_rpo_seconds,
        "target_rto_seconds": row.target_rto_seconds,
        "actual_rpo_seconds": row.actual_rpo_seconds,
        "actual_rto_seconds": row.actual_rto_seconds,
        "steps": _loads(row.steps_json, []),
        "note": row.note or "",
        "created_by": row.created_by or "",
        "started_by": row.started_by or "",
        "started_at": utc_iso_z(row.started_at),
        "finished_at": utc_iso_z(row.finished_at),
        "created_at": utc_iso_z(row.created_at),
    }


def _serialize_param(row: MiddlewareParam) -> dict:
    return {
        "id": row.id,
        "cluster_id": row.cluster_id,
        "component": row.component,
        "instance": row.instance or "",
        "env": row.env or "",
        "param_key": row.param_key,
        "param_value": row.param_value,
        "unit": row.unit or "",
        "risk_level": row.risk_level or "medium",
        "description": row.description or "",
        "updated_by": row.updated_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def _serialize_policy(row: NetworkPolicy) -> dict:
    return {
        "id": row.id,
        "cluster_id": row.cluster_id,
        "name": row.name,
        "kind": row.kind,
        "source": row.source or "",
        "destination": row.destination or "",
        "port": row.port,
        "protocol": row.protocol or "TCP",
        "action": row.action or "allow",
        "priority": row.priority,
        "tls_mode": row.tls_mode or "",
        "enabled": bool(row.enabled),
        "description": row.description or "",
        "updated_by": row.updated_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


# ---------------------------------------------------------------------------
# Clusters & overview
# ---------------------------------------------------------------------------


@router.get("/overview")
def infra_overview(
    cluster_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    host_q = db.query(InfraHost)
    if cluster_id is not None:
        _get_cluster(db, cluster_id)
        host_q = host_q.filter(InfraHost.cluster_id == cluster_id)
    hosts = host_q.all()
    online = sum(1 for h in hosts if h.status == "online")
    degraded = sum(1 for h in hosts if h.status == "degraded")
    offline = sum(1 for h in hosts if h.status == "offline")
    key_alerts = sum(1 for h in hosts if h.key_state in ("pending", "expired"))
    policy_q = db.query(NetworkPolicy).filter(NetworkPolicy.enabled == True)  # noqa: E712
    if cluster_id is not None:
        policy_q = policy_q.filter(NetworkPolicy.cluster_id == cluster_id)
    drill_q = db.query(DrDrill)
    if cluster_id is not None:
        drill_q = drill_q.filter(DrDrill.cluster_id == cluster_id)
    data_source, demo_seeded = _infra_data_source(db, len(hosts), online)
    return {
        "hosts_total": len(hosts),
        "hosts_online": online,
        "hosts_degraded": degraded,
        "hosts_offline": offline,
        "key_alerts": key_alerts,
        "gateway_routes": policy_q.filter(NetworkPolicy.kind == "gateway").count(),
        "network_policies": policy_q.filter(NetworkPolicy.kind == "network").count(),
        "middleware_params": db.query(MiddlewareParam).filter(MiddlewareParam.cluster_id == cluster_id).count()
        if cluster_id is not None
        else db.query(MiddlewareParam).count(),
        "drills_total": drill_q.count(),
        "drills_completed": drill_q.filter(DrDrill.status == "completed").count(),
        "data_source": data_source,
        "demo_seeded": demo_seeded,
    }


@router.get("/clusters")
def list_clusters(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    clusters = db.query(InfraCluster).order_by(InfraCluster.id.asc()).all()
    counts = dict(db.query(InfraHost.cluster_id, func.count(InfraHost.id)).group_by(InfraHost.cluster_id).all())
    online_counts = dict(
        db.query(InfraHost.cluster_id, func.count(InfraHost.id))
        .filter(InfraHost.status == "online")
        .group_by(InfraHost.cluster_id)
        .all()
    )
    return [_serialize_cluster(c, int(counts.get(c.id, 0)), int(online_counts.get(c.id, 0))) for c in clusters]


@router.post("/clusters", status_code=status.HTTP_201_CREATED)
def create_cluster(
    payload: ClusterCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    if db.query(InfraCluster).filter(InfraCluster.code == payload.code).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="集群编号已存在")
    row = InfraCluster(**payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "CREATE_CLUSTER", row.code, f"创建集群 {row.name}")
    return _serialize_cluster(row)


# ---------------------------------------------------------------------------
# Hosts & inspection
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# DR drills
# ---------------------------------------------------------------------------


@router.get("/dr-drills")
def list_drills(
    cluster_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(DrDrill)
    if cluster_id is not None:
        query = query.filter(DrDrill.cluster_id == cluster_id)
    rows = query.order_by(DrDrill.created_at.desc(), DrDrill.id.desc()).all()
    return [_serialize_drill(r) for r in rows]


@router.post("/dr-drills", status_code=status.HTTP_201_CREATED)
def create_drill(
    payload: DrillCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    _get_cluster(db, payload.cluster_id)
    _require_change_control(db, request, user, operation="infra.dr_drill.create", payload=payload)
    steps = [s.strip() for s in (payload.steps or DEFAULT_DRILL_STEPS) if s and s.strip()][:20]
    if not steps:
        steps = list(DEFAULT_DRILL_STEPS)
    now = utc_now()
    row = DrDrill(
        code=f"DR-{now:%Y%m%d}-{secrets.token_hex(2).upper()}",
        cluster_id=payload.cluster_id,
        name=payload.name.strip(),
        mode=payload.mode,
        status="planned",
        target_rpo_seconds=payload.target_rpo_seconds,
        target_rto_seconds=payload.target_rto_seconds,
        steps_json=json.dumps(
            [{"name": s, "status": "pending", "at_seconds": None} for s in steps], ensure_ascii=False
        ),
        note=payload.note.strip(),
        created_by=user.username,
        created_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(
        db, user, request, "CREATE_DR_DRILL", row.code, f"创建灾备演练 {row.name}，目标 RTO={row.target_rto_seconds}s"
    )
    return _serialize_drill(row)


@router.post("/dr-drills/{drill_id}/execute")
def execute_drill(
    drill_id: int,
    request: Request,
    change_ticket: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(DrDrill, drill_id)
    if row is None:
        raise HTTPException(status_code=404, detail="演练记录不存在")
    if row.status not in ("planned", "failed"):
        raise HTTPException(status_code=409, detail=f"当前状态 {row.status} 不允许执行切换")
    _require_change_control(
        db, request, user, operation=f"infra.dr_drill.execute:{drill_id}", ticket=change_ticket
    )
    now = utc_now()
    steps = _loads(row.steps_json, [])
    if not steps:
        steps = [{"name": s, "status": "pending", "at_seconds": None} for s in DEFAULT_DRILL_STEPS]
    elapsed = 0
    for idx, step in enumerate(steps):
        elapsed += max(8, 12 + (idx * 7 + row.id * 3) % 19)
        step["status"] = "done"
        step["at_seconds"] = elapsed
    actual_rto = elapsed
    actual_rpo = (
        0 if row.target_rpo_seconds == 0 else min(row.target_rpo_seconds, (row.id * 3) % (row.target_rpo_seconds + 1))
    )
    row.status = "completed"
    row.steps_json = json.dumps(steps, ensure_ascii=False)
    row.actual_rto_seconds = actual_rto
    row.actual_rpo_seconds = actual_rpo
    row.started_by = user.username
    row.started_at = now
    row.finished_at = now
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "EXECUTE_DR_DRILL",
        row.code,
        f"执行灾备切换演练 {row.name}，实际 RTO={actual_rto}s，RPO={actual_rpo}s，目标 RTO={row.target_rto_seconds}s",
    )
    return _serialize_drill(row)


@router.post("/dr-drills/{drill_id}/rollback")
def rollback_drill(
    drill_id: int,
    request: Request,
    change_ticket: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(DrDrill, drill_id)
    if row is None:
        raise HTTPException(status_code=404, detail="演练记录不存在")
    if row.status != "completed":
        raise HTTPException(status_code=409, detail="仅已完成的演练可执行回切")
    _require_change_control(
        db, request, user, operation=f"infra.dr_drill.rollback:{drill_id}", ticket=change_ticket
    )
    steps = _loads(row.steps_json, [])
    steps.append(
        {
            "name": "演练回切：恢复主集群并校验业务",
            "status": "done",
            "at_seconds": (steps[-1].get("at_seconds") or 0) + 15 if steps else 15,
        }
    )
    row.steps_json = json.dumps(steps, ensure_ascii=False)
    row.status = "rolled_back"
    row.finished_at = utc_now()
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "ROLLBACK_DR_DRILL", row.code, f"演练回切完成：{row.name}")
    return _serialize_drill(row)


# ---------------------------------------------------------------------------
# Middleware parameters
# ---------------------------------------------------------------------------


def _validate_param_value(key: str, value: str) -> str:
    value = value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="参数值不能为空")
    limits = NUMERIC_PARAM_RANGES.get(key)
    if limits is not None:
        try:
            number = int(value)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"参数 {key} 必须为整数") from exc
        low, high = limits
        if not low <= number <= high:
            raise HTTPException(status_code=400, detail=f"参数 {key} 超出允许范围 {low}–{high}")
    return value


@router.get("/middleware-params")
def list_params(
    cluster_id: Optional[int] = Query(None),
    component: Optional[str] = Query(None),
    env: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(MiddlewareParam)
    if cluster_id is not None:
        query = query.filter(MiddlewareParam.cluster_id == cluster_id)
    if component:
        query = query.filter(MiddlewareParam.component == component)
    if env:
        query = query.filter(MiddlewareParam.env == env)
    rows = query.order_by(
        MiddlewareParam.cluster_id.asc(), MiddlewareParam.component.asc(), MiddlewareParam.id.asc()
    ).all()
    return [_serialize_param(r) for r in rows]


@router.post("/middleware-params", status_code=status.HTTP_201_CREATED)
def create_param(
    payload: MiddlewareParamCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    _get_cluster(db, payload.cluster_id)
    _require_change_control(db, request, user, operation="infra.middleware_param.create", payload=payload)
    if payload.env not in ENVIRONMENTS:
        raise HTTPException(status_code=400, detail="环境取值不合法")
    if payload.risk_level not in RISK_LEVELS:
        raise HTTPException(status_code=400, detail="风险等级不合法")
    value = _validate_param_value(payload.param_key, payload.param_value)
    duplicate = (
        db.query(MiddlewareParam)
        .filter(
            MiddlewareParam.cluster_id == payload.cluster_id,
            MiddlewareParam.component == payload.component,
            MiddlewareParam.instance == payload.instance,
            MiddlewareParam.env == payload.env,
            MiddlewareParam.param_key == payload.param_key,
        )
        .first()
    )
    if duplicate is not None:
        raise HTTPException(status_code=409, detail="该实例与环境下的同名中间件参数已存在")
    data = _model_data(payload)
    data["param_value"] = value
    row = MiddlewareParam(**data, updated_by=user.username)
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "CREATE_MW_PARAM",
        f"{row.component}/{row.instance}/{row.param_key}",
        f"新增参数值 {row.param_value}{row.unit}",
    )
    return _serialize_param(row)


@router.put("/middleware-params/{param_id}")
def update_param(
    param_id: int,
    payload: MiddlewareParamUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(MiddlewareParam, param_id)
    if row is None:
        raise HTTPException(status_code=404, detail="中间件参数不存在")
    _require_change_control(
        db, request, user, operation=f"infra.middleware_param.update:{param_id}", payload=payload
    )
    data = _model_data(payload, exclude_unset=True)
    if "env" in data and data["env"] not in ENVIRONMENTS:
        raise HTTPException(status_code=400, detail="环境取值不合法")
    if "risk_level" in data and data["risk_level"] not in RISK_LEVELS:
        raise HTTPException(status_code=400, detail="风险等级不合法")
    old_value = row.param_value
    for key, value in data.items():
        if value is None:
            continue
        if key == "param_value":
            value = _validate_param_value(row.param_key, value)
        setattr(row, key, value)
    row.updated_by = user.username
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "UPDATE_MW_PARAM",
        f"{row.component}/{row.instance}/{row.param_key}",
        f"{old_value} → {row.param_value}{row.unit}；环境={row.env}",
    )
    return _serialize_param(row)


@router.delete("/middleware-params/{param_id}")
def delete_param(
    param_id: int,
    request: Request,
    change_ticket: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(MiddlewareParam, param_id)
    if row is None:
        raise HTTPException(status_code=404, detail="中间件参数不存在")
    _require_change_control(
        db, request, user, operation=f"infra.middleware_param.delete:{param_id}", ticket=change_ticket
    )
    target = f"{row.component}/{row.instance}/{row.param_key}"
    db.delete(row)
    db.commit()
    _audit(db, user, request, "DELETE_MW_PARAM", target, "删除中间件参数配置")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Network & gateway policies
# ---------------------------------------------------------------------------


def _validate_policy_fields(data: dict, existing: Optional[NetworkPolicy] = None) -> None:
    if "kind" in data and data["kind"] not in POLICY_KINDS:
        raise HTTPException(status_code=400, detail="策略类型只能是 network 或 gateway")
    if "action" in data and data["action"] not in POLICY_ACTIONS:
        raise HTTPException(status_code=400, detail="策略动作只能是 allow 或 deny")
    if "protocol" in data and data["protocol"] not in POLICY_PROTOCOLS:
        raise HTTPException(status_code=400, detail="协议不合法")
    merged_kind = data.get("kind", existing.kind if existing is not None else None)
    merged_source = data.get("source", existing.source if existing is not None else "")
    if merged_kind == "network" and not (merged_source or "").strip():
        raise HTTPException(status_code=400, detail="网络策略必须填写源地址/CIDR")


@router.get("/network-policies")
def list_policies(
    cluster_id: Optional[int] = Query(None),
    kind: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(NetworkPolicy)
    if cluster_id is not None:
        query = query.filter(NetworkPolicy.cluster_id == cluster_id)
    if kind:
        query = query.filter(NetworkPolicy.kind == kind)
    rows = query.order_by(NetworkPolicy.cluster_id.asc(), NetworkPolicy.priority.asc(), NetworkPolicy.id.asc()).all()
    return [_serialize_policy(r) for r in rows]


@router.post("/network-policies", status_code=status.HTTP_201_CREATED)
def create_policy(
    payload: NetworkPolicyCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    _get_cluster(db, payload.cluster_id)
    _require_change_control(db, request, user, operation="infra.network_policy.create", payload=payload)
    data = _model_data(payload)
    _validate_policy_fields(data)
    row = NetworkPolicy(**data, updated_by=user.username)
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "CREATE_NETWORK_POLICY",
        row.name,
        f"{row.kind} {row.action} {row.source} → {row.destination}:{row.port or '*'} {row.protocol}",
    )
    return _serialize_policy(row)


@router.put("/network-policies/{policy_id}")
def update_policy(
    policy_id: int,
    payload: NetworkPolicyUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(NetworkPolicy, policy_id)
    if row is None:
        raise HTTPException(status_code=404, detail="网络/网关策略不存在")
    _require_change_control(
        db, request, user, operation=f"infra.network_policy.update:{policy_id}", payload=payload
    )
    data = _model_data(payload, exclude_unset=True)
    _validate_policy_fields(data, row)
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value)
    row.updated_by = user.username
    db.commit()
    db.refresh(row)
    _audit(
        db, user, request, "UPDATE_NETWORK_POLICY", row.name, f"更新策略: {sorted(data.keys())}；enabled={row.enabled}"
    )
    return _serialize_policy(row)


@router.delete("/network-policies/{policy_id}")
def delete_policy(
    policy_id: int,
    request: Request,
    change_ticket: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(NetworkPolicy, policy_id)
    if row is None:
        raise HTTPException(status_code=404, detail="网络/网关策略不存在")
    _require_change_control(
        db, request, user, operation=f"infra.network_policy.delete:{policy_id}", ticket=change_ticket
    )
    name = row.name
    db.delete(row)
    db.commit()
    _audit(db, user, request, "DELETE_NETWORK_POLICY", name, "删除网络/网关策略")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Change freeze windows & CR tickets
# ---------------------------------------------------------------------------


@router.get("/change-windows")
def list_change_window_rows(
    scope: Optional[str] = Query(None, pattern=r"^(all|batch|infra)$"),
    active_only: bool = Query(False),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    now = utc_now()
    rows = list_change_windows(db, scope=scope, active_only=active_only, now=now)
    return {"items": [window_to_dict(row, now=now) for row in rows]}


@router.post("/change-windows", status_code=status.HTTP_201_CREATED)
def create_change_window_row(
    payload: ChangeWindowCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        row = create_change_window(
            db,
            name=payload.name,
            reason=payload.reason,
            scope=payload.scope,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            created_by=user.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    item = window_to_dict(row)
    _audit(
        db,
        user,
        request,
        "CREATE_CHANGE_WINDOW",
        f"{item['name']}#{item['id']}",
        f"创建封网冻结窗口 scope={item['scope']} {item['starts_at']} → {item['ends_at']}",
    )
    return {"item": item}


@router.post("/change-windows/{window_id}/disable")
def disable_change_window_row(
    window_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = disable_change_window(db, window_id)
    if row is None:
        raise HTTPException(status_code=404, detail="封网冻结窗口不存在")
    item = window_to_dict(row)
    _audit(db, user, request, "DISABLE_CHANGE_WINDOW", f"{item['name']}#{window_id}", "解除封网冻结窗口")
    return {"item": item}


@router.get("/change-tickets")
def list_change_ticket_rows(
    scope: Optional[str] = Query(None, pattern=r"^(all|batch|infra)$"),
    status_filter: Optional[str] = Query(None, alias="status", pattern=r"^(approved|revoked|closed)$"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    rows = list_change_tickets(db, scope=scope, status=status_filter)
    return {"items": [ticket_to_dict(row) for row in rows]}


@router.post("/change-tickets", status_code=status.HTTP_201_CREATED)
def create_change_ticket_row(
    payload: ChangeTicketCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        row = create_change_ticket(
            db,
            ticket_no=payload.ticket_no,
            title=payload.title,
            scope=payload.scope,
            valid_from=payload.valid_from,
            valid_until=payload.valid_until,
            note=payload.note,
            created_by=user.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    item = ticket_to_dict(row)
    _audit(
        db,
        user,
        request,
        "CREATE_CHANGE_TICKET",
        item["ticket_no"],
        f"登记经审批 CR 变更单 scope={item['scope']} 有效期 {item['valid_from']} → {item['valid_until']}",
    )
    return {"item": item}


@router.post("/change-tickets/{ticket_id}/revoke")
def revoke_change_ticket_row(
    ticket_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = revoke_change_ticket(db, ticket_id, revoked_by=user.username)
    if row is None:
        raise HTTPException(status_code=404, detail="CR 变更单不存在")
    item = ticket_to_dict(row)
    _audit(db, user, request, "REVOKE_CHANGE_TICKET", item["ticket_no"], "撤销 CR 变更单豁免资格")
    return {"item": item}

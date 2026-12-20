"""Shared constants, audit helpers and change-control glue for infra_ops routes."""

from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.infra_ops.change_control import ChangeControlError, enforce_change_control
from backend.models.infra_ops import (
    DrDrill,
    InfraCluster,
    InfraHost,
    MiddlewareParam,
    NetworkPolicy,
)
from backend.models.models import User
from backend.services.audit_service import record_audit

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

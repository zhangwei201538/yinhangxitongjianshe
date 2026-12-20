"""Infrastructure overview and cluster endpoints."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.models.infra_ops import DrDrill, InfraCluster, InfraHost, MiddlewareParam, NetworkPolicy
from backend.models.models import User

from .common import _audit, _get_cluster, _infra_data_source
from .schemas import ClusterCreate
from .serializers import _serialize_cluster

router = APIRouter()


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

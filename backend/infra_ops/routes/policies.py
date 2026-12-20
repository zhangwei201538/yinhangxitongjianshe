"""Network and gateway policy endpoints."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.models.infra_ops import NetworkPolicy
from backend.models.models import User

from .common import (
    POLICY_ACTIONS,
    POLICY_KINDS,
    POLICY_PROTOCOLS,
    _audit,
    _get_cluster,
    _model_data,
    _require_change_control,
)
from .schemas import NetworkPolicyCreate, NetworkPolicyUpdate
from .serializers import _serialize_policy

router = APIRouter()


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

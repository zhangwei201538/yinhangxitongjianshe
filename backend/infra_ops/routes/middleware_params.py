"""Middleware parameter configuration endpoints."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.models.infra_ops import MiddlewareParam
from backend.models.models import User

from .common import (
    ENVIRONMENTS,
    NUMERIC_PARAM_RANGES,
    RISK_LEVELS,
    _audit,
    _get_cluster,
    _model_data,
    _require_change_control,
)
from .schemas import MiddlewareParamCreate, MiddlewareParamUpdate
from .serializers import _serialize_param

router = APIRouter()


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

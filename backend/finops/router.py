"""Read-only FinOps API: capacity forecasting, peak scenarios, idle assets and cost allocation."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.finops.service import (
    DEFAULT_CRITICAL_THRESHOLD,
    DEFAULT_WARNING_THRESHOLD,
    allocate_resource_costs,
    assess_peak_scenario,
    forecast_capacity,
    identify_zombie_assets,
)
from backend.models.models import User

router = APIRouter(prefix="/finops", tags=["FinOps 资源运营分析"])


def _default_resources() -> list[Literal["cpu", "memory", "disk"]]:
    return ["cpu", "memory", "disk"]


class PeakScenarioRequest(BaseModel):
    """Inputs for a what-if peak utilization assessment."""

    model_config = ConfigDict(extra="forbid")

    scenario: str = Field(..., min_length=1, max_length=128, description="场景标识，如 month_end_interest")
    peak_multiplier: float = Field(..., ge=1.0, le=100.0, description="峰值相对当前水位的倍数")
    resources: list[Literal["cpu", "memory", "disk"]] = Field(
        default_factory=_default_resources,
        min_length=1,
        max_length=3,
        description="评估的资源类型",
    )
    asset_ids: list[Annotated[int, Field(ge=1)]] = Field(
        default_factory=list, max_length=500, description="限定资产 ID 列表；空表示全部资产"
    )
    application_id: Optional[int] = Field(None, ge=1, description="可选，按 CMDB 应用绑定限定资产")
    warning_threshold: float = Field(DEFAULT_WARNING_THRESHOLD, gt=0, le=100)
    critical_threshold: float = Field(DEFAULT_CRITICAL_THRESHOLD, gt=0, le=100)


@router.get("/capacity/forecast")
def get_capacity_forecast(
    asset_id: Optional[int] = Query(None, ge=1),
    application_id: Optional[int] = Query(None, ge=1),
    horizon_hours: float = Query(24.0, gt=0, le=8760),
    lookback_hours: float = Query(168.0, gt=0, le=8760),
    warning_threshold: float = Query(DEFAULT_WARNING_THRESHOLD, gt=0, le=100),
    critical_threshold: float = Query(DEFAULT_CRITICAL_THRESHOLD, gt=0, le=100),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Forecast CPU/memory/disk trends from MetricSnapshot history; honest insufficient_data on gaps."""
    try:
        return forecast_capacity(
            db,
            asset_id=asset_id,
            application_id=application_id,
            horizon_hours=horizon_hours,
            lookback_hours=lookback_hours,
            warning_threshold=warning_threshold,
            critical_threshold=critical_threshold,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/capacity/scenarios")
def get_peak_scenario_assessment(
    scenario: str = Query(..., min_length=1, max_length=128),
    peak_multiplier: float = Query(..., ge=1, le=100),
    resources: Optional[list[str]] = Query(None),
    asset_ids: Optional[list[int]] = Query(None),
    application_id: Optional[int] = Query(None, ge=1),
    warning_threshold: float = Query(DEFAULT_WARNING_THRESHOLD, gt=0, le=100),
    critical_threshold: float = Query(DEFAULT_CRITICAL_THRESHOLD, gt=0, le=100),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Read-only peak scenario evaluation usable by every authenticated role."""
    try:
        return assess_peak_scenario(
            db,
            scenario=scenario,
            peak_multiplier=peak_multiplier,
            resources=resources,
            asset_ids=asset_ids,
            application_id=application_id,
            warning_threshold=warning_threshold,
            critical_threshold=critical_threshold,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/capacity/scenarios")
def post_peak_scenario_assessment(
    payload: PeakScenarioRequest,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
) -> dict[str, Any]:
    """Same read-only computation with a JSON body; operator/admin role required for POST."""
    try:
        return assess_peak_scenario(
            db,
            scenario=payload.scenario,
            peak_multiplier=payload.peak_multiplier,
            resources=payload.resources,
            asset_ids=payload.asset_ids,
            application_id=payload.application_id,
            warning_threshold=payload.warning_threshold,
            critical_threshold=payload.critical_threshold,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/zombie-assets")
def get_zombie_assets(
    lookback_days: float = Query(7.0, gt=0, le=365),
    min_samples: int = Query(3, ge=1, le=10000),
    min_span_hours: float = Query(24.0, ge=0, le=8760),
    cpu_avg_threshold: float = Query(5.0, ge=0, le=100),
    mem_avg_threshold: float = Query(10.0, ge=0, le=100),
    cpu_max_threshold: float = Query(10.0, ge=0, le=100),
    mem_max_threshold: float = Query(15.0, ge=0, le=100),
    include_insufficient: bool = Query(True),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """List suspected sustained low-utilization assets; thresholds are caller tunable."""
    try:
        return identify_zombie_assets(
            db,
            lookback_days=lookback_days,
            min_samples=min_samples,
            min_span_hours=min_span_hours,
            cpu_avg_threshold=cpu_avg_threshold,
            mem_avg_threshold=mem_avg_threshold,
            cpu_max_threshold=cpu_max_threshold,
            mem_max_threshold=mem_max_threshold,
            include_insufficient=include_insufficient,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/cost-allocation")
def get_cost_allocation(
    cpu_cost_per_core_month: Optional[float] = Query(None, ge=0),
    memory_cost_per_gb_month: Optional[float] = Query(None, ge=0),
    disk_cost_per_gb_month: Optional[float] = Query(None, ge=0),
    currency: str = Query("CNY", min_length=3, max_length=8, pattern="^[A-Za-z]+$"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Estimate capacity-based monthly costs by department/application from supplied unit rates."""
    try:
        return allocate_resource_costs(
            db,
            cpu_cost_per_core_month=cpu_cost_per_core_month,
            memory_cost_per_gb_month=memory_cost_per_gb_month,
            disk_cost_per_gb_month=disk_cost_per_gb_month,
            currency=currency,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

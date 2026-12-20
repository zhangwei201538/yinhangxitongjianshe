"""Shared constants, numeric normalization, scope resolution and snapshot loading."""
from __future__ import annotations

import json
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Optional

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from backend.models.bank_platform import Application, AppServer
from backend.models.models import MetricSnapshot, ServerAsset

RESOURCE_FIELDS: dict[str, str] = {
    "cpu": "cpu_usage",
    "memory": "mem_usage",
    "disk": "disk_usage",
}
CAPACITY_FIELDS: dict[str, str] = {
    "cpu": "cpu_cores",
    "memory": "memory_gb",
    "disk": "disk_gb",
}
RESOURCE_LABELS = {"cpu": "CPU", "memory": "内存", "disk": "磁盘"}
MIN_FORECAST_SAMPLES = 3
MIN_FORECAST_SPAN_HOURS = 1.0
DEFAULT_WARNING_THRESHOLD = 80.0
DEFAULT_CRITICAL_THRESHOLD = 90.0
DEFAULT_HORIZON_HOURS = 24.0
DEFAULT_LOOKBACK_HOURS = 168.0
SCENARIO_LABELS = {
    "month_end_interest": "月末结息",
    "quarter_end_interest": "季末结息",
    "year_end_interest": "年末结息",
}


def _naive_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _finite_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _round(value: Optional[float], digits: int = 2) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), digits)


def _loads_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _asset_applications(db: Session, asset_ids: Sequence[int]) -> dict[int, list[dict[str, Any]]]:
    """Return distinct bound applications per asset without loading ORM relationships."""
    if not asset_ids:
        return {}
    rows = (
        db.query(
            AppServer.server_id,
            Application.id,
            Application.code,
            Application.name,
            Application.department,
        )
        .join(Application, Application.id == AppServer.app_id)
        .filter(AppServer.server_id.in_(list(asset_ids)))
        .order_by(AppServer.server_id.asc(), Application.id.asc())
        .all()
    )
    result: dict[int, list[dict[str, Any]]] = {}
    seen: set[tuple[int, int]] = set()
    for server_id, app_id, code, name, department in rows:
        key = (int(server_id), int(app_id))
        if key in seen:
            continue
        seen.add(key)
        result.setdefault(int(server_id), []).append(
            {
                "id": int(app_id),
                "code": code or "",
                "name": name or "",
                "department": department or "",
            }
        )
    return result


def _resolve_assets(
    db: Session,
    *,
    asset_id: Optional[int] = None,
    asset_ids: Optional[Sequence[int]] = None,
    application_id: Optional[int] = None,
) -> list[ServerAsset]:
    selected_ids: Optional[set[int]] = None

    if asset_id is not None:
        row = db.get(ServerAsset, asset_id)
        if row is None:
            raise LookupError(f"资产不存在: asset_id={asset_id}")
        return [row]

    if application_id is not None:
        if db.get(Application, application_id) is None:
            raise LookupError(f"应用不存在: application_id={application_id}")
        selected_ids = {
            int(item[0])
            for item in db.query(AppServer.server_id)
            .filter(AppServer.app_id == application_id)
            .distinct()
            .all()
        }

    if asset_ids is not None and len(asset_ids) > 0:
        requested = sorted({int(item) for item in asset_ids})
        if any(item <= 0 for item in requested):
            raise ValueError("asset_ids 必须为正整数")
        found = {
            int(item[0])
            for item in db.query(ServerAsset.id).filter(ServerAsset.id.in_(requested)).all()
        }
        missing = [item for item in requested if item not in found]
        if missing:
            raise LookupError(f"资产不存在: asset_ids={missing}")
        selected_ids = found if selected_ids is None else selected_ids & found

    query = db.query(ServerAsset)
    if selected_ids is not None:
        if not selected_ids:
            return []
        query = query.filter(ServerAsset.id.in_(sorted(selected_ids)))
    return query.order_by(ServerAsset.id.asc()).all()


def _load_snapshots(
    db: Session,
    assets: Sequence[ServerAsset],
    start: datetime,
    end: datetime,
) -> dict[int, list[Any]]:
    ids = [int(asset.id) for asset in assets]
    if not ids:
        return {}
    hostname_to_id: dict[str, int] = {}
    for asset in assets:
        hostname = str(asset.hostname or "")
        if hostname:
            hostname_to_id.setdefault(hostname, int(asset.id))
    conditions: list[Any] = [MetricSnapshot.asset_id.in_(ids)]
    if hostname_to_id:
        conditions.append(
            and_(
                MetricSnapshot.asset_id.is_(None),
                MetricSnapshot.hostname.in_(list(hostname_to_id)),
            )
        )
    rows = (
        db.query(MetricSnapshot)
        .filter(
            MetricSnapshot.recorded_at >= start,
            MetricSnapshot.recorded_at <= end,
            or_(*conditions),
        )
        .order_by(MetricSnapshot.recorded_at.asc(), MetricSnapshot.id.asc())
        .all()
    )
    by_asset: dict[int, list[Any]] = {int(asset.id): [] for asset in assets}
    for raw_row in rows:
        row: Any = raw_row
        target_id: Optional[int] = None
        if row.asset_id is not None and int(row.asset_id) in by_asset:
            target_id = int(row.asset_id)
        elif row.hostname:
            target_id = hostname_to_id.get(row.hostname)
        if target_id is None:
            continue
        stamp = _naive_utc(row.recorded_at)
        if stamp is None or stamp < start or stamp > end:
            continue
        by_asset[target_id].append(row)
    return by_asset

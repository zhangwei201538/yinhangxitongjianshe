"""Read-only FinOps analytics over CMDB and historical metric snapshots.

All calculations are deterministic and local.  Missing observations stay
explicitly unknown instead of being replaced by synthetic or zero values.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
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


def _validate_thresholds(warning_threshold: float, critical_threshold: float) -> tuple[float, float]:
    warning = _finite_float(warning_threshold)
    critical = _finite_float(critical_threshold)
    if warning is None or critical is None:
        raise ValueError("水位阈值必须为有限数值")
    if not 0 < warning < critical <= 100:
        raise ValueError("水位阈值须满足 0 < warning_threshold < critical_threshold <= 100")
    return warning, critical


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


def _metric_samples(
    rows: Iterable[Any], field: str
) -> list[tuple[datetime, float]]:
    samples: list[tuple[datetime, float]] = []
    for row in rows:
        stamp = _naive_utc(row.recorded_at)
        value = _finite_float(getattr(row, field, None))
        if stamp is None or value is None or not 0.0 <= value <= 100.0:
            continue
        samples.append((stamp, value))
    samples.sort(key=lambda item: item[0])
    return samples


def _insufficient_metric(
    resource: str,
    field: str,
    *,
    samples: list[tuple[datetime, float]],
    warning: float,
    critical: float,
    reason: str,
) -> dict[str, Any]:
    latest = samples[-1] if samples else None
    return {
        "resource": resource,
        "metric": field,
        "unit": "percent",
        "status": "insufficient_data",
        "alert_level": "insufficient_data",
        "high_water_alert": None,
        "trend": None,
        "current_usage_pct": _round(latest[1]) if latest else None,
        "latest_observed_at": utc_iso_z(latest[0]) if latest else None,
        "slope_per_hour": None,
        "slope_per_day": None,
        "projected_usage_pct": None,
        "raw_projected_usage_pct": None,
        "forecast_for": None,
        "projected_peak_pct": None,
        "samples_used": len(samples),
        "window_start": utc_iso_z(samples[0][0]) if samples else None,
        "window_end": utc_iso_z(samples[-1][0]) if samples else None,
        "thresholds": {"warning": warning, "critical": critical},
        "reason": reason,
    }


def _forecast_metric(
    resource: str,
    field: str,
    samples: list[tuple[datetime, float]],
    *,
    now: datetime,
    horizon_hours: float,
    warning: float,
    critical: float,
) -> dict[str, Any]:
    if len(samples) < MIN_FORECAST_SAMPLES:
        return _insufficient_metric(
            resource,
            field,
            samples=samples,
            warning=warning,
            critical=critical,
            reason=(
                f"有效历史样本仅 {len(samples)} 个，少于预测所需的最小样本数 "
                f"{MIN_FORECAST_SAMPLES}，不输出趋势外推"
            ),
        )
    first_ts, last_ts = samples[0][0], samples[-1][0]
    span_hours = (last_ts - first_ts).total_seconds() / 3600.0
    if span_hours < MIN_FORECAST_SPAN_HOURS:
        return _insufficient_metric(
            resource,
            field,
            samples=samples,
            warning=warning,
            critical=critical,
            reason=(
                f"有效历史样本时间跨度 {span_hours:.2f} 小时，少于最小跨度 "
                f"{MIN_FORECAST_SPAN_HOURS:g} 小时，无法可靠识别趋势"
            ),
        )
    xs = [(stamp - first_ts).total_seconds() / 3600.0 for stamp, _ in samples]
    ys = [value for _, value in samples]
    n = float(len(samples))
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    variance_x = sum((x - mean_x) ** 2 for x in xs)
    if variance_x <= 0:
        return _insufficient_metric(
            resource,
            field,
            samples=samples,
            warning=warning,
            critical=critical,
            reason="历史样本时间戳没有有效离散度，无法拟合时间趋势",
        )
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / variance_x
    intercept = mean_y - slope * mean_x
    forecast_for = now + timedelta(hours=horizon_hours)
    target_x = (forecast_for - first_ts).total_seconds() / 3600.0
    raw_projection = intercept + slope * target_x
    projected = min(100.0, max(0.0, raw_projection))
    current = ys[-1]
    projected_peak = max(current, projected)
    if projected_peak >= critical:
        alert_level = "critical"
    elif projected_peak >= warning:
        alert_level = "warning"
    else:
        alert_level = "ok"
    slope_per_day = slope * 24.0
    if abs(slope_per_day) < 0.1:
        trend = "stable"
    elif slope_per_day > 0:
        trend = "rising"
    else:
        trend = "falling"
    if alert_level == "critical":
        alert_reason = (
            f"当前/预测峰值 {projected_peak:.2f}% 达到严重高水位阈值 {critical:g}%"
        )
    elif alert_level == "warning":
        alert_reason = f"当前/预测峰值 {projected_peak:.2f}% 达到高水位预警阈值 {warning:g}%"
    else:
        alert_reason = ""
    return {
        "resource": resource,
        "metric": field,
        "unit": "percent",
        "status": "ok",
        "alert_level": alert_level,
        "high_water_alert": alert_level != "ok",
        "trend": trend,
        "current_usage_pct": _round(current),
        "latest_observed_at": utc_iso_z(last_ts),
        "slope_per_hour": _round(slope, 4),
        "slope_per_day": _round(slope_per_day, 3),
        "projected_usage_pct": _round(projected),
        "raw_projected_usage_pct": _round(raw_projection),
        "forecast_for": utc_iso_z(forecast_for),
        "projected_peak_pct": _round(projected_peak),
        "samples_used": len(samples),
        "window_start": utc_iso_z(first_ts),
        "window_end": utc_iso_z(last_ts),
        "thresholds": {"warning": warning, "critical": critical},
        "reason": alert_reason,
    }


def forecast_capacity(
    db: Session,
    *,
    asset_id: Optional[int] = None,
    application_id: Optional[int] = None,
    horizon_hours: float = DEFAULT_HORIZON_HOURS,
    lookback_hours: float = DEFAULT_LOOKBACK_HOURS,
    warning_threshold: float = DEFAULT_WARNING_THRESHOLD,
    critical_threshold: float = DEFAULT_CRITICAL_THRESHOLD,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Forecast CPU, memory and disk utilization per asset with OLS linear trends.

    A metric requires at least three valid observations spanning at least one
    hour.  Otherwise its section is returned as ``insufficient_data``.
    """
    warning, critical = _validate_thresholds(warning_threshold, critical_threshold)
    horizon = _finite_float(horizon_hours)
    lookback = _finite_float(lookback_hours)
    if horizon is None or not 0 < horizon <= 8760:
        raise ValueError("horizon_hours 必须为 (0, 8760] 内的有限数值")
    if lookback is None or not 0 < lookback <= 8760:
        raise ValueError("lookback_hours 必须为 (0, 8760] 内的有限数值")
    reference = _naive_utc(now) or utc_now()
    start = reference - timedelta(hours=lookback)
    assets = _resolve_assets(db, asset_id=asset_id, application_id=application_id)
    asset_ids = [int(row.id) for row in assets]
    app_map = _asset_applications(db, asset_ids)
    snapshots = _load_snapshots(db, assets, start, reference)
    items: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    total_metrics = 0
    ok_metrics = 0
    assets_with_any_forecast = 0

    for asset in assets:
        metric_results: dict[str, dict[str, Any]] = {}
        for resource, field in RESOURCE_FIELDS.items():
            samples = _metric_samples(snapshots.get(int(asset.id), []), field)
            result = _forecast_metric(
                resource,
                field,
                samples,
                now=reference,
                horizon_hours=horizon,
                warning=warning,
                critical=critical,
            )
            metric_results[resource] = result
            total_metrics += 1
            if result["status"] == "ok":
                ok_metrics += 1
                if result["alert_level"] in ("warning", "critical"):
                    alerts.append(
                        {
                            "asset_id": int(asset.id),
                            "hostname": asset.hostname,
                            "resource": resource,
                            "alert_level": result["alert_level"],
                            "current_usage_pct": result["current_usage_pct"],
                            "projected_usage_pct": result["projected_usage_pct"],
                            "projected_peak_pct": result["projected_peak_pct"],
                            "thresholds": result["thresholds"],
                            "reason": result["reason"],
                        }
                    )
        any_forecast = any(result["status"] == "ok" for result in metric_results.values())
        if any_forecast:
            assets_with_any_forecast += 1
        if all(result["status"] == "ok" for result in metric_results.values()):
            asset_status = "ok"
        elif any_forecast:
            asset_status = "partial"
        else:
            asset_status = "insufficient_data"
        items.append(
            {
                "asset_id": int(asset.id),
                "hostname": asset.hostname,
                "status": asset_status,
                "asset_status": asset.status or "",
                "applications": app_map.get(int(asset.id), []),
                "metrics": metric_results,
            }
        )

    if ok_metrics == 0:
        overall_status = "insufficient_data"
    elif ok_metrics < total_metrics:
        overall_status = "partial"
    else:
        overall_status = "ok"
    return {
        "generated_at": utc_iso_z(reference),
        "status": overall_status,
        "read_only": True,
        "method": {
            "name": "ordinary_least_squares_linear_trend",
            "min_samples": MIN_FORECAST_SAMPLES,
            "min_span_hours": MIN_FORECAST_SPAN_HOURS,
            "unit": "percent",
            "output_clamp": [0.0, 100.0],
        },
        "parameters": {
            "horizon_hours": horizon,
            "lookback_hours": lookback,
            "warning_threshold": warning,
            "critical_threshold": critical,
        },
        "scope": {
            "asset_id": asset_id,
            "application_id": application_id,
            "asset_count": len(assets),
            "asset_ids": asset_ids,
        },
        "summary": {
            "assets_total": len(assets),
            "assets_with_any_forecast": assets_with_any_forecast,
            "assets_without_forecast": len(assets) - assets_with_any_forecast,
            "metrics_total": total_metrics,
            "metrics_forecast_ok": ok_metrics,
            "metrics_insufficient_data": total_metrics - ok_metrics,
            "high_water_alerts": len(alerts),
            "critical_alerts": sum(1 for item in alerts if item["alert_level"] == "critical"),
        },
        "high_water_alerts": alerts,
        "items": items,
        "sources": [
            {"model": "ServerAsset", "use": "资产范围、主机名与应用绑定"},
            {"model": "Application/AppServer", "use": "按应用筛选资产"},
            {"model": "MetricSnapshot", "use": "窗口内历史 CPU/内存/磁盘水位趋势"},
        ],
        "assumptions": [
            "仅使用查询时刻之前 lookback_hours 内的 MetricSnapshot 有效百分比样本（0~100）。",
            "每个指标至少 3 个有效样本且首末时间跨度不少于 1 小时，否则返回 insufficient_data。",
            "趋势为普通最小二乘线性拟合；预测值仅作容量参考并裁剪到 0~100%，不代表承诺或真实账单。",
            "高水位按最新观测值与 horizon 预测值中的较大者对照阈值判定。",
        ],
    }


def _normalize_resources(resources: Optional[Sequence[str]]) -> list[str]:
    if resources is None or len(resources) == 0:
        return list(RESOURCE_FIELDS)
    normalized: list[str] = []
    for raw in resources:
        key = str(raw).strip().lower()
        if key not in RESOURCE_FIELDS:
            raise ValueError(f"不支持的资源类型: {raw!r}，可选 cpu/memory/disk")
        if key not in normalized:
            normalized.append(key)
    return normalized


def assess_peak_scenario(
    db: Session,
    *,
    scenario: str,
    peak_multiplier: float,
    resources: Optional[Sequence[str]] = None,
    asset_ids: Optional[Sequence[int]] = None,
    application_id: Optional[int] = None,
    warning_threshold: float = DEFAULT_WARNING_THRESHOLD,
    critical_threshold: float = DEFAULT_CRITICAL_THRESHOLD,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Assess whether CMDB current utilization can absorb a peak multiplier."""
    key = str(scenario or "").strip()
    if not key:
        raise ValueError("scenario 不能为空")
    warning, critical = _validate_thresholds(warning_threshold, critical_threshold)
    multiplier = _finite_float(peak_multiplier)
    if multiplier is None or not 1.0 <= multiplier <= 100.0:
        raise ValueError("peak_multiplier 必须为 [1, 100] 内的有限数值")
    resource_keys = _normalize_resources(resources)
    reference = _naive_utc(now) or utc_now()
    assets = _resolve_assets(db, asset_ids=asset_ids, application_id=application_id)
    asset_id_list = [int(row.id) for row in assets]
    app_map = _asset_applications(db, asset_id_list)
    entries: list[dict[str, Any]] = []
    with_data = 0

    for asset in assets:
        resource_items: list[dict[str, Any]] = []
        for resource in resource_keys:
            field = RESOURCE_FIELDS[resource]
            current = _finite_float(getattr(asset, field, None))
            base = {
                "resource": resource,
                "metric": field,
                "unit": "percent",
                "current_usage_pct": _round(current) if current is not None else None,
                "peak_multiplier": multiplier,
                "warning_threshold": warning,
                "critical_threshold": critical,
            }
            if current is None or not 0.0 < current <= 100.0:
                resource_items.append(
                    {
                        **base,
                        "status": "insufficient_data",
                        "projected_usage_pct": None,
                        "breach_level": "insufficient_data",
                        "action_required": None,
                        "headroom_to_warning_pct": None,
                        "required_capacity_multiplier": None,
                        "additional_capacity_pct_of_current": None,
                        "reason": (
                            f"CMDB 当前 {RESOURCE_LABELS[resource]} 水位缺失、非正值或超出 0~100% 口径，"
                            "无法区分真实零负载与未采集"
                        ),
                    }
                )
                continue
            projected = current * multiplier
            required_multiplier = max(1.0, projected / warning)
            if projected >= critical:
                breach = "critical"
            elif projected >= warning:
                breach = "warning"
            else:
                breach = "ok"
            with_data += 1
            resource_items.append(
                {
                    **base,
                    "status": "ok",
                    "projected_usage_pct": _round(projected),
                    "breach_level": breach,
                    "action_required": breach != "ok",
                    "headroom_to_warning_pct": _round(warning - current),
                    "required_capacity_multiplier": _round(required_multiplier, 4),
                    "additional_capacity_pct_of_current": _round(
                        max(0.0, required_multiplier - 1.0) * 100.0
                    ),
                    "reason": (
                        f"按当前水位线性放大 {multiplier:g} 倍；为将峰值水位控制在预警阈值 "
                        f"{warning:g}% 内，需达到现有容量的 {required_multiplier:.2f} 倍"
                        if breach != "ok"
                        else f"按当前水位线性放大 {multiplier:g} 倍后仍低于预警阈值 {warning:g}%"
                    ),
                }
            )
        entries.append(
            {
                "asset_id": int(asset.id),
                "hostname": asset.hostname,
                "asset_status": asset.status or "",
                "applications": app_map.get(int(asset.id), []),
                "resources": resource_items,
            }
        )

    all_resources = [item for entry in entries for item in entry["resources"]]
    total_resources = len(all_resources)
    if with_data == 0:
        overall_status = "insufficient_data"
    elif with_data < total_resources:
        overall_status = "partial"
    else:
        overall_status = "ok"
    warnings = sum(1 for item in all_resources if item["breach_level"] == "warning")
    criticals = sum(1 for item in all_resources if item["breach_level"] == "critical")
    return {
        "generated_at": utc_iso_z(reference),
        "status": overall_status,
        "read_only": True,
        "scenario": {
            "key": key,
            "label": SCENARIO_LABELS.get(key.lower(), key),
            "peak_multiplier": multiplier,
        },
        "parameters": {
            "resources": resource_keys,
            "warning_threshold": warning,
            "critical_threshold": critical,
        },
        "scope": {
            "asset_ids": asset_id_list,
            "application_id": application_id,
            "requested_asset_ids": sorted({int(x) for x in asset_ids}) if asset_ids else [],
        },
        "summary": {
            "assets_total": len(assets),
            "resource_entries_total": total_resources,
            "resource_entries_with_data": with_data,
            "resource_entries_insufficient": total_resources - with_data,
            "warning_count": warnings,
            "critical_count": criticals,
            "action_required_count": warnings + criticals,
        },
        "items": entries,
        "sources": [
            {"model": "ServerAsset", "use": "当前 CPU/内存/磁盘水位与配置容量"},
            {"model": "Application/AppServer", "use": "按应用限定评估范围"},
        ],
        "assumptions": [
            "峰值测算基于 CMDB ServerAsset 的当前水位，不使用预测值回填缺失水位。",
            "线性假设：峰值水位 = 当前水位 × peak_multiplier；达到 critical_threshold 判为 critical。",
            "扩容倍数按将峰值压至 warning_threshold 计算（峰值水位 ÷ 预警阈值），未建模冗余、批次或采购周期。",
            "当前水位为 0、缺失、非有限或不在 0~100% 范围时返回 insufficient_data，不当作真实零负载。",
        ],
    }


def identify_zombie_assets(
    db: Session,
    *,
    lookback_days: float = 7.0,
    min_samples: int = 3,
    min_span_hours: float = 24.0,
    cpu_avg_threshold: float = 5.0,
    mem_avg_threshold: float = 10.0,
    cpu_max_threshold: float = 10.0,
    mem_max_threshold: float = 15.0,
    include_insufficient: bool = True,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Identify sustained low-utilization assets using explicit, tunable rules."""
    days = _finite_float(lookback_days)
    if days is None or not 0 < days <= 365:
        raise ValueError("lookback_days 必须为 (0, 365] 内的有限数值")
    span_required = _finite_float(min_span_hours)
    if span_required is None or not 0 <= span_required <= 24 * 365:
        raise ValueError("min_span_hours 必须为 [0, 8760] 内的有限数值")
    if not 1 <= int(min_samples) <= 10000:
        raise ValueError("min_samples 必须为 [1, 10000] 内的整数")
    thresholds = {
        "cpu_avg_threshold": cpu_avg_threshold,
        "cpu_max_threshold": cpu_max_threshold,
        "mem_avg_threshold": mem_avg_threshold,
        "mem_max_threshold": mem_max_threshold,
    }
    clean_thresholds: dict[str, float] = {}
    for name, raw in thresholds.items():
        value = _finite_float(raw)
        if value is None or not 0 <= value <= 100:
            raise ValueError(f"{name} 必须为 [0, 100] 内的有限数值")
        clean_thresholds[name] = value
    if clean_thresholds["cpu_max_threshold"] < clean_thresholds["cpu_avg_threshold"]:
        raise ValueError("cpu_max_threshold 不应低于 cpu_avg_threshold")
    if clean_thresholds["mem_max_threshold"] < clean_thresholds["mem_avg_threshold"]:
        raise ValueError("mem_max_threshold 不应低于 mem_avg_threshold")

    reference = _naive_utc(now) or utc_now()
    window_start = reference - timedelta(days=days)
    assets = _resolve_assets(db)
    asset_ids = [int(row.id) for row in assets]
    app_map = _asset_applications(db, asset_ids)
    snapshots = _load_snapshots(db, assets, window_start, reference)
    candidates: list[dict[str, Any]] = []
    insufficient: list[dict[str, Any]] = []
    evaluated = 0

    for asset in assets:
        observations: list[tuple[datetime, float, float]] = []
        for raw_row in snapshots.get(int(asset.id), []):
            row: Any = raw_row
            stamp = _naive_utc(row.recorded_at)
            cpu = _finite_float(getattr(row, "cpu_usage", None))
            memory = _finite_float(getattr(row, "mem_usage", None))
            if stamp is None or cpu is None or memory is None:
                continue
            if not (0 <= cpu <= 100 and 0 <= memory <= 100):
                continue
            observations.append((stamp, cpu, memory))
        observations.sort(key=lambda item: item[0])
        base = {
            "asset_id": int(asset.id),
            "hostname": asset.hostname,
            "asset_status": asset.status or "",
            "region": asset.region or "",
            "group_name": asset.group_name or "",
            "applications": app_map.get(int(asset.id), []),
            "sample_count": len(observations),
            "observed_span_hours": None,
            "avg_cpu_pct": None,
            "max_cpu_pct": None,
            "avg_memory_pct": None,
            "max_memory_pct": None,
            "window_start": utc_iso_z(observations[0][0]) if observations else None,
            "window_end": utc_iso_z(observations[-1][0]) if observations else None,
        }
        if observations:
            base["observed_span_hours"] = _round(
                (observations[-1][0] - observations[0][0]).total_seconds() / 3600.0
            )
        if len(observations) < int(min_samples):
            insufficient.append(
                {
                    **base,
                    "reason": f"有效同时含 CPU/内存的样本仅 {len(observations)} 个，少于 {int(min_samples)} 个",
                }
            )
            continue
        span_hours = (observations[-1][0] - observations[0][0]).total_seconds() / 3600.0
        if span_hours < span_required:
            insufficient.append(
                {
                    **base,
                    "reason": f"观测跨度 {span_hours:.2f} 小时，少于要求的 {span_required:g} 小时",
                }
            )
            continue
        evaluated += 1
        cpu_values = [item[1] for item in observations]
        mem_values = [item[2] for item in observations]
        avg_cpu = sum(cpu_values) / len(cpu_values)
        avg_mem = sum(mem_values) / len(mem_values)
        max_cpu = max(cpu_values)
        max_mem = max(mem_values)
        base.update(
            {
                "avg_cpu_pct": _round(avg_cpu),
                "max_cpu_pct": _round(max_cpu),
                "avg_memory_pct": _round(avg_mem),
                "max_memory_pct": _round(max_mem),
            }
        )
        is_zombie = (
            avg_cpu <= clean_thresholds["cpu_avg_threshold"]
            and max_cpu <= clean_thresholds["cpu_max_threshold"]
            and avg_mem <= clean_thresholds["mem_avg_threshold"]
            and max_mem <= clean_thresholds["mem_max_threshold"]
        )
        if is_zombie:
            candidates.append(
                {
                    **base,
                    "matched_rule": (
                        "窗口内平均 CPU/内存与峰值 CPU/内存均不超过各自阈值，判定为低负载疑似僵尸资产"
                    ),
                    "recommendation": (
                        "仅列入人工复核清单；确认业务绑定、备份与下线审批后再评估回收，"
                        "本接口不执行回收。"
                    ),
                }
            )

    if evaluated == 0:
        overall_status = "insufficient_data"
    elif insufficient:
        overall_status = "partial"
    else:
        overall_status = "ok"
    return {
        "generated_at": utc_iso_z(reference),
        "status": overall_status,
        "read_only": True,
        "rules": {
            "lookback_days": days,
            "min_samples": int(min_samples),
            "min_span_hours": span_required,
            "condition": (
                "avg_cpu <= cpu_avg_threshold AND max_cpu <= cpu_max_threshold AND "
                "avg_memory <= mem_avg_threshold AND max_memory <= mem_max_threshold"
            ),
            "thresholds": clean_thresholds,
            "evaluation_unit": "percent",
            "requires_joint_cpu_memory_sample": True,
        },
        "summary": {
            "assets_total": len(assets),
            "assets_evaluated": evaluated,
            "candidates": len(candidates),
            "insufficient_data": len(insufficient),
        },
        "items": candidates,
        "insufficient_data": insufficient if include_insufficient else [],
        "sources": [
            {"model": "MetricSnapshot", "use": "回看窗口内 CPU/内存历史样本"},
            {"model": "ServerAsset", "use": "资产清单与当前状态"},
            {"model": "Application/AppServer", "use": "资产绑定的应用归属"},
        ],
        "assumptions": [
            "仅在同时具备有效 CPU 与内存的样本上评估；CPU/内存单位均为百分比。",
            "低于最小样本数或最小观测跨度时归入 insufficient_data，不进入僵尸资产清单。",
            "规则表示持续低负载的疑似候选，磁盘使用率不作为低负载的否定条件；结果不执行任何删除或回收。",
        ],
    }


def _capacity_value(value: Any) -> Optional[float]:
    parsed = _finite_float(value)
    if parsed is None or parsed <= 0:
        return None
    return parsed


def _cost_from_caps(caps: Mapping[str, Optional[float]], rates: Mapping[str, Optional[float]]) -> Optional[float]:
    if any(rates.get(key) is None for key in CAPACITY_FIELDS):
        return None
    if any(caps.get(key) is None for key in CAPACITY_FIELDS):
        return None
    total = 0.0
    for key in CAPACITY_FIELDS:
        rate = rates.get(key)
        cap = caps.get(key)
        if rate is None or cap is None:
            return None
        total += float(rate) * float(cap)
    return total


def allocate_resource_costs(
    db: Session,
    *,
    cpu_cost_per_core_month: Optional[float] = None,
    memory_cost_per_gb_month: Optional[float] = None,
    disk_cost_per_gb_month: Optional[float] = None,
    currency: str = "CNY",
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Estimate capacity-based monthly cost allocation from caller-supplied rates.

    No default price is invented.  Shared assets are split equally between
    distinct bound applications; unbound assets go to an explicit unallocated
    bucket.  Every monetary output is an estimate, never a real bill.
    """
    api_rates = {
        "cpu_cost_per_core_month": cpu_cost_per_core_month,
        "memory_cost_per_gb_month": memory_cost_per_gb_month,
        "disk_cost_per_gb_month": disk_cost_per_gb_month,
    }
    rates: dict[str, Optional[float]] = {
        "cpu": None,
        "memory": None,
        "disk": None,
    }
    rate_to_resource = {
        "cpu_cost_per_core_month": "cpu",
        "memory_cost_per_gb_month": "memory",
        "disk_cost_per_gb_month": "disk",
    }
    missing_rates: list[str] = []
    for api_name, raw in api_rates.items():
        if raw is None:
            missing_rates.append(api_name)
            continue
        value = _finite_float(raw)
        if value is None or value < 0:
            raise ValueError(f"{api_name} 必须为非负有限数值")
        rates[rate_to_resource[api_name]] = value
    rates_complete = not missing_rates
    currency_code = str(currency or "CNY").strip().upper()
    if not 3 <= len(currency_code) <= 8 or not currency_code.isalpha():
        raise ValueError("currency 必须为 3~8 位字母货币代码")
    reference = _naive_utc(now) or utc_now()
    assets = _resolve_assets(db)
    asset_ids = [int(row.id) for row in assets]
    app_map = _asset_applications(db, asset_ids)

    app_buckets: dict[int, dict[str, Any]] = {}
    unallocated: dict[str, Any] = {
        "resource_units": {"cpu_cores": 0.0, "memory_gb": 0.0, "disk_gb": 0.0},
        "asset_ids": set(),
        "capacity_incomplete": False,
        "cost_sum": 0.0,
        "cost_complete": True,
    }
    total_caps = {"cpu": 0.0, "memory": 0.0, "disk": 0.0}
    missing_capacity_counts = {"cpu": 0, "memory": 0, "disk": 0}
    total_asset_cost = 0.0
    all_asset_cost_complete = True
    bound_assets = 0

    for asset in assets:
        caps = {
            "cpu": _capacity_value(getattr(asset, "cpu_cores", None)),
            "memory": _capacity_value(getattr(asset, "memory_gb", None)),
            "disk": _capacity_value(getattr(asset, "disk_gb", None)),
        }
        for resource, cap in caps.items():
            if cap is None:
                missing_capacity_counts[resource] += 1
            else:
                total_caps[resource] += cap
        asset_cost = _cost_from_caps(caps, rates)
        if asset_cost is None:
            all_asset_cost_complete = False
        else:
            total_asset_cost += asset_cost
        apps = app_map.get(int(asset.id), [])
        if apps:
            bound_assets += 1
            share = 1.0 / len(apps)
            targets: list[tuple[Optional[int], dict[str, Any]]] = []
            for app_info in apps:
                app_id = int(app_info["id"])
                bucket = app_buckets.get(app_id)
                if bucket is None:
                    bucket = {
                        "application": app_info,
                        "resource_units": {"cpu_cores": 0.0, "memory_gb": 0.0, "disk_gb": 0.0},
                        "asset_ids": set(),
                        "capacity_incomplete": False,
                        "cost_sum": 0.0,
                        "cost_complete": True,
                    }
                    app_buckets[app_id] = bucket
                targets.append((app_id, bucket))
        else:
            share = 1.0
            targets = [(None, unallocated)]

        for _app_id, bucket in targets:
            bucket["asset_ids"].add(int(asset.id))
            for resource, cap in caps.items():
                if cap is None:
                    bucket["capacity_incomplete"] = True
                    continue
                unit_key = {"cpu": "cpu_cores", "memory": "memory_gb", "disk": "disk_gb"}[resource]
                bucket["resource_units"][unit_key] += cap * share
            if asset_cost is None:
                bucket["cost_complete"] = False
            else:
                bucket["cost_sum"] += asset_cost * share

    def _bucket_cost(bucket: Mapping[str, Any]) -> Optional[float]:
        if not rates_complete or not bucket["cost_complete"] or not bucket["asset_ids"]:
            return None
        return _round(bucket["cost_sum"])

    def _cost_status(bucket: Mapping[str, Any]) -> str:
        if not rates_complete:
            return "incomplete_pricing"
        if not bucket["cost_complete"]:
            return "incomplete_capacity"
        return "estimated"

    by_application: list[dict[str, Any]] = []
    for app_id in sorted(app_buckets):
        bucket = app_buckets[app_id]
        app_info = bucket["application"]
        by_application.append(
            {
                "application_id": app_id,
                "code": app_info["code"],
                "name": app_info["name"],
                "department": app_info["department"].strip() or "未分配业务条线",
                "asset_ids": sorted(bucket["asset_ids"]),
                "asset_count": len(bucket["asset_ids"]),
                "allocated_resources": {
                    "cpu_cores": _round(bucket["resource_units"]["cpu_cores"]),
                    "memory_gb": _round(bucket["resource_units"]["memory_gb"]),
                    "disk_gb": _round(bucket["resource_units"]["disk_gb"]),
                },
                "capacity_incomplete": bucket["capacity_incomplete"],
                "estimated_monthly_cost": _bucket_cost(bucket),
                "cost_status": _cost_status(bucket),
                "allocation_basis": "shared_equally_across_bound_applications",
            }
        )

    department_buckets: dict[str, dict[str, Any]] = {}
    for app_entry in by_application:
        dept = app_entry["department"]
        bucket = department_buckets.get(dept)
        if bucket is None:
            bucket = {
                "resource_units": {"cpu_cores": 0.0, "memory_gb": 0.0, "disk_gb": 0.0},
                "asset_ids": set(),
                "applications": [],
                "capacity_incomplete": False,
                "cost_sum": 0.0,
                "cost_complete": True,
            }
            department_buckets[dept] = bucket
        app_bucket = app_buckets[app_entry["application_id"]]
        bucket["asset_ids"].update(app_bucket["asset_ids"])
        for key in bucket["resource_units"]:
            bucket["resource_units"][key] += app_bucket["resource_units"][key]
        bucket["applications"].append(
            {
                "id": app_entry["application_id"],
                "code": app_entry["code"],
                "name": app_entry["name"],
            }
        )
        bucket["capacity_incomplete"] = bucket["capacity_incomplete"] or app_bucket["capacity_incomplete"]
        bucket["cost_complete"] = bucket["cost_complete"] and app_bucket["cost_complete"]
        bucket["cost_sum"] += app_bucket["cost_sum"]

    by_department: list[dict[str, Any]] = []
    for dept in sorted(department_buckets):
        bucket = department_buckets[dept]
        by_department.append(
            {
                "department": dept,
                "asset_ids": sorted(bucket["asset_ids"]),
                "asset_count": len(bucket["asset_ids"]),
                "application_count": len(bucket["applications"]),
                "applications": bucket["applications"],
                "allocated_resources": {
                    "cpu_cores": _round(bucket["resource_units"]["cpu_cores"]),
                    "memory_gb": _round(bucket["resource_units"]["memory_gb"]),
                    "disk_gb": _round(bucket["resource_units"]["disk_gb"]),
                },
                "capacity_incomplete": bucket["capacity_incomplete"],
                "estimated_monthly_cost": _bucket_cost(bucket),
                "cost_status": _cost_status(bucket),
            }
        )

    unallocated_entry = {
        "asset_ids": sorted(unallocated["asset_ids"]),
        "asset_count": len(unallocated["asset_ids"]),
        "allocated_resources": {
            "cpu_cores": _round(unallocated["resource_units"]["cpu_cores"]),
            "memory_gb": _round(unallocated["resource_units"]["memory_gb"]),
            "disk_gb": _round(unallocated["resource_units"]["disk_gb"]),
        },
        "capacity_incomplete": unallocated["capacity_incomplete"],
        "estimated_monthly_cost": _bucket_cost(unallocated),
        "cost_status": _cost_status(unallocated),
    }

    global_complete = rates_complete and all_asset_cost_complete
    if not assets:
        overall_status = "insufficient_data"
    elif not rates_complete:
        overall_status = "insufficient_pricing"
    elif global_complete:
        overall_status = "ok"
    else:
        overall_status = "partial_data"
    dept_costs = [item["estimated_monthly_cost"] for item in by_department]
    allocated_cost = (
        _round(sum(cost for cost in dept_costs if cost is not None))
        if dept_costs and all(cost is not None for cost in dept_costs)
        else None
    )
    any_rate = any(value is not None for value in api_rates.values())
    return {
        "generated_at": utc_iso_z(reference),
        "status": overall_status,
        "read_only": True,
        "estimated": True,
        "actual_billing": False,
        "billing_mode": "capacity_based_estimate",
        "currency": currency_code,
        "pricing": {
            "source": "caller_supplied_parameters" if any_rate else "not_provided",
            "complete": rates_complete,
            "rates": {key: api_rates[key] for key in api_rates},
            "missing": missing_rates,
        },
        "assumptions": [
            "所有金额均为基于调用方提供单价与 CMDB 配置容量的估算值（estimated=true），不是真实财务账单或已发生费用。",
            "容量口径：CPU 核数 × 每核月单价 + 内存 GB × 每 GB 月单价 + 磁盘 GB × 每 GB 月单价。",
            "共享资产在绑定的不同应用间按应用数量均分；未绑定应用的资产归入 unallocated 未分摊桶。",
            "未提供的单价按缺失处理，不按 0 计费；容量缺失或配置为 0/负数的资产对应成本返回 null，"
            "并标记 capacity_incomplete。",
        ],
        "summary": {
            "assets_total": len(assets),
            "assets_bound": bound_assets,
            "assets_unbound": len(assets) - bound_assets,
            "total_capacity_known": {
                "cpu_cores": _round(total_caps["cpu"]),
                "memory_gb": _round(total_caps["memory"]),
                "disk_gb": _round(total_caps["disk"]),
            },
            "capacity_missing_counts": missing_capacity_counts,
            "estimated_monthly_cost": (
                _round(total_asset_cost) if global_complete and assets else None
            ),
            "allocated_to_departments_monthly_cost": allocated_cost,
            "unallocated_monthly_cost": unallocated_entry["estimated_monthly_cost"],
        },
        "by_department": by_department,
        "by_application": by_application,
        "unallocated": unallocated_entry,
        "sources": [
            {"model": "ServerAsset", "use": "CPU 核数、内存 GB、磁盘 GB 配置容量"},
            {"model": "Application/AppServer", "use": "应用、业务条线与共享资产归属"},
            {"source": "query_parameters", "use": "调用方传入的单价，不读取或伪造真实账单"},
        ],
    }

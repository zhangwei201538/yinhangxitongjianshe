"""Capacity utilization forecasting and what-if peak scenario analytics."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.finops.analyzers.common import (
    DEFAULT_CRITICAL_THRESHOLD,
    DEFAULT_HORIZON_HOURS,
    DEFAULT_LOOKBACK_HOURS,
    DEFAULT_WARNING_THRESHOLD,
    MIN_FORECAST_SAMPLES,
    MIN_FORECAST_SPAN_HOURS,
    RESOURCE_FIELDS,
    RESOURCE_LABELS,
    SCENARIO_LABELS,
    _asset_applications,
    _finite_float,
    _load_snapshots,
    _naive_utc,
    _resolve_assets,
    _round,
)


def _validate_thresholds(warning_threshold: float, critical_threshold: float) -> tuple[float, float]:
    warning = _finite_float(warning_threshold)
    critical = _finite_float(critical_threshold)
    if warning is None or critical is None:
        raise ValueError("水位阈值必须为有限数值")
    if not 0 < warning < critical <= 100:
        raise ValueError("水位阈值须满足 0 < warning_threshold < critical_threshold <= 100")
    return warning, critical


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

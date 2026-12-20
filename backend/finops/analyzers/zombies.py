"""Sustained low-utilization (suspected zombie) asset identification."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.finops.analyzers.common import (
    _asset_applications,
    _finite_float,
    _load_snapshots,
    _naive_utc,
    _resolve_assets,
    _round,
)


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

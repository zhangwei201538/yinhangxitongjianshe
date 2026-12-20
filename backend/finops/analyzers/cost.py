"""Capacity-based monthly cost allocation estimates from caller-supplied rates."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.finops.analyzers.common import (
    CAPACITY_FIELDS,
    _asset_applications,
    _finite_float,
    _naive_utc,
    _resolve_assets,
    _round,
)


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

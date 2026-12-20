"""Read-only FinOps analytics over CMDB and historical metric snapshots.

All calculations are deterministic and local.  Missing observations stay
explicitly unknown instead of being replaced by synthetic or zero values.

Compatibility facade: implementations live in responsibility-focused modules
under :mod:`backend.finops.analyzers` while all historical imports remain valid.
"""

from __future__ import annotations

from backend.finops.analyzers.capacity import (
    _forecast_metric,
    _insufficient_metric,
    _metric_samples,
    _normalize_resources,
    _validate_thresholds,
    assess_peak_scenario,
    forecast_capacity,
)
from backend.finops.analyzers.common import (
    CAPACITY_FIELDS,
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
    _loads_list,
    _naive_utc,
    _resolve_assets,
    _round,
)
from backend.finops.analyzers.cost import (
    _capacity_value,
    _cost_from_caps,
    allocate_resource_costs,
)
from backend.finops.analyzers.zombies import identify_zombie_assets

__all__ = [
    "CAPACITY_FIELDS",
    "DEFAULT_CRITICAL_THRESHOLD",
    "DEFAULT_HORIZON_HOURS",
    "DEFAULT_LOOKBACK_HOURS",
    "DEFAULT_WARNING_THRESHOLD",
    "MIN_FORECAST_SAMPLES",
    "MIN_FORECAST_SPAN_HOURS",
    "RESOURCE_FIELDS",
    "RESOURCE_LABELS",
    "SCENARIO_LABELS",
    "_asset_applications",
    "_capacity_value",
    "_cost_from_caps",
    "_finite_float",
    "_forecast_metric",
    "_insufficient_metric",
    "_load_snapshots",
    "_loads_list",
    "_metric_samples",
    "_naive_utc",
    "_normalize_resources",
    "_resolve_assets",
    "_round",
    "_validate_thresholds",
    "allocate_resource_costs",
    "assess_peak_scenario",
    "forecast_capacity",
    "identify_zombie_assets",
]

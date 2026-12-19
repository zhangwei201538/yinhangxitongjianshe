"""Fast sanity checks for the offline performance harness (does not enforce runner-specific thresholds)."""
from __future__ import annotations

from tests.perf.load_baseline import (
    benchmark_batch_concurrency,
    benchmark_log_write_throughput,
    collect_baseline,
    compare_to_baseline,
    percentile,
)


def test_percentile_and_concurrency_harness_offline():
    assert percentile([1, 2, 3, 4, 5], 50) == 3
    assert percentile([1, 2, 3, 4, 5], 99) > 4.9

    import asyncio

    result = asyncio.run(benchmark_batch_concurrency(jobs=12, concurrency=3))
    assert result["jobs"] == 12 and result["concurrency"] == 3
    assert result["count"] == 12 and result["p95_ms"] >= 0 and result["throughput_jobs_per_s"] > 0


def test_log_writer_quick_throughput_and_template_comparison():
    logs = benchmark_log_write_throughput(iterations=30, batch_size=10)
    assert logs["rows"] == 30 and logs["rows_per_s"] > 0
    current = {
        "baselines": {
            "batch_concurrency": {"p95_ms": 11, "p99_ms": 15},
            "auth_latency": {"p95_ms": 22, "p99_ms": 30},
            "log_write_throughput": {"rows_per_s": 9000},
        }
    }
    baseline = {
        "baselines": {
            "batch_concurrency": {"p95_ms": 10, "p99_ms": 14},
            "auth_latency": {"p95_ms": 20, "p99_ms": 28},
            "log_write_throughput": {"rows_per_s": 10000},
        }
    }
    comparison = compare_to_baseline(current, baseline)
    assert comparison["passed"] is True and len(comparison["checks"]) == 5
    regressed = {"baselines": {**current["baselines"], "auth_latency": {"p95_ms": 50, "p99_ms": 60}}}
    assert compare_to_baseline(regressed, baseline)["passed"] is False


def test_full_quick_harness_reports_all_three_dimensions():
    import asyncio

    report = asyncio.run(collect_baseline(quick=True))
    assert report["schema_version"] == 1
    assert set(report["baselines"]) == {"batch_concurrency", "log_write_throughput", "auth_latency"}
    for metric in ("p50_ms", "p95_ms", "p99_ms"):
        assert metric in report["baselines"]["batch_concurrency"]
        assert metric in report["baselines"]["auth_latency"]
    assert report["baselines"]["auth_latency"]["all_authenticated"] is True

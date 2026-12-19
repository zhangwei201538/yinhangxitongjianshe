"""Offline pure-Python/asyncio performance baseline harness.

Coverage: bounded batch-task concurrency, log-write throughput and authenticated API latency.
The thresholds in BASELINE_TEMPLATE.md are environment-specific; compare on the same runner.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sqlite3
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Sequence


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (len(ordered) - 1) * max(0.0, min(100.0, p)) / 100.0
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    fraction = rank - low
    return float(ordered[low] + (ordered[high] - ordered[low]) * fraction)


def latency_stats(samples_ms: list[float]) -> dict[str, float]:
    return {
        "count": len(samples_ms),
        "min_ms": round(min(samples_ms), 3) if samples_ms else 0.0,
        "mean_ms": round(sum(samples_ms) / len(samples_ms), 3) if samples_ms else 0.0,
        "p50_ms": round(percentile(samples_ms, 50), 3),
        "p95_ms": round(percentile(samples_ms, 95), 3),
        "p99_ms": round(percentile(samples_ms, 99), 3),
        "max_ms": round(max(samples_ms), 3) if samples_ms else 0.0,
    }


async def _bounded_batch(
    jobs: int, concurrency: int, job_operation: Optional[Callable[[int], Awaitable[Any]]] = None
) -> list[float]:
    semaphore = asyncio.Semaphore(max(1, concurrency))
    samples: list[float] = []

    async def _job(index: int) -> None:
        async with semaphore:
            started = time.perf_counter()
            if job_operation is not None:
                await job_operation(index)
            else:
                # Deterministic local workload approximating a batch host fan-out step.
                for _ in range(20):
                    await asyncio.sleep(0)
            samples.append((time.perf_counter() - started) * 1000.0)

    await asyncio.gather(*(_job(i) for i in range(jobs)))
    return samples


async def benchmark_batch_concurrency(
    jobs: int = 32,
    concurrency: int = 8,
    job_operation: Optional[Callable[[int], Awaitable[Any]]] = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    samples = await _bounded_batch(jobs, concurrency, job_operation)
    elapsed = max(time.perf_counter() - started, 1e-9)
    stats = latency_stats(samples)
    stats.update(
        {
            "jobs": jobs,
            "concurrency": concurrency,
            "throughput_jobs_per_s": round(jobs / elapsed, 3),
        }
    )
    return stats


def benchmark_log_write_throughput(iterations: int = 500, batch_size: int = 100) -> dict[str, Any]:
    """Measure durable SQLite WAL log insert throughput in an isolated temp database."""
    with tempfile.TemporaryDirectory(prefix="aether-perf-logs-") as directory:
        path = Path(directory) / "logs.sqlite"
        connection = sqlite3.connect(str(path))
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute(
                "CREATE TABLE logs (id INTEGER PRIMARY KEY, host TEXT NOT NULL, "
                "severity TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL)"
            )
            started = time.perf_counter()
            written = 0
            while written < iterations:
                count = min(batch_size, iterations - written)
                now = datetime.now(UTC).isoformat()
                connection.executemany(
                    "INSERT INTO logs(host, severity, message, created_at) VALUES (?, ?, ?, ?)",
                    [
                        (f"node-{i % 8}", "INFO", f"perf log record {i} " + "x" * 64, now)
                        for i in range(written, written + count)
                    ],
                )
                connection.commit()
                written += count
            elapsed = max(time.perf_counter() - started, 1e-9)
            actual_rows = connection.execute("SELECT COUNT(*) FROM logs").fetchone()[0]
            assert actual_rows == iterations
        finally:
            connection.close()
    return {
        "rows": iterations,
        "batch_size": batch_size,
        "elapsed_ms": round(elapsed * 1000.0, 3),
        "rows_per_s": round(iterations / elapsed, 3),
    }


async def benchmark_auth_latency(
    requests: int = 20, concurrency: int = 4, *, username: str = "admin", password: str = "admin123"
) -> dict[str, Any]:
    """Measure concurrent latency of an authenticated protected endpoint against the ASGI app."""
    import httpx

    from backend.main import app

    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://perf.sandbox") as client:
            login = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
            if login.status_code != 200:
                raise RuntimeError(f"performance auth setup login failed: HTTP {login.status_code}")
            headers = {"Authorization": f"Bearer {login.json()['access_token']}", "X-Correlation-ID": "perf-baseline"}
            semaphore = asyncio.Semaphore(max(1, concurrency))
            samples: list[float] = []
            statuses: list[int] = []

            async def _one() -> None:
                async with semaphore:
                    started = time.perf_counter()
                    response = await client.get("/api/v1/system/capabilities", headers=headers)
                    samples.append((time.perf_counter() - started) * 1000.0)
                    statuses.append(response.status_code)

            await asyncio.gather(*(_one() for _ in range(requests)))
    if any(status != 200 for status in statuses):
        raise RuntimeError(f"performance auth benchmark saw non-200 statuses: {sorted(set(statuses))}")
    stats = latency_stats(samples)
    stats.update(
        {
            "requests": requests,
            "concurrency": concurrency,
            "endpoint": "GET /api/v1/system/capabilities",
            "all_authenticated": True,
        }
    )
    return stats


def compare_to_baseline(
    current: dict[str, Any], baseline: dict[str, Any], *, max_regression_percent: float = 20.0
) -> dict[str, Any]:
    """Compare P95/P99 numbers in two reports; return per-metric pass/fail for a CI job."""
    checks: list[dict[str, Any]] = []
    current_base = current.get("baselines", {})
    baseline_base = baseline.get("baselines", {})
    for group in ("batch_concurrency", "auth_latency"):
        for metric in ("p95_ms", "p99_ms"):
            cur = current_base.get(group, {}).get(metric)
            ref = baseline_base.get(group, {}).get(metric)
            if cur is None or ref is None:
                continue
            limit = float(ref) * (1.0 + max_regression_percent / 100.0)
            checks.append(
                {
                    "group": group,
                    "metric": metric,
                    "current": cur,
                    "baseline": ref,
                    "max_allowed": round(limit, 3),
                    "passed": float(cur) <= limit,
                }
            )
    if "log_write_throughput" in current_base and "log_write_throughput" in baseline_base:
        cur_rows = float(current_base["log_write_throughput"].get("rows_per_s", 0))
        ref_rows = float(baseline_base["log_write_throughput"].get("rows_per_s", 0))
        minimum = ref_rows * (1.0 - max_regression_percent / 100.0)
        checks.append(
            {
                "group": "log_write_throughput",
                "metric": "rows_per_s",
                "current": cur_rows,
                "baseline": ref_rows,
                "min_allowed": round(minimum, 3),
                "passed": cur_rows >= minimum,
            }
        )
    return {"passed": all(check["passed"] for check in checks) if checks else False, "checks": checks}


async def collect_baseline(
    quick: bool = False, *, username: str = "admin", password: str = "admin123"
) -> dict[str, Any]:
    batch = await benchmark_batch_concurrency(jobs=12 if quick else 64, concurrency=4 if quick else 16)
    logs = benchmark_log_write_throughput(iterations=80 if quick else 1000, batch_size=40)
    auth = await benchmark_auth_latency(
        requests=4 if quick else 40, concurrency=2 if quick else 8, username=username, password=password
    )
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "processor": platform.processor(),
        },
        "baselines": {
            "batch_concurrency": batch,
            "log_write_throughput": logs,
            "auth_latency": auth,
        },
        "thresholds_template": {
            "max_regression_percent": 20,
            "note": "Compare only on equivalent runner/DB; adopt measured P95/P99 as the baseline after review.",
        },
    }


def _prepare_cli_database() -> tuple[str, str]:
    """CLI-only isolation: never point a local load script at the production database."""
    directory = tempfile.mkdtemp(prefix="aether-perf-")
    db_path = Path(directory) / "perf.sqlite"
    os.environ["OPS_DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    os.environ["OPS_ENV"] = "test"
    os.environ["OPS_SECRET_KEY"] = "offline-perf-only-secret-0123456789abcdef"
    os.environ["OPS_DATA_KEY"] = "offline-perf-only-data-key-0123456789abcdef"
    os.environ["OPS_RUN_COLLECTOR"] = "false"
    os.environ["OPS_SEED_DEMO"] = "false"
    username, password = "admin", "Perf-Admin-Password-123!"
    # The app lifespan performs its normal secure bootstrap for this isolated temp DB.
    os.environ["OPS_ADMIN_USER"] = username
    os.environ["OPS_ADMIN_PASS"] = password
    return username, password


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AETHER-OPS offline performance baseline (pure asyncio)")
    parser.add_argument("--quick", action="store_true", help="small smoke-sized workload")
    parser.add_argument("--output", help="write JSON report to this path")
    parser.add_argument("--baseline", help="compare against a previous JSON report")
    args = parser.parse_args(argv)
    username, password = _prepare_cli_database()
    report = asyncio.run(collect_baseline(quick=args.quick, username=username, password=password))
    if args.baseline:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        report["comparison"] = compare_to_baseline(report, baseline)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report.get("comparison", {}).get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())

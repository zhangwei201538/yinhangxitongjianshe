"""Offline/static and live acceptance checks for AETHER-OPS Compose stacks.

Examples (run from the repository root)::

    python -m backend.scripts.verify_compose_stack --mode standalone --dry-run
    python -m backend.scripts.verify_compose_stack --mode ha --dry-run
    OPS_METRICS_TOKEN=... python -m backend.scripts.verify_compose_stack --mode standalone
    python -m backend.scripts.verify_compose_stack --mode ha --gateway https://ops.example.invalid

``--dry-run`` never opens a socket or starts Docker: it only parses the Compose YAML,
the Dockerfile healthcheck and the checked-in environment contract. Live mode checks, in
order: five subsystem ``/health`` + ``/health/ready`` probes, the AAM OIDC discovery
document, ``/metrics`` token enforcement on every subsystem, the scheduler's Redis leader
lease, and Celery broker/worker connectivity.

Exit codes: 0 = every required check passed (WARN is informational), 1 = at least one
FAIL, 2 = no FAIL but an UNCONFIGURED external prerequisite prevented complete
verification (or invalid CLI configuration). Secrets are never included in the report.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Sequence
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.scripts.compose_stack_common import (
    BASE_SUBSYSTEM_SERVICES,
    COMPOSE_RELATIVE,
    DOCKERFILE_RELATIVE,
    ROOT,
    SUBSYSTEM_ALIASES,
    SUBSYSTEM_BY_KEY,
    SUBSYSTEM_KEYS,
    CheckResult,
    CheckStatus,
    exit_code,
    format_report,
)
from backend.scripts.compose_stack_live import (
    OIDC_ENDPOINTS,
    LiveConfig,
    Target,
    _celery_results,
    _clip,
    _headers,
    _health_results,
    _json_object,
    _metrics_denied,
    _metrics_results,
    _normalize_url,
    _oidc_results,
    _redis_result,
    _scheduler_results,
    build_targets,
    verify_live,
)
from backend.scripts.compose_stack_static import (
    BASE_PROBES,
    BASE_ROLE_SHARED_KEYS,
    BASE_ROLES,
    BASE_SCHEDULER_REQUIRED_KEYS,
    BASE_WORKER_REQUIRED_KEYS,
    CROSS_MODE_PARITY_KEYS,
    HA_PROBES,
    HA_ROLE_SHARED_KEYS,
    HA_ROLES,
    HA_SCHEDULER_PARITY_KEYS,
    SUBSYSTEM_SHARED_KEYS,
    ComposeLoadError,
    _dockerfile_healthcheck,
    _duration_seconds,
    _env_problems,
    _health_problems,
    _issue_result,
    _logging_problems,
    _missing_keys,
    _probe_result,
    _required_secret,
    _sensitive_issue,
    _sensitive_key,
    _sensitive_problems,
    _service_environments,
    _test_text,
    _topology_problems,
    env_signature,
    load_compose,
    run_static,
)
from backend.scripts.compose_stack_transport import (
    MAX_BODY_CHARS,
    CommandResult,
    DockerCliTransport,
    HttpResult,
    HttpTransport,
    LiveTransport,
    ProbeError,
    ProbeUnavailable,
    RuntimeTransport,
)

# Keep the original import surface while implementations live in focused helpers.
_REEXPORTED_API = (
    BASE_SUBSYSTEM_SERVICES,
    COMPOSE_RELATIVE,
    DOCKERFILE_RELATIVE,
    ROOT,
    SUBSYSTEM_ALIASES,
    SUBSYSTEM_BY_KEY,
    SUBSYSTEM_KEYS,
    CheckResult,
    CheckStatus,
    exit_code,
    format_report,
    OIDC_ENDPOINTS,
    LiveConfig,
    Target,
    _celery_results,
    _clip,
    _headers,
    _health_results,
    _json_object,
    _metrics_denied,
    _metrics_results,
    _normalize_url,
    _oidc_results,
    _redis_result,
    _scheduler_results,
    build_targets,
    verify_live,
    BASE_PROBES,
    BASE_ROLE_SHARED_KEYS,
    BASE_ROLES,
    BASE_SCHEDULER_REQUIRED_KEYS,
    BASE_WORKER_REQUIRED_KEYS,
    CROSS_MODE_PARITY_KEYS,
    HA_PROBES,
    HA_ROLE_SHARED_KEYS,
    HA_ROLES,
    HA_SCHEDULER_PARITY_KEYS,
    SUBSYSTEM_SHARED_KEYS,
    ComposeLoadError,
    _dockerfile_healthcheck,
    _duration_seconds,
    _env_problems,
    _health_problems,
    _issue_result,
    _logging_problems,
    _missing_keys,
    _probe_result,
    _required_secret,
    _sensitive_issue,
    _sensitive_key,
    _sensitive_problems,
    _service_environments,
    _test_text,
    _topology_problems,
    env_signature,
    load_compose,
    run_static,
    MAX_BODY_CHARS,
    CommandResult,
    DockerCliTransport,
    HttpResult,
    HttpTransport,
    LiveTransport,
    ProbeError,
    ProbeUnavailable,
    RuntimeTransport,
    shutil,
    subprocess,
    urllib,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_compose_stack",
        description="AETHER-OPS Compose/HA 离线静态检查与实时验收（退出码 0=通过 1=FAIL 2=UNCONFIGURED/配置错误）",
    )
    parser.add_argument("--mode", choices=("standalone", "ha"), default="standalone", help="目标编排拓扑")
    parser.add_argument("--dry-run", action="store_true", help="仅离线 YAML/Dockerfile 静态检查；不联网、不调用 docker")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根目录（默认自动定位）")
    parser.add_argument(
        "--gateway", default=None, help="子系统 HTTP 网关 origin；standalone 默认 http://127.0.0.1（按 Host 路由）"
    )
    parser.add_argument(
        "--target",
        action="append",
        default=[],
        metavar="KEY=URL",
        help="覆盖单个子系统入口，如 aam=https://aam.example.invalid",
    )
    parser.add_argument("--timeout", type=float, default=10.0, help="单次探测/命令超时秒数（默认 10）")
    parser.add_argument(
        "--metrics-token", default=None, help="指标令牌（默认读取 OPS_METRICS_TOKEN；报告绝不输出该值）"
    )
    parser.add_argument(
        "--aam-issuer", default=None, help="期望 OIDC issuer（默认读取 OPS_AAM_ISSUER 或 AAM 入口公开 origin）"
    )
    parser.add_argument(
        "--leader-name", default=None, help="Scheduler 租约名（默认 OPS_SCHEDULER_LEADER_NAME 或 leader）"
    )
    parser.add_argument(
        "--celery-worker", action="append", default=[], help="待执行 inspect ping 的 Compose worker 服务名（可重复）"
    )
    parser.add_argument(
        "--env-file", type=Path, default=None, help="docker compose exec 使用的 env 文件（默认 .env / .env.ha）"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.dry_run:
        results = run_static(args.mode, root)
        print(format_report(results, mode=args.mode, dry_run=True))
        return exit_code(results)
    if args.timeout <= 0:
        print("[FAIL] 配置: --timeout 必须大于 0")
        return 2
    try:
        targets = build_targets(args.mode, args.gateway, args.target)
        token = args.metrics_token if args.metrics_token is not None else os.getenv("OPS_METRICS_TOKEN", "")
        issuer_raw = args.aam_issuer if args.aam_issuer is not None else os.getenv("OPS_AAM_ISSUER", "")
        expected_issuer = issuer_raw.strip() or None
        if expected_issuer is None and "aam" in targets:
            expected_issuer = targets["aam"].public_origin
        leader_name = args.leader_name or os.getenv("OPS_SCHEDULER_LEADER_NAME", "leader").strip() or "leader"
        if not re.fullmatch(r"[A-Za-z0-9_.:-]+", leader_name):
            raise ValueError(f"Scheduler 租约名含非法字符: {leader_name!r}")
        workers = tuple(args.celery_worker) if args.celery_worker else ()
        if any(not re.fullmatch(r"[A-Za-z0-9_-]+", worker) for worker in workers):
            raise ValueError("--celery-worker 必须是 Compose 服务名")
        config = LiveConfig(
            mode=args.mode,
            targets=targets,
            metrics_token=(token or "").strip(),
            expected_issuer=expected_issuer,
            leader_name=leader_name,
            timeout=args.timeout,
            celery_workers=workers,
        )
        transport: LiveTransport = RuntimeTransport(
            root=root, mode=args.mode, env_file=args.env_file, timeout=args.timeout
        )
        results = verify_live(config, transport, clock=time.time)
    except ValueError as exc:
        print(f"[FAIL] 配置: {exc}")
        return 2
    print(format_report(results, mode=args.mode, dry_run=False))
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())

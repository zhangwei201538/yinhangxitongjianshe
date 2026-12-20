"""Offline/static and live acceptance checks for AETHER-OPS Compose stacks (D-47).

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
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_RELATIVE = {
    "standalone": Path("docker-compose.yml"),
    "ha": Path("deploy/prod/docker-compose.ha.yml"),
}
DOCKERFILE_RELATIVE = Path("deploy/Dockerfile")
MAX_BODY_CHARS = 262_144
_WHOLE_INTERPOLATION = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?+])(.*))?\}$", re.DOTALL)
_DURATION = re.compile(r"^(\d+)(ms|s|m|h)$")
_ONESHOT_SERVICES = frozenset({"aam-clients-sync"})


class CheckStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    WARN = "WARN"
    UNCONFIGURED = "UNCONFIGURED"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str = ""


def exit_code(results: Sequence[CheckResult]) -> int:
    """FAIL dominates; an incomplete (UNCONFIGURED) run is distinct from failure."""
    statuses = {result.status for result in results}
    if CheckStatus.FAIL in statuses:
        return 1
    if CheckStatus.UNCONFIGURED in statuses:
        return 2
    return 0


def format_report(results: Sequence[CheckResult], *, mode: str, dry_run: bool) -> str:
    phase = "dry-run（离线，不访问网络/Docker）" if dry_run else "live"
    lines = [f"AETHER-OPS Compose 验收 mode={mode} phase={phase}"]
    for result in results:
        suffix = f": {result.detail}" if result.detail else ""
        lines.append(f"[{result.status.value}] {result.name}{suffix}")
    counts = Counter(result.status.value for result in results)
    lines.append(
        "汇总: "
        f"PASS={counts.get('PASS', 0)} FAIL={counts.get('FAIL', 0)} "
        f"WARN={counts.get('WARN', 0)} UNCONFIGURED={counts.get('UNCONFIGURED', 0)} "
        f"exit={exit_code(results)}"
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Static contracts
# ---------------------------------------------------------------------------
# The runtime knobs below must be reachable by all base app roles. The lists are
# explicit on purpose: deriving them from the currently parsed files would hide a
# removed key or a missing HA passthrough.
BASE_ROLE_SHARED_KEYS: tuple[str, ...] = (
    "CELERY_BROKER_URL",
    "CELERY_RESULT_BACKEND",
    "OPS_ALLOW_INSECURE_WEBHOOK_DEV",
    "OPS_ALLOW_LOCAL_EXEC",
    "OPS_COMPLIANCE_ARCHIVE_DIR",
    "OPS_DATABASE_URL",
    "OPS_DATA_KEY",
    "OPS_DATA_KEY_PREVIOUS",
    "OPS_DATA_KEYS",
    "OPS_DB_MAX_OVERFLOW",
    "OPS_DB_POOL_RECYCLE",
    "OPS_DB_POOL_SIZE",
    "OPS_DB_POOL_TIMEOUT",
    "OPS_DB_STATEMENT_TIMEOUT_MS",
    "OPS_DOWNLOAD_TICKET_SECONDS",
    "OPS_ENV",
    "OPS_K8S_DISCOVERY_CA_FILE",
    "OPS_K8S_DISCOVERY_TOKEN",
    "OPS_K8S_DISCOVERY_URL",
    "OPS_MAX_BUNDLE_BYTES",
    "OPS_PASSWORD_HASH_ITERATIONS",
    "OPS_PASSWORD_HASH_LEGACY_ITERATIONS",
    "OPS_PIPELINE_LEASE_TTL_SECONDS",
    "OPS_PIPELINE_LIVE_ENABLED",
    "OPS_PIPELINE_MAX_CONCURRENT_RUNS",
    "OPS_PIPELINE_MAX_QUEUED_RUNS",
    "OPS_PROMETHEUS_DISCOVERY_TOKEN",
    "OPS_PROMETHEUS_DISCOVERY_URL",
    "OPS_REDIS_URL",
    "OPS_REGISTRY_ALLOWED_HOSTS",
    "OPS_REGISTRY_CA_FILE",
    "OPS_REGISTRY_DEV_PASSWORD",
    "OPS_REGISTRY_DEV_USER",
    "OPS_REGISTRY_MODE",
    "OPS_REGISTRY_PREPROD_PASSWORD",
    "OPS_REGISTRY_PREPROD_USER",
    "OPS_REGISTRY_PROD_PASSWORD",
    "OPS_REGISTRY_PROD_USER",
    "OPS_SECRET_KEY",
    "OPS_SEED_DEMO",
    "OPS_SFTP_MAX_BYTES",
    "OPS_SMTP_ALLOWED_HOSTS",
    "OPS_SMTP_ALLOWED_PORTS",
    "OPS_SSH_RECORDING_DIR",
    "OPS_UPLOAD_DIR",
    "OPS_USE_CELERY",
    "OPS_WEBHOOK_ALLOWED_HOSTS",
    "OPS_WEBHOOK_MAX_RESPONSE_BYTES",
    "OPS_WEBHOOK_TIMEOUT_SECONDS",
)
HA_ROLE_SHARED_KEYS: tuple[str, ...] = (
    "CELERY_BROKER_URL",
    "CELERY_RESULT_BACKEND",
    "OPS_AAM_DUAL_CONTROL_VERIFY_URL",
    "OPS_AAM_ENABLED",
    "OPS_AAM_REQUIRED",
    "OPS_ALLOW_INSECURE_WEBHOOK_DEV",
    "OPS_ALLOW_LOCAL_EXEC",
    "OPS_COLLECT_INTERVAL",
    "OPS_COMPLIANCE_ARCHIVE_DIR",
    "OPS_CORS_ORIGINS",
    "OPS_DATABASE_URL",
    "OPS_DATA_KEY",
    "OPS_DATA_KEY_PREVIOUS",
    "OPS_DATA_KEYS",
    "OPS_DB_MAX_OVERFLOW",
    "OPS_DB_POOL_RECYCLE",
    "OPS_DB_POOL_SIZE",
    "OPS_DB_POOL_TIMEOUT",
    "OPS_DB_STATEMENT_TIMEOUT_MS",
    "OPS_DOWNLOAD_TICKET_SECONDS",
    "OPS_DUAL_CONTROL_REQUIRED",
    "OPS_ENV",
    "OPS_FORWARDED_ALLOW_IPS",
    "OPS_K8S_DISCOVERY_CA_FILE",
    "OPS_K8S_DISCOVERY_TOKEN",
    "OPS_K8S_DISCOVERY_URL",
    "OPS_LDAP_ENABLED",
    "OPS_MAX_BUNDLE_BYTES",
    "OPS_METRICS_TOKEN",
    "OPS_PASSWORD_HASH_ITERATIONS",
    "OPS_PASSWORD_HASH_LEGACY_ITERATIONS",
    "OPS_PIPELINE_LEASE_TTL_SECONDS",
    "OPS_PIPELINE_LIVE_ENABLED",
    "OPS_PIPELINE_MAX_CONCURRENT_RUNS",
    "OPS_PIPELINE_MAX_QUEUED_RUNS",
    "OPS_PROMETHEUS_DISCOVERY_TOKEN",
    "OPS_PROMETHEUS_DISCOVERY_URL",
    "OPS_REDIS_URL",
    "OPS_REGISTRY_ALLOWED_HOSTS",
    "OPS_REGISTRY_CA_FILE",
    "OPS_REGISTRY_MODE",
    "OPS_REMOTE_METRICS_CONCURRENCY",
    "OPS_REMOTE_METRICS_ENABLED",
    "OPS_REMOTE_METRICS_TIMEOUT",
    "OPS_REQUIRE_CHANGE_TICKET",
    "OPS_SECRET_KEY",
    "OPS_SEED_DEMO",
    "OPS_SFTP_MAX_BYTES",
    "OPS_SSH_RECORDING_DIR",
    "OPS_SYSLOG_ENABLED",
    "OPS_UPLOAD_DIR",
    "OPS_USE_CELERY",
)
# Shared application settings that both topologies must expose equivalently.
CROSS_MODE_PARITY_KEYS: tuple[str, ...] = (
    "OPS_AAM_ENABLED",
    "OPS_AAM_REQUIRED",
    "OPS_ADMIN_PASS",
    "OPS_ADMIN_USER",
    "OPS_ALLOW_INSECURE_WEBHOOK_DEV",
    "OPS_ALLOW_LOCAL_EXEC",
    "OPS_COMPLIANCE_ARCHIVE_DIR",
    "OPS_CORS_ORIGINS",
    "OPS_DATA_KEY",
    "OPS_DATA_KEY_PREVIOUS",
    "OPS_DATA_KEYS",
    "OPS_DB_MAX_OVERFLOW",
    "OPS_DB_POOL_RECYCLE",
    "OPS_DB_POOL_SIZE",
    "OPS_DB_POOL_TIMEOUT",
    "OPS_DB_STATEMENT_TIMEOUT_MS",
    "OPS_DOWNLOAD_TICKET_SECONDS",
    "OPS_ENV",
    "OPS_FORWARDED_ALLOW_IPS",
    "OPS_K8S_DISCOVERY_CA_FILE",
    "OPS_K8S_DISCOVERY_TOKEN",
    "OPS_K8S_DISCOVERY_URL",
    "OPS_MAX_BUNDLE_BYTES",
    "OPS_METRICS_TOKEN",
    "OPS_PASSWORD_HASH_ITERATIONS",
    "OPS_PASSWORD_HASH_LEGACY_ITERATIONS",
    "OPS_PIPELINE_LEASE_TTL_SECONDS",
    "OPS_PIPELINE_LIVE_ENABLED",
    "OPS_PIPELINE_MAX_CONCURRENT_RUNS",
    "OPS_PIPELINE_MAX_QUEUED_RUNS",
    "OPS_PROMETHEUS_DISCOVERY_TOKEN",
    "OPS_PROMETHEUS_DISCOVERY_URL",
    "OPS_REGISTRY_ALLOWED_HOSTS",
    "OPS_REGISTRY_CA_FILE",
    "OPS_REGISTRY_MODE",
    "OPS_REQUIRE_CHANGE_TICKET",
    "OPS_RUN_COLLECTOR",
    "OPS_SECRET_KEY",
    "OPS_SEED_DEMO",
    "OPS_SFTP_MAX_BYTES",
    "OPS_SSH_RECORDING_DIR",
    "OPS_UPLOAD_DIR",
    "OPS_USE_CELERY",
    "OPS_WS_REVALIDATE_SECONDS",
)
SUBSYSTEM_SHARED_KEYS: tuple[str, ...] = (
    "OPS_AAM_ISSUER",
    "OPS_ADMIN_PASS",
    "OPS_ADMIN_USER",
    "OPS_ALLOW_LOCAL_EXEC",
    "OPS_COMPLIANCE_ARCHIVE_DIR",
    "OPS_CORS_ORIGINS",
    "OPS_CSP_STRICT_STYLE",
    "OPS_DATABASE_URL",
    "OPS_DATA_KEY",
    "OPS_DATA_KEY_PREVIOUS",
    "OPS_DATA_KEYS",
    "OPS_DOWNLOAD_TICKET_SECONDS",
    "OPS_ENV",
    "OPS_FORWARDED_ALLOW_IPS",
    "OPS_K8S_DISCOVERY_CA_FILE",
    "OPS_K8S_DISCOVERY_TOKEN",
    "OPS_K8S_DISCOVERY_URL",
    "OPS_MAX_BUNDLE_BYTES",
    "OPS_METRICS_TOKEN",
    "OPS_PASSWORD_HASH_ITERATIONS",
    "OPS_PASSWORD_HASH_LEGACY_ITERATIONS",
    "OPS_PROMETHEUS_DISCOVERY_TOKEN",
    "OPS_PROMETHEUS_DISCOVERY_URL",
    "OPS_REDIS_URL",
    "OPS_REQUIRE_CHANGE_TICKET",
    "OPS_RUN_COLLECTOR",
    "OPS_SECRET_KEY",
    "OPS_SEED_DEMO",
    "OPS_SFTP_MAX_BYTES",
    "OPS_SIEM_EXPORT_BATCH_SIZE",
    "OPS_SIEM_WEBHOOK_TOKEN",
    "OPS_SIEM_WEBHOOK_URL",
    "OPS_SSH_RECORDING_DIR",
    "OPS_SUPPLY_CHAIN_GATE_ENABLED",
    "OPS_SUPPLY_CHAIN_GATE_REQUIRED",
)
BASE_ROLES = ("aether-api", "celery-worker", "scheduler")
HA_ROLES = ("aether-api-1", "celery-worker-1", "scheduler-1")
BASE_SCHEDULER_REQUIRED_KEYS: tuple[str, ...] = (
    "OPS_SCHEDULER_LEADER_NAME",
    "OPS_SCHEDULER_LEADER_TTL_SECONDS",
    "OPS_SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS",
    "OPS_COLLECT_INTERVAL",
    "OPS_MAX_METRIC_POINTS",
    "OPS_MAX_LOG_ENTRIES",
    "OPS_AUDIT_RETENTION_DAYS",
    "OPS_ALERT_RETENTION_DAYS",
    "OPS_BATCH_RETENTION_DAYS",
    "OPS_RETENTION_EVERY_TICKS",
    "OPS_BATCH_JOB_TIMEOUT_SECONDS",
    "OPS_REMOTE_METRICS_ENABLED",
    "OPS_REMOTE_METRICS_TIMEOUT",
    "OPS_REMOTE_METRICS_CONCURRENCY",
    "OPS_SYSLOG_ENABLED",
    "OPS_SYSLOG_BIND",
    "OPS_SYSLOG_PORT",
    "OPS_SYSLOG_ALLOWED_CIDRS",
    "OPS_SYSLOG_RATE_LIMIT_PER_SOURCE",
    "OPS_SYSLOG_MAX_TCP_CONNECTIONS",
)
BASE_WORKER_REQUIRED_KEYS: tuple[str, ...] = (
    "OPS_BATCH_MAX_CONCURRENT_JOBS",
    "OPS_BATCH_MAX_CONCURRENT_HOSTS",
    "OPS_BATCH_MAX_QUEUED_JOBS",
)
HA_SCHEDULER_PARITY_KEYS: tuple[str, ...] = (
    "OPS_SCHEDULER_LEADER_NAME",
    "OPS_SCHEDULER_LEADER_TTL_SECONDS",
    "OPS_SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS",
    "OPS_MAX_METRIC_POINTS",
    "OPS_MAX_LOG_ENTRIES",
    "OPS_AUDIT_RETENTION_DAYS",
    "OPS_ALERT_RETENTION_DAYS",
    "OPS_BATCH_RETENTION_DAYS",
    "OPS_RETENTION_EVERY_TICKS",
    "OPS_BATCH_JOB_TIMEOUT_SECONDS",
)
_SUBSYSTEM_ORDER = (
    ("aam", "aam-portal", "bank-aam-portal", "aam.localhost", 0),
    ("dev", "dev-release-hub", "bank-dev-release-hub", "dev.localhost", 1),
    ("audit", "release-audit", "bank-release-audit", "audit.localhost", 2),
    ("infra", "infra-ops", "bank-infra-ops", "infra.localhost", 3),
    ("obs", "obs-collab", "bank-observability-collab", "obs.localhost", 4),
)
BASE_SUBSYSTEM_SERVICES = tuple(item[1] for item in _SUBSYSTEM_ORDER)
SUBSYSTEM_KEYS = tuple(item[0] for item in _SUBSYSTEM_ORDER)
SUBSYSTEM_BY_KEY = {item[0]: item for item in _SUBSYSTEM_ORDER}
SUBSYSTEM_ALIASES: dict[str, str] = {
    **{item[0]: item[0] for item in _SUBSYSTEM_ORDER},
    **{item[1]: item[0] for item in _SUBSYSTEM_ORDER},
    **{item[2]: item[0] for item in _SUBSYSTEM_ORDER},
    **{item[3]: item[0] for item in _SUBSYSTEM_ORDER},
}

BASE_PROBES: dict[str, tuple[str, ...]] = {
    "db": ("pg_isready",),
    "redis": ("redis-cli", "ping", "pong"),
    "aether-api": ("/health/ready",),
    "celery-worker": ("celery", "inspect", "ping"),
    "scheduler": ("schedule_healthcheck.py",),
    **{name: ("curl", "/health") for name in BASE_SUBSYSTEM_SERVICES},
}
HA_PROBES: dict[str, tuple[str, ...]] = {
    "pg-primary": ("pg_isready",),
    "pg-replica": ("pg_isready", "pg_is_in_recovery"),
    "redis-master": ("redis-cli", "ping", "pong"),
    "redis-replica": ("redis-cli", "ping", "pong"),
    "redis-sentinel-1": ("redis-cli", "ping", "pong"),
    "redis-sentinel-2": ("redis-cli", "ping", "pong"),
    "redis-sentinel-3": ("redis-cli", "ping", "pong"),
    "redis-router": ("nc", "6379"),
    "aether-api-1": ("/health/ready",),
    "aether-api-2": ("/health/ready",),
    "celery-worker-1": ("celery", "inspect", "ping"),
    "celery-worker-2": ("celery", "inspect", "ping"),
    "scheduler-1": ("schedule_healthcheck.py",),
    "scheduler-2": ("schedule_healthcheck.py",),
}


class ComposeLoadError(Exception):
    pass


def load_compose(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ComposeLoadError(f"{path.name}: {type(exc).__name__}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
        raise ComposeLoadError(f"{path}: 缺少 services 映射")
    return data


def env_signature(value: Any) -> tuple[str, ...]:
    """Canonical effective default/required marker.

    Compose error messages after ``:?`` and the difference between a literal default
    and ``${VAR:-same}`` are intentionally normalised to their observable default.
    """
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif value is None:
        text = ""
    elif isinstance(value, str):
        text = value.strip()
    else:
        text = str(value)
    match = _WHOLE_INTERPOLATION.match(text)
    if not match:
        return ("value", text)
    name, operator, argument = match.groups()
    operator = operator or ""
    if operator in (":?", "?"):
        return ("required", name)
    if operator in (":+", "+"):
        return ("alternate", name, argument or "")
    if not operator:
        return ("inherit", name)
    return ("value", argument or "")


def _env_problems(roles: Mapping[str, Mapping[str, Any]], keys: Sequence[str]) -> list[str]:
    problems: list[str] = []
    for key in keys:
        signatures: dict[str, tuple[str, ...]] = {}
        for role, environment in roles.items():
            if key not in environment:
                problems.append(f"{role} 缺少 {key}")
            else:
                signatures[role] = env_signature(environment[key])
        if len(signatures) == len(roles) and len(set(signatures.values())) > 1:
            values = ", ".join(f"{role}={value}" for role, value in signatures.items())
            problems.append(f"{key} 不一致 ({values})")
    return problems


def _missing_keys(roles: Mapping[str, Mapping[str, Any]], keys: Sequence[str]) -> list[str]:
    return [f"{role} 缺少 {key}" for role, environment in roles.items() for key in keys if key not in environment]


def _service_environments(services: Mapping[str, Any], names: Sequence[str]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for name in names:
        service = services.get(name)
        environment = service.get("environment") if isinstance(service, Mapping) else None
        if not isinstance(environment, Mapping):
            result[name] = {}
            continue
        result[name] = environment
    return result


def _issue_result(name: str, problems: Sequence[str], success: str) -> CheckResult:
    if problems:
        return CheckResult(name, CheckStatus.FAIL, "; ".join(problems[:12]))
    return CheckResult(name, CheckStatus.PASS, success)


def _required_secret(value: Any, variable: str) -> bool:
    return isinstance(value, str) and bool(re.search(rf"\$\{{{variable}:\?[^}}]*\}}", value))


def _topology_problems(mode: str, services: Mapping[str, Any], envs: Mapping[str, Mapping[str, Any]]) -> list[str]:
    problems: list[str] = []
    roles = BASE_ROLES if mode == "standalone" else HA_ROLES
    redis_host = "@redis:6379/" if mode == "standalone" else "@redis-router:6379/"
    checked = list(roles) + (list(BASE_SUBSYSTEM_SERVICES) if mode == "standalone" else [])
    for role in checked:
        env = envs.get(role, {})
        for key, db in (("OPS_REDIS_URL", "2"), ("CELERY_BROKER_URL", "0"), ("CELERY_RESULT_BACKEND", "1")):
            if role not in roles and key != "OPS_REDIS_URL":
                continue
            value = env.get(key)
            if not isinstance(value, str) or redis_host not in value or not value.rstrip("/").endswith(f"/{db}"):
                problems.append(f"{role}.{key} 未指向 {redis_host}{db}")
            elif not _required_secret(value, "REDIS_PASSWORD"):
                problems.append(f"{role}.{key} 的 REDIS_PASSWORD 未使用必填插值")
        if role in roles:
            db_url = env.get("OPS_DATABASE_URL")
            expected_db = "@db:5432/" if mode == "standalone" else ":5432/"
            if (
                not isinstance(db_url, str)
                or expected_db not in db_url
                or not db_url.startswith("postgresql+psycopg://")
            ):
                problems.append(f"{role}.OPS_DATABASE_URL 拓扑不正确")
            elif not _required_secret(db_url, "POSTGRES_PASSWORD"):
                problems.append(f"{role}.OPS_DATABASE_URL 的 POSTGRES_PASSWORD 未使用必填插值")
            if env_signature(env.get("OPS_USE_CELERY")) != ("value", "true"):
                problems.append(f"{role}.OPS_USE_CELERY 必须为 true")
    return problems


def _sensitive_key(key: str) -> bool:
    upper = key.upper()
    return upper.endswith(
        ("PASSWORD", "PASS", "PASSWD", "SECRET", "SECRET_KEY", "TOKEN", "DATA_KEY", "DATA_KEYS")
    ) or upper.startswith("OPS_DATA_KEY")


def _sensitive_issue(key: str, value: Any) -> str | None:
    if not _sensitive_key(key):
        return None
    if not isinstance(value, str):
        return f"{key} 必须使用环境变量插值"
    match = _WHOLE_INTERPOLATION.match(value.strip())
    if not match:
        return f"{key} 含硬编码敏感值"
    _name, operator, argument = match.groups()
    operator = operator or ""
    if operator in (":?", "?"):
        return None
    if operator in (":-", "-") and argument == "":
        return None
    return f"{key} 含非空敏感默认值或缺少必填标记"


def _sensitive_problems(services: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    for service_name, service in services.items():
        env = service.get("environment") if isinstance(service, Mapping) else None
        if not isinstance(env, Mapping):
            continue
        for key, value in env.items():
            issue = _sensitive_issue(str(key), value)
            if issue:
                problems.append(f"{service_name}.{issue}")
    return problems


def _duration_seconds(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    if isinstance(value, str):
        match = _DURATION.match(value.strip())
        if not match:
            return None
        amount, unit = match.groups()
        multiplier = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}[unit]
        result = int(amount) * multiplier
        return result if result > 0 else None
    return None


def _test_text(healthcheck: Mapping[str, Any]) -> str:
    test = healthcheck.get("test")
    if isinstance(test, str):
        return test
    if isinstance(test, Sequence) and not isinstance(test, (str, bytes)):
        return " ".join(str(part) for part in test)
    return ""


def _dockerfile_healthcheck(text: str) -> str:
    collected: list[str] = []
    active = False
    for raw in text.splitlines():
        line = raw.strip()
        if not active:
            if line.startswith("#"):
                continue
            if line.upper().startswith("HEALTHCHECK "):
                active = True
                collected.append(line)
            else:
                continue
        else:
            collected.append(line)
        if not line.endswith("\\"):
            break
    return " ".join(part.rstrip("\\").strip() for part in collected)


def _health_problems(services: Mapping[str, Any], dockerfile_health: str) -> list[str]:
    problems: list[str] = []
    for name, service in services.items():
        if not isinstance(service, Mapping):
            problems.append(f"{name} 不是服务映射")
            continue
        healthcheck = service.get("healthcheck")
        if healthcheck is None:
            continue
        if not isinstance(healthcheck, Mapping):
            problems.append(f"{name}.healthcheck 不是映射")
            continue
        if healthcheck.get("disable") is True:
            if name not in _ONESHOT_SERVICES:
                problems.append(f"{name} 禁用健康探针")
            continue
        test = _test_text(healthcheck).strip()
        if not test or test.upper() == "NONE":
            problems.append(f"{name} 健康探针 test 为空")
        interval = _duration_seconds(healthcheck.get("interval"))
        timeout = _duration_seconds(healthcheck.get("timeout"))
        if interval is None:
            problems.append(f"{name} interval 无效")
        if timeout is None:
            problems.append(f"{name} timeout 无效")
        if interval is not None and timeout is not None and timeout > interval:
            problems.append(f"{name} timeout 大于 interval")
        retries = healthcheck.get("retries")
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 1:
            problems.append(f"{name} retries 无效")
        if "start_period" in healthcheck and _duration_seconds(healthcheck["start_period"]) is None:
            problems.append(f"{name} start_period 无效")
    return problems


def _probe_result(
    mode: str, services: Mapping[str, Any], dockerfile_text: str, dockerfile_health: str
) -> list[CheckResult]:
    problems = _health_problems(services, dockerfile_health)
    expected = BASE_PROBES if mode == "standalone" else HA_PROBES
    effective_probe: set[str] = set()
    for name in services:
        service = services.get(name)
        healthcheck = service.get("healthcheck") if isinstance(service, Mapping) else None
        probe = _test_text(healthcheck) if isinstance(healthcheck, Mapping) else ""
        enabled = isinstance(healthcheck, Mapping) and healthcheck.get("disable") is not True
        from_dockerfile = False
        if name == "aether-api" and mode == "standalone" and not probe and dockerfile_health:
            probe = dockerfile_health
            from_dockerfile = True
        if (enabled or from_dockerfile) and probe:
            effective_probe.add(name)
    for name, keywords in expected.items():
        service = services.get(name)
        if not isinstance(service, Mapping):
            problems.append(f"缺少必需服务 {name}")
            continue
        healthcheck = service.get("healthcheck")
        probe = (
            _test_text(healthcheck).lower()
            if isinstance(healthcheck, Mapping) and healthcheck.get("disable") is not True
            else ""
        )
        if name == "aether-api" and mode == "standalone" and not probe:
            if not dockerfile_health or "/health/ready" not in dockerfile_health.lower():
                problems.append("aether-api 既无 Compose healthcheck，Dockerfile HEALTHCHECK 也不含 /health/ready")
                continue
            probe = dockerfile_health.lower()
        if not probe:
            problems.append(f"{name} 缺少健康探针")
            continue
        missing = [word for word in keywords if word.lower() not in probe]
        if missing:
            problems.append(f"{name} 探针缺少 {'/'.join(missing)}")
    for name, service in services.items():
        if not isinstance(service, Mapping):
            continue
        depends = service.get("depends_on")
        if not isinstance(depends, Mapping):
            continue
        for dependency, condition in depends.items():
            if (
                isinstance(condition, Mapping)
                and condition.get("condition") == "service_healthy"
                and dependency not in effective_probe
            ):
                problems.append(f"{name} 依赖 {dependency} service_healthy 但后者没有有效探针")
    results: list[CheckResult] = []
    if problems:
        results.append(CheckResult(f"health.probes.{mode}", CheckStatus.FAIL, "; ".join(problems[:16])))
    else:
        results.append(
            CheckResult(
                f"health.probes.{mode}",
                CheckStatus.PASS,
                f"{len(expected)} 个关键服务探针有效，depends_on 健康条件有据",
            )
        )
    missing_optional = sorted(
        name
        for name, service in services.items()
        if isinstance(service, Mapping)
        and name not in _ONESHOT_SERVICES
        and name not in expected
        and not (
            isinstance(service.get("healthcheck"), Mapping)
            and _test_text(service["healthcheck"]).strip()
            and service["healthcheck"].get("disable") is not True
        )
    )
    if missing_optional:
        results.append(
            CheckResult(
                f"health.optional-coverage.{mode}",
                CheckStatus.WARN,
                f"非关键辅助服务未声明探针: {', '.join(missing_optional)}（依赖镜像自身探针/不参与 service_healthy）",
            )
        )
    return results


def _logging_problems(services: Mapping[str, Any]) -> tuple[list[str], int]:
    problems: list[str] = []
    checked = 0
    for name, service in services.items():
        if name in _ONESHOT_SERVICES or not isinstance(service, Mapping):
            continue
        checked += 1
        logging = service.get("logging")
        if not isinstance(logging, Mapping):
            problems.append(f"{name} 缺少日志轮转 logging")
            continue
        if logging.get("driver") != "json-file":
            problems.append(f"{name} logging.driver 不是 json-file")
        options = logging.get("options")
        if not isinstance(options, Mapping):
            problems.append(f"{name} 缺少 logging.options")
            continue
        max_size = str(options.get("max-size", "")).strip().lower()
        size_match = re.match(r"^(\d+)([kmg]?)$", max_size)
        if not size_match or int(size_match.group(1)) <= 0:
            problems.append(f"{name} max-size 无效或未设置")
        try:
            max_file = int(str(options.get("max-file", "")).strip())
        except ValueError:
            max_file = 0
        if max_file < 2:
            problems.append(f"{name} max-file 必须 >= 2")
    return problems, checked


def run_static(mode: str, root: Path = ROOT) -> list[CheckResult]:
    """Pure offline YAML/Dockerfile/contract validation; never performs I/O beyond files."""
    if mode not in COMPOSE_RELATIVE:
        return [CheckResult("compose.mode", CheckStatus.FAIL, f"未知模式 {mode}")]
    root = Path(root)
    base_path, ha_path = root / COMPOSE_RELATIVE["standalone"], root / COMPOSE_RELATIVE["ha"]
    try:
        base = load_compose(base_path)
    except ComposeLoadError as exc:
        return [CheckResult("compose.load.standalone", CheckStatus.FAIL, str(exc))]
    try:
        ha = load_compose(ha_path)
    except ComposeLoadError as exc:
        return [CheckResult("compose.load.ha", CheckStatus.FAIL, str(exc))]
    try:
        dockerfile_text = (root / DOCKERFILE_RELATIVE).read_text(encoding="utf-8")
    except OSError as exc:
        return [CheckResult("compose.load.dockerfile", CheckStatus.FAIL, f"{type(exc).__name__}: {exc}")]
    dockerfile_health = _dockerfile_healthcheck(dockerfile_text)
    services = base["services"] if mode == "standalone" else ha["services"]
    results: list[CheckResult] = []

    base_envs = _service_environments(base["services"], BASE_ROLES)
    ha_envs = _service_environments(ha["services"], HA_ROLES)
    subsys_envs = _service_environments(base["services"], BASE_SUBSYSTEM_SERVICES)
    base_role_problems = _env_problems(base_envs, BASE_ROLE_SHARED_KEYS)
    base_role_problems += _missing_keys({"scheduler": base_envs["scheduler"]}, BASE_SCHEDULER_REQUIRED_KEYS)
    base_role_problems += _missing_keys({"celery-worker": base_envs["celery-worker"]}, BASE_WORKER_REQUIRED_KEYS)
    results.append(
        _issue_result(
            "env.base.roles",
            base_role_problems,
            f"{', '.join(BASE_ROLES)} 共享 {len(BASE_ROLE_SHARED_KEYS)} 项关键透传一致",
        )
    )
    ha_scheduler_envs = _service_environments(ha["services"], ("scheduler-1", "scheduler-2"))
    ha_role_problems = _env_problems(ha_envs, HA_ROLE_SHARED_KEYS)
    ha_role_problems += _env_problems(ha_scheduler_envs, HA_SCHEDULER_PARITY_KEYS)
    results.append(
        _issue_result(
            "env.ha.roles",
            ha_role_problems,
            f"{', '.join(HA_ROLES)} 共享 {len(HA_ROLE_SHARED_KEYS)} 项且双 scheduler 选主/保留策略透传一致",
        )
    )
    cross_problems: list[str] = []
    for role in ("aether-api", "aether-api-1"):
        source = base_envs if role == "aether-api" else ha_envs
        env = source.get(role, {})
        for key in CROSS_MODE_PARITY_KEYS:
            if key not in env:
                cross_problems.append(f"{role} 缺少 {key}")
    if not cross_problems:
        cross_problems = _env_problems(
            {"standalone:aether-api": base_envs["aether-api"], "ha:aether-api-1": ha_envs["aether-api-1"]},
            CROSS_MODE_PARITY_KEYS,
        )
    results.append(
        _issue_result(
            "env.cross_mode",
            cross_problems,
            f"standalone/HA 共有 {len(CROSS_MODE_PARITY_KEYS)} 项应用透传有效默认/必填语义一致",
        )
    )
    results.append(
        _issue_result(
            "env.subsystems",
            _env_problems(subsys_envs, SUBSYSTEM_SHARED_KEYS),
            f"五子系统共享 {len(SUBSYSTEM_SHARED_KEYS)} 项配置一致",
        )
    )
    aam_subsystem_env = subsys_envs.get("aam-portal", {})
    relying_problems: list[str] = []
    if env_signature(aam_subsystem_env.get("OPS_AAM_ENABLED")) != ("value", "false"):
        relying_problems.append("aam-portal 不应启用自身 OIDC 登录")
    for name in BASE_SUBSYSTEM_SERVICES[1:]:
        env = subsys_envs.get(name, {})
        for key in ("OPS_AAM_ENABLED", "OPS_AAM_REQUIRED"):
            if env_signature(env.get(key)) != ("value", "true"):
                relying_problems.append(f"{name}.{key} 必须为 true")
        if not _required_secret(env.get("OPS_AAM_CLIENT_SECRET"), "OPS_AAM_CLIENT_SECRET"):
            # Relying parties map their own per-client variable, which must be required too.
            secret = env.get("OPS_AAM_CLIENT_SECRET")
            match = _WHOLE_INTERPOLATION.match(secret.strip()) if isinstance(secret, str) else None
            if not match or (match.group(2) or "") not in (":?", "?"):
                relying_problems.append(f"{name}.OPS_AAM_CLIENT_SECRET 必须使用必填变量插值")
    results.append(
        _issue_result("env.aam_relying_parties", relying_problems, "AAM 保持 IdP，四个依赖方强制并具备必填客户端密钥")
    )
    results.append(
        _issue_result(
            f"env.topology.{mode}",
            _topology_problems(mode, services, {**base_envs, **ha_envs, **subsys_envs}),
            "数据库/Redis/Celery 端点拓扑与必填密码插值正确",
        )
    )
    sensitive_problems = _sensitive_problems(base["services"]) + [
        f"HA.{item}" for item in _sensitive_problems(ha["services"])
    ]
    results.append(
        _issue_result(
            "env.sensitive_defaults",
            sensitive_problems,
            "敏感环境变量均为必填或显式空默认，无硬编码口令/弱默认口令",
        )
    )
    results.extend(_probe_result(mode, services, dockerfile_text, dockerfile_health))
    logging_problems, checked = _logging_problems(services)
    results.append(
        _issue_result(
            "logging.rotation", logging_problems, f"{checked} 个常驻服务均启用 json-file max-size/max-file 有界轮转"
        )
    )
    return results


# ---------------------------------------------------------------------------
# Live transport (stdlib only; fake transports replace this in tests)
# ---------------------------------------------------------------------------
class ProbeError(Exception):
    """Reachable transport/probe failure (FAIL)."""


class ProbeUnavailable(Exception):
    """Optional prerequisite/tool absent (UNCONFIGURED, never PASS)."""


@dataclass(frozen=True)
class HttpResult:
    status: int
    body: str
    headers: Mapping[str, str]


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str = ""


class LiveTransport(Protocol):
    def http_get(self, url: str, headers: Mapping[str, str], timeout: float) -> HttpResult: ...

    def redis_command(self, db: int, args: Sequence[str], timeout: float) -> CommandResult: ...

    def celery_ping(self, worker: str, timeout: float) -> CommandResult: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


class HttpTransport:
    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def http_get(self, url: str, headers: Mapping[str, str], timeout: float) -> HttpResult:
        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with self._opener.open(request, timeout=timeout) as response:
                body = response.read(MAX_BODY_CHARS).decode("utf-8", "replace")
                return HttpResult(response.status, body, dict(response.headers.items()))
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(MAX_BODY_CHARS).decode("utf-8", "replace")
            except OSError:
                body = ""
            return HttpResult(exc.code, body, dict(exc.headers.items()) if exc.headers else {})
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ProbeError(f"HTTP 不可达 {type(exc).__name__}: {reason}") from exc


class DockerCliTransport:
    def __init__(self, *, root: Path, mode: str, env_file: Path | None = None) -> None:
        self.root = Path(root)
        self.mode = mode
        self.env_file = env_file

    def _compose_base(self) -> list[str]:
        docker = shutil.which("docker")
        if not docker:
            raise ProbeUnavailable("未找到 docker CLI；请安装 Docker Compose 或在部署主机运行")
        compose_path = self.root / COMPOSE_RELATIVE[self.mode]
        if not compose_path.is_file():
            raise ProbeUnavailable(f"Compose 文件不存在: {compose_path}")
        env_file = self.env_file
        if env_file is None:
            candidate = self.root / (".env" if self.mode == "standalone" else ".env.ha")
            env_file = candidate if candidate.is_file() else None
        command = [docker, "compose"]
        if env_file is not None:
            if not Path(env_file).is_file():
                raise ProbeUnavailable(f"env 文件不存在: {env_file}")
            command.extend(["--env-file", str(env_file)])
        command.extend(["-f", str(compose_path), "exec", "-T"])
        return command

    def _run(self, command: list[str], timeout: float) -> CommandResult:
        try:
            completed = subprocess.run(
                command,
                cwd=str(self.root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                stdin=subprocess.DEVNULL,
            )
        except FileNotFoundError as exc:
            raise ProbeUnavailable(f"无法启动 docker: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ProbeError(f"容器探针超时（{timeout:.0f}s）") from exc
        return CommandResult(completed.returncode, completed.stdout, completed.stderr)

    def redis_command(self, db: int, args: Sequence[str], timeout: float) -> CommandResult:
        service = "redis" if self.mode == "standalone" else "redis-master"
        script = f'REDISCLI_AUTH="$REDIS_PASSWORD" exec redis-cli --no-auth-warning -n {int(db)} --raw ' + shlex.join(
            args
        )
        return self._run([*self._compose_base(), service, "sh", "-c", script], timeout + 5)

    def celery_ping(self, worker: str, timeout: float) -> CommandResult:
        inspect_timeout = str(max(1, int(timeout)))
        script = (
            "exec celery -A backend.tasks.celery_app.celery_app inspect "
            '--timeout "$1" --destination "celery@$HOSTNAME" ping'
        )
        return self._run([*self._compose_base(), worker, "sh", "-c", script, "sh", inspect_timeout], timeout + 10)


class RuntimeTransport:
    """Real transport: HTTP via urllib, Redis/Celery via `docker compose exec`."""

    def __init__(self, *, root: Path, mode: str, env_file: Path | None = None, timeout: float = 10.0) -> None:
        self._http = HttpTransport(timeout)
        self._docker = DockerCliTransport(root=root, mode=mode, env_file=env_file)

    def http_get(self, url: str, headers: Mapping[str, str], timeout: float) -> HttpResult:
        return self._http.http_get(url, headers, timeout)

    def redis_command(self, db: int, args: Sequence[str], timeout: float) -> CommandResult:
        return self._docker.redis_command(db, args, timeout)

    def celery_ping(self, worker: str, timeout: float) -> CommandResult:
        return self._docker.celery_ping(worker, timeout)


# ---------------------------------------------------------------------------
# Live checks
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Target:
    key: str
    base_url: str
    host_header: str | None = None

    @property
    def public_origin(self) -> str:
        if self.host_header:
            return f"{urlsplit(self.base_url).scheme}://{self.host_header}"
        return self.base_url


@dataclass(frozen=True)
class LiveConfig:
    mode: str
    targets: Mapping[str, Target]
    metrics_token: str = field(default="", repr=False)
    expected_issuer: str | None = None
    leader_name: str = "leader"
    timeout: float = 10.0
    celery_workers: tuple[str, ...] = ()


def _normalize_url(raw: str) -> str:
    value = raw.strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"无效 URL（需要 http/https origin）: {raw!r}")
    return value


def build_targets(mode: str, gateway: str | None, overrides: Sequence[str] = ()) -> dict[str, Target]:
    """Build subsystem targets. Standalone defaults to the loopback Traefik gateway."""
    if mode not in COMPOSE_RELATIVE:
        raise ValueError(f"未知模式: {mode}")
    if gateway is None and mode == "standalone":
        gateway = "http://127.0.0.1"
    targets: dict[str, Target] = {}
    gateway_url = _normalize_url(gateway) if gateway else None
    if gateway_url:
        for key in SUBSYSTEM_KEYS:
            host = SUBSYSTEM_BY_KEY[key][3]
            targets[key] = Target(key, gateway_url, host)
    for item in overrides:
        if "=" not in item:
            raise ValueError(f"--target 需要 KEY=URL 格式: {item!r}")
        raw_key, raw_url = item.split("=", 1)
        override_key = SUBSYSTEM_ALIASES.get(raw_key.strip())
        if override_key is None:
            raise ValueError(f"未知子系统键 {raw_key!r}，允许: {', '.join(SUBSYSTEM_KEYS)}")
        targets[override_key] = Target(override_key, _normalize_url(raw_url), None)
    return targets


def _headers(target: Target, *, accept: str = "application/json", authorization: str | None = None) -> dict[str, str]:
    headers = {"Accept": accept, "User-Agent": "aether-compose-verifier/1.0"}
    if target.host_header:
        headers["Host"] = target.host_header
    if authorization is not None:
        headers["Authorization"] = authorization
    return headers


def _clip(text: str, limit: int = 180) -> str:
    collapsed = " ".join(str(text).split())
    return collapsed if len(collapsed) <= limit else collapsed[:limit] + "..."


def _json_object(body: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _health_results(transport: LiveTransport, targets: Mapping[str, Target], timeout: float) -> list[CheckResult]:
    results: list[CheckResult] = []
    for key in SUBSYSTEM_KEYS:
        _key, _compose, service_name, _host, _offset = SUBSYSTEM_BY_KEY[key]
        target = targets.get(key)
        if target is None:
            results.extend(
                [
                    CheckResult(f"health.{key}", CheckStatus.UNCONFIGURED, "未配置子系统入口"),
                    CheckResult(f"ready.{key}", CheckStatus.UNCONFIGURED, "未配置子系统入口"),
                ]
            )
            continue
        for path, label, expected_statuses in (
            ("/health", "health", {"ok", "healthy"}),
            ("/health/ready", "ready", {"ready"}),
        ):
            name = f"{label}.{key}"
            try:
                response = transport.http_get(target.base_url + path, _headers(target), timeout)
                payload = _json_object(response.body)
                if response.status != 200:
                    detail = f"HTTP {response.status} status={payload.get('status') if payload else 'invalid-json'}"
                    results.append(CheckResult(name, CheckStatus.FAIL, detail))
                    continue
                if payload is None:
                    results.append(CheckResult(name, CheckStatus.FAIL, "HTTP 200 但响应不是 JSON 对象"))
                    continue
                if payload.get("status") not in expected_statuses:
                    results.append(CheckResult(name, CheckStatus.FAIL, f"status={payload.get('status')!r}"))
                    continue
                if payload.get("service") != service_name:
                    results.append(
                        CheckResult(name, CheckStatus.FAIL, f"service={payload.get('service')!r}，期望 {service_name}")
                    )
                    continue
                if label == "ready":
                    if payload.get("database") != "ok" or payload.get("redis") != "ok":
                        readiness = f"database={payload.get('database')!r} redis={payload.get('redis')!r}"
                        results.append(
                            CheckResult(
                                name,
                                CheckStatus.FAIL,
                                f"HTTP 200 但依赖未全部就绪 {readiness}",
                            )
                        )
                        continue
                    results.append(
                        CheckResult(
                            name, CheckStatus.PASS, f"HTTP 200 status=ready service={service_name} database=ok redis=ok"
                        )
                    )
                else:
                    results.append(
                        CheckResult(
                            name, CheckStatus.PASS, f"HTTP 200 status={payload.get('status')} service={service_name}"
                        )
                    )
            except ProbeUnavailable as exc:
                results.append(CheckResult(name, CheckStatus.UNCONFIGURED, str(exc)))
            except ProbeError as exc:
                results.append(CheckResult(name, CheckStatus.FAIL, str(exc)))
    return results


OIDC_ENDPOINTS = {
    "authorization_endpoint": "/oauth/authorize",
    "token_endpoint": "/oauth/token",
    "userinfo_endpoint": "/oauth/userinfo",
    "end_session_endpoint": "/oauth/logout",
    "jwks_uri": "/.well-known/jwks.json",
}


def _oidc_results(
    transport: LiveTransport, targets: Mapping[str, Target], expected_issuer: str | None, timeout: float
) -> list[CheckResult]:
    name = "oidc.discovery"
    target = targets.get("aam")
    if target is None:
        return [CheckResult(name, CheckStatus.UNCONFIGURED, "未配置 AAM 入口")]
    try:
        response = transport.http_get(target.base_url + "/.well-known/openid-configuration", _headers(target), timeout)
    except ProbeUnavailable as exc:
        return [CheckResult(name, CheckStatus.UNCONFIGURED, str(exc))]
    except ProbeError as exc:
        return [CheckResult(name, CheckStatus.FAIL, str(exc))]
    if response.status != 200:
        return [CheckResult(name, CheckStatus.FAIL, f"HTTP {response.status}")]
    payload = _json_object(response.body)
    if payload is None:
        return [CheckResult(name, CheckStatus.FAIL, "Discovery 响应不是 JSON 对象")]
    issues: list[str] = []
    issuer = payload.get("issuer")
    if not isinstance(issuer, str) or not issuer.strip():
        issues.append("issuer 缺失")
        issuer = ""
    issuer = issuer.rstrip("/")
    if expected_issuer and issuer and issuer != expected_issuer.rstrip("/"):
        issues.append(f"issuer={issuer!r} 与期望 {expected_issuer.rstrip('/')!r} 不一致")
    if issuer:
        parsed_issuer = urlsplit(issuer)
        if parsed_issuer.scheme not in ("http", "https") or not parsed_issuer.hostname:
            issues.append("issuer 不是绝对 HTTP(S) URL")
    for field_name, path in OIDC_ENDPOINTS.items():
        value = payload.get(field_name)
        if not isinstance(value, str) or not value.strip():
            issues.append(f"{field_name} 缺失")
            continue
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            issues.append(f"{field_name} 不是绝对 URL")
        elif issuer and value.rstrip("/") != issuer + path:
            issues.append(f"{field_name} 应为 issuer+{path}")
    response_types = payload.get("response_types_supported")
    if not isinstance(response_types, list) or "code" not in response_types:
        issues.append("response_types_supported 未声明 code")
    pkce_methods = payload.get("code_challenge_methods_supported")
    if not isinstance(pkce_methods, list) or "S256" not in pkce_methods:
        issues.append("code_challenge_methods_supported 未声明 S256")
    auth_methods = payload.get("token_endpoint_auth_methods_supported")
    if not isinstance(auth_methods, list) or "client_secret_basic" not in auth_methods:
        issues.append("token_endpoint_auth_methods_supported 未声明 client_secret_basic")
    if issues:
        return [CheckResult(name, CheckStatus.FAIL, "; ".join(issues[:8]))]
    return [CheckResult(name, CheckStatus.PASS, f"issuer={issuer} OIDC 端点/JWKS/code+S256 声明完整")]


def _metrics_denied(status: int) -> bool:
    return status in (401, 403)


def _metrics_results(
    transport: LiveTransport, targets: Mapping[str, Target], token: str, timeout: float
) -> list[CheckResult]:
    results: list[CheckResult] = []
    configured = bool((token or "").strip())
    for key in SUBSYSTEM_KEYS:
        name = f"metrics.{key}"
        target = targets.get(key)
        if target is None:
            results.append(CheckResult(name, CheckStatus.UNCONFIGURED, "未配置子系统入口"))
            continue
        base_url = target.base_url + "/metrics"
        try:
            anonymous = transport.http_get(base_url, _headers(target, accept="text/plain"), timeout)
        except ProbeUnavailable as exc:
            results.append(CheckResult(name, CheckStatus.UNCONFIGURED, str(exc)))
            continue
        except ProbeError as exc:
            results.append(CheckResult(name, CheckStatus.FAIL, str(exc)))
            continue
        if not _metrics_denied(anonymous.status):
            results.append(
                CheckResult(name, CheckStatus.FAIL, f"匿名 /metrics 返回 HTTP {anonymous.status}，令牌门禁未生效")
            )
            continue
        if not configured:
            results.append(
                CheckResult(
                    name,
                    CheckStatus.UNCONFIGURED,
                    f"匿名被拒绝(HTTP {anonymous.status})，但 OPS_METRICS_TOKEN 未提供，无法验证错令牌与有效令牌",
                )
            )
            continue
        wrong_token = "aether-invalid-verification-token"
        try:
            wrong = transport.http_get(
                base_url, _headers(target, accept="text/plain", authorization=f"Bearer {wrong_token}"), timeout
            )
            if not _metrics_denied(wrong.status):
                results.append(CheckResult(name, CheckStatus.FAIL, f"错误 Bearer 令牌返回 HTTP {wrong.status}"))
                continue
            valid = transport.http_get(
                base_url, _headers(target, accept="text/plain", authorization=f"Bearer {token.strip()}"), timeout
            )
        except ProbeUnavailable as exc:
            results.append(CheckResult(name, CheckStatus.UNCONFIGURED, str(exc)))
            continue
        except ProbeError as exc:
            results.append(CheckResult(name, CheckStatus.FAIL, str(exc)))
            continue
        content_type = next((v for k, v in valid.headers.items() if k.lower() == "content-type"), "")
        if valid.status != 200:
            results.append(
                CheckResult(
                    name,
                    CheckStatus.FAIL,
                    f"有效令牌被拒或异常: HTTP {valid.status}（匿名={anonymous.status} 错令牌={wrong.status}）",
                )
            )
        elif "text/plain" not in content_type.lower():
            results.append(CheckResult(name, CheckStatus.FAIL, f"有效令牌 HTTP 200 但 Content-Type={content_type!r}"))
        else:
            results.append(
                CheckResult(
                    name,
                    CheckStatus.PASS,
                    f"匿名={anonymous.status} 错令牌={wrong.status} 有效令牌=200 text/plain",
                )
            )
    return results


def _redis_result(
    name: str, command: Callable[[], CommandResult], validate: Callable[[CommandResult], tuple[bool, str]]
) -> CheckResult:
    try:
        result = command()
    except ProbeUnavailable as exc:
        return CheckResult(name, CheckStatus.UNCONFIGURED, str(exc))
    except ProbeError as exc:
        return CheckResult(name, CheckStatus.FAIL, str(exc))
    if result.returncode != 0:
        output = result.stderr.strip() or result.stdout.strip() or "无输出"
        return CheckResult(name, CheckStatus.FAIL, f"命令退出码 {result.returncode}: {_clip(output)}")
    ok, detail = validate(result)
    return CheckResult(name, CheckStatus.PASS if ok else CheckStatus.FAIL, detail)


def _scheduler_results(
    transport: LiveTransport, leader_name: str, timeout: float, clock: Callable[[], float]
) -> list[CheckResult]:
    name = "scheduler.leader"
    key = f"aether:scheduler:{leader_name}"
    try:
        fetched = transport.redis_command(2, ("GET", key), timeout)
    except ProbeUnavailable as exc:
        return [CheckResult(name, CheckStatus.UNCONFIGURED, str(exc))]
    except ProbeError as exc:
        return [CheckResult(name, CheckStatus.FAIL, str(exc))]
    if fetched.returncode != 0:
        return [
            CheckResult(
                name,
                CheckStatus.FAIL,
                f"Redis GET 退出码 {fetched.returncode}: {_clip(fetched.stderr or fetched.stdout)}",
            )
        ]
    raw = fetched.stdout.strip()
    if not raw or raw == "(nil)":
        return [CheckResult(name, CheckStatus.FAIL, f"未找到活跃租约 {key}（scheduler 未运行或选主失败）")]
    try:
        record = json.loads(raw)
    except ValueError:
        return [CheckResult(name, CheckStatus.FAIL, "租约值不是合法 JSON")]
    if not isinstance(record, dict):
        return [CheckResult(name, CheckStatus.FAIL, "租约值不是 JSON 对象")]
    issues: list[str] = []
    owner = record.get("owner")
    if not isinstance(owner, str) or not owner.strip():
        issues.append("owner 缺失")
    if not isinstance(record.get("token"), str) or not record.get("token"):
        issues.append("fencing token 缺失")
    if record.get("backend") != "redis":
        issues.append(f"backend={record.get('backend')!r}，非 Redis 分布式租约")
    if record.get("name") not in (None, leader_name):
        issues.append(f"name={record.get('name')!r} 与期望 {leader_name!r} 不一致")
    expires_at = record.get("expires_at")
    if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)):
        issues.append("expires_at 无效")
    elif float(expires_at) <= float(clock()):
        issues.append("expires_at 已过期（leader 未续租）")
    if issues:
        return [CheckResult(name, CheckStatus.FAIL, "; ".join(issues))]

    def validate_ttl(ttl_result: CommandResult) -> tuple[bool, str]:
        text = ttl_result.stdout.strip()
        try:
            ttl_ms = int(text)
        except ValueError:
            return False, f"PTTL 返回非整数: {_clip(text)}"
        if ttl_ms <= 0:
            return False, f"PTTL={ttl_ms}，租约键无剩余 TTL"
        return True, f"owner={_clip(str(owner), 80)} backend=redis ttl_ms={ttl_ms} 单活租约有效"

    return [
        _redis_result(
            name,
            lambda: transport.redis_command(2, ("PTTL", key), timeout),
            validate_ttl,
        )
    ]


def _celery_results(transport: LiveTransport, workers: Sequence[str], timeout: float) -> list[CheckResult]:
    results: list[CheckResult] = []

    def validate_broker(result: CommandResult) -> tuple[bool, str]:
        if result.stdout.strip().upper() == "PONG":
            return True, "Redis broker db 0 PING=PONG"
        return False, f"broker PING 异常返回: {_clip(result.stdout or result.stderr)}"

    results.append(
        _redis_result(
            "celery.broker",
            lambda: transport.redis_command(0, ("PING",), timeout),
            validate_broker,
        )
    )
    for worker in workers:
        name = f"celery.worker.{worker}"
        try:
            response = transport.celery_ping(worker, timeout)
        except ProbeUnavailable as exc:
            results.append(CheckResult(name, CheckStatus.UNCONFIGURED, str(exc)))
            continue
        except ProbeError as exc:
            results.append(CheckResult(name, CheckStatus.FAIL, str(exc)))
            continue
        if response.returncode != 0:
            results.append(
                CheckResult(
                    name,
                    CheckStatus.FAIL,
                    f"inspect ping 退出码 {response.returncode}: {_clip(response.stderr or response.stdout)}",
                )
            )
        elif not re.search(r"\bpong\b", response.stdout, re.IGNORECASE):
            results.append(
                CheckResult(
                    name, CheckStatus.FAIL, f"inspect ping 未返回 pong: {_clip(response.stdout or response.stderr)}"
                )
            )
        else:
            results.append(CheckResult(name, CheckStatus.PASS, f"{worker} 应答 pong（Celery broker/控制通道连通）"))
    return results


def verify_live(
    config: LiveConfig, transport: LiveTransport, *, clock: Callable[[], float] = time.time
) -> list[CheckResult]:
    """Execute live checks strictly in the documented order; never fabricates PASS."""
    results: list[CheckResult] = []
    results.extend(_health_results(transport, config.targets, config.timeout))
    results.extend(_oidc_results(transport, config.targets, config.expected_issuer, config.timeout))
    results.extend(_metrics_results(transport, config.targets, config.metrics_token, config.timeout))
    results.extend(_scheduler_results(transport, config.leader_name, config.timeout, clock))
    workers = config.celery_workers or (
        ("celery-worker",) if config.mode == "standalone" else ("celery-worker-1", "celery-worker-2")
    )
    results.extend(_celery_results(transport, workers, config.timeout))
    return results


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

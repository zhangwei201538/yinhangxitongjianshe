"""Pure offline Compose, Dockerfile and environment-contract validation."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from backend.scripts.compose_stack_common import (
    BASE_SUBSYSTEM_SERVICES,
    COMPOSE_RELATIVE,
    DOCKERFILE_RELATIVE,
    ROOT,
    CheckResult,
    CheckStatus,
)

_WHOLE_INTERPOLATION = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?+])(.*))?\}$", re.DOTALL)
_DURATION = re.compile(r"^(\d+)(ms|s|m|h)$")
_ONESHOT_SERVICES = frozenset({"aam-clients-sync"})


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

BASE_PROBES: dict[str, tuple[str, ...]] = {
    "db": ("pg_isready",),
    "redis": ("redis-cli", "ping", "pong"),
    "aether-api": ("/health/ready",),
    "celery-worker": ("celery", "inspect", "ping"),
    "scheduler": ("schedule_healthcheck.py",),
    **{name: ("curl", "/health/ready") for name in BASE_SUBSYSTEM_SERVICES},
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
            f"六子系统共享 {len(SUBSYSTEM_SHARED_KEYS)} 项配置一致",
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
        _issue_result("env.aam_relying_parties", relying_problems, "AAM 保持 IdP，五个依赖方强制并具备必填客户端密钥")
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

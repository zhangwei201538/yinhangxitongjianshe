"""Offline static acceptance checks for a rendered production Compose file."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from backend.scripts.prod_readiness_common import _check, _exception_summary

RENDER_REQUIRED_SERVICES = (
    "db",
    "redis",
    "celery-worker",
    "scheduler",
    "aam-portal",
    "dev-release-hub",
    "release-audit",
    "infra-ops",
    "obs-collab",
    "itsm-hub",
)
RENDER_SUBSYSTEM_PORTS = {
    "aam-portal": "127.0.0.1:8181:8000",
    "dev-release-hub": "127.0.0.1:8182:8000",
    "release-audit": "127.0.0.1:8183:8000",
    "infra-ops": "127.0.0.1:8184:8000",
    "obs-collab": "127.0.0.1:8185:8000",
    "itsm-hub": "127.0.0.1:8186:8000",
}
_INTERPOLATION = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?+])(.*))?\}$", re.DOTALL)


def _sensitive_key(key: str) -> bool:
    upper = key.upper()
    return upper.endswith(
        ("PASSWORD", "PASS", "PASSWD", "SECRET", "SECRET_KEY", "TOKEN", "DATA_KEY", "DATA_KEYS")
    ) or upper.startswith("OPS_DATA_KEY")


def _sensitive_value_problem(key: str, value: Any) -> str | None:
    if not _sensitive_key(key):
        return None
    if not isinstance(value, str):
        return f"{key} 必须使用环境变量插值"
    match = _INTERPOLATION.match(value.strip())
    if not match:
        return f"{key} 含硬编码敏感值"
    _name, operator, argument = match.groups()
    operator = operator or ""
    if operator in (":?", "?"):
        return None
    if operator in (":-", "-") and (argument or "") == "":
        return None
    return f"{key} 含非空敏感默认值或缺少必填标记"


def _compose_dependency_problems(services: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    for name, service in services.items():
        if not isinstance(service, Mapping):
            continue
        depends = service.get("depends_on")
        if depends is None:
            continue
        if isinstance(depends, Mapping):
            pairs = list(depends.items())
        elif isinstance(depends, list):
            pairs = [(item, None) for item in depends]
        else:
            problems.append(f"{name}.depends_on 不是映射或列表")
            continue
        for dependency, condition in pairs:
            target = services.get(dependency)
            if not isinstance(target, Mapping):
                problems.append(f"{name} 依赖不存在的服务 {dependency}")
                continue
            if isinstance(condition, Mapping) and condition.get("condition") == "service_healthy":
                healthcheck = target.get("healthcheck")
                if (
                    not isinstance(healthcheck, Mapping)
                    or healthcheck.get("disable") is True
                    or not healthcheck.get("test")
                ):
                    problems.append(f"{name} 依赖 {dependency} service_healthy 但后者没有可用健康探针")
    return problems


def _compose_port_problems(services: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    for name, service in services.items():
        if not isinstance(service, Mapping):
            continue
        ports = service.get("ports")
        if ports is None:
            continue
        if not isinstance(ports, list):
            problems.append(f"{name}.ports 不是列表")
            continue
        for entry in ports:
            if isinstance(entry, str):
                if not entry.startswith("127.0.0.1:"):
                    problems.append(f"{name} 发布非回环端口 {entry}")
            elif isinstance(entry, Mapping):
                if entry.get("host_ip") != "127.0.0.1":
                    problems.append(f"{name} 发布端口缺少 host_ip=127.0.0.1：{entry}")
            else:
                problems.append(f"{name} 端口声明格式不可判定")
    return problems


def _compose_checks(compose_path: Path) -> list[dict[str, Any]]:
    path = Path(compose_path)
    try:
        import yaml

        raw = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw)
        if not isinstance(data, Mapping) or not isinstance(data.get("services"), Mapping):
            raise ValueError("缺少 services 映射")
    except Exception as exc:
        return [
            _check(
                "compose.load",
                "compose",
                "渲染 compose 可加载",
                "fail",
                f"无法加载渲染 compose：{_exception_summary(exc)}",
                {"compose_file": str(path)},
            )
        ]
    services: Mapping[str, Any] = data["services"]
    checks: list[dict[str, Any]] = []
    checks.append(
        _check(
            "compose.load",
            "compose",
            "渲染 compose 可加载",
            "pass",
            f"已离线解析渲染 compose，共 {len(services)} 个服务",
            {"compose_file": str(path), "services": sorted(str(name) for name in services)},
        )
    )

    services_text = yaml.safe_dump(dict(services), allow_unicode=True, sort_keys=True)
    monolith_present = "aether-api" in services or "aether-api" in services_text
    checks.append(
        _check(
            "compose.monolith_absent",
            "compose",
            "弃用单体 aether-api 不在新渲染中",
            "fail" if monolith_present else "pass",
            "渲染结果仍包含或引用 aether-api；仅 --include-monolith 逃生开关会保留弃用单体，"
            "不具备新渲染投产验收资格"
            if monolith_present
            else "新渲染的 services、depends_on 与环境变量均不含弃用单体 aether-api",
            {"monolith_present": monolith_present},
        )
    )

    missing_services = [name for name in RENDER_REQUIRED_SERVICES if name not in services]
    checks.append(
        _check(
            "compose.required_services",
            "compose",
            "渲染必需服务齐全",
            "fail" if missing_services else "pass",
            "缺少必需服务：" + ", ".join(missing_services)
            if missing_services
            else f"db/redis/celery-worker/scheduler 与六子系统共 {len(RENDER_REQUIRED_SERVICES)} 个服务齐全",
            {"missing": missing_services, "required": list(RENDER_REQUIRED_SERVICES)},
        )
    )

    production_problems: list[str] = []
    for name, expected_port in RENDER_SUBSYSTEM_PORTS.items():
        service = services.get(name)
        if not isinstance(service, Mapping):
            production_problems.append(f"{name} 缺失")
            continue
        env = service.get("environment")
        if not isinstance(env, Mapping):
            production_problems.append(f"{name}.environment 缺失")
            env = {}
        if str(env.get("OPS_ENV", "")).strip() != "production":
            production_problems.append(f"{name}.OPS_ENV 不是 production")
        if str(env.get("OPS_SEED_DEMO", "")).strip().lower() != "false":
            production_problems.append(f"{name}.OPS_SEED_DEMO 不是 false")
        if service.get("ports") != [expected_port]:
            production_problems.append(f"{name}.ports 应为 {expected_port}")
        if not isinstance(service.get("healthcheck"), Mapping):
            production_problems.append(f"{name} 缺少健康探针")
    checks.append(
        _check(
            "compose.production_subsystems",
            "compose",
            "六子系统生产环境与回环端口",
            "fail" if production_problems else "pass",
            "; ".join(production_problems[:12])
            if production_problems
            else "六子系统均为 production、OPS_SEED_DEMO=false、回环端口固定且带健康探针",
            {"problems": production_problems},
        )
    )

    port_problems = _compose_port_problems(services)
    checks.append(
        _check(
            "compose.loopback_ports",
            "compose",
            "渲染中所有发布端口仅绑定回环",
            "fail" if port_problems else "pass",
            "; ".join(port_problems[:12]) if port_problems else "全部发布端口均绑定 127.0.0.1",
            {"problems": port_problems},
        )
    )

    secret_problems: list[str] = []
    for name, service in services.items():
        if not isinstance(service, Mapping):
            continue
        env = service.get("environment")
        if not isinstance(env, Mapping):
            continue
        for key, value in env.items():
            problem = _sensitive_value_problem(str(key), value)
            if problem:
                secret_problems.append(f"{name}.{problem}")
    checks.append(
        _check(
            "compose.secret_hygiene",
            "compose",
            "渲染敏感配置不含硬编码默认值",
            "fail" if secret_problems else "pass",
            "; ".join(secret_problems[:12])
            if secret_problems
            else "敏感环境变量全部使用必填插值或显式空默认，未嵌入明文口令",
            {"problems": secret_problems},
        )
    )

    dependency_problems = _compose_dependency_problems(services)
    checks.append(
        _check(
            "compose.dependencies",
            "compose",
            "渲染服务依赖图可解析",
            "fail" if dependency_problems else "pass",
            "; ".join(dependency_problems[:12])
            if dependency_problems
            else "depends_on 均指向现存服务，service_healthy 目标均有健康探针",
            {"problems": dependency_problems},
        )
    )
    return checks

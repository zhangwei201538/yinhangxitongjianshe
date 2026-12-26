"""Static production secret, compliance-switch and database-pool checks."""

from __future__ import annotations

from typing import Any

from backend.core.config import _weak_secret, password_is_strong
from backend.scripts.prod_readiness_common import _check


def _strength_check(
    check_id: str,
    env_name: str,
    value: str,
    *,
    strong: bool,
    requirement: str,
) -> dict[str, Any]:
    details = {"configured": bool(value), "length": len(value)}
    if not value:
        return _check(check_id, "secrets", f"{env_name} 强度", "fail", "未配置", details)
    if not strong:
        return _check(
            check_id,
            "secrets",
            f"{env_name} 强度",
            "fail",
            f"不满足投产强度要求：{requirement}",
            details,
        )
    return _check(
        check_id,
        "secrets",
        f"{env_name} 强度",
        "pass",
        f"已配置强随机值（长度 {len(value)}；{requirement}；报告不回显原值）",
        details,
    )


def _secrets_checks(settings_obj: Any) -> list[dict[str, Any]]:
    secret_key = str(getattr(settings_obj, "SECRET_KEY", "") or "").strip()
    data_key = str(getattr(settings_obj, "DATA_KEY", "") or "").strip()
    admin_pass = str(getattr(settings_obj, "DEFAULT_ADMIN_PASS", "") or "")
    metrics_token = str(getattr(settings_obj, "METRICS_TOKEN", "") or "").strip()
    checks = [
        _strength_check(
            "secrets.ops_secret_key",
            "OPS_SECRET_KEY",
            secret_key,
            strong=not _weak_secret(secret_key),
            requirement="至少 32 字符且不得为公开占位值",
        ),
        _strength_check(
            "secrets.ops_data_key",
            "OPS_DATA_KEY",
            data_key,
            strong=not _weak_secret(data_key),
            requirement="至少 32 字符且不得为公开占位值",
        ),
        _strength_check(
            "secrets.ops_admin_pass",
            "OPS_ADMIN_PASS",
            admin_pass,
            strong=password_is_strong(admin_pass),
            requirement="至少 12 位、包含大小写/数字/符号中至少三类，且不得为弱口令",
        ),
        _strength_check(
            "secrets.ops_metrics_token",
            "OPS_METRICS_TOKEN",
            metrics_token,
            strong=not _weak_secret(metrics_token),
            requirement="至少 32 字符且不得为公开占位值",
        ),
    ]

    labelled = [
        ("OPS_SECRET_KEY", secret_key),
        ("OPS_DATA_KEY", data_key),
        ("OPS_ADMIN_PASS", admin_pass),
        ("OPS_METRICS_TOKEN", metrics_token),
    ]
    configured_names = [name for name, value in labelled if value]
    shared_pairs: list[str] = []
    for index, (left_name, left_value) in enumerate(labelled):
        for right_name, right_value in labelled[index + 1 :]:
            if left_value and right_value and left_value == right_value:
                shared_pairs.append(f"{left_name} == {right_name}")
    if len(configured_names) < len(labelled):
        checks.append(
            _check(
                "secrets.independence",
                "secrets",
                "生产密钥独立性（两两不复用）",
                "fail",
                "四项密钥/口令未全部配置，无法满足相互独立要求",
                {"variables_configured": configured_names, "shared_pairs": shared_pairs},
            )
        )
    elif shared_pairs:
        checks.append(
            _check(
                "secrets.independence",
                "secrets",
                "生产密钥独立性（两两不复用）",
                "fail",
                "存在复用的密钥/口令：" + "；".join(shared_pairs),
                {"variables_configured": configured_names, "shared_pairs": shared_pairs},
            )
        )
    else:
        checks.append(
            _check(
                "secrets.independence",
                "secrets",
                "生产密钥独立性（两两不复用）",
                "pass",
                "四项密钥/口令已分别配置且两两不相同（报告不回显原值）",
                {"variables_configured": configured_names, "shared_pairs": shared_pairs},
            )
        )
    return checks


# ---------------------------------------------------------------------------
# 2. Compliance and execution switches
# ---------------------------------------------------------------------------


def _gates_checks(settings_obj: Any) -> list[dict[str, Any]]:
    ticket = bool(getattr(settings_obj, "REQUIRE_CHANGE_TICKET", False))
    supply_required = bool(getattr(settings_obj, "SUPPLY_CHAIN_GATE_REQUIRED", False))
    supply_enabled = bool(getattr(settings_obj, "SUPPLY_CHAIN_GATE_ENABLED", True))
    live_enabled = bool(getattr(settings_obj, "PIPELINE_LIVE_ENABLED", False))
    registry_mode = str(getattr(settings_obj, "REGISTRY_MODE", "simulation") or "").strip().lower()
    csp_strict = bool(getattr(settings_obj, "CSP_STRICT_STYLE", False))

    checks: list[dict[str, Any]] = []
    checks.append(
        _check(
            "gates.require_change_ticket",
            "gates",
            "OPS_REQUIRE_CHANGE_TICKET",
            "pass" if ticket else "warn",
            "已强制校验已批准且处于窗口内的变更单"
            if ticket
            else "未强制变更单：封网窗口外的高风险写操作缺少统一 CR 硬门禁",
            {"actual": ticket, "expected": True},
        )
    )
    if supply_required and supply_enabled:
        supply_status, supply_message = "pass", "已要求供应链接入门禁且门禁处于启用状态"
    elif supply_required:
        supply_status, supply_message = "warn", "REQUIRED=true 但 SUPPLY_CHAIN_GATE_ENABLED=false，门禁实际未启用"
    else:
        supply_status, supply_message = "warn", "未强制 SBOM/镜像签名验签门禁（REQUIRED=false）"
    checks.append(
        _check(
            "gates.supply_chain_gate_required",
            "gates",
            "OPS_SUPPLY_CHAIN_GATE_REQUIRED",
            supply_status,
            supply_message,
            {"actual": supply_required, "expected": True, "gate_enabled": supply_enabled},
        )
    )
    checks.append(
        _check(
            "gates.pipeline_live_enabled",
            "gates",
            "OPS_PIPELINE_LIVE_ENABLED",
            "pass",
            "live 已显式开启；属于能力放行开关，仍需变更单、发布审核与外部环境验收"
            if live_enabled
            else "live 已关闭（默认拒绝）；仅 simulation 演练模式可用",
            {"actual": live_enabled},
        )
    )
    checks.append(
        _check(
            "gates.registry_mode",
            "gates",
            "OPS_REGISTRY_MODE",
            "pass" if registry_mode == "harbor" else "warn",
            "已选择 Harbor 真实适配器（连接完整性见 external.harbor）"
            if registry_mode == "harbor"
            else "当前为 simulation 离线模拟，不具备生产镜像晋级接入",
            {
                "actual": registry_mode,
                "raw": str(getattr(settings_obj, "REGISTRY_MODE_RAW", registry_mode) or ""),
            },
        )
    )
    checks.append(
        _check(
            "gates.csp_strict_style",
            "gates",
            "OPS_CSP_STRICT_STYLE",
            "pass" if csp_strict else "warn",
            "业务页面 style-src 已启用严格策略（'self'）"
            if csp_strict
            else "仍允许 inline style（style-src 含 'unsafe-inline'），需完成 Mermaid 等内联样式改造",
            {"actual": csp_strict, "expected": True},
        )
    )
    return checks


def _int_setting(settings_obj: Any, name: str) -> int | None:
    value = getattr(settings_obj, name, None)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _database_pool_check(settings_obj: Any) -> dict[str, Any]:
    url = str(getattr(settings_obj, "DATABASE_URL", "") or "").strip()
    scheme = url.split(":", 1)[0].strip().lower() if ":" in url else ""
    pool_size = _int_setting(settings_obj, "DB_POOL_SIZE")
    max_overflow = _int_setting(settings_obj, "DB_MAX_OVERFLOW")
    recycle = _int_setting(settings_obj, "DB_POOL_RECYCLE")
    timeout = _int_setting(settings_obj, "DB_POOL_TIMEOUT")
    statement_timeout = _int_setting(settings_obj, "DB_STATEMENT_TIMEOUT_MS")
    values = {
        "dialect": scheme,
        "pool_size": pool_size,
        "max_overflow": max_overflow,
        "pool_recycle": recycle,
        "pool_timeout": timeout,
        "statement_timeout_ms": statement_timeout,
    }
    if scheme == "sqlite":
        return _check(
            "database.pool",
            "database",
            "数据库连接池配置",
            "warn",
            "当前为 SQLite，不启用生产连接池；仅可用于本地或自动化测试临时库",
            {**values, "pool_applicable": False},
        )
    if scheme not in {"postgresql", "postgres", "mysql", "mariadb"}:
        return _check(
            "database.pool",
            "database",
            "数据库连接池配置",
            "fail",
            "未识别到受支持的生产数据库方言（PostgreSQL/MySQL）；连接池配置不成立",
            values,
        )
    issues: list[str] = []
    if pool_size is None or pool_size < 1:
        issues.append("DB_POOL_SIZE 必须为正整数")
    if max_overflow is None or max_overflow < 0:
        issues.append("DB_MAX_OVERFLOW 必须为非负整数")
    if recycle is None or recycle < 1:
        issues.append("DB_POOL_RECYCLE 必须为正整数")
    if timeout is None or timeout < 1:
        issues.append("DB_POOL_TIMEOUT 必须为正整数")
    if statement_timeout is None or statement_timeout < 1:
        issues.append("DB_STATEMENT_TIMEOUT_MS 必须为正整数")
    if issues:
        return _check(
            "database.pool",
            "database",
            "数据库连接池配置",
            "fail",
            "连接池配置不完整：" + "；".join(issues),
            values,
        )
    return _check(
        "database.pool",
        "database",
        "数据库连接池配置",
        "pass",
        f"已配置 {scheme} 连接池：size={pool_size}, max_overflow={max_overflow}, "
        f"recycle={recycle}s, timeout={timeout}s, statement_timeout={statement_timeout}ms",
        {**values, "pool_applicable": True},
    )

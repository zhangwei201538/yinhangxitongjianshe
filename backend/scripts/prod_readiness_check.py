"""Offline production-readiness report for security and compliance controls.

The check is intentionally static for external infrastructure: it reports
``configured`` only when a usable plug-in/configuration is registered and never
claims that an unconfigured KMS, Vault, GM, LDAP, Harbor or SIEM integration is
ready. The audit-chain check reads the configured database, and WORM archives
are verified locally without extracting or modifying them.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from backend.core.config import _weak_secret, password_is_strong, settings

SCHEMA_VERSION = 1
FORMATS = ("json", "markdown")
READY_STATUSES = frozenset({"pass", "configured"})
UNRESOLVED_STATUSES = frozenset({"fail", "warn", "unconfigured"})
STATUS_KEYS = ("pass", "configured", "warn", "fail", "unconfigured")


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _exception_summary(exc: BaseException) -> str:
    message = " ".join(str(exc).split())[:240]
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def _check(
    check_id: str,
    group: str,
    title: str,
    status: str,
    message: str,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": check_id,
        "group": group,
        "title": title,
        "status": status,
        "message": message,
        "details": dict(details or {}),
    }


# ---------------------------------------------------------------------------
# 1. Production secrets: strength and independence (never include values)
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# 3. External infrastructure: contract/configuration status only, no probes
# ---------------------------------------------------------------------------


def _secret_provider_check(
    name: str,
    label: str,
    secret_status: Mapping[str, Any],
    status_error: str | None,
) -> dict[str, Any]:
    entry = secret_status.get(name)
    check_id = f"external.{name}"
    title = f"{label} SecretProvider"
    if status_error:
        return _check(
            check_id,
            "external",
            title,
            "unconfigured",
            f"无法确认 {label} 已接入：{status_error}",
            {"provider": name, "lookup_error": status_error},
        )
    if not isinstance(entry, Mapping):
        return _check(
            check_id,
            "external",
            title,
            "unconfigured",
            f"{label} 未注册，状态为 unconfigured",
            {"provider": name, "registered": False},
        )
    configured = (
        entry.get("configured") is True
        and entry.get("status") == "configured"
        and entry.get("implemented", True) is not False
    )
    details = {
        "provider": name,
        "registered": True,
        "configured": configured,
        "implemented": entry.get("implemented"),
    }
    if configured:
        message = f"{label} 已注册可用实现并报告 configured（仅契约状态，未发起远端调用）"
        status = "configured"
    else:
        message = (
            f"{label} 状态为 unconfigured：环境变量或地址不是可用客户端，"
            "内置适配桩不构成接入；需注入真实 SecretProvider"
        )
        status = "unconfigured"
    return _check(check_id, "external", title, status, message, details)


def _gm_check(cipher_status: Mapping[str, Any], status_error: str | None) -> dict[str, Any]:
    check_id, title = "external.gm_sm3_sm4", "国密 SM3/SM4 CipherBackend"
    if status_error:
        return _check(
            check_id,
            "external",
            title,
            "unconfigured",
            f"无法确认国密后端已接入：{status_error}",
            {"lookup_error": status_error},
        )
    algorithms: dict[str, dict[str, Any]] = {}
    available: dict[str, bool] = {}
    for algorithm in ("sm3", "sm4"):
        raw = cipher_status.get(algorithm)
        entry = raw if isinstance(raw, Mapping) else {}
        is_available = entry.get("available") is True and entry.get("status") == "available"
        available[algorithm] = is_available
        algorithms[algorithm] = {
            "registered": isinstance(raw, Mapping),
            "available": is_available,
            "status": entry.get("status", "unconfigured"),
        }
    if all(available.values()):
        return _check(
            check_id,
            "external",
            title,
            "configured",
            "SM3 与 SM4 均已注册可用后端（仅契约状态，未执行算法自检或数据加密）",
            {"sm3": algorithms["sm3"], "sm4": algorithms["sm4"]},
        )
    missing = [name for name, ready in available.items() if not ready]
    return _check(
        check_id,
        "external",
        title,
        "unconfigured",
        f"国密后端未全部可用（{', '.join(missing)} 为 unconfigured）；内置桩不代表已接入商用密码库",
        {"sm3": algorithms["sm3"], "sm4": algorithms["sm4"]},
    )


def _module_available(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


def _ldap_check(settings_obj: Any, dependency_available: bool | None) -> dict[str, Any]:
    enabled = bool(getattr(settings_obj, "LDAP_ENABLED", False))
    use_ssl = bool(getattr(settings_obj, "LDAP_USE_SSL", True))
    values = {
        "server_url": str(getattr(settings_obj, "LDAP_SERVER_URL", "") or "").strip(),
        "base_dn": str(getattr(settings_obj, "LDAP_BASE_DN", "") or "").strip(),
        "bind_dn": str(getattr(settings_obj, "LDAP_BIND_DN", "") or "").strip(),
        "bind_password": str(getattr(settings_obj, "LDAP_BIND_PASSWORD", "") or ""),
    }
    ldap3_available = _module_available("ldap3") if dependency_available is None else bool(dependency_available)
    issues: list[str] = []
    if not enabled:
        issues.append("OPS_LDAP_ENABLED=false")
    if not use_ssl:
        issues.append("OPS_LDAP_USE_SSL=false（未启用 TLS，不符合投产基线）")
    issues.extend(f"缺少 {name}" for name, value in values.items() if not value.strip())
    if not ldap3_available:
        issues.append("可选依赖 ldap3 不可用")
    details = {
        "enabled": enabled,
        "server_url_configured": bool(values["server_url"]),
        "base_dn_configured": bool(values["base_dn"]),
        "bind_dn_configured": bool(values["bind_dn"]),
        "bind_password_configured": bool(values["bind_password"]),
        "ldap3_available": ldap3_available,
        "use_ssl": use_ssl,
        "issues": issues,
    }
    if issues:
        return _check(
            "external.ldap_ad",
            "external",
            "LDAP/AD 目录服务",
            "unconfigured",
            "LDAP/AD 未就绪：" + "；".join(issues),
            details,
        )
    return _check(
        "external.ldap_ad",
        "external",
        "LDAP/AD 目录服务",
        "configured",
        "LDAP/AD 配置齐全且 ldap3 依赖可用（仅静态核验，未连接目录服务器）",
        details,
    )


def _harbor_check(settings_obj: Any) -> dict[str, Any]:
    mode = str(getattr(settings_obj, "REGISTRY_MODE", "simulation") or "").strip().lower()
    raw_hosts = getattr(settings_obj, "REGISTRY_ALLOWED_HOSTS", []) or []
    hosts = [str(host).strip() for host in raw_hosts if str(host).strip()]
    raw_credentials = getattr(settings_obj, "REGISTRY_CREDENTIALS", {}) or {}
    credentials = raw_credentials if isinstance(raw_credentials, Mapping) else {}
    issues: list[str] = []
    if mode != "harbor":
        issues.append(f"OPS_REGISTRY_MODE={mode or 'unknown'}（非 harbor）")
    if not hosts:
        issues.append("OPS_REGISTRY_ALLOWED_HOSTS 为空")

    credential_presence: dict[str, dict[str, bool]] = {}
    usernames: dict[str, str] = {}
    passwords: dict[str, str] = {}
    for env_name in ("dev", "preprod", "prod"):
        pair = credentials.get(env_name)
        username, password = ("", "")
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            username, password = str(pair[0] or "").strip(), str(pair[1] or "")
        credential_presence[env_name] = {
            "username_configured": bool(username),
            "password_configured": bool(password.strip()),
        }
        if not username.strip() or not password.strip():
            issues.append(f"{env_name} 环境凭据缺失")
            continue
        if username in usernames:
            issues.append(f"{env_name} 与 {usernames[username]} 复用同一用户名")
        else:
            usernames[username] = env_name
        if password in passwords:
            issues.append(f"{env_name} 与 {passwords[password]} 复用同一密码")
        else:
            passwords[password] = env_name
    ca_file = str(getattr(settings_obj, "REGISTRY_CA_FILE", "") or "").strip()
    if ca_file and not Path(ca_file).expanduser().is_file():
        issues.append("OPS_REGISTRY_CA_FILE 指向的 CA 文件不存在")
    details = {
        "mode": mode,
        "allowed_hosts_count": len(hosts),
        "credentials": credential_presence,
        "ca_file_configured": bool(ca_file),
        "issues": issues,
    }
    if issues:
        return _check(
            "external.harbor",
            "external",
            "Harbor 镜像仓库",
            "unconfigured",
            "Harbor 未就绪：" + "；".join(issues),
            details,
        )
    return _check(
        "external.harbor",
        "external",
        "Harbor 镜像仓库",
        "configured",
        "Harbor 模式、主机白名单与三环境独立凭据已配置（仅静态核验，未联网验证仓库权限或连通性）",
        details,
    )


def _siem_check(settings_obj: Any) -> dict[str, Any]:
    url = str(getattr(settings_obj, "SIEM_WEBHOOK_URL", "") or "").strip()
    token = str(getattr(settings_obj, "SIEM_WEBHOOK_TOKEN", "") or "").strip()
    details = {"url_configured": bool(url), "token_configured": bool(token)}
    if not url:
        return _check(
            "external.siem_webhook",
            "external",
            "SIEM Webhook",
            "unconfigured",
            "未配置 OPS_SIEM_WEBHOOK_URL，审计外送未接入",
            details,
        )
    if not token:
        return _check(
            "external.siem_webhook",
            "external",
            "SIEM Webhook",
            "unconfigured",
            "已提供 OPS_SIEM_WEBHOOK_URL 但 OPS_SIEM_WEBHOOK_TOKEN 为空，按不完整配置处理",
            details,
        )
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        return _check(
            "external.siem_webhook",
            "external",
            "SIEM Webhook",
            "unconfigured",
            "SIEM Webhook 仅接受不含内嵌凭据的 HTTPS URL；当前配置不符合要求",
            details,
        )
    return _check(
        "external.siem_webhook",
        "external",
        "SIEM Webhook",
        "configured",
        "SIEM HTTPS Webhook URL 与 Bearer 令牌已配置（仅静态核验，未发送测试事件）",
        details,
    )


# ---------------------------------------------------------------------------
# 4. Database pool, audit hash chain and latest WORM archive
# ---------------------------------------------------------------------------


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


def _audit_chain_check(session_factory: Callable[[], Any]) -> dict[str, Any]:
    db: Any = None
    try:
        from backend.services.audit_service import verify_audit_chain

        db = session_factory()
        result = verify_audit_chain(db)
    except Exception as exc:  # A failed check is a hard readiness failure, never a pass.
        return _check(
            "audit.hash_chain",
            "audit",
            "业务审计哈希链完整性",
            "fail",
            f"审计链校验执行失败：{_exception_summary(exc)}",
            {"error": _exception_summary(exc)},
        )
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass
    ok = isinstance(result, Mapping) and result.get("ok") is True
    details = {
        "ok": ok,
        "checked": result.get("checked") if isinstance(result, Mapping) else None,
        "legacy_prefix": result.get("legacy_prefix") if isinstance(result, Mapping) else None,
        "first_break_id": result.get("first_break_id") if isinstance(result, Mapping) else None,
    }
    if ok:
        checked = details["checked"]
        legacy = details["legacy_prefix"]
        message = (
            f"哈希链完整：已核验 {checked} 条链式记录，legacy_prefix={legacy}"
            if checked
            else "哈希链为空且校验通过（当前库没有链式审计记录）"
        )
        return _check("audit.hash_chain", "audit", "业务审计哈希链完整性", "pass", message, details)
    return _check(
        "audit.hash_chain",
        "audit",
        "业务审计哈希链完整性",
        "fail",
        f"审计哈希链损坏或校验结果异常，first_break_id={details['first_break_id']}",
        details,
    )


def _latest_archive(archive_dir: Path) -> Path | None:
    candidates: list[tuple[int, str, Path]] = []
    for entry in archive_dir.iterdir():
        if entry.name.startswith(".") or entry.suffix.lower() != ".zip" or not entry.is_file():
            continue
        candidates.append((entry.stat().st_mtime_ns, entry.name, entry))
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item[0], item[1]))[2]


def _worm_check(settings_obj: Any, archive_dir: str | Path | None) -> dict[str, Any]:
    configured = archive_dir if archive_dir is not None else getattr(settings_obj, "COMPLIANCE_ARCHIVE_DIR", None)
    directory = (
        Path(configured)
        if configured
        else Path(getattr(settings_obj, "DATA_DIR", "data")) / "compliance_archives"
    )
    check_id, title = "worm.latest_archive", "最近 WORM 合规归档包"
    try:
        if not directory.exists():
            return _check(
                check_id,
                "worm",
                title,
                "unconfigured",
                f"归档目录不存在，尚无 WORM 合规归档包：{directory}",
                {"archive_dir": str(directory), "archives_found": 0},
            )
        if not directory.is_dir():
            return _check(
                check_id,
                "worm",
                title,
                "fail",
                "OPS_COMPLIANCE_ARCHIVE_DIR 指向的路径不是目录",
                {"archive_dir": str(directory)},
            )
        latest = _latest_archive(directory)
    except OSError as exc:
        return _check(
            check_id,
            "worm",
            title,
            "fail",
            f"归档目录读取失败：{_exception_summary(exc)}",
            {"archive_dir": str(directory), "error": _exception_summary(exc)},
        )
    if latest is None:
        return _check(
            check_id,
            "worm",
            title,
            "unconfigured",
            "归档目录中没有 .zip 合规归档包，尚未完成 WORM 归档",
            {"archive_dir": str(directory), "archives_found": 0},
        )
    try:
        from backend.release_audit.compliance_bundle import verify_compliance_bundle

        modified_at = _utc_iso(datetime.fromtimestamp(latest.stat().st_mtime, UTC))
        result = verify_compliance_bundle(latest)
    except Exception as exc:
        return _check(
            check_id,
            "worm",
            title,
            "fail",
            f"WORM 归档包校验执行失败：{_exception_summary(exc)}",
            {"archive": latest.name, "archive_dir": str(directory), "error": _exception_summary(exc)},
        )
    if not isinstance(result, Mapping) or result.get("ok") is not True:
        error = result.get("error") if isinstance(result, Mapping) else "verification returned no report"
        return _check(
            check_id,
            "worm",
            title,
            "fail",
            f"最近 WORM 归档包完整性校验失败：{error}",
            {"archive": latest.name, "archive_dir": str(directory), "error": error, "modified_at": modified_at},
        )
    embedded_chain = result.get("audit_chain")
    details = {
        "archive": latest.name,
        "archive_dir": str(directory),
        "modified_at": modified_at,
        "bundle_id": result.get("bundle_id"),
        "files_checked": result.get("files_checked"),
        "range": result.get("range"),
        "archive_sha256": result.get("archive_sha256"),
        "manifest_sha256": result.get("manifest_sha256"),
        "audit_chain": embedded_chain,
    }
    if isinstance(embedded_chain, Mapping) and embedded_chain.get("ok") is False:
        return _check(
            check_id,
            "worm",
            title,
            "fail",
            "归档包签名与载荷摘要完整，但归档时内的审计链结论为损坏",
            details,
        )
    if not isinstance(embedded_chain, Mapping):
        return _check(
            check_id,
            "worm",
            title,
            "warn",
            "归档包签名与载荷摘要完整，但未携带可判定的审计链结论",
            details,
        )
    return _check(
        check_id,
        "worm",
        title,
        "pass",
        f"最近归档包 {latest.name} 已通过签名、清单与载荷摘要校验，"
        f"files_checked={result.get('files_checked')}，归档内审计链完整",
        details,
    )


# ---------------------------------------------------------------------------
# Report assembly and renderers
# ---------------------------------------------------------------------------


def _load_security_statuses(
    cipher_status: Mapping[str, Any] | None,
    secret_status: Mapping[str, Any] | None,
) -> tuple[Mapping[str, Any], Mapping[str, Any], str | None, str | None]:
    cipher: Mapping[str, Any] = cipher_status if cipher_status is not None else {}
    secret: Mapping[str, Any] = secret_status if secret_status is not None else {}
    cipher_error: str | None = None
    secret_error: str | None = None
    if cipher_status is None or secret_status is None:
        try:
            from backend.core import crypto
        except Exception as exc:
            error = _exception_summary(exc)
            cipher_error = error if cipher_status is None else None
            secret_error = error if secret_status is None else None
        else:
            if cipher_status is None:
                try:
                    cipher = crypto.crypto_backend_status()
                except Exception as exc:
                    cipher_error = _exception_summary(exc)
            if secret_status is None:
                try:
                    secret = crypto.secret_provider_status()
                except Exception as exc:
                    secret_error = _exception_summary(exc)
    return cipher, secret, cipher_error, secret_error


def evaluate_readiness(
    settings_obj: Any | None = None,
    *,
    strict: bool = False,
    session_factory: Callable[[], Any] | None = None,
    archive_dir: str | Path | None = None,
    cipher_status: Mapping[str, Any] | None = None,
    secret_status: Mapping[str, Any] | None = None,
    ldap_dependency_available: bool | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build a serializable readiness report without contacting external services."""
    current = settings_obj if settings_obj is not None else settings
    if session_factory is None:
        from backend.core.database import SessionLocal

        session_factory = SessionLocal
    cipher, secret, cipher_error, secret_error = _load_security_statuses(cipher_status, secret_status)
    checks: list[dict[str, Any]] = []
    checks.extend(_secrets_checks(current))
    checks.extend(_gates_checks(current))
    checks.extend(
        [
            _secret_provider_check("kms", "KMS", secret, secret_error),
            _secret_provider_check("vault", "Vault", secret, secret_error),
            _gm_check(cipher, cipher_error),
            _ldap_check(current, ldap_dependency_available),
            _harbor_check(current),
            _siem_check(current),
            _database_pool_check(current),
            _audit_chain_check(session_factory),
            _worm_check(current, archive_dir),
        ]
    )
    counts = {key: 0 for key in STATUS_KEYS}
    for check in checks:
        counts[check["status"]] = counts.get(check["status"], 0) + 1
    unresolved = [check["id"] for check in checks if check["status"] in UNRESOLVED_STATUSES]
    ready = not unresolved
    overall = "pass" if ready else ("fail" if counts["fail"] else "warn")
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "prod_readiness_check",
        "generated_at": _utc_iso(now or datetime.now(UTC)),
        "environment": str(getattr(current, "ENVIRONMENT", "") or ""),
        "strict": bool(strict),
        "ready": ready,
        "overall_status": overall,
        "summary": {"total": len(checks), **counts},
        "unresolved": unresolved,
        "checks": checks,
    }


# Friendly alias for callers that treat the script as a gate function.
run_checks = evaluate_readiness


def render_json(report: Mapping[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)


def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_markdown(report: Mapping[str, Any]) -> str:
    summary = report.get("summary", {})
    checks = report.get("checks", [])
    overall_labels = {"pass": "通过", "warn": "存在未就绪项", "fail": "存在阻断项"}
    overall = str(report.get("overall_status", "warn"))
    lines = [
        "# 银行业投产前安全与合规就绪报告",
        "",
        f"- 生成时间（UTC）：{report.get('generated_at', '')}",
        f"- 环境：{report.get('environment', '')}",
        f"- 总体状态：**{overall}（{overall_labels.get(overall, overall)}）**",
        f"- 达到投产就绪：**{'true' if report.get('ready') else 'false'}**",
        f"- 严格模式：{'true' if report.get('strict') else 'false'}",
        "- 说明：外部基础设施仅核验配置/插件契约状态，不联网探活，也不把未接入项计为通过。",
        "",
        "## 汇总",
        "",
        "| 状态 | 数量 |",
        "|---|---:|",
        f"| pass | {summary.get('pass', 0)} |",
        f"| configured | {summary.get('configured', 0)} |",
        f"| warn | {summary.get('warn', 0)} |",
        f"| fail | {summary.get('fail', 0)} |",
        f"| unconfigured | {summary.get('unconfigured', 0)} |",
        f"| 合计 | {summary.get('total', len(checks))} |",
        "",
        "## 检查明细",
        "",
        "| 分组 | 检查项 | 状态 | 结论 |",
        "|---|---|---|---|",
    ]
    group_labels = {
        "secrets": "生产密钥",
        "gates": "合规门禁",
        "external": "外部基建",
        "database": "数据库",
        "audit": "审计链",
        "worm": "WORM 归档",
    }
    for check in checks:
        lines.append(
            "| {group} | {title} | {status} | {message} |".format(
                group=_md_cell(group_labels.get(check.get("group"), check.get("group", ""))),
                title=_md_cell(check.get("title", "")),
                status=_md_cell(check.get("status", "")),
                message=_md_cell(check.get("message", "")),
            )
        )
    unresolved = report.get("unresolved", [])
    lines.extend(["", "## 未就绪项", ""])
    if unresolved:
        lines.extend(f"- `{item}`" for item in unresolved)
    else:
        lines.append("- 无")
    return "\n".join(lines) + "\n"


def render_report(report: Mapping[str, Any], output_format: str) -> str:
    if output_format == "json":
        return render_json(report)
    if output_format == "markdown":
        return render_markdown(report)
    raise ValueError(f"unsupported output format: {output_format}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="AETHER-OPS 银行业投产前安全与合规就绪自检（离线运行，不调用外部基建）"
    )
    parser.add_argument("--format", choices=FORMATS, default="markdown", help="报告输出格式（默认 markdown）")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="严格退出码：只要存在 fail/warn/unconfigured 或未配置项即返回 1",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    settings_obj: Any | None = None,
    session_factory: Callable[[], Any] | None = None,
    archive_dir: str | Path | None = None,
    cipher_status: Mapping[str, Any] | None = None,
    secret_status: Mapping[str, Any] | None = None,
    ldap_dependency_available: bool | None = None,
) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    report = evaluate_readiness(
        settings_obj,
        strict=bool(args.strict),
        session_factory=session_factory,
        archive_dir=archive_dir,
        cipher_status=cipher_status,
        secret_status=secret_status,
        ldap_dependency_available=ldap_dependency_available,
    )
    print(render_report(report, args.format))
    if args.strict:
        return 0 if report["ready"] else 1
    return 1 if int(report["summary"]["fail"]) > 0 else 0


if __name__ == "__main__":
    sys.exit(main())

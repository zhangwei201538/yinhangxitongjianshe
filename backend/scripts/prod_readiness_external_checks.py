"""External integration contract checks without remote network probes."""

from __future__ import annotations

import importlib.util
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from backend.scripts.prod_readiness_common import _check, _exception_summary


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

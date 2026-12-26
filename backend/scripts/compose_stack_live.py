"""Transport-independent live HTTP, Redis and Celery acceptance checks."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from backend.scripts.compose_stack_common import (
    COMPOSE_RELATIVE,
    SUBSYSTEM_ALIASES,
    SUBSYSTEM_BY_KEY,
    SUBSYSTEM_KEYS,
    CheckResult,
    CheckStatus,
)
from backend.scripts.compose_stack_transport import (
    CommandResult,
    LiveTransport,
    ProbeError,
    ProbeUnavailable,
)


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

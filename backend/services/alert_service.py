import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import smtplib
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime
from email.mime.text import MIMEText
from typing import Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.correlation import correlation_headers
from backend.core.resilience import get_circuit_breaker
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import AlertEvent, AlertRule, NotificationChannel, NotificationOutbox, ServerAsset
from backend.schemas.schemas import ALERT_METRICS, ALERT_OPERATORS
from backend.services import alert_delivery

logger = logging.getLogger("uvicorn.error")

# Explicit metric -> ServerAsset attribute mapping. Alert rules must never
# dereference arbitrary attribute names from the database.
_METRIC_ATTRS = {
    "cpu_usage": "cpu_usage",
    "mem_usage": "mem_usage",
    "disk_usage": "disk_usage",
    "load_avg": "load_avg",
}

_HTTP_CHANNEL_TYPES = ("dingtalk", "wecom", "webhook", "feishu")
OUTBOX_MAX_ATTEMPTS = 3
OUTBOX_RETRY_BASE_SECONDS = 5.0
OUTBOX_RETRY_MAX_SECONDS = 300.0
OUTBOX_CLAIM_TIMEOUT_SECONDS = 300.0
OUTBOX_BATCH_SIZE = 200
_ACTIVE_EVENT_STATUSES = ("firing", "acknowledged")


@dataclass(frozen=True)
class SMSMessage:
    """Immutable payload handed to an explicitly registered SMS provider SPI."""

    provider: str
    phone: str
    template: str
    text: str
    api_key: str = field(repr=False)


SMSProvider = Callable[[SMSMessage], Tuple[bool, str]]
_SMS_PROVIDERS: Dict[str, SMSProvider] = {}


def register_sms_provider(name: str, sender: SMSProvider) -> None:
    """Register a real SMS provider implementation for the given provider name.

    The repository ships no vendor client. Deployments (or isolated tests) must
    explicitly inject one; an unregistered provider never reports fake success.
    """
    normalized = str(name or "").strip().lower()
    if not normalized:
        raise ValueError("SMS provider 名称不能为空")
    if not callable(sender):
        raise TypeError("SMS provider 必须是可调用对象")
    _SMS_PROVIDERS[normalized] = sender


def unregister_sms_provider(name: str) -> None:
    """Remove a previously registered provider implementation (primarily for tests)."""
    _SMS_PROVIDERS.pop(str(name or "").strip().lower(), None)


# In-memory sustained-breach tracker keyed by (rule_id, asset_id) -> first breach UTC time.
_pending_breaches: Dict[Tuple[int, int], datetime] = {}


def clear_pending_alert_state() -> None:
    """Reset in-memory sustained-breach state (primarily for isolated tests)."""
    _pending_breaches.clear()


def _cleanup_orphaned_breaches(valid_rule_ids: set, valid_asset_ids: set) -> None:
    """Drop tracker entries whose rule/asset was deleted, avoiding unbounded growth."""
    for key in list(_pending_breaches):
        if key[0] not in valid_rule_ids or key[1] not in valid_asset_ids:
            _pending_breaches.pop(key, None)


def _compare(value: float, operator: str, threshold: float) -> bool:
    if operator not in ALERT_OPERATORS:
        raise ValueError(f"不支持的比较运算符: {operator!r}")
    if operator == ">":
        return value > threshold
    if operator == ">=":
        return value >= threshold
    if operator == "<":
        return value < threshold
    if operator == "<=":
        return value <= threshold
    return abs(value - threshold) < 1e-6


def _read_metric(asset: ServerAsset, metric: str) -> float:
    """Resolve a rule metric to a numeric value, raising on unsupported metrics."""
    if metric == "offline":
        return 1.0 if asset.status == "offline" else 0.0
    # 状态 unknown 表示远程采集失败，资产上的指标是旧值/占位值：
    # 不参与 cpu/mem/disk/load 规则评估，避免误报与误恢复（offline 规则不受影响）。
    if asset.status == "unknown":
        raise ValueError("资产状态为 unknown（远程采集失败），跳过该指标评估")
    attr = _METRIC_ATTRS.get(metric)
    if attr is None or metric not in ALERT_METRICS:
        raise ValueError(f"不支持的告警指标: {metric!r}")
    raw = getattr(asset, attr, None)
    try:
        return float(raw or 0.0)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"指标 {metric} 取值无法转换为数值: {raw!r}") from exc


def _dingtalk_signed_url(url: str, secret: str) -> str:
    """Append DingTalk timestamp/sign query params (official robot signing algorithm)."""
    timestamp = str(int(time.time() * 1000))
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256).digest()
    sign = base64.b64encode(digest).decode("utf-8")
    parsed = urlparse(url)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    query.extend([("timestamp", timestamp), ("sign", sign)])
    return urlunparse(parsed._replace(query=urlencode(query)))


def _feishu_signature(timestamp: str, secret: str) -> str:
    """Official Feishu bot signature: HMAC-SHA256(key="<timestamp>\\n<secret>", msg="")."""
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def _interpret_http_response(resp) -> Tuple[bool, str]:
    """A 2xx is only a success unless the JSON body carries a non-zero `errcode`."""
    status = resp.status_code
    try:
        body = resp.json()
    except Exception:
        body = None
    has_errcode = isinstance(body, dict) and "errcode" in body
    errcode = body.get("errcode") if has_errcode else None
    errmsg = body.get("errmsg", "") if has_errcode else ""

    if not 200 <= status < 300:
        detail = f"HTTP {status}"
        if has_errcode:
            detail += f" errcode={errcode} errmsg={errmsg}"
        return False, detail
    if has_errcode and errcode != 0:
        return False, f"HTTP {status} errcode={errcode} errmsg={errmsg}"
    return True, f"HTTP {status}"


def _interpret_feishu_response(resp) -> Tuple[bool, str]:
    """Feishu contract: HTTP 2xx is success; non-2xx is failure."""
    status = resp.status_code
    if 200 <= status < 300:
        return True, f"HTTP {status}"
    return False, f"HTTP {status}"


def _is_demo_placeholder(ctype: str, url: str, smtp_host: str) -> bool:
    """Legacy demo/placeholder targets, now only eligible for dry-run in DEMO_MODE."""
    if ctype == "email":
        return not smtp_host or ".internal" in smtp_host.lower()
    return not url or "demo_" in url.lower() or ".internal" in url.lower()


_FEISHU_PLACEHOLDER_MARKERS = (
    "demo_",
    "demo-",
    "your-webhook",
    "your_webhook",
    "replace-with",
    "placeholder",
    "changeme",
    "xxxx",
)


def _normalize_sms_provider(value: object) -> str:
    return str(value or "").strip().lower()


def _is_feishu_placeholder_url(url: str) -> bool:
    """Reject documented/demo placeholders; allowlisted enterprise ``.internal`` stays usable."""
    raw = (url or "").strip()
    if not raw:
        return True
    low = raw.lower()
    if any(marker in low for marker in _FEISHU_PLACEHOLDER_MARKERS):
        return True
    try:
        parsed = urlparse(raw)
        host = parsed.hostname or ""
        port = parsed.port or (443 if (parsed.scheme or "").lower() == "https" else 80)
    except ValueError:
        return True
    if host == "invalid" or host.endswith(".invalid"):
        return True
    token = parsed.path.rstrip("/").rsplit("/", 1)[-1].lower()
    if (
        token in {"demo", "test", "token", "webhook", "placeholder", "xxxx", "xxxxxx"}
        or token.startswith(("demo_", "demo-", "your_", "your-", "replace-", "test_", "test-"))
        or (bool(token) and set(token) <= {"x"})
    ):
        return True
    if not _is_demo_placeholder("feishu", raw, ""):
        return False
    return not _host_port_in_allowlist(host, port, settings.WEBHOOK_ALLOWED_HOSTS)


def _sms_missing_fields(cfg: Dict) -> List[str]:
    return [
        key
        for key in ("provider", "phone", "template")
        if not str(cfg.get(key) or "").strip()
    ]


def _sms_runtime_issue(provider: str) -> Optional[str]:
    """Return an explicit readiness error shared by config validation and dispatch."""
    configured = _normalize_sms_provider(getattr(settings, "SMS_PROVIDER", ""))
    if not configured:
        return "SMS 未配置：缺少 OPS_SMS_PROVIDER"
    api_key = str(getattr(settings, "SMS_API_KEY", "") or "").strip()
    if not api_key:
        return "SMS 未配置：缺少 OPS_SMS_API_KEY"
    if provider != configured:
        return f"SMS 渠道 provider={provider!r} 与 OPS_SMS_PROVIDER={configured!r} 不一致"
    return None


def validate_notification_channel_config(channel_type: str, config: Dict) -> Tuple[bool, str]:
    """Type-specific channel config validation shared with the channel API.

    Legacy types keep their historical permissive config contract. Feishu requires
    a real ``webhook_url``; SMS requires all three channel fields plus a selected
    runtime provider/key. Provider SPI implementation readiness is checked only
    at dispatch time, so a configured channel can still be saved for later wiring.
    """
    ctype = str(channel_type or "").strip().lower()
    if not isinstance(config, dict):
        return False, "config 必须是 JSON 对象"
    if ctype == "feishu":
        raw_url = config.get("webhook_url")
        url = str(raw_url).strip() if raw_url is not None else ""
        if not url:
            return False, "飞书渠道必须配置 webhook_url"
        if _is_feishu_placeholder_url(url):
            return False, "飞书 webhook_url 不能使用演示/占位地址"
        try:
            parsed = urlparse(url)
            scheme = (parsed.scheme or "").lower()
            hostname = parsed.hostname or ""
            port = parsed.port
        except ValueError:
            return False, "飞书 webhook_url 格式无效"
        if not hostname or (port is not None and not 1 <= port <= 65535):
            return False, "飞书 webhook_url 格式无效"
        scheme_allowed = scheme == "https" or (
            scheme == "http"
            and settings.ALLOW_INSECURE_WEBHOOK_DEV
            and not settings.is_production()
        )
        if not scheme_allowed:
            return False, "飞书 webhook_url 仅支持 https 协议（本地开发例外需显式开启开关）"
        return True, ""
    if ctype == "sms":
        missing = _sms_missing_fields(config)
        if missing:
            return False, "SMS 渠道配置缺少必填字段: " + ", ".join(missing)
        provider = _normalize_sms_provider(config.get("provider"))
        issue = _sms_runtime_issue(provider)
        if issue:
            return False, issue
        return True, ""
    return True, ""


def _resolve_host_addresses(hostname: str, port: int) -> List[str]:
    """Resolve every A/AAAA record for SSRF validation (patchable in tests)."""
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


_ALWAYS_BLOCKED_ADDRESSES = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("fd00:ec2::254"),
}


def _is_prohibited_address(raw: str, *, allow_private: bool = False) -> bool:
    """Reject any address that is not a globally routable public address.

    `is_global` covers loopback/private/link-local/reserved/unspecified as well
    as CGNAT shared space (`100.64.0.0/10`) and cloud metadata (`169.254.169.254`).
    Multicast is explicitly rejected too: global-scope multicast (`224.0.0.1`)
    reports `is_global == True` but is never a valid notification target.
    IPv4-mapped IPv6 addresses are unwrapped first so `::ffff:127.0.0.1` cannot
    bypass the IPv4 checks.
    """
    address = ipaddress.ip_address(raw)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    # Link-local/metadata/multicast/unspecified/reserved are never valid outbound targets,
    # even for explicitly allowlisted enterprise hosts.
    if (
        address in _ALWAYS_BLOCKED_ADDRESSES
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address.is_reserved
    ):
        return True
    if allow_private:
        # Exact allowlist match: enterprise private/loopback destinations are permitted,
        # while the always-blocked classes above remain forbidden.
        return False
    if isinstance(address, ipaddress.IPv4Address):
        # Version-independent CGNAT guard (older Python releases disagree on
        # whether 100.64.0.0/10 counts as global).
        if address in ipaddress.ip_network("100.64.0.0/10"):
            return True
    return bool(not address.is_global)


def _host_port_in_allowlist(hostname: str, port: int, entries: Sequence[str]) -> bool:
    """Match exact host entries (optionally ``host:port``) from an explicit allowlist."""
    target_host = (hostname or "").strip().strip("[]").lower()
    if not target_host:
        return False
    try:
        target_port = int(port)
    except (TypeError, ValueError):
        return False
    for raw in entries or ():
        entry = str(raw).strip().lower()
        if not entry:
            continue
        entry_host = entry
        entry_port: Optional[int] = None
        if entry.startswith("["):
            end = entry.find("]")
            if end > 0:
                entry_host = entry[1:end]
                rest = entry[end + 1 :]
                if rest.startswith(":") and rest[1:].isdigit():
                    entry_port = int(rest[1:])
        elif entry.count(":") == 1:
            maybe_host, maybe_port = entry.rsplit(":", 1)
            if maybe_port.isdigit():
                entry_host, entry_port = maybe_host, int(maybe_port)
        entry_host = entry_host.strip("[]")
        if target_host == entry_host and (entry_port is None or entry_port == target_port):
            return True
    return False


def _order_addresses(addresses: Sequence[str]) -> List[str]:
    """Keep only validated addresses, IPv4 first (dual-stack fallback order).

    On IPv4-only networks dialing an AAAA record fails with `Network is
    unreachable`; trying the A records first avoids that path, while the
    remaining addresses still act as fallbacks for IPv6-only targets.
    """
    v4: List[str] = []
    v6: List[str] = []
    for raw in addresses:
        value = str(raw)
        if value in v4 or value in v6:
            continue
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            continue
        (v4 if isinstance(address, ipaddress.IPv4Address) else v6).append(value)
    return [*v4, *v6]


def _validate_public_target(
    hostname: str, port: int, kind: str, *, allow_private: bool = False
) -> Tuple[bool, str, Optional[List[str]]]:
    """SSRF guard: the target must resolve exclusively to public addresses.

    Returns every validated address so the caller can pin the connection to
    one of them instead of resolving the hostname a second time
    (DNS-rebinding TOCTOU). IPv4 addresses come first so dual-stack targets
    still work on IPv4-only networks; the rest are connection fallbacks.
    """
    host = (hostname or "").strip().strip("[]")
    if not host:
        return False, f"{kind} 目标不能为空", None
    try:
        addresses = _resolve_host_addresses(host, int(port))
    except Exception:
        # Do not echo the resolver exception (may contain internal DNS details).
        return False, f"{kind} 目标无法解析（仅允许公网地址）", None
    if not addresses:
        return False, f"{kind} 目标无法解析（仅允许公网地址）", None
    for raw in addresses:
        try:
            prohibited = _is_prohibited_address(raw, allow_private=allow_private)
        except ValueError:
            prohibited = True
        if prohibited:
            return False, f"{kind} 目标地址不允许（仅允许公网地址或显式 allowlist 的内网目标）", None
    ordered = _order_addresses(addresses)
    if not ordered:
        return False, f"{kind} 目标无法解析（仅允许公网地址）", None
    return True, "", ordered


def _validate_webhook_url(url: str) -> Tuple[bool, str, Optional[Tuple[str, str, int, List[str]]]]:
    """Validate scheme + resolved addresses before any outbound webhook request.

    The returned tuple contains (scheme, hostname, port, validated_ips) so the
    request can be pinned to a validated address and fall back to the others.
    """
    try:
        parsed = urlparse(url)
        scheme = (parsed.scheme or "").lower()
        hostname = parsed.hostname or ""
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        return False, "Webhook URL 格式无效", None
    scheme_allowed = scheme == "https" or (
        scheme == "http"
        and settings.ALLOW_INSECURE_WEBHOOK_DEV
        and not settings.is_production()
    )
    if not scheme_allowed:
        return False, "Webhook URL 仅支持 https 协议（本地开发例外需显式开启开关）", None
    allowlisted = _host_port_in_allowlist(hostname, port, settings.WEBHOOK_ALLOWED_HOSTS)
    ok, reason, ips = _validate_public_target(
        hostname, port, "Webhook", allow_private=allowlisted
    )
    if not ok or not ips:
        return False, reason, None
    return True, "", (scheme, hostname, port, ips)


def _pinned_url(url: str, scheme: str, ip: str, port: int) -> str:
    """Replace the URL host with the already-validated IP (no second DNS lookup).

    Any `user:password@` userinfo from the original webhook URL is preserved so
    Basic-auth webhooks keep working; httpx turns it into an Authorization header.
    """
    parsed = urlparse(url)
    default_port = 443 if scheme == "https" else 80
    host_literal = f"[{ip}]" if ":" in ip else ip
    userinfo = ""
    if "@" in parsed.netloc:
        userinfo = parsed.netloc.rsplit("@", 1)[0] + "@"
    netloc = userinfo + (host_literal if port == default_port else f"{host_literal}:{port}")
    return urlunparse(parsed._replace(netloc=netloc, fragment=""))


class ResponseTooLargeError(RuntimeError):
    """Webhook response exceeded the configured byte budget."""


class _BoundedResponse:
    def __init__(self, status_code: int, content: bytes, headers=None) -> None:
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}

    def json(self):
        import json as _json

        return _json.loads(self.content.decode("utf-8", errors="replace"))


def _post_json_pinned(
    url: str,
    payload: Dict,
    *,
    scheme: str,
    hostname: str,
    port: int,
    ip: str,
    fallback_ips: Sequence[str] = (),
) -> httpx.Response:
    """POST JSON to a validated IP while preserving Host and TLS SNI.

    The URL contains the IP literal, so httpx/httpcore never performs another
    DNS lookup between validation and connection (DNS-rebinding safe). TLS
    still validates the certificate against the original hostname through
    httpcore's `sni_hostname` extension. Only connect-phase failures (e.g.
    dialing an AAAA record on an IPv4-only network) fall back to the remaining
    validated addresses: a read timeout is NOT retried, because the peer may
    already have received the POST.
    """
    default_port = 443 if scheme == "https" else 80
    host_literal = f"[{hostname}]" if ":" in hostname else hostname
    host_header = host_literal if port == default_port else f"{host_literal}:{port}"
    extensions = {"sni_hostname": hostname} if scheme == "https" else {}
    last_exc: Optional[Exception] = None
    max_bytes = max(1, int(settings.WEBHOOK_MAX_RESPONSE_BYTES))
    timeout = float(max(1, int(settings.WEBHOOK_TIMEOUT_SECONDS)))
    for candidate in (ip, *fallback_ips):
        try:
            with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
                pinned = _pinned_url(url, scheme, candidate, port)
                # The real client streams the response so an oversized body is never buffered
                # unbounded in memory. Lightweight test doubles may only implement post().
                if hasattr(client, "stream") and hasattr(client, "_transport"):
                    with client.stream(
                        "POST",
                        pinned,
                        json=payload,
                        headers=correlation_headers({"Host": host_header}),
                        extensions=extensions,
                    ) as response:
                        chunks = bytearray()
                        for chunk in response.iter_bytes():
                            chunks.extend(chunk)
                            if len(chunks) > max_bytes:
                                raise ResponseTooLargeError("webhook response exceeded size limit")
                        return _BoundedResponse(
                            response.status_code, bytes(chunks), getattr(response, "headers", {})
                        )
                response = client.post(
                    pinned,
                    json=payload,
                    headers=correlation_headers({"Host": host_header}),
                    extensions=extensions,
                )
                content = getattr(response, "content", None)
                if content is not None and len(content) > max_bytes:
                    raise ResponseTooLargeError("webhook response exceeded size limit")
                return response
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            # Only failures before an HTTP exchange may be retried on another
            # validated IP; a ReadTimeout means the peer may already have the
            # POST and must not be sent a duplicate.
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("没有可用的校验地址")


def _sanitize_header_value(value: object) -> str:
    """Remove CR/LF so rule-controlled names cannot inject mail headers."""
    return str(value).replace("\r", "").replace("\n", "").strip()


def _normalize_recipients(raw: object) -> List[str]:
    """Accept a list or a comma/semicolon-separated string (legacy configs)."""
    if isinstance(raw, str):
        parts: List[object] = [p for p in raw.replace(";", ",").split(",")]
    elif isinstance(raw, (list, tuple)):
        parts = list(raw)
    else:
        parts = []
    return [value for value in (_sanitize_header_value(p) for p in parts) if value]



def _safe_dispatch_error(exc: Exception) -> str:
    """Avoid exposing raw socket/DNS/internal network details in API responses."""
    return f"发送失败（{type(exc).__name__}）"


def _format_utc(dt: Optional[datetime]) -> str:
    """统一的中文时间展示：naive UTC 明确标注 UTC，避免值班人员误读。"""
    if dt is None:
        return "未知"
    return dt.strftime("%Y-%m-%d %H:%M:%S") + " UTC"


def _format_duration_cn(seconds: float) -> str:
    """把秒数格式化为中文时长，例如 1 天 2 小时 3 分 4 秒。"""
    total = max(0, int(round(seconds)))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts: List[str] = []
    if days:
        parts.append(f"{days} 天")
    if hours:
        parts.append(f"{hours} 小时")
    if minutes:
        parts.append(f"{minutes} 分钟")
    if secs or not parts:
        parts.append(f"{secs} 秒")
    return " ".join(parts)


def _had_successful_trigger_dispatch(dispatch_status: str) -> bool:
    """触发阶段至少有一个渠道发送成功（格式如 `已分发: 钉钉(OK), 邮件(FAIL)`）。

    只有满足该条件才发恢复通知，避免出现“只有恢复、没有告警”的通知。
    """
    return "(OK)" in (dispatch_status or "")


def _enabled_rule_channels(db: Session, rule: AlertRule) -> List[NotificationChannel]:
    """Resolve direct and routed channels immediately before creating delivery work."""
    from backend.obs_collab.unified import effective_rule_channels

    return effective_rule_channels(db, rule)


def enqueue_event_notifications(
    db: Session,
    event: AlertEvent,
    channels: Sequence[NotificationChannel],
    *,
    title: str,
    message: str,
    kind: str = "trigger",
    now: Optional[datetime] = None,
) -> int:
    return alert_delivery.enqueue_event_notifications(
        db,
        event,
        channels,
        title=title,
        message=message,
        kind=kind,
        now=now,
        max_attempts=OUTBOX_MAX_ATTEMPTS,
    )


def close_alert_rule_events(
    db: Session,
    rule: AlertRule,
    *,
    reason: str,
    now: Optional[datetime] = None,
) -> int:
    return alert_delivery.close_alert_rule_events(db, rule, reason=reason, now=now)


def resolve_secret_expiry_events(
    db: Session,
    asset_id: int,
    *,
    reason: str,
    now: Optional[datetime] = None,
) -> int:
    return alert_delivery.resolve_secret_expiry_events(db, asset_id, reason=reason, now=now)


def _has_successful_trigger(db: Session, event: AlertEvent) -> bool:
    return alert_delivery.has_successful_trigger(db, event)


def refresh_event_delivery_status(db: Session, event: AlertEvent) -> None:
    alert_delivery.refresh_event_delivery_status(db, event)


def process_notification_outbox(db: Session, *, now: Optional[datetime] = None) -> List[dict]:
    return alert_delivery.process_notification_outbox(
        db,
        dispatch=dispatch_notification,
        now=now,
        retry_base_seconds=OUTBOX_RETRY_BASE_SECONDS,
        retry_max_seconds=OUTBOX_RETRY_MAX_SECONDS,
        claim_timeout_seconds=OUTBOX_CLAIM_TIMEOUT_SECONDS,
        batch_size=OUTBOX_BATCH_SIZE,
    )


def _notify_with_retry(
    fn, *, max_attempts: int = 2, retry_delay: float = 0.1, breaker_name: Optional[str] = None
) -> Tuple[bool, str]:
    """Run a channel send with bounded retry for transient connect/5xx failures."""
    breaker = (
        get_circuit_breaker(
            breaker_name,
            failure_threshold=settings.WEBHOOK_CIRCUIT_FAILURE_THRESHOLD,
            recovery_timeout=float(settings.WEBHOOK_CIRCUIT_RECOVERY_SECONDS),
        )
        if breaker_name
        else None
    )
    last_info = ""
    for attempt in range(max_attempts):
        if breaker is not None and not breaker.allow_request():
            return False, "下游 Webhook 熔断中，已跳过本次发送"
        try:
            ok, info = fn()
        except (httpx.ConnectError, httpx.ConnectTimeout, OSError, smtplib.SMTPException) as exc:
            if breaker is not None:
                breaker.record_failure()
            last_info = _safe_dispatch_error(exc)
            if attempt + 1 < max_attempts:
                time.sleep(retry_delay)
                continue
            return False, last_info
        except Exception as exc:
            # Never retry ReadTimeout (peer may already have processed POST) or unexpected bugs.
            if breaker is not None:
                breaker.record_failure()
            return False, _safe_dispatch_error(exc)
        if ok:
            if breaker is not None:
                breaker.record_success()
            return True, info
        last_info = info
        # Retry only on transient 5xx responses, not 4xx / API errcode / config / SSRF errors.
        if info.startswith("HTTP 5") and attempt + 1 < max_attempts:
            if breaker is not None:
                breaker.record_failure()
            time.sleep(retry_delay)
            continue
        if breaker is not None and not info.startswith("HTTP 5"):
            breaker.record_success()
        return False, info
    return False, last_info


def notify_alert_resolved(
    db: Session,
    event: AlertEvent,
    *,
    rule: Optional[AlertRule] = None,
    resolved_at: Optional[datetime] = None,
    current_value: Optional[float] = None,
    manual_by: Optional[str] = None,
    process: bool = True,
) -> None:
    """Persist idempotent recovery work while preserving the legacy display contract."""
    try:
        if rule is None and event.rule_id is not None:
            rule = db.query(AlertRule).filter(AlertRule.id == event.rule_id).first()
        alert_delivery.cancel_event_outbox(db, event.id, kind="trigger", reason="事件已关闭，停止触发通知重试")
        if rule is None:
            if process:
                db.commit()
            return
        if not bool(getattr(rule, "notify_on_resolve", True)):
            if process:
                db.commit()
            return
        if not _has_successful_trigger(db, event):
            if process:
                db.commit()
            return

        resolved = resolved_at or event.resolved_at or utc_now()
        fired = event.fired_at
        duration = (resolved - fired).total_seconds() if fired else 0.0
        value = event.current_value if current_value is None else current_value
        unit = "%" if event.metric in ("cpu_usage", "mem_usage", "disk_usage") else ""
        origin = f"由 {manual_by} 手动关闭" if manual_by else "条件已恢复正常，自动恢复"
        title = f"[已恢复] {event.rule_name or rule.name} - {event.hostname}"
        message = (
            f"节点: {event.hostname}\n"
            f"指标: {event.metric}\n"
            f"当前值: {value}{unit} (阈值 {rule.operator} {event.threshold}{unit})\n"
            f"触发时间: {_format_utc(fired)}\n"
            f"恢复时间: {_format_utc(resolved)}\n"
            f"持续时长: {_format_duration_cn(duration)}\n"
            f"关闭方式: {origin}"
        )

        channels = _enabled_rule_channels(db, rule)
        enqueue_event_notifications(
            db,
            event,
            channels,
            title=title,
            message=message,
            kind="resolved",
            now=resolved,
        )
        existing_resolve = (
            db.query(NotificationOutbox.id)
            .filter(NotificationOutbox.event_id == event.id, NotificationOutbox.kind == "resolved")
            .first()
        )
        if not channels and existing_resolve is None:
            base = (event.dispatch_status or "").split("；恢复通知:", 1)[0]
            line = "恢复通知: 无可用渠道（未绑定或已停用）"
            event.dispatch_status = f"{base}；{line}" if base else line
        if process:
            db.commit()
            process_notification_outbox(db, now=resolved)
    except Exception:
        logger.error("恢复通知处理失败 event=%s", getattr(event, "id", "?"), exc_info=True)
        if process:
            db.rollback()
        else:
            raise


class _PinnedSMTP_SSL(smtplib.SMTP_SSL):
    """SMTP_SSL that dials validated IPs but keeps the hostname for SNI."""

    def __init__(
        self, host: str, port: int, *, resolved_ip: str, fallback_ips: Sequence[str] = (), **kwargs
    ):
        self._resolved_ips = [resolved_ip, *fallback_ips]
        super().__init__(host, port, **kwargs)

    def _get_socket(self, host, port, timeout):
        last_exc: Optional[Exception] = None
        for ip in self._resolved_ips:
            try:
                return super()._get_socket(ip, port, timeout)
            except Exception as exc:  # noqa: BLE001 - try the next validated address
                last_exc = exc
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("没有可用的校验地址")


def _dispatch_sms(cfg: Dict, title: str, message: str) -> Tuple[bool, str]:
    """Honest SMS dispatch: configured env + fields + injected SPI are all required."""
    missing = _sms_missing_fields(cfg)
    if missing:
        return False, "SMS 渠道配置缺少必填字段: " + ", ".join(missing)
    provider = _normalize_sms_provider(cfg.get("provider"))
    issue = _sms_runtime_issue(provider)
    if issue:
        return False, issue
    sender = _SMS_PROVIDERS.get(provider)
    if sender is None:
        return (
            False,
            f"SMS 已配置 OPS_SMS_PROVIDER={provider!r}，但未接入真实 provider SPI 实现，未发送",
        )
    sms = SMSMessage(
        provider=provider,
        phone=str(cfg.get("phone") or "").strip(),
        template=str(cfg.get("template") or "").strip(),
        text=f"{title}\n{message}",
        api_key=str(settings.SMS_API_KEY).strip(),
    )
    try:
        result = sender(sms)
    except Exception as exc:
        return False, _safe_dispatch_error(exc)
    if not isinstance(result, tuple) or len(result) != 2 or not isinstance(result[0], bool):
        return False, "SMS provider SPI 返回格式无效"
    ok, info = result
    detail = str(info).strip()
    if not detail:
        detail = "SMS OK" if ok else "SMS 发送失败"
    return ok, detail


def dispatch_notification(channel: NotificationChannel, title: str, message: str) -> Tuple[bool, str]:
    """
    Dispatch alert to Webhook / DingTalk / WeCom / Feishu / Email / SMS.

    Delivery is only reported as successful when the HTTP response is 2xx (and,
    for robot APIs, `errcode == 0`). Dry-run "success" is strictly limited to
    legacy channels in OPS_SEED_DEMO; Feishu placeholders and all SMS paths never
    fabricate success. SMS additionally requires a registered real provider SPI.
    """
    try:
        cfg = json.loads(channel.config_json or "{}")
        if not isinstance(cfg, dict):
            cfg = {}
    except Exception:
        cfg = {}

    ctype = (channel.channel_type or "").lower()
    if ctype == "feishu":
        url = str(cfg.get("webhook_url") or "").strip()
    else:
        url = str(cfg.get("webhook_url") or cfg.get("url") or "").strip()
    smtp_host = str(cfg.get("smtp_host") or "").strip()

    if ctype not in ("email", *_HTTP_CHANNEL_TYPES, "sms"):
        return False, f"不支持的通知渠道类型: {ctype}"

    if ctype == "sms":
        # Never enter the legacy OPS_SEED_DEMO simulation branch for SMS.
        return _dispatch_sms(cfg, title, message)

    if ctype == "feishu":
        if not url:
            return False, "未配置飞书 webhook_url，无法发送 feishu 通知"
        if _is_feishu_placeholder_url(url):
            return False, "飞书 webhook_url 是演示/占位地址，已拒绝发送"

    if settings.SEED_DEMO and _is_demo_placeholder(ctype, url, smtp_host):
        if ctype == "email":
            return True, f"[模拟邮件发送成功] {channel.name} -> {cfg.get('recipients', [])}"
        return True, f"[模拟分发成功:{ctype}] {channel.name}"

    if ctype == "email":
        if not smtp_host:
            return False, "未配置 SMTP 服务器 (smtp_host)，无法发送邮件"
        try:
            smtp_port = int(cfg.get("smtp_port", 465))
        except (TypeError, ValueError):
            return False, "SMTP 端口无效"
        try:
            allowed_ports = {int(p) for p in settings.SMTP_ALLOWED_PORTS}
        except (TypeError, ValueError):
            allowed_ports = set()
        if smtp_port not in allowed_ports:
            return False, "SMTP 端口不在 OPS_SMTP_ALLOWED_PORTS 允许列表"
        smtp_allowlisted = _host_port_in_allowlist(
            smtp_host, smtp_port, settings.SMTP_ALLOWED_HOSTS
        )
        ok, reason, resolved_ips = _validate_public_target(
            smtp_host, smtp_port, "SMTP", allow_private=smtp_allowlisted
        )
        if not ok or not resolved_ips:
            return False, reason
        try:
            msg = MIMEText(message, "plain", "utf-8")
            msg["Subject"] = _sanitize_header_value(title)
            sender = _sanitize_header_value(cfg.get("sender") or "") or "alert@aether-ops.io"
            recipients = _normalize_recipients(cfg.get("recipients", []))
            msg["From"] = sender
            msg["To"] = ", ".join(recipients)
            # Dial the validated IPs; TLS SNI/validation still uses smtp_host.
            smtp_target = {"resolved_ip": resolved_ips[0]}
            if len(resolved_ips) > 1:
                smtp_target["fallback_ips"] = resolved_ips[1:]
            with _PinnedSMTP_SSL(
                smtp_host, smtp_port, **smtp_target, timeout=float(max(1, settings.WEBHOOK_TIMEOUT_SECONDS))
            ) as server:
                if cfg.get("username") and cfg.get("password"):
                    server.login(cfg["username"], cfg["password"])
                server.sendmail(sender, recipients, msg.as_string())
            return True, "SMTP OK"
        except (OSError, smtplib.SMTPException) as exc:
            return False, _safe_dispatch_error(exc)
        except Exception as exc:
            return False, _safe_dispatch_error(exc)

    if not url:
        return False, f"未配置 Webhook URL，无法发送 {ctype} 通知"

    ok, reason, target = _validate_webhook_url(url)
    if not ok or target is None:
        return False, reason
    scheme, hostname, port, resolved_ips = target
    pinned_kwargs: Dict = {"scheme": scheme, "hostname": hostname, "port": port, "ip": resolved_ips[0]}
    if len(resolved_ips) > 1:
        pinned_kwargs["fallback_ips"] = resolved_ips[1:]

    if ctype == "dingtalk":
        secret = str(cfg.get("secret") or "").strip()
        if secret:
            url = _dingtalk_signed_url(url, secret)
        payload = {"msgtype": "markdown", "markdown": {"title": title, "text": f"### {title}\n{message}"}}
        # Redirects are never followed automatically: a 3xx counts as failure,
        # so a public URL cannot bounce the request to an internal target.
        return _notify_with_retry(
            lambda: _interpret_http_response(_post_json_pinned(url, payload, **pinned_kwargs)),
            breaker_name=f"webhook:{hostname}",
        )

    if ctype == "wecom":
        payload = {"msgtype": "markdown", "markdown": {"content": f"**{title}**\n{message}"}}
        return _notify_with_retry(
            lambda: _interpret_http_response(_post_json_pinned(url, payload, **pinned_kwargs)),
            breaker_name=f"webhook:{hostname}",
        )

    if ctype == "feishu":
        payload: Dict = {"msg_type": "text", "content": {"text": f"{title}\n{message}"}}
        secret = str(cfg.get("secret") or "").strip()
        if secret:
            timestamp = str(int(time.time()))
            payload["timestamp"] = timestamp
            payload["sign"] = _feishu_signature(timestamp, secret)
        return _notify_with_retry(
            lambda: _interpret_feishu_response(_post_json_pinned(url, payload, **pinned_kwargs)),
            breaker_name=f"webhook:{hostname}",
        )

    payload = {"title": title, "message": message, "timestamp": utc_iso_z(utc_now())}
    return _notify_with_retry(
        lambda: _interpret_http_response(_post_json_pinned(url, payload, **pinned_kwargs)),
        breaker_name=f"webhook:{hostname}",
    )


def evaluate_alert_rule_value(
    db: Session,
    rule: AlertRule,
    value: float,
    *,
    hostname: str,
    now: Optional[datetime] = None,
) -> Tuple[Optional[AlertEvent], bool]:
    """Evaluate a supplied value through the same event/outbox path as scheduler ticks."""
    current = now or utc_now()
    host = (hostname or "ALL")[:128]
    firing = bool(rule.enabled) and _compare(float(value), rule.operator, rule.threshold)
    active = (
        db.query(AlertEvent)
        .filter(
            AlertEvent.rule_id == rule.id,
            AlertEvent.asset_id.is_(None),
            AlertEvent.hostname == host,
            AlertEvent.status.in_(_ACTIVE_EVENT_STATUSES),
        )
        .all()
    )
    event = active[0] if active else None
    if firing:
        if event is None:
            message = f"[{rule.severity.upper()}] {host} {rule.metric} 达到 {value:g} (阈值 {rule.operator} {rule.threshold:g})"
            candidate = AlertEvent(
                rule_id=rule.id,
                rule_name=rule.name,
                asset_id=None,
                hostname=host,
                severity=rule.severity,
                metric=rule.metric,
                current_value=round(float(value), 2),
                threshold=rule.threshold,
                message=message,
                status="firing",
                dispatch_status="",
                fired_at=current,
            )
            try:
                with db.begin_nested():
                    db.add(candidate)
                    db.flush()
                event = candidate
            except IntegrityError:
                event = (
                    db.query(AlertEvent)
                    .filter(
                        AlertEvent.rule_id == rule.id,
                        AlertEvent.asset_id.is_(None),
                        AlertEvent.hostname == host,
                        AlertEvent.status.in_(_ACTIVE_EVENT_STATUSES),
                    )
                    .first()
                )
            if event is candidate:
                enqueue_event_notifications(
                    db,
                    event,
                    _enabled_rule_channels(db, rule),
                    title=f"[{rule.severity.upper()}] {rule.name}",
                    message=f"节点/目标: {host}\n指标: {rule.metric}={value:g} (阈值 {rule.operator} {rule.threshold:g})",
                    now=current,
                )
        else:
            event.current_value = round(float(value), 2)
        db.commit()
    else:
        for item in active:
            item.status = "resolved"
            item.resolved_at = current
            item.message = f"{item.message} [已自动恢复: {rule.metric}={value:g}]"
        db.commit()
        for item in active:
            notify_alert_resolved(
                db,
                item,
                rule=rule,
                resolved_at=current,
                current_value=value,
                process=False,
            )
        db.commit()
    process_notification_outbox(db, now=current)
    return event, firing


def evaluate_alert_rules(db: Session) -> Tuple[List[AlertEvent], List[dict]]:
    """Evaluate canonical rules, persist events/work first, then drain due channel deliveries."""
    now = utc_now()
    rules = db.query(AlertRule).filter(AlertRule.enabled == True).all()  # noqa: E712
    assets = db.query(ServerAsset).all()
    new_events: List[AlertEvent] = []
    skipped_rules: List[dict] = []
    open_events: dict = {}
    for ev in db.query(AlertEvent).filter(AlertEvent.status.in_(_ACTIVE_EVENT_STATUSES)).all():
        open_events.setdefault((ev.rule_id, ev.asset_id), []).append(ev)

    for rule in rules:
        rule_id = rule.id
        rule_name = rule.name
        rule_events: List[AlertEvent] = []
        resolved_any = False
        pending_resolves: List[Tuple[AlertEvent, AlertRule, float]] = []
        popped: List[Tuple[Tuple[int, int], List[AlertEvent]]] = []
        rule_savepoint = None
        try:
            if rule.silenced_until and rule.silenced_until > now:
                continue
            rule_savepoint = db.begin_nested()
            from backend.obs_collab.unified import obs_rule_for_legacy

            obs_rule = obs_rule_for_legacy(db, rule)
            for asset in assets:
                if rule.target_group and rule.target_group != "ALL" and asset.group_name != rule.target_group:
                    continue
                metric = rule.metric
                if metric == "offline":
                    val = 1.0 if asset.status == "offline" else 0.0
                else:
                    if asset.status in ("offline", "unknown"):
                        _pending_breaches.pop((rule.id, asset.id), None)
                        continue
                    val = _read_metric(asset, metric)

                triggered = _compare(val, rule.operator, rule.threshold)
                if not triggered:
                    _pending_breaches.pop((rule.id, asset.id), None)
                    key = (rule.id, asset.id)
                    evs = open_events.pop(key, [])
                    if evs:
                        popped.append((key, evs))
                    for ev in evs:
                        ev.status = "resolved"
                        ev.resolved_at = now
                        ev.message = f"{ev.message} [已自动恢复: {rule.metric}={val:g}]"
                        pending_resolves.append((ev, rule, val))
                        resolved_any = True
                    if evs and obs_rule is not None:
                        obs_rule.state = "ok"
                    continue

                for_seconds = int(getattr(rule, "for_seconds", 0) or 0)
                if for_seconds > 0:
                    first_seen = _pending_breaches.setdefault((rule.id, asset.id), now)
                    if (now - first_seen).total_seconds() < for_seconds:
                        continue
                if open_events.get((rule.id, asset.id)):
                    continue

                unit = "%" if rule.metric in ("cpu_usage", "mem_usage", "disk_usage") else ""
                msg = (
                    f"[{rule.severity.upper()}] {asset.hostname} 节点离线不可达"
                    if rule.metric == "offline"
                    else f"[{rule.severity.upper()}] {asset.hostname} {rule.metric} 达到 {val:.1f}{unit} (阈值 {rule.operator} {rule.threshold}{unit})"
                )
                candidate = AlertEvent(
                    rule_id=rule.id,
                    rule_name=rule.name,
                    asset_id=asset.id,
                    hostname=asset.hostname,
                    severity=rule.severity,
                    metric=rule.metric,
                    current_value=round(val, 2),
                    threshold=rule.threshold,
                    message=msg,
                    status="firing",
                    dispatch_status="",
                    fired_at=now,
                )
                try:
                    with db.begin_nested():
                        db.add(candidate)
                        db.flush()
                except IntegrityError:
                    existing = (
                        db.query(AlertEvent)
                        .filter(
                            AlertEvent.rule_id == rule.id,
                            AlertEvent.asset_id == asset.id,
                            AlertEvent.status.in_(_ACTIVE_EVENT_STATUSES),
                        )
                        .first()
                    )
                    if existing is not None:
                        open_events.setdefault((rule.id, asset.id), []).append(existing)
                    continue
                event = candidate
                open_events.setdefault((rule.id, asset.id), []).append(event)
                rule_events.append(event)
                enqueue_event_notifications(
                    db,
                    event,
                    _enabled_rule_channels(db, rule),
                    title=f"[{rule.severity.upper()}] {rule.name}",
                    message=(
                        f"节点: {asset.hostname} ({asset.ip})\n"
                        f"指标: {rule.metric}={val} (阈值 {rule.operator} {rule.threshold})"
                    ),
                    now=now,
                )
                if obs_rule is not None:
                    obs_rule.state = "firing"
                    obs_rule.last_fired_at = now

            for ev, rule_obj, val in pending_resolves:
                notify_alert_resolved(
                    db,
                    ev,
                    rule=rule_obj,
                    resolved_at=ev.resolved_at,
                    current_value=val,
                    process=False,
                )
            rule_savepoint.commit()
            if rule_events or resolved_any:
                db.commit()
            new_events.extend(rule_events)
        except Exception as exc:
            if rule_savepoint is not None and rule_savepoint.is_active:
                rule_savepoint.rollback()
            for key, evs in popped:
                open_events[key] = evs
            skipped_rules.append({"rule_id": rule_id, "rule_name": rule_name, "error": str(exc)})
            logger.error(
                "告警规则评估失败，已跳过该规则 (id=%s, name=%s): %s",
                rule_id,
                rule_name,
                exc,
                exc_info=not isinstance(exc, ValueError),
            )

    all_rule_ids = {row[0] for row in db.query(AlertRule.id).all()}
    _cleanup_orphaned_breaches(all_rule_ids, {asset.id for asset in assets})
    process_notification_outbox(db, now=now)
    return new_events, skipped_rules

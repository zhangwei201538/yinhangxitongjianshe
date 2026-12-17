"""Harbor / OCI Registry v2 真实适配层。

安全与行为约定（全部在每次调用时读取 ``settings`` 当前值，不缓存环境配置）：

* 主机白名单 ``settings.REGISTRY_ALLOWED_HOSTS``：条目为 ``hostname`` 或
  ``hostname:port``；不带端口的 ``hostname`` 匹配该主机的任意端口。白名单为空时
  以 HTTP 400 拒绝一切真实仓库请求（fail closed）。
* 仅允许 ``http`` / ``https``，禁止 URL 中出现 userinfo（``user:pass@host``）。
  明文 ``http`` 只允许回环地址（localhost / 127.0.0.0/8 / ::1）且仍需显式在白名单中，
  用于本地假仓库测试；其余主机必须使用 HTTPS。
* 每次请求（包括上传 ``Location`` 与 Bearer ``realm``）都重新校验 URL 与白名单。
  不自动跟随 3xx 重定向；上传 Location 指向白名单外主机时直接拒绝，凭据不会外发。
* HTTPS 使用 ``ssl.create_default_context(cafile=REGISTRY_CA_FILE)``（如配置）。
  CA 文件不存在或无效时明确报错，绝不关闭证书校验或主机名校验。HTTP 不构建 TLS 上下文。
* 认证：每个环境使用独立凭据（源仓库只用 source env，目标仓库只用 target env）。
  初始请求使用 Basic；收到 ``401 WWW-Authenticate: Bearer realm=...,service=...,scope=...``
  时向已验证（scheme/白名单）的 realm 用本环境凭据换取 token，再以 Bearer 重试。
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import json
import re
import ssl
import tempfile
import time
import urllib.error
import urllib.request
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application, ImagePromotion, ImageRecord, ReleaseBundle
from backend.models.models import User
from backend.services.release_bundle_service import verify_bundle_integrity

MEDIA_TYPE_DOCKER_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
MEDIA_TYPE_DOCKER_MANIFEST_LIST = "application/vnd.docker.distribution.manifest.list.v2+json"
MEDIA_TYPE_OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
MEDIA_TYPE_OCI_INDEX = "application/vnd.oci.image.index.v1+json"

MANIFEST_ACCEPT_HEADER = ", ".join(
    [
        MEDIA_TYPE_DOCKER_MANIFEST,
        MEDIA_TYPE_OCI_MANIFEST,
        MEDIA_TYPE_DOCKER_MANIFEST_LIST,
        MEDIA_TYPE_OCI_INDEX,
    ]
)
INDEX_MEDIA_TYPES = {MEDIA_TYPE_DOCKER_MANIFEST_LIST, MEDIA_TYPE_OCI_INDEX}
MANIFEST_MEDIA_TYPES = {MEDIA_TYPE_DOCKER_MANIFEST, MEDIA_TYPE_OCI_MANIFEST}

MAX_INDEX_DEPTH = 5
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_TOKEN_RESPONSE_BYTES = 1024 * 1024
CHUNK_SIZE = 1024 * 1024
SPOOL_MEMORY_BYTES = 8 * 1024 * 1024
DEFAULT_TIMEOUT = 30.0

_DIGEST_RE = re.compile(r"^sha256:[0-9a-fA-F]{64}$")
_IMAGE_TAG_RE = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9._\-]{0,127}$")
_REPO_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_AUTH_PARAM_RE = re.compile(r'([A-Za-z0-9_\-]+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^,\s]+))')


# ---------------------------------------------------------------------------------------------
# 配置与 URL 校验
# ---------------------------------------------------------------------------------------------

def _config_error(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def normalize_digest(digest: str, what: str = "Digest") -> str:
    cleaned = (digest or "").strip()
    if not _DIGEST_RE.match(cleaned):
        raise _config_error(
            status.HTTP_400_BAD_REQUEST,
            f"无效的 {what}: {digest!r}，格式必须为 sha256:<64位十六进制>",
        )
    return "sha256:" + cleaned.split(":", 1)[1].lower()


def _normalize_allow_entry(entry: Any) -> Optional[tuple[str, Optional[int]]]:
    text = str(entry or "").strip().lower()
    if not text:
        return None
    if "://" in text:
        try:
            parsed = urlsplit(text)
            host = parsed.hostname
            port = parsed.port
        except ValueError:
            return None
        if not host:
            return None
        return host.rstrip("."), port
    if text.startswith("["):
        end = text.find("]")
        if end <= 1:
            return None
        host = text[1:end]
        rest = text[end + 1 :]
        if not rest:
            return host, None
        if not rest.startswith(":"):
            return None
        port_text = rest[1:]
    elif text.count(":") == 1:
        host, port_text = text.rsplit(":", 1)
    elif text.count(":") == 0:
        return text.rstrip("."), None
    else:
        # 裸 IPv6 字面量
        return text, None
    if not host or not port_text.isdigit():
        return None
    port = int(port_text)
    if not (1 <= port <= 65535):
        return None
    return host.rstrip("."), port


def _allowed_host_entries() -> list[tuple[str, Optional[int]]]:
    """每次调用读取 settings.REGISTRY_ALLOWED_HOSTS，避免缓存旧值。"""
    raw_values: list[Any] = []
    raw = getattr(settings, "REGISTRY_ALLOWED_HOSTS", None)
    if isinstance(raw, str):
        raw_values.extend(raw.split(","))
    elif isinstance(raw, (list, tuple, set)):
        raw_values.extend(raw)
    elif raw is not None:
        raw_values.append(raw)
    entries: list[tuple[str, Optional[int]]] = []
    for item in raw_values:
        entry = _normalize_allow_entry(item)
        if entry is not None and entry not in entries:
            entries.append(entry)
    return entries


def _default_port(scheme: str) -> int:
    return 443 if scheme == "https" else 80


def _is_loopback_host(host: str) -> bool:
    host_norm = (host or "").strip().lower().rstrip(".")
    if host_norm == "localhost":
        return True
    try:
        return ipaddress.ip_address(host_norm).is_loopback
    except ValueError:
        return False


def _has_forbidden_url_chars(url: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch in " \t\r\n\\" for ch in url)


@dataclass(frozen=True)
class RegistryEndpoint:
    raw: str
    scheme: str
    host: str
    port: int
    origin: str
    project_prefix: str

    @property
    def origin_key(self) -> tuple[str, str, int]:
        return (self.scheme, self.host, self.port)


def _format_origin(scheme: str, host: str, port: int) -> str:
    host_part = f"[{host}]" if ":" in host else host
    if port != _default_port(scheme):
        host_part = f"{host_part}:{port}"
    return f"{scheme}://{host_part}"


def _validate_scheme_host(url: str, *, role: str) -> tuple[str, str, int, str, Any]:
    """返回 (scheme, host, effective_port, origin, split_result)。"""
    if not isinstance(url, str) or not url.strip():
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址为空")
    raw = url.strip()
    if _has_forbidden_url_chars(raw):
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址包含非法字符")
    try:
        parsed = urlsplit(raw)
        port = parsed.port
        hostname = parsed.hostname
    except ValueError as exc:
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址格式无效: {raw}") from exc
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise _config_error(
            status.HTTP_400_BAD_REQUEST,
            f"{role}仓库地址必须使用 http/https（当前 scheme: {parsed.scheme or '空'}）: {raw}",
        )
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址禁止包含用户信息 (userinfo): {raw}")
    if "%" in parsed.netloc:
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址主机部分包含非法转义: {raw}")
    if not hostname:
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址缺少主机名: {raw}")
    host = hostname.lower().rstrip(".")
    if not host or not host.isascii():
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址主机名无效: {raw}")
    effective_port = port if port is not None else _default_port(scheme)
    if not (1 <= effective_port <= 65535):
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址端口无效: {raw}")
    if scheme == "http" and not _is_loopback_host(host):
        raise _config_error(
            status.HTTP_400_BAD_REQUEST,
            f"明文 HTTP 仅允许用于回环地址的本地测试，{role}仓库 {host} 必须使用 HTTPS",
        )
    return scheme, host, effective_port, _format_origin(scheme, host, effective_port), parsed


def _check_allowlist(scheme: str, host: str, port: int, origin: str, *, role: str) -> None:
    entries = _allowed_host_entries()
    if not entries:
        raise _config_error(
            status.HTTP_400_BAD_REQUEST,
            f"Harbor 主机白名单为空（fail closed），已拒绝{role}仓库请求: {origin}",
        )
    for allowed_host, allowed_port in entries:
        if allowed_host != host:
            continue
        if allowed_port is None or allowed_port == port:
            return
    raise _config_error(
        status.HTTP_400_BAD_REQUEST,
        f"{role}仓库主机不在 Harbor 白名单内: {origin}",
    )


def validate_registry_base(url: str, *, role: str = "仓库") -> RegistryEndpoint:
    """严格校验并解析 registry 基础 URL（可包含 Harbor 项目前缀路径）。"""
    scheme, host, port, origin, parsed = _validate_scheme_host(url, role=role)
    if parsed.query or parsed.fragment:
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址不允许包含查询串或片段: {url}")
    raw_path = parsed.path or ""
    segments: list[str] = []
    for seg in raw_path.split("/"):
        if seg == "":
            continue
        if seg in (".", "..") or not _REPO_SEGMENT_RE.match(seg):
            raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}仓库地址路径包含非法片段: {url}")
        segments.append(seg)
    project_prefix = "/".join(segments)
    _check_allowlist(scheme, host, port, origin, role=role)
    return RegistryEndpoint(
        raw=(url or "").strip(),
        scheme=scheme,
        host=host,
        port=port,
        origin=origin,
        project_prefix=project_prefix,
    )


def validate_request_url(url: str, *, role: str = "仓库请求") -> tuple[str, str, int, str, Any]:
    """对任意将被访问的绝对 URL（含 Location / realm）做 scheme、userinfo、白名单校验。"""
    scheme, host, port, origin, parsed = _validate_scheme_host(url, role=role)
    if parsed.fragment:
        raise _config_error(status.HTTP_400_BAD_REQUEST, f"{role}地址不允许包含片段: {url}")
    _check_allowlist(scheme, host, port, origin, role=role)
    return scheme, host, port, origin, parsed


def validate_image_name(image_name: str) -> str:
    name = (image_name or "").strip().strip("/")
    if not name:
        raise _config_error(status.HTTP_400_BAD_REQUEST, "镜像名称为空")
    segments = name.split("/")
    for seg in segments:
        if not seg or seg in (".", "..") or not _REPO_SEGMENT_RE.match(seg):
            raise _config_error(status.HTTP_400_BAD_REQUEST, f"无效的镜像名称: {image_name!r}")
    return "/".join(segments)


def _repo_path(endpoint: RegistryEndpoint, image_name: str) -> str:
    name = validate_image_name(image_name)
    return f"{endpoint.project_prefix}/{name}" if endpoint.project_prefix else name


def _add_query(url: str, params: list[tuple[str, str]], *, replace_keys: tuple[str, ...] = ()) -> str:
    parts = urlsplit(url)
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in replace_keys]
    pairs.extend(params)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), ""))


def _with_query_digest(url: str, digest: str) -> str:
    return _add_query(url, [("digest", digest)], replace_keys=("digest",))


def _resolve_location(origin: str, location: Optional[str], *, role: str) -> str:
    """把目标仓库返回的 Location（相对路径或绝对 URL）按目标 origin 解析并重新校验。"""
    loc = (location or "").strip()
    if not loc:
        raise _config_error(status.HTTP_502_BAD_GATEWAY, f"{role}未返回上传 Location")
    if _has_forbidden_url_chars(loc):
        raise _config_error(status.HTTP_502_BAD_GATEWAY, f"{role}返回的 Location 包含非法字符")
    absolute = urljoin(origin.rstrip("/") + "/", loc)
    validate_request_url(absolute, role=f"{role} Location")
    return absolute


# ---------------------------------------------------------------------------------------------
# TLS
# ---------------------------------------------------------------------------------------------

def build_ssl_context() -> ssl.SSLContext:
    """按 settings.REGISTRY_CA_FILE 构建校验证书与主机名的 TLS 上下文（不接受 verify=False）。"""
    ca_raw = getattr(settings, "REGISTRY_CA_FILE", "")
    if ca_raw is not None and str(ca_raw).strip() != "":
        ca_path = Path(str(ca_raw)).expanduser()
        if not ca_path.is_file():
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"Harbor CA 证书文件不存在或不是文件: {ca_path}",
            )
        try:
            ctx = ssl.create_default_context(cafile=str(ca_path))
        except (ssl.SSLError, OSError, ValueError) as exc:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"Harbor CA 证书文件无效，无法建立 TLS 信任: {ca_path}",
            ) from exc
    else:
        try:
            ctx = ssl.create_default_context()
        except (ssl.SSLError, OSError, ValueError) as exc:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                "无法创建系统默认 TLS 信任上下文",
            ) from exc
    # 显式加固：绝不允许绕过证书或主机名校验。
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


# ---------------------------------------------------------------------------------------------
# HTTP 传输（不跟随重定向、禁用环境代理、支持 Basic + Bearer challenge）
# ---------------------------------------------------------------------------------------------

class RegistryTransportError(Exception):
    def __init__(self, message: str, *, status_code: Optional[int] = None, redirect: bool = False):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.redirect = redirect


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _parse_auth_params(text: str) -> dict[str, str]:
    params: dict[str, str] = {}
    for match in _AUTH_PARAM_RE.finditer(text or ""):
        key = match.group(1).lower()
        if match.group(2) is not None:
            value = re.sub(r"\\(.)", r"\1", match.group(2))
        else:
            value = match.group(3) or ""
        params[key] = value
    return params


def parse_www_authenticate(headers: Any) -> Optional[tuple[str, dict[str, str]]]:
    """从 401 响应头解析 Bearer 或 Basic challenge（Bearer 优先）。"""
    if headers is None:
        return None
    try:
        values = headers.get_all("WWW-Authenticate") or []
    except AttributeError:
        single = headers.get("WWW-Authenticate") if hasattr(headers, "get") else None
        values = [single] if single else []
    for raw in values:
        if not raw:
            continue
        match = re.search(r"(?i)\bbearer\b", raw)
        if match:
            return "bearer", _parse_auth_params(raw[match.end() :])
    for raw in values:
        if not raw:
            continue
        match = re.search(r"(?i)\bbasic\b", raw)
        if match:
            return "basic", _parse_auth_params(raw[match.end() :])
    return None


def _safe_network_reason(exc: BaseException) -> str:
    reason: Any = exc
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
    text = str(reason) or type(reason).__name__
    text = text.replace("\r", " ").replace("\n", " ").strip()
    return text[:200]


class _RegistryClient:
    """绑定一个 registry 环境（端点 + 独立凭据）的小型 HTTP 客户端。"""

    def __init__(
        self,
        endpoint: RegistryEndpoint,
        *,
        env: str,
        username: str,
        password: str,
        timeout: float,
        ssl_context_provider,
        label: str,
    ) -> None:
        self.endpoint = endpoint
        self.env = env
        self.username = username
        self.password = password
        self.timeout = timeout
        self._ssl_context_provider = ssl_context_provider
        self.label = label
        self._tokens_by_hint: dict[tuple[tuple[str, str, int], str], str] = {}
        self._tokens: dict[tuple[str, str, str], str] = {}

    def _basic_header(self) -> str:
        raw = base64.b64encode(f"{self.username}:{self.password}".encode()).decode("ascii")
        return f"Basic {raw}"

    def _build_opener(self, scheme: str) -> urllib.request.OpenerDirector:
        handlers: list[Any] = [urllib.request.ProxyHandler({}), _NoRedirectHandler()]
        if scheme == "https":
            handlers.append(urllib.request.HTTPSHandler(context=self._ssl_context_provider()))
        return urllib.request.build_opener(*handlers)

    def _initial_auth(self, origin_key: tuple[str, str, int], scope_hint: Optional[str]) -> Optional[str]:
        # 只对与当前环境端点同源的 registry 请求预置凭据；跨源上传 Location 默认匿名，
        # 仅当服务器给出经过白名单校验的 Bearer 挑战后才换取该环境的 token。
        if origin_key != self.endpoint.origin_key:
            return None
        if scope_hint:
            token = self._tokens_by_hint.get((origin_key, scope_hint))
            if token:
                return f"Bearer {token}"
        return self._basic_header()

    def _fetch_bearer_token(
        self,
        params: dict[str, str],
        scope_hint: Optional[str],
        *,
        force_refresh: bool,
    ) -> str:
        realm = (params.get("realm") or "").strip()
        if not realm:
            raise RegistryTransportError(
                f"{self.label} Bearer 认证挑战缺少 realm，已拒绝", status_code=401
            )
        _, _, _, realm_origin, _ = validate_request_url(realm, role=f"{self.label}令牌服务 realm")
        service = (params.get("service") or "").strip()
        scope = (params.get("scope") or scope_hint or "").strip()
        cache_key = (realm, service, scope)
        if not force_refresh and cache_key in self._tokens:
            token = self._tokens[cache_key]
            if scope_hint:
                self._tokens_by_hint[(self.endpoint.origin_key, scope_hint)] = token
            return token

        token_params: list[tuple[str, str]] = []
        if service:
            token_params.append(("service", service))
        if scope:
            token_params.append(("scope", scope))
        token_url = _add_query(realm, token_params, replace_keys=("service", "scope"))
        token_parts = urlsplit(token_url)
        headers = {"Accept": "application/json", "Authorization": self._basic_header()}
        req = urllib.request.Request(token_url, headers=headers, method="GET")
        opener = self._build_opener(token_parts.scheme.lower())
        try:
            with opener.open(req, timeout=self.timeout) as resp:
                status_code = getattr(resp, "status", 200)
                if status_code != 200:
                    raise RegistryTransportError(
                        f"{self.label}令牌服务返回意外状态 HTTP {status_code}", status_code=status_code
                    )
                raw = resp.read(MAX_TOKEN_RESPONSE_BYTES + 1)
        except RegistryTransportError:
            raise
        except urllib.error.HTTPError as exc:
            code = exc.code
            try:
                exc.close()
            except Exception:
                pass
            if 300 <= code < 400:
                raise RegistryTransportError(
                    f"{self.label}令牌服务返回 HTTP {code} 重定向，已拒绝自动跟随",
                    status_code=code,
                    redirect=True,
                ) from exc
            raise RegistryTransportError(
                f"{self.label}令牌服务认证失败（HTTP {code}）", status_code=code
            ) from exc
        except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError, ssl.SSLError) as exc:
            raise RegistryTransportError(
                f"{self.label}令牌服务请求失败: {_safe_network_reason(exc)}"
            ) from exc
        if len(raw) > MAX_TOKEN_RESPONSE_BYTES:
            raise RegistryTransportError(f"{self.label}令牌服务响应过大")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RegistryTransportError(f"{self.label}令牌服务返回了无效 JSON") from exc
        token = ""
        if isinstance(payload, dict):
            token = str(payload.get("token") or payload.get("access_token") or "")
        token = token.strip()
        if not token or "\r" in token or "\n" in token or " " in token:
            raise RegistryTransportError(f"{self.label}令牌服务未返回可用 token")
        self._tokens[cache_key] = token
        if scope_hint:
            self._tokens_by_hint[(self.endpoint.origin_key, scope_hint)] = token
        return token

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[dict[str, str]] = None,
        data: Any = None,
        scope_hint: Optional[str] = None,
    ):
        """发送请求并返回 2xx 响应；401 自动完成 Basic/Bearer 协商；3xx 一律拒绝。"""
        scheme, _host, _port, _origin, _parsed = validate_request_url(url, role=self.label)
        origin_key = (scheme, _host, _port)
        auth_header = self._initial_auth(origin_key, scope_hint)
        base_headers = dict(headers or {})
        base_headers.pop("Authorization", None)
        base_headers.pop("authorization", None)
        last_error: Optional[RegistryTransportError] = None
        for attempt in range(4):
            attempt_headers = dict(base_headers)
            if auth_header:
                attempt_headers["Authorization"] = auth_header
            if data is not None and hasattr(data, "seek"):
                try:
                    data.seek(0)
                except Exception:
                    pass
            req = urllib.request.Request(url, data=data, headers=attempt_headers, method=method)
            opener = self._build_opener(scheme)
            try:
                return opener.open(req, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                code = exc.code
                resp_headers = exc.headers
                try:
                    exc.read(65536)
                    exc.close()
                except Exception:
                    pass
                if code == 401 and attempt < 3:
                    challenge = parse_www_authenticate(resp_headers)
                    if challenge is None:
                        last_error = RegistryTransportError(
                            f"{self.label}返回 HTTP 401 且未提供可识别的 WWW-Authenticate 挑战",
                            status_code=401,
                        )
                        raise last_error from exc
                    auth_scheme, auth_params = challenge
                    if auth_scheme == "bearer":
                        force_refresh = bool(auth_header and auth_header.startswith("Bearer "))
                        token = self._fetch_bearer_token(auth_params, scope_hint, force_refresh=force_refresh)
                        auth_header = f"Bearer {token}"
                        continue
                    if auth_scheme == "basic":
                        if origin_key == self.endpoint.origin_key and not (
                            auth_header and auth_header.startswith("Basic ")
                        ):
                            auth_header = self._basic_header()
                            continue
                        last_error = RegistryTransportError(
                            f"{self.label}认证失败（HTTP 401）", status_code=401
                        )
                        raise last_error from exc
                    last_error = RegistryTransportError(
                        f"{self.label}要求不支持的认证方式: {auth_scheme}", status_code=401
                    )
                    raise last_error from exc
                if 300 <= code < 400:
                    last_error = RegistryTransportError(
                        f"{self.label}返回 HTTP {code} 重定向，已拒绝自动跟随",
                        status_code=code,
                        redirect=True,
                    )
                    raise last_error from exc
                if method.upper() == "GET" and (code == 429 or 500 <= code < 600) and attempt < 2:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                if code == 401:
                    last_error = RegistryTransportError(
                        f"{self.label}认证失败（HTTP 401）", status_code=401
                    )
                else:
                    last_error = RegistryTransportError(
                        f"{self.label}返回 HTTP {code}", status_code=code
                    )
                raise last_error from exc
            except (
                urllib.error.URLError,
                http.client.HTTPException,
                OSError,
                TimeoutError,
                ssl.SSLError,
            ) as exc:
                last_error = RegistryTransportError(
                    f"{self.label}网络请求失败: {_safe_network_reason(exc)}"
                )
                if method.upper() == "GET" and attempt < 2:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                raise last_error from exc
        raise last_error or RegistryTransportError(f"{self.label}请求失败（认证重试次数耗尽）")


# ---------------------------------------------------------------------------------------------
# Harbor 适配器
# ---------------------------------------------------------------------------------------------

class HarborRegistryAdapter:
    """Harbor / OCI Registry v2 真实复制：校验摘要、跨库 mount/流式回退复制、多级索引与 Bearer 认证。"""

    mode = "harbor"

    def __init__(
        self,
        *,
        source_registry: str,
        target_registry: str,
        source_env: Optional[str] = None,
        target_env: Optional[str] = None,
        source_credentials: Optional[tuple[str, str]] = None,
        target_credentials: Optional[tuple[str, str]] = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.source_endpoint = validate_registry_base(source_registry, role="源")
        self.target_endpoint = validate_registry_base(target_registry, role="目标")
        self.source_env = (source_env or "").strip().lower()
        self.target_env = (target_env or "").strip().lower()
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        # Unbound adapters still validate URLs/allowlist/CA immediately, but defer
        # credential binding until copy_manifest receives an environment context.
        self._source = _RegistryClient(
            self.source_endpoint,
            env=self.source_env,
            username="",
            password="",
            timeout=self.timeout,
            ssl_context_provider=self._ssl_context,
            label="源镜像仓库",
        )
        self._target = _RegistryClient(
            self.target_endpoint,
            env=self.target_env,
            username="",
            password="",
            timeout=self.timeout,
            ssl_context_provider=self._ssl_context,
            label="目标镜像仓库",
        )
        if source_env is not None or target_env is not None:
            self._bind(
                self.source_env,
                self.target_env,
                source_credentials,
                target_credentials,
            )
        # 任一端点为 HTTPS 时立即验证 CA 配置，让配置错误在发起任何网络请求前失败。
        if self.source_endpoint.scheme == "https" or self.target_endpoint.scheme == "https":
            self._ssl_context()

    @classmethod
    def unbound(cls, source_registry: str, target_registry: str, timeout: float = DEFAULT_TIMEOUT):
        """Create an adapter whose environment/credential pair is bound at copy time."""
        return cls(
            source_registry=source_registry,
            target_registry=target_registry,
            timeout=timeout,
        )

    def _bind(
        self,
        source_env: str,
        target_env: str,
        source_credentials: Optional[tuple[str, str]],
        target_credentials: Optional[tuple[str, str]],
    ) -> None:
        for env_name, role in ((source_env, "源"), (target_env, "目标")):
            if env_name not in ("dev", "preprod", "prod"):
                raise _config_error(
                    status.HTTP_400_BAD_REQUEST,
                    f"Harbor 适配器需要合法的{role}环境标识 (dev/preprod/prod)，当前: {env_name!r}",
                )
        creds_map = getattr(settings, "REGISTRY_CREDENTIALS", {}) or {}
        if source_credentials is None:
            source_credentials = tuple(creds_map.get(source_env, ("", "")))
        if target_credentials is None:
            target_credentials = tuple(creds_map.get(target_env, ("", "")))
        for env_name, creds, role in (
            (source_env, source_credentials, "源"),
            (target_env, target_credentials, "目标"),
        ):
            if len(creds) != 2 or not str(creds[0] or "").strip() or not str(creds[1] or ""):
                raise _config_error(
                    status.HTTP_400_BAD_REQUEST,
                    f"缺少{role}环境 {env_name} 的 Harbor 凭据（用户名/密码）",
                )
        self.source_env = source_env
        self.target_env = target_env
        self._source = _RegistryClient(
            self.source_endpoint,
            env=source_env,
            username=str(source_credentials[0]),
            password=str(source_credentials[1]),
            timeout=self.timeout,
            ssl_context_provider=self._ssl_context,
            label="源镜像仓库",
        )
        self._target = _RegistryClient(
            self.target_endpoint,
            env=target_env,
            username=str(target_credentials[0]),
            password=str(target_credentials[1]),
            timeout=self.timeout,
            ssl_context_provider=self._ssl_context,
            label="目标镜像仓库",
        )

    def _ensure_bound(self) -> None:
        if self.source_env in VALID_ENVS and self.target_env in VALID_ENVS:
            return
        envs = _PROMOTION_CONTEXT.get()
        if envs is None:
            raise _config_error(
                status.HTTP_400_BAD_REQUEST,
                "Harbor 复制缺少源/目标环境上下文；请通过 promote_image 执行晋级",
            )
        self._bind(envs[0], envs[1], None, None)

    def _ssl_context(self) -> ssl.SSLContext:
        """HTTPS 请求使用的 TLS 上下文（每次按当前 settings 构建，便于测试动态切换 CA）。"""
        return build_ssl_context()

    @staticmethod
    def _fail(stage: str, exc: RegistryTransportError) -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{stage}失败：{exc.message}",
        )

    def _verify_endpoints(self, source_registry: str, target_registry: str) -> None:
        src = validate_registry_base(source_registry, role="源")
        tgt = validate_registry_base(target_registry, role="目标")
        if (src.scheme, src.host, src.port, src.project_prefix) != (
            self.source_endpoint.scheme,
            self.source_endpoint.host,
            self.source_endpoint.port,
            self.source_endpoint.project_prefix,
        ) or (tgt.scheme, tgt.host, tgt.port, tgt.project_prefix) != (
            self.target_endpoint.scheme,
            self.target_endpoint.host,
            self.target_endpoint.port,
            self.target_endpoint.project_prefix,
        ):
            raise _config_error(
                status.HTTP_400_BAD_REQUEST,
                "copy_manifest 的仓库地址与适配器初始化时的源/目标地址不一致",
            )

    # ---- manifest fetch / parse ------------------------------------------------------------

    def _fetch_manifest(self, digest: str) -> tuple[bytes, str]:
        repo = self._source_repo
        url = f"{self.source_endpoint.origin}/v2/{quote(repo, safe='/')}/manifests/{quote(digest, safe=':')}"
        headers = {"Accept": MANIFEST_ACCEPT_HEADER}
        scope = f"repository:{repo}:pull"
        try:
            with self._source.request("GET", url, headers=headers, scope_hint=scope) as resp:
                status_code = getattr(resp, "status", 200)
                if status_code != 200:
                    raise RegistryTransportError(
                        f"源镜像仓库拉取 Manifest 返回意外状态 HTTP {status_code}",
                        status_code=status_code,
                    )
                data = resp.read(MAX_MANIFEST_BYTES + 1)
                raw_ct = resp.headers.get("Content-Type") or ""
        except RegistryTransportError as exc:
            raise self._fail("从源镜像仓库拉取 Manifest", exc) from exc
        except (http.client.HTTPException, OSError, ValueError, ssl.SSLError) as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"从源镜像仓库读取 Manifest 失败（{type(exc).__name__}）",
            ) from exc
        if len(data) > MAX_MANIFEST_BYTES:
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "源 Manifest 大小超过安全上限，已中止")
        actual = "sha256:" + hashlib.sha256(data).hexdigest()
        if actual != digest:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"源 Manifest 内容本地摘要 ({actual}) 与请求 Digest ({digest}) 不一致，晋级已中止",
            )
        content_type = raw_ct.strip()
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "源 Manifest 不是合法的 UTF-8 JSON") from exc
        if not isinstance(parsed, dict):
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "源 Manifest JSON 顶层必须为对象")
        if not content_type:
            declared = str(parsed.get("mediaType") or "").split(";")[0].strip()
            content_type = declared or MEDIA_TYPE_DOCKER_MANIFEST
        return data, content_type

    @staticmethod
    def _classify_manifest(data: bytes, content_type: str) -> tuple[bool, list[str], list[str]]:
        """返回 (是否索引, blob digests, 子 manifest digests)。"""
        try:
            obj = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest 内容不是合法 JSON") from exc
        if not isinstance(obj, dict):
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest JSON 顶层必须为对象")
        declared = str(obj.get("mediaType") or "").split(";")[0].strip().lower()
        ct_media = (content_type or "").split(";")[0].strip().lower()
        if declared and declared not in INDEX_MEDIA_TYPES and declared not in MANIFEST_MEDIA_TYPES:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"不支持的 Manifest 媒体类型: {declared}",
            )
        manifests_field = obj.get("manifests")
        is_index = (
            declared in INDEX_MEDIA_TYPES
            or (not declared and ct_media in INDEX_MEDIA_TYPES)
            or isinstance(manifests_field, list)
        )
        if is_index:
            if not isinstance(manifests_field, list):
                raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest 索引缺少 manifests 列表")
            children: list[str] = []
            for idx, descriptor in enumerate(manifests_field):
                if not isinstance(descriptor, dict):
                    raise _config_error(
                        status.HTTP_502_BAD_GATEWAY, f"Manifest 索引第 {idx} 个 descriptor 无效"
                    )
                try:
                    child_digest = normalize_digest(str(descriptor.get("digest") or ""), "子 Manifest Digest")
                except HTTPException as exc:
                    raise _config_error(
                        status.HTTP_502_BAD_GATEWAY,
                        f"Manifest 索引第 {idx} 个 descriptor 摘要无效: {exc.detail}",
                    ) from exc
                children.append(child_digest)
            return True, [], children

        if not (
            declared in MANIFEST_MEDIA_TYPES
            or (not declared and ct_media in MANIFEST_MEDIA_TYPES)
            or isinstance(obj.get("config"), dict)
            or isinstance(obj.get("layers"), list)
        ):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"不支持的 Manifest 类型（mediaType={declared or '空'}）",
            )
        blobs: list[str] = []
        config = obj.get("config")
        if config is not None:
            if not isinstance(config, dict):
                raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest 的 config descriptor 无效")
            try:
                blobs.append(normalize_digest(str(config.get("digest") or ""), "config Blob Digest"))
            except HTTPException as exc:
                raise _config_error(status.HTTP_502_BAD_GATEWAY, f"Manifest config 摘要无效: {exc.detail}") from exc
        layers = obj.get("layers", [])
        if not isinstance(layers, list):
            raise _config_error(status.HTTP_502_BAD_GATEWAY, "Manifest 的 layers 字段必须为列表")
        for idx, layer in enumerate(layers):
            if not isinstance(layer, dict):
                raise _config_error(status.HTTP_502_BAD_GATEWAY, f"Manifest 第 {idx} 个 layer descriptor 无效")
            try:
                blobs.append(normalize_digest(str(layer.get("digest") or ""), "layer Blob Digest"))
            except HTTPException as exc:
                raise _config_error(
                    status.HTTP_502_BAD_GATEWAY, f"Manifest 第 {idx} 个 layer 摘要无效: {exc.detail}"
                ) from exc
        return False, blobs, []

    # ---- blobs ------------------------------------------------------------------------------

    def _copy_blobs(self, source_repo: str, target_repo: str, blob_digests: list[str], copied: set[str]) -> None:
        for digest in blob_digests:
            if digest in copied:
                continue
            self._copy_blob(source_repo, target_repo, digest)
            copied.add(digest)

    def _copy_blob(self, source_repo: str, target_repo: str, digest: str) -> None:
        target = self._target
        target_origin = self.target_endpoint.origin
        push_scope = f"repository:{target_repo}:pull,push"

        # 1) 尝试 cross-repo mount：201 成功；202 / 其他非成功响应回退为流式 copy。
        mount_url = _add_query(
            f"{target_origin}/v2/{quote(target_repo, safe='/')}/blobs/uploads/",
            [("mount", digest), ("from", source_repo)],
        )
        try:
            with target.request(
                "POST", mount_url, data=b"", headers={"Accept": "application/json"}, scope_hint=push_scope
            ) as resp:
                mount_status = getattr(resp, "status", 0)
                mount_digest = (resp.headers.get("Docker-Content-Digest") or "").strip().lower()
        except RegistryTransportError as exc:
            if exc.status_code is None or exc.redirect:
                raise self._fail(f"向目标镜像仓库发起 Blob mount ({digest})", exc) from exc
            # 任何非 2xx 的状态（权限/不支持 mount 等）都按规范回退到普通上传。
            mount_status = exc.status_code
            mount_digest = ""
        if mount_status == 201:
            if mount_digest and mount_digest != digest:
                raise _config_error(
                    status.HTTP_400_BAD_REQUEST,
                    f"目标镜像仓库 mount 返回的 Blob Digest ({mount_digest}) 与期望 ({digest}) 不一致",
                )
            return

        # 2) fallback：流式拉取源 Blob 到临时存储（大层落盘，不进内存），本地校验 sha256。
        spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES)
        try:
            size = self._download_blob(source_repo, digest, spool)
            self._upload_blob(target_repo, digest, spool, size)
        finally:
            try:
                spool.close()
            except Exception:
                pass

    def _download_blob(self, source_repo: str, digest: str, spool) -> int:
        source = self._source
        url = f"{self.source_endpoint.origin}/v2/{quote(source_repo, safe='/')}/blobs/{quote(digest, safe=':')}"
        scope = f"repository:{source_repo}:pull"
        hasher = hashlib.sha256()
        size = 0
        try:
            resp = source.request(
                "GET", url, headers={"Accept": "application/octet-stream"}, scope_hint=scope
            )
            with resp:
                status_code = getattr(resp, "status", 200)
                if status_code != 200:
                    raise RegistryTransportError(
                        f"源镜像仓库拉取 Blob 返回意外状态 HTTP {status_code}", status_code=status_code
                    )
                while True:
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    spool.write(chunk)
                    size += len(chunk)
        except RegistryTransportError as exc:
            raise self._fail(f"从源镜像仓库流式读取 Blob ({digest})", exc) from exc
        except (http.client.HTTPException, OSError, ValueError, ssl.SSLError) as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"从源镜像仓库读取 Blob ({digest}) 中断（{type(exc).__name__}）",
            ) from exc
        actual = "sha256:" + hasher.hexdigest()
        if actual != digest:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"源 Blob 内容本地摘要 ({actual}) 与描述符 Digest ({digest}) 不一致，上传已中止",
            )
        try:
            spool.seek(0)
        except Exception:
            pass
        return size

    def _verify_blob_digest_header(self, resp_headers: Any, digest: str) -> None:
        returned = (resp_headers.get("Docker-Content-Digest") or "").strip().lower()
        if returned and returned != digest:
            raise _config_error(
                status.HTTP_400_BAD_REQUEST,
                f"目标镜像仓库返回的 Blob Digest ({returned}) 与期望 Digest ({digest}) 不一致",
            )

    def _upload_blob(self, target_repo: str, digest: str, spool, size: int) -> None:
        target = self._target
        target_origin = self.target_endpoint.origin
        push_scope = f"repository:{target_repo}:pull,push"
        blob_headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(size),
        }
        empty_headers = {"Content-Type": "application/octet-stream", "Content-Length": "0"}

        # 开启上传会话
        uploads_url = f"{target_origin}/v2/{quote(target_repo, safe='/')}/blobs/uploads/"
        try:
            with target.request(
                "POST", uploads_url, data=b"", headers={"Accept": "application/json"}, scope_hint=push_scope
            ) as resp:
                post_status = getattr(resp, "status", 0)
                location = resp.headers.get("Location")
        except RegistryTransportError as exc:
            raise self._fail(f"在目标镜像仓库开启 Blob 上传会话 ({digest})", exc) from exc
        if post_status == 201:
            return
        if post_status not in (200, 202):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"目标镜像仓库开启 Blob 上传会话返回意外状态 HTTP {post_status}",
            )
        upload_url = _resolve_location(target_origin, location, role="目标镜像仓库")

        # 形态 A：monolithic PUT（POST 会话后 PUT Location?digest=... 携带完整内容）
        put_url = _with_query_digest(upload_url, digest)
        try:
            with target.request("PUT", put_url, data=spool, headers=blob_headers, scope_hint=push_scope) as resp:
                put_status = getattr(resp, "status", 0)
                put_location = resp.headers.get("Location")
                self._verify_blob_digest_header(resp.headers, digest)
        except RegistryTransportError as exc:
            if exc.status_code == 405 and not exc.redirect:
                # 形态 C：某些仓库拒绝 monolithic PUT，需要 PATCH 上传内容后再 PUT 定稿。
                self._upload_blob_via_patch(
                    target_repo, digest, upload_url, spool, size, blob_headers, empty_headers, push_scope
                )
                return
            raise self._fail(f"向目标镜像仓库上传 Blob ({digest})", exc) from exc

        if put_status in (200, 201):
            return
        if put_status == 202:
            # 形态 B：PUT 返回 202，按 Location 再发送一次带 digest 的空 PUT 定稿。
            final_url = _with_query_digest(
                _resolve_location(target_origin, put_location or upload_url, role="目标镜像仓库"),
                digest,
            )
            try:
                with target.request("PUT", final_url, data=b"", headers=empty_headers, scope_hint=push_scope) as resp:
                    final_status = getattr(resp, "status", 0)
                    self._verify_blob_digest_header(resp.headers, digest)
            except RegistryTransportError as exc:
                raise self._fail(f"向目标镜像仓库定稿 Blob ({digest})", exc) from exc
            if final_status not in (200, 201):
                raise _config_error(
                    status.HTTP_502_BAD_GATEWAY,
                    f"目标镜像仓库定稿 Blob 返回意外状态 HTTP {final_status}",
                )
            return
        raise _config_error(
            status.HTTP_502_BAD_GATEWAY,
            f"目标镜像仓库上传 Blob 返回意外状态 HTTP {put_status}",
        )

    def _upload_blob_via_patch(
        self,
        target_repo: str,
        digest: str,
        upload_url: str,
        spool,
        size: int,
        blob_headers: dict[str, str],
        empty_headers: dict[str, str],
        push_scope: str,
    ) -> None:
        target = self._target
        target_origin = self.target_endpoint.origin
        try:
            with target.request("PATCH", upload_url, data=spool, headers=blob_headers, scope_hint=push_scope) as resp:
                patch_status = getattr(resp, "status", 0)
                patch_location = resp.headers.get("Location")
        except RegistryTransportError as exc:
            raise self._fail(f"向目标镜像仓库分块上传 Blob ({digest})", exc) from exc
        if patch_status not in (200, 202, 204):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"目标镜像仓库 PATCH 上传 Blob 返回意外状态 HTTP {patch_status}",
            )
        final_url = _with_query_digest(
            _resolve_location(target_origin, patch_location or upload_url, role="目标镜像仓库"),
            digest,
        )
        try:
            with target.request("PUT", final_url, data=b"", headers=empty_headers, scope_hint=push_scope) as resp:
                final_status = getattr(resp, "status", 0)
                self._verify_blob_digest_header(resp.headers, digest)
        except RegistryTransportError as exc:
            raise self._fail(f"向目标镜像仓库定稿 Blob ({digest})", exc) from exc
        if final_status not in (200, 201):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"目标镜像仓库定稿 Blob 返回意外状态 HTTP {final_status}",
            )

    # ---- manifest push / recursive copy ------------------------------------------------------

    def _push_manifest(self, reference: str, expected_digest: str, data: bytes, content_type: str) -> None:
        target_repo = self._target_repo
        url = (
            f"{self.target_endpoint.origin}/v2/{quote(target_repo, safe='/')}/manifests/"
            f"{quote(reference, safe=':')}"
        )
        headers = {
            "Content-Type": content_type or MEDIA_TYPE_DOCKER_MANIFEST,
            "Content-Length": str(len(data)),
        }
        scope = f"repository:{target_repo}:pull,push"
        try:
            with self._target.request("PUT", url, data=data, headers=headers, scope_hint=scope) as resp:
                pushed_status = getattr(resp, "status", 0)
                returned_digest = (resp.headers.get("Docker-Content-Digest") or "").strip().lower()
        except RegistryTransportError as exc:
            raise self._fail(f"向目标镜像仓库推送 Manifest ({reference})", exc) from exc
        if pushed_status not in (200, 201):
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"目标镜像仓库推送 Manifest ({reference}) 返回意外状态 HTTP {pushed_status}",
            )
        if returned_digest and returned_digest != expected_digest.lower():
            raise _config_error(
                status.HTTP_400_BAD_REQUEST,
                f"目标镜像仓库返回的 SHA256 Digest ({returned_digest}) "
                f"与期望 Digest ({expected_digest}) 不一致，晋级已中止",
            )

    def _prepare_node(
        self,
        digest: str,
        *,
        depth: int,
        ancestors: tuple[str, ...],
        copied_blobs: set[str],
        pushed_children: set[str],
    ) -> tuple[bytes, str]:
        """拉取并校验节点；递归复制子节点及其 blobs，并把子 manifest 按 digest 推送到目标库。

        本函数不推送当前节点本身，由调用方决定按 tag（顶层）或按 digest（子节点）推送。
        """
        if digest in ancestors:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"Manifest 索引存在循环引用（digest={digest}），已中止",
            )
        if depth > MAX_INDEX_DEPTH:
            raise _config_error(
                status.HTTP_502_BAD_GATEWAY,
                f"Manifest 索引嵌套深度超过上限 {MAX_INDEX_DEPTH}，已中止",
            )
        data, content_type = self._fetch_manifest(digest)
        is_index, blob_digests, children = self._classify_manifest(data, content_type)
        if not is_index:
            self._copy_blobs(self._source_repo, self._target_repo, blob_digests, copied_blobs)
            return data, content_type
        next_ancestors = ancestors + (digest,)
        for child_digest in children:
            child_data, child_ct = self._prepare_node(
                child_digest,
                depth=depth + 1,
                ancestors=next_ancestors,
                copied_blobs=copied_blobs,
                pushed_children=pushed_children,
            )
            if child_digest not in pushed_children:
                self._push_manifest(child_digest, child_digest, child_data, child_ct)
                pushed_children.add(child_digest)
        return data, content_type

    def copy_manifest(
        self,
        *,
        source_registry: str,
        target_registry: str,
        image_name: str,
        image_tag: str,
        image_digest: str,
    ) -> str:
        self._ensure_bound()
        self._verify_endpoints(source_registry, target_registry)
        name = validate_image_name(image_name)
        tag = (image_tag or "").strip()
        if not tag or not _IMAGE_TAG_RE.match(tag):
            raise _config_error(status.HTTP_400_BAD_REQUEST, f"无效的镜像标签: {image_tag!r}")
        digest = normalize_digest(image_digest, "镜像 Digest")
        self._source_repo = _repo_path(self.source_endpoint, name)
        self._target_repo = _repo_path(self.target_endpoint, name)

        copied_blobs: set[str] = set()
        pushed_children: set[str] = set()
        top_bytes, top_content_type = self._prepare_node(
            digest, depth=0, ancestors=(), copied_blobs=copied_blobs, pushed_children=pushed_children
        )
        # 顶层 index/manifest 始终保持源原始 bytes 与 Content-Type，按目标 tag 推送。
        self._push_manifest(tag, digest, top_bytes, top_content_type)
        return digest


VALID_ENVS = {"dev", "preprod", "prod"}
_IMAGE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/\-]{0,254}$")
_IMAGE_TAG_RE = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9._\-]{0,127}$")
_PROMOTION_CONTEXT: ContextVar[tuple[str, str] | None] = ContextVar("aether_registry_promotion_envs", default=None)


def normalize_and_validate_digest(digest: str) -> str:
    cleaned = (digest or "").strip()
    if not _DIGEST_RE.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="无效的镜像 SHA256 Digest，格式必须为 sha256:<64位十六进制字符串>",
        )
    return "sha256:" + cleaned.split(":", 1)[1].lower()


def _registry_url_for_env(app_obj: Application, env: str) -> str:
    if env == "dev":
        return (app_obj.dev_registry or "").strip() or f"sim://dev-registry.bank.local/{app_obj.code}"
    if env == "preprod":
        return (app_obj.preprod_registry or "").strip() or f"sim://preprod-registry.bank.local/{app_obj.code}"
    if env == "prod":
        return (app_obj.prod_registry or "").strip() or f"sim://prod-registry.bank.local/{app_obj.code}"
    return ""


class SimulationRegistryAdapter:
    """内置本地模拟演练模式：模拟三环境 Harbor/Registry 跨库复制并严格保持 SHA256 Digest。"""

    mode = "simulation"

    def copy_manifest(
        self,
        *,
        source_registry: str,
        target_registry: str,
        image_name: str,
        image_tag: str,
        image_digest: str,
    ) -> str:
        # Simulation preserves the exact immutable SHA256 digest across registries.
        return image_digest



def _current_registry_mode() -> str:
    """Read the current mode on every call so monkeypatched settings work in tests."""
    raw = str(getattr(settings, "REGISTRY_MODE", "simulation") or "").strip().lower()
    return "harbor" if raw == "harbor" else "simulation"


def _make_harbor_adapter(
    source_registry: str,
    target_registry: str,
    *,
    source_env: str,
    target_env: str,
    timeout: float | None = None,
) -> HarborRegistryAdapter:
    src_env = str(source_env or "").strip().lower()
    tgt_env = str(target_env or "").strip().lower()
    validate_registry_base(source_registry, role="源")
    validate_registry_base(target_registry, role="目标")
    for env_name, role in ((src_env, "源"), (tgt_env, "目标")):
        if env_name not in VALID_ENVS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Harbor 真实模式缺少合法的{role}环境标识 (dev/preprod/prod)",
            )
    creds_map = getattr(settings, "REGISTRY_CREDENTIALS", {}) or {}
    source_creds = tuple(creds_map.get(src_env, ("", "")))
    target_creds = tuple(creds_map.get(tgt_env, ("", "")))
    for env_name, creds, role in ((src_env, source_creds, "源"), (tgt_env, target_creds, "目标")):
        if len(creds) != 2 or not str(creds[0]).strip() or not str(creds[1]):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"缺少{role}环境 {env_name} 的 Harbor 凭据（用户名/密码）",
            )
    return HarborRegistryAdapter(
        source_registry=source_registry,
        target_registry=target_registry,
        source_env=src_env,
        target_env=tgt_env,
        source_credentials=(str(source_creds[0]), str(source_creds[1])),
        target_credentials=(str(target_creds[0]), str(target_creds[1])),
        timeout=float(timeout) if timeout is not None else DEFAULT_TIMEOUT,
    )


def get_registry_adapter(source_registry: str, target_registry: str):
    """Return the simulation or Harbor adapter without changing the public signature.

    ``promote_image`` binds the source/target environment pair in a context variable
    before calling this function, so credentials always come from the matching
    ``settings.REGISTRY_CREDENTIALS`` entries.  A two-argument call outside a
    promotion still validates endpoints/allowlist and returns a lazy Harbor adapter;
    its ``copy_manifest`` fails closed if no environment context was bound.
    """
    if _current_registry_mode() != "harbor":
        return SimulationRegistryAdapter()
    envs = _PROMOTION_CONTEXT.get()
    if envs is not None:
        return _make_harbor_adapter(
            source_registry,
            target_registry,
            source_env=envs[0],
            target_env=envs[1],
        )
    validate_registry_base(source_registry, role="源")
    validate_registry_base(target_registry, role="目标")
    return HarborRegistryAdapter.unbound(source_registry, target_registry)


def register_dev_image(
    db: Session,
    app_id: int,
    image_name: str,
    image_tag: str,
    image_digest: str,
    git_commit: Optional[str],
    actor: User,
) -> ImageRecord:
    """仅允许登记开发环境 (dev) 镜像记录并锁定其 SHA256 Digest。"""
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    name_norm = (image_name or "").strip()
    tag_norm = (image_tag or "").strip()
    if not name_norm or not _IMAGE_NAME_RE.match(name_norm):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"无效的镜像名称: {image_name}")
    if not tag_norm or not _IMAGE_TAG_RE.match(tag_norm):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"无效的镜像标签: {image_tag}")
    digest_norm = normalize_and_validate_digest(image_digest)

    record = ImageRecord(
        app_id=app_id,
        env="dev",
        registry_url=_registry_url_for_env(app_obj, "dev"),
        image_name=name_norm,
        image_tag=tag_norm,
        image_digest=digest_norm,
        git_commit=(git_commit or "").strip(),
        source_image_id=None,
        pushed_by=actor.username,
        created_at=utc_now(),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def promote_image(
    db: Session,
    app_id: int,
    source_image_id: int,
    target_env: str,
    actor: User,
    bundle_id: Optional[int] = None,
    expected_digest: Optional[str] = None,
) -> ImagePromotion:
    """按三环境链路晋级镜像（dev -> preprod -> prod），严格保持原 SHA256 Digest。"""
    target_norm = (target_env or "").strip().lower()
    if target_norm not in {"preprod", "prod"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的晋级目标环境: {target_env}，允许值: preprod, prod",
        )

    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    source_image = (
        db.query(ImageRecord)
        .filter(ImageRecord.id == source_image_id, ImageRecord.app_id == app_id)
        .first()
    )
    if source_image is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源镜像记录不存在")

    # Enforce strict 3-tier promotion order: dev -> preprod -> prod
    if target_norm == "preprod" and source_image.env != "dev":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"晋级准生产 (preprod) 必须源自 dev 镜像（当前源环境: {source_image.env}）",
        )
    if target_norm == "prod" and source_image.env != "preprod":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="严禁跳过准生产 (preprod) 直接晋级到生产 (prod) 镜像仓库",
        )

    # Optional caller-side digest pin check
    if expected_digest is not None and expected_digest.strip() != "":
        expected_norm = normalize_and_validate_digest(expected_digest)
        if expected_norm != source_image.image_digest.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"镜像 SHA256 Digest 校验不一致：期望 {expected_norm}，"
                    f"实际 {source_image.image_digest}"
                ),
            )

    # Review Focus #3: preprod -> prod MUST carry a QA-signed frozen ReleaseBundle with matching digest
    if target_norm == "prod":
        if bundle_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="晋级生产 (prod) 镜像必须提供经测试签核的冻结发布包 (bundle_id)",
            )
        bundle = (
            db.query(ReleaseBundle)
            .filter(ReleaseBundle.id == bundle_id, ReleaseBundle.app_id == app_id)
            .first()
        )
        if bundle is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="关联的冻结发布包不存在或不属于当前应用",
            )
        if not bundle.is_frozen or not bundle.qa_signed_by or bundle.qa_signed_at is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="关联发布包尚未完成测试签核并冻结，禁止晋级生产镜像仓库",
            )
        if not verify_bundle_integrity(bundle):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="冻结发布包完整性校验失败 (bundle_sha256 不匹配)，禁止晋级生产",
            )
        if bundle.image_digest.lower() != source_image.image_digest.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"源镜像 SHA256 Digest ({source_image.image_digest}) 与冻结发布包锁定摘要 "
                    f"({bundle.image_digest}) 不一致，拒绝晋级生产"
                ),
            )

    source_registry = source_image.registry_url or _registry_url_for_env(app_obj, source_image.env)
    target_registry = _registry_url_for_env(app_obj, target_norm)
    # Snapshot values before a failure rollback so the failed/rejected promotion row survives.
    source_image_id_value = source_image.id
    source_env_value = source_image.env
    source_digest_value = source_image.image_digest
    image_name_value = source_image.image_name
    image_tag_value = source_image.image_tag
    actor_username = actor.username
    bundle_for_record = bundle_id if target_norm == "prod" else None
    mode = _current_registry_mode()
    token = _PROMOTION_CONTEXT.set((source_env_value, target_norm))
    try:
        try:
            # Keep the original two-argument call: source/target environments are bound
            # in the context variable and consumed by get_registry_adapter.
            adapter = get_registry_adapter(source_registry, target_registry)
            mode = adapter.mode
            promoted_digest = adapter.copy_manifest(
                source_registry=source_registry,
                target_registry=target_registry,
                image_name=image_name_value,
                image_tag=image_tag_value,
                image_digest=source_digest_value,
            )
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            rejected = isinstance(exc, HTTPException) and exc.status_code in (400, 403)
            failed_promotion = ImagePromotion(
                app_id=app_id,
                source_image_id=source_image_id_value,
                target_image_id=None,
                source_env=source_env_value,
                target_env=target_norm,
                image_digest=source_digest_value,
                bundle_id=bundle_for_record,
                mode=mode,
                status="rejected" if rejected else "failed",
                promoted_by=actor_username,
                created_at=utc_now(),
            )
            db.add(failed_promotion)
            db.commit()
            if isinstance(exc, HTTPException):
                raise HTTPException(
                    status_code=exc.status_code,
                    detail=exc.detail,
                    headers=getattr(exc, "headers", None),
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"镜像晋级失败：仓库适配器发生内部错误（{type(exc).__name__}）",
            ) from exc
    finally:
        _PROMOTION_CONTEXT.reset(token)

    now = utc_now()
    target_image = ImageRecord(
        app_id=app_id,
        env=target_norm,
        registry_url=target_registry,
        image_name=image_name_value,
        image_tag=image_tag_value,
        image_digest=promoted_digest,
        git_commit=source_image.git_commit or "",
        source_image_id=source_image_id_value,
        pushed_by=actor_username,
        created_at=now,
    )
    db.add(target_image)
    db.flush()

    promotion = ImagePromotion(
        app_id=app_id,
        source_image_id=source_image_id_value,
        target_image_id=target_image.id,
        source_env=source_env_value,
        target_env=target_norm,
        image_digest=promoted_digest,
        bundle_id=bundle_for_record,
        mode=adapter.mode,
        status="success",
        promoted_by=actor_username,
        created_at=now,
    )
    db.add(promotion)
    db.commit()
    db.refresh(promotion)
    return promotion


def serialize_image_record(record: ImageRecord) -> dict:
    registry_prefix = (record.registry_url or "").rstrip("/")
    image_ref = (
        f"{registry_prefix}/{record.image_name}:{record.image_tag}"
        if registry_prefix
        else f"{record.image_name}:{record.image_tag}"
    )
    return {
        "id": record.id,
        "app_id": record.app_id,
        "env": record.env,
        "registry_url": record.registry_url or "",
        "image_name": record.image_name,
        "image_tag": record.image_tag,
        "image_ref": image_ref,
        "image_digest": record.image_digest,
        "git_commit": record.git_commit or "",
        "source_image_id": record.source_image_id,
        "pushed_by": record.pushed_by or "",
        "created_at": utc_iso_z(record.created_at),
    }


def serialize_image_promotion(prom: ImagePromotion) -> dict:
    return {
        "id": prom.id,
        "app_id": prom.app_id,
        "source_image_id": prom.source_image_id,
        "target_image_id": prom.target_image_id,
        "source_env": prom.source_env,
        "target_env": prom.target_env,
        "image_digest": prom.image_digest,
        "bundle_id": prom.bundle_id,
        "mode": prom.mode,
        "status": prom.status,
        "promoted_by": prom.promoted_by or "",
        "created_at": utc_iso_z(prom.created_at),
    }


__all__ = [
    "HarborRegistryAdapter",
    "SimulationRegistryAdapter",
    "VALID_ENVS",
    "build_ssl_context",
    "get_registry_adapter",
    "normalize_and_validate_digest",
    "promote_image",
    "register_dev_image",
    "serialize_image_promotion",
    "serialize_image_record",
]

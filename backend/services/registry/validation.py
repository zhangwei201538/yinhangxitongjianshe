from __future__ import annotations

import ipaddress
import re
import ssl
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from fastapi import HTTPException, status

from backend.core.config import settings

VALID_ENVS = {"dev", "preprod", "prod"}
_IMAGE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/\-]{0,254}$")
_PROMOTION_CONTEXT: ContextVar[tuple[str, str] | None] = ContextVar("aether_registry_promotion_envs", default=None)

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

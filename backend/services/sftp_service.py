"""Web SFTP transport built on the same pinned-host-key SSH client as Web SSH.

The module keeps the Paramiko client behind a small context-manager factory so
route tests can inject a fake SFTP implementation without a real SSH server.
Remote paths are POSIX paths only and are normalized before they reach SFTP.
"""
from __future__ import annotations

import posixpath
import stat as stat_module
import unicodedata
from datetime import UTC, datetime
from typing import Any, Callable, ContextManager, Optional, Protocol

from backend.core.config import settings
from backend.core.time_utils import utc_iso_z
from backend.models.models import ServerAsset
from backend.services.ssh_hostkeys import create_ssh_client
from backend.services.ssh_service import load_ssh_private_key

REMOTE_SFTP_TIMEOUT_SECONDS = 10.0
SFTP_CHUNK_SIZE = 64 * 1024


class SftpPathError(ValueError):
    """A remote path or upload filename violated the POSIX path policy."""


class SftpTooLargeError(RuntimeError):
    """An upload exceeded OPS_SFTP_MAX_BYTES while streaming."""


class SftpSession(Protocol):
    def __enter__(self) -> Any: ...

    def __exit__(self, exc_type, exc, tb) -> None: ...


SftpFactory = Callable[[ServerAsset], ContextManager[Any]]


class ParamikoSftpSession:
    """Open one short-lived SFTP session with strict host-key verification."""

    def __init__(self, asset: ServerAsset, *, timeout: float = REMOTE_SFTP_TIMEOUT_SECONDS) -> None:
        self.asset = asset
        self.timeout = timeout
        self.client = None
        self.sftp = None

    def __enter__(self):
        asset = self.asset
        client = create_ssh_client(
            asset.ip,
            int(asset.port or 22),
            expected_fingerprint=getattr(asset, "ssh_host_key_fingerprint", ""),
        )
        try:
            kwargs = {
                "hostname": asset.ip,
                "port": int(asset.port or 22),
                "username": asset.ssh_user or "root",
                "timeout": self.timeout,
                "banner_timeout": self.timeout,
                "auth_timeout": self.timeout,
                "allow_agent": False,
                "look_for_keys": False,
            }
            if asset.auth_type == "key":
                if not asset.ssh_key:
                    raise ValueError("SSH key 资产未配置私钥，拒绝连接")
                kwargs["pkey"] = load_ssh_private_key(asset.ssh_key)
            elif asset.auth_type == "password":
                if not asset.ssh_password:
                    raise ValueError("SSH password 资产未配置密码，拒绝连接")
                kwargs["password"] = asset.ssh_password
            else:
                raise ValueError(f"不支持的 SFTP 认证类型: {asset.auth_type}")
            client.connect(**kwargs)
            sftp = client.open_sftp()
            channel = sftp.get_channel()
            if channel is not None and hasattr(channel, "settimeout"):
                channel.settimeout(self.timeout)
            self.client = client
            self.sftp = sftp
            return sftp
        except Exception:
            try:
                client.close()
            finally:
                raise

    def __exit__(self, exc_type, exc, tb) -> None:
        sftp, client = self.sftp, self.client
        self.sftp = None
        self.client = None
        if sftp is not None:
            try:
                sftp.close()
            except Exception:
                pass
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


_sftp_factory_override: Optional[SftpFactory] = None


def set_sftp_factory(factory: Optional[SftpFactory]) -> None:
    """Install a test/local factory; pass None to restore Paramiko."""
    global _sftp_factory_override
    _sftp_factory_override = factory


def get_sftp_factory() -> SftpFactory:
    return _sftp_factory_override or ParamikoSftpSession


def open_sftp_session(asset: ServerAsset) -> ContextManager[Any]:
    return get_sftp_factory()(asset)


def normalize_remote_path(raw: object) -> str:
    """Validate and normalize an absolute POSIX remote path."""
    text = "" if raw is None else str(raw)
    if not text:
        raise SftpPathError("远端路径不能为空")
    if len(text) > 4096:
        raise SftpPathError("远端路径过长")
    for char in text:
        if ord(char) < 32 or ord(char) == 127 or unicodedata.category(char) in {"Cc", "Cf"}:
            raise SftpPathError("远端路径包含控制字符")
    if not text.startswith("/"):
        raise SftpPathError("远端路径必须为绝对 POSIX 路径")
    normalized = posixpath.normpath(text)
    if normalized.startswith("//"):
        normalized = "/" + normalized.lstrip("/")
    return normalized


def safe_upload_name(raw: object) -> str:
    """Return a single basename for an uploaded file and reject traversal/control input."""
    text = "" if raw is None else str(raw)
    if not text:
        raise SftpPathError("上传文件名不能为空")
    if any(ord(char) < 32 or ord(char) == 127 or unicodedata.category(char) in {"Cc", "Cf"} for char in text):
        raise SftpPathError("上传文件名包含控制字符")
    normalized = text.replace("\\", "/")
    if "/" in normalized:
        raise SftpPathError("上传文件名不能包含路径分隔符")
    name = normalized
    if name in {"", ".", ".."}:
        raise SftpPathError("上传文件名无效")
    if len(name.encode("utf-8", errors="ignore")) > 255:
        raise SftpPathError("上传文件名过长")
    return name


def audit_path_snippet(raw: object, limit: int = 160) -> str:
    """Bounded, single-line path for audit targets/details."""
    text = "" if raw is None else str(raw)
    cleaned = "".join("?" if ord(char) < 32 or ord(char) == 127 else char for char in text)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1] + "…"


def _mtime_iso(value: object) -> Optional[str]:
    if value is None:
        return None
    try:
        timestamp = float(str(value))
        if timestamp <= 0:
            return None
        dt = datetime.fromtimestamp(timestamp, tz=UTC).replace(tzinfo=None)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return utc_iso_z(dt)


def serialize_entries(base_path: str, attrs: list[Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for attr in attrs:
        name = str(getattr(attr, "filename", "") or "")
        if name in {"", ".", ".."} or "/" in name:
            continue
        mode = int(getattr(attr, "st_mode", 0) or 0)
        is_dir = stat_module.S_ISDIR(mode)
        entries.append(
            {
                "name": name,
                "path": posixpath.join(base_path, name),
                "is_dir": is_dir,
                "size": int(getattr(attr, "st_size", 0) or 0),
                "mtime": _mtime_iso(getattr(attr, "st_mtime", None)),
            }
        )
    entries.sort(key=lambda item: (not item["is_dir"], item["name"]))
    return entries


def max_upload_bytes() -> int:
    return max(1, int(settings.SFTP_MAX_BYTES))

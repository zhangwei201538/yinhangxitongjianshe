import base64
import hashlib
import logging
import threading
from pathlib import Path
from typing import Callable, Optional

import paramiko

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.services.audit_service import record_audit

logger = logging.getLogger("uvicorn.error")

# Serialise appends within one process. Appending (instead of rewriting the
# whole file) keeps independent API/Worker first-connections from clobbering
# each other's known_hosts entries.
_KNOWN_HOSTS_LOCK = threading.Lock()

HostKeyCallback = Callable[[paramiko.PKey], None]


def fingerprint(key: paramiko.PKey) -> str:
    """Modern SHA256 fingerprint (same shape as OpenSSH's SHA256:... form)."""
    digest = hashlib.sha256(key.asbytes()).digest()
    encoded = base64.b64encode(digest).decode("ascii").rstrip("=")
    return f"SHA256:{encoded}"


def known_hosts_key(hostname: str, port: int) -> str:
    """Paramiko/OpenSSH known_hosts key: plain host for 22, [host]:port otherwise."""
    return hostname if int(port) == 22 else f"[{hostname}]:{int(port)}"


def _known_host_line(host_key: str, key: paramiko.PKey) -> str:
    return f"{host_key} {key.get_name()} {key.get_base64()}\n"


def append_known_host(path: Path, host_key: str, key: paramiko.PKey) -> bool:
    """Append one known_hosts line if the same entry is not already present.

    Returns True when a new line was written. Reading the file for duplicate
    detection is safe; the only write is a single append under a process lock.
    """
    line = _known_host_line(host_key, key)
    with _KNOWN_HOSTS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                content = ""
            if any(existing.strip() == line.strip() for existing in content.splitlines()):
                return False
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line)
    return True


class TrustOnFirstUsePolicy(paramiko.MissingHostKeyPolicy):
    """Persist the first key seen for a host, then pin it like known_hosts."""

    def __init__(
        self,
        known_hosts_file: Path,
        host_key: str,
        on_learned: Optional[HostKeyCallback] = None,
    ) -> None:
        self.known_hosts_file = Path(known_hosts_file)
        self.host_key = host_key
        self.on_learned = on_learned

    def missing_host_key(self, client, hostname, key) -> None:
        try:
            append_known_host(self.known_hosts_file, self.host_key, key)
        except Exception:
            # Persistence failure must not break the connection; it only means
            # this host will be prompted again on the next connection.
            logger.error("known_hosts 写入失败 host=%s", self.host_key, exc_info=True)
        try:
            client.get_host_keys().add(self.host_key, key.get_name(), key)
        except Exception:
            logger.warning("known_hosts 内存缓存更新失败 host=%s", self.host_key, exc_info=True)
        if self.on_learned is not None:
            try:
                self.on_learned(key)
            except Exception:
                logger.error("SSH 主机密钥学习审计失败 host=%s", self.host_key, exc_info=True)


def create_ssh_client(
    hostname: str,
    port: int,
    on_learned: Optional[HostKeyCallback] = None,
) -> paramiko.SSHClient:
    """Build an SSHClient with the configured host-key policy.

    strict: RejectPolicy, known hosts only. tofu: persist first-seen keys;
    later key changes still raise BadHostKeyException before the policy runs.
    """
    client = paramiko.SSHClient()
    path = Path(settings.KNOWN_HOSTS_FILE)
    if path.exists():
        try:
            client.load_host_keys(str(path))
        except Exception:
            logger.error("known_hosts 读取失败 path=%s", path, exc_info=True)
            raise
    if settings.SSH_HOST_KEY_POLICY == "strict":
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
    else:
        client.set_missing_host_key_policy(
            TrustOnFirstUsePolicy(
                path,
                known_hosts_key(hostname, port),
                on_learned=on_learned,
            )
        )
    return client


def _record_host_key_event(
    username: str,
    host: str,
    port: int,
    action: str,
    status: str,
    detail: str,
) -> None:
    try:
        db = SessionLocal()
    except Exception:
        logger.error("SSH 主机密钥审计无法打开数据库 action=%s host=%s", action, host, exc_info=True)
        return
    try:
        record_audit(
            db,
            username=username or "system",
            module="SSH",
            action=action,
            target=f"{host}:{port}",
            detail=detail,
            status=status,
        )
    except Exception:
        logger.error("SSH 主机密钥审计写入失败 action=%s host=%s", action, host, exc_info=True)
    finally:
        db.close()


def record_host_key_learned(username: str, host: str, port: int, key: paramiko.PKey) -> None:
    _record_host_key_event(
        username,
        host,
        port,
        action="SSH_HOST_KEY_LEARNED",
        status="success",
        detail=(
            f"首次信任 SSH 主机密钥: host={host} port={port} "
            f"类型={key.get_name()} 指纹={fingerprint(key)}"
        ),
    )


def record_host_key_mismatch(
    username: str,
    host: str,
    port: int,
    expected_key: paramiko.PKey,
    got_key: paramiko.PKey,
) -> None:
    _record_host_key_event(
        username,
        host,
        port,
        action="SSH_HOST_KEY_MISMATCH",
        status="failed",
        detail=(
            f"SSH 主机密钥不匹配: host={host} port={port} "
            f"期望类型={expected_key.get_name()} 期望指纹={fingerprint(expected_key)} "
            f"实际类型={got_key.get_name()} 实际指纹={fingerprint(got_key)}"
        ),
    )

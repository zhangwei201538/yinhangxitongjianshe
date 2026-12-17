"""Strict SSH host-key verification against an admin-confirmed asset fingerprint.

Unknown hosts are always rejected. A presented key is accepted only when its
OpenSSH SHA256 fingerprint exactly matches the value stored on ``ServerAsset``.
Updating that stored value is an explicit admin-only confirmation API action;
connections never trust-on-first-use and never persist a key automatically.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
from typing import Optional

import paramiko

from backend.core.database import SessionLocal
from backend.services.audit_service import record_audit

logger = logging.getLogger("uvicorn.error")


def fingerprint(key: paramiko.PKey) -> str:
    """Modern SHA256 fingerprint (same shape as OpenSSH's SHA256:... form)."""
    digest = hashlib.sha256(key.asbytes()).digest()
    encoded = base64.b64encode(digest).decode("ascii").rstrip("=")
    return f"SHA256:{encoded}"


def fingerprint_text(value: object) -> str:
    if isinstance(value, paramiko.PKey):
        return fingerprint(value)
    return str(value or "")


class SSHHostKeyError(paramiko.SSHException):
    """Raised by the strict host-key policy before any credential is sent."""

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        expected_fingerprint: str = "",
        actual_fingerprint: str = "",
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.expected_fingerprint = expected_fingerprint
        self.actual_fingerprint = actual_fingerprint


class ConfirmedFingerprintPolicy(paramiko.MissingHostKeyPolicy):
    """Accept only the exact fingerprint pinned on the asset; reject everything else."""

    def __init__(self, expected_fingerprint: Optional[str], host_key: str) -> None:
        self.expected_fingerprint = (expected_fingerprint or "").strip()
        self.host_key = host_key

    def missing_host_key(self, client, hostname, key) -> None:
        presented = fingerprint(key)
        key_name = key.get_name()
        if not self.expected_fingerprint:
            raise SSHHostKeyError(
                f"SSH 主机密钥未确认（{hostname}，{key_name}，{presented}）；"
                "请由管理员先确认并保存指纹后再连接",
                reason="unknown",
                actual_fingerprint=presented,
            )
        if not hmac.compare_digest(self.expected_fingerprint, presented):
            raise SSHHostKeyError(
                f"SSH 主机密钥不匹配（{hostname}）：期望 {self.expected_fingerprint}，"
                f"实际 {presented}；已拒绝连接，需管理员复核确认",
                reason="mismatch",
                expected_fingerprint=self.expected_fingerprint,
                actual_fingerprint=presented,
            )
        client.get_host_keys().add(self.host_key, key_name, key)


def create_ssh_client(
    hostname: str,
    port: int,
    *,
    expected_fingerprint: Optional[str] = None,
) -> paramiko.SSHClient:
    """Build an SSHClient with strict asset-pinned host-key verification."""
    client = paramiko.SSHClient()
    host_key = hostname if int(port) == 22 else f"[{hostname}]:{int(port)}"
    client.set_missing_host_key_policy(ConfirmedFingerprintPolicy(expected_fingerprint, host_key))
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


def record_host_key_mismatch(
    username: str,
    host: str,
    port: int,
    expected: object,
    got: object,
) -> None:
    _record_host_key_event(
        username,
        host,
        port,
        action="SSH_HOST_KEY_MISMATCH",
        status="failed",
        detail=(
            f"SSH 主机密钥不匹配: host={host} port={port} "
            f"期望指纹={fingerprint_text(expected)} 实际指纹={fingerprint_text(got)}"
        ),
    )


def record_host_key_unknown(
    username: str,
    host: str,
    port: int,
    got: object,
) -> None:
    _record_host_key_event(
        username,
        host,
        port,
        action="SSH_HOST_KEY_UNKNOWN",
        status="failed",
        detail=(
            f"SSH 主机密钥未确认，已拒绝连接: host={host} port={port} "
            f"实际指纹={fingerprint_text(got)}"
        ),
    )


def record_host_key_error(username: str, host: str, port: int, exc: SSHHostKeyError) -> None:
    if exc.reason == "mismatch":
        record_host_key_mismatch(
            username, host, port, exc.expected_fingerprint, exc.actual_fingerprint
        )
    else:
        record_host_key_unknown(username, host, port, exc.actual_fingerprint)

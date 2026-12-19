"""Asciicast v2 Web SSH recording with credential-line redaction and a file index."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from backend.core.config import settings
from backend.core.redaction import looks_like_secret_input, redact_sensitive_text

logger = logging.getLogger("uvicorn.error")

_PASSWORD_PROMPT_RE = re.compile(
    r"(?i)(?:password|passphrase|pin|口令|密码)[^\r\n:：]{0,24}[:：]\s*$"
)
_PASSWORD_PROMPT_ANY_RE = re.compile(r"(?i)(?:password|passphrase|pin|口令|密码)[^\r\n:：]{0,24}[:：]")
_REDACTED = "[REDACTED]"


@dataclass(frozen=True)
class RecordingInfo:
    path: Path
    session_id: str
    username: str
    asset_id: Optional[int]
    asset_name: str
    client_ip: str
    started_at: float
    size_bytes: int
    header: dict[str, Any]

    def to_dict(self, *, include_header: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "session_id": self.session_id,
            "username": self.username,
            "asset_id": self.asset_id,
            "asset_name": self.asset_name,
            "client_ip": self.client_ip,
            "started_at": datetime.fromtimestamp(self.started_at, UTC).isoformat().replace("+00:00", "Z"),
            "size_bytes": self.size_bytes,
            "filename": self.path.name,
        }
        if include_header:
            data["header"] = self.header
        return data


class AsciicastRecorder:
    """Append-only asciicast v2 writer.

    Input is sanitized before it reaches disk. After a password-like prompt only a
    fixed mask is written, and the next output line break is suppressed so terminal
    echo cannot leak the secret. Oversized output is truncated to a bounded budget.
    """

    MAX_EVENT_CHARS = 1_000_000
    MAX_RECORDING_BYTES = 64 * 1024 * 1024

    def __init__(
        self,
        *,
        session_id: str,
        username: str,
        asset_id: Optional[int],
        asset_name: str,
        client_ip: str,
        output_dir: Optional[Path | str] = None,
        width: int = 120,
        height: int = 36,
    ) -> None:
        self.session_id = session_id or "unknown"
        self.username = username or "unknown"
        self.asset_id = asset_id
        self.asset_name = asset_name or ""
        self.client_ip = client_ip or ""
        directory = Path(output_dir) if output_dir is not None else Path(settings.SSH_RECORDING_DIR)
        directory.mkdir(parents=True, exist_ok=True)
        filename = hashlib.sha256(self.session_id.encode("utf-8")).hexdigest()[:40] + ".cast"
        self.path = directory / filename
        self._started = time.time()
        self._started_monotonic = time.monotonic()
        self._lock = threading.RLock()
        self._closed = False
        self._bytes_written = 0
        self._secret_mode = False
        self._suppress_echo_until_newline = False
        header = {
            "version": 2,
            "width": max(1, int(width)),
            "height": max(1, int(height)),
            "timestamp": int(self._started),
            "title": f"{self.username}@{self.asset_name}",
            "env": {"TERM": "xterm-256color", "OPS_SESSION_ID": self.session_id},
            "session_id": self.session_id,
            "username": self.username,
            "asset_id": self.asset_id,
            "asset_name": self.asset_name,
            "client_ip": self.client_ip,
        }
        fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        self._handle = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        self._write_line(header)

    def _write_line(self, value: Any) -> None:
        if self._closed or self._bytes_written >= self.MAX_RECORDING_BYTES:
            return
        line = json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"
        encoded = line.encode("utf-8")
        remaining = self.MAX_RECORDING_BYTES - self._bytes_written
        if len(encoded) > remaining:
            return
        self._handle.write(line)
        self._handle.flush()
        self._bytes_written += len(encoded)

    def _event(self, kind: str, data: str) -> None:
        if not data:
            return
        if len(data) > self.MAX_EVENT_CHARS:
            data = data[: self.MAX_EVENT_CHARS] + "\n[TRUNCATED]"
        self._write_line([round(time.monotonic() - self._started_monotonic, 6), kind, data])

    def record_output(self, data: str) -> None:
        if not data or self._closed:
            return
        with self._lock:
            original = data
            if self._suppress_echo_until_newline:
                # The shell's echo of a just-entered secret is never written.
                newline = data.find("\n")
                if newline < 0:
                    return
                data = data[newline + 1 :]
                self._suppress_echo_until_newline = False
            if self._secret_mode:
                # While a password prompt is active, output may contain terminal echo.
                # Keep a trailing prompt only, never content that resembles an echo.
                prompt_match = None
                for match in _PASSWORD_PROMPT_ANY_RE.finditer(data):
                    prompt_match = match
                if prompt_match:
                    data = data[prompt_match.start() :]
                else:
                    return
            else:
                data = redact_sensitive_text(data)
            if _PASSWORD_PROMPT_RE.search(original.strip()) or (
                self._secret_mode and _PASSWORD_PROMPT_RE.search(data.strip())
            ):
                self._secret_mode = True
            self._event("o", data)

    def record_input(self, data: str) -> None:
        if not data or self._closed:
            return
        with self._lock:
            original = data
            if self._secret_mode:
                ended = "\n" in original or "\r" in original
                suffix = "\r\n" if ("\r\n" in original or "\n" in original) else ("\r" if "\r" in original else "")
                self._event("i", _REDACTED + suffix)
                if ended:
                    self._secret_mode = False
                    self._suppress_echo_until_newline = True
                return
            sanitized = redact_sensitive_text(original)
            secretish = looks_like_secret_input(original)
            if secretish:
                # If a secret-like command still contains a bare value, mask the complete line.
                if sanitized == original and not re.search(r"(?i)passwd|chpasswd|read\s+-[sp]", original):
                    sanitized = _REDACTED + ("\r\n" if "\n" in original else ("\r" if "\r" in original else ""))
                elif "\n" in original or "\r" in original:
                    self._suppress_echo_until_newline = True
            self._event("i", sanitized)

    def close(self) -> Path:
        with self._lock:
            if not self._closed:
                self._closed = True
                try:
                    self._handle.flush()
                    os.fsync(self._handle.fileno())
                except OSError:
                    logger.exception("SSH 录像落盘 fsync 失败 session_id=%s", self.session_id)
                finally:
                    self._handle.close()
            return self.path


def _parse_header(line: str) -> dict[str, Any]:
    try:
        value = json.loads(line)
    except (TypeError, ValueError) as exc:
        raise ValueError("录像文件头不是合法 JSON") from exc
    if not isinstance(value, dict) or value.get("version") != 2:
        raise ValueError("仅支持 asciicast v2 录像")
    return value


def search_recordings(
    *,
    output_dir: Optional[Path | str] = None,
    session_id: Optional[str] = None,
    username: Optional[str] = None,
    asset_id: Optional[int] = None,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    limit: int = 200,
) -> list[RecordingInfo]:
    directory = Path(output_dir) if output_dir is not None else Path(settings.SSH_RECORDING_DIR)
    if not directory.exists():
        return []
    result: list[RecordingInfo] = []
    for path in sorted(directory.glob("*.cast"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            with path.open("r", encoding="utf-8") as handle:
                header = _parse_header(handle.readline())
        except (OSError, ValueError):
            continue
        info = RecordingInfo(
            path=path,
            session_id=str(header.get("session_id") or ""),
            username=str(header.get("username") or ""),
            asset_id=header.get("asset_id") if isinstance(header.get("asset_id"), int) else None,
            asset_name=str(header.get("asset_name") or ""),
            client_ip=str(header.get("client_ip") or ""),
            started_at=float(header.get("timestamp") or path.stat().st_mtime),
            size_bytes=path.stat().st_size,
            header=header,
        )
        if session_id and session_id not in info.session_id:
            continue
        if username and username != info.username:
            continue
        if asset_id is not None and asset_id != info.asset_id:
            continue
        if start is not None and info.started_at < start.timestamp():
            continue
        if end is not None and info.started_at > end.timestamp():
            continue
        result.append(info)
        if len(result) >= max(1, min(limit, 1000)):
            break
    return result


def find_recording(session_id: str, output_dir: Optional[Path | str] = None) -> Optional[RecordingInfo]:
    for info in search_recordings(output_dir=output_dir, session_id=session_id, limit=1000):
        if info.session_id == session_id:
            return info
    return None


def load_recording(session_id: str, path: Path | str) -> dict[str, Any]:
    target = Path(path)
    if target.suffix != ".cast":
        raise ValueError("录像路径必须为 .cast 文件")
    with target.open("r", encoding="utf-8") as handle:
        header = _parse_header(handle.readline())
        if header.get("session_id") != session_id:
            raise ValueError("录像文件与会话 ID 不匹配")
        events: list[list[Any]] = []
        for line in handle:
            if not line.strip():
                continue
            event = json.loads(line)
            if (
                not isinstance(event, list)
                or len(event) != 3
                or not isinstance(event[0], (int, float))
                or event[1] not in {"i", "o", "r", "m"}
                or not isinstance(event[2], str)
            ):
                raise ValueError("录像事件格式无效")
            events.append(event)
    return {"session_id": session_id, "version": header["version"], "header": header, "events": events}

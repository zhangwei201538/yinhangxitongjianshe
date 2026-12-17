"""Small, dependency-free secret redaction helpers.

These helpers are intentionally conservative: when text looks like it carries a
credential (``password=...``, ``token=...``, private-key PEM blocks, URL
userinfo, provider query tokens), the value is replaced before it reaches an
audit row, a batch result, an error message, or an SSH command audit record.
"""
from __future__ import annotations

import re

MASK = "[REDACTED]"

_PEM_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_URL_USERINFO_RE = re.compile(r"(?P<prefix>[A-Za-z][A-Za-z0-9+.\-]*://)(?P<user>[^/\s:@]*):(?P<pw>[^/\s@]+)@")
_AUTH_HEADER_RE = re.compile(r"(?i)(authorization\s*[:=]\s*)(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=\-]+")
_QUERY_SECRET_RE = re.compile(
    r"(?i)(?P<prefix>[?&](?:access_token|token|key|api_key|secret|sign|signature|password|passwd|pwd|webhook[_-]?secret)=)(?P<value>[^&#\s\"']+)"
)
_KV_SECRET_RE = re.compile(
    r"(?i)(?P<prefix>\b(?:[A-Z0-9_]*?(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)[A-Z0-9_]*?)\s*(?:=>|:=|=|:)\s*)(?P<quote>[\"']?)(?P<value>[^\s,;\"'&]+)"
)
_CLI_SECRET_RE = re.compile(
    r"(?i)(?P<prefix>\b(?:sshpass\s+-p|mysql\s+-p|curl\s+-u|--password(?:=|\s+)|--token(?:=|\s+)|--secret(?:=|\s+)))(?P<value>[^\s\"']+)"
)


def redact_sensitive_text(value: object) -> str:
    """Return text with common secret shapes removed."""
    text = "" if value is None else str(value)
    if not text:
        return text
    text = _PEM_PRIVATE_KEY_RE.sub(f"{MASK} (private key omitted)", text)
    text = _URL_USERINFO_RE.sub(lambda m: f"{m.group('prefix')}{m.group('user')}:{MASK}@", text)
    text = _AUTH_HEADER_RE.sub(lambda m: f"{m.group(1)}{MASK}", text)
    text = _QUERY_SECRET_RE.sub(lambda m: f"{m.group('prefix')}{MASK}", text)
    text = _CLI_SECRET_RE.sub(lambda m: f"{m.group('prefix')}{MASK}", text)
    text = _KV_SECRET_RE.sub(lambda m: f"{m.group('prefix')}{m.group('quote')}{MASK}", text)
    return text


_SENSITIVE_COMMAND_RE = re.compile(
    r"(?i)("
    r"password\s*=|passwd\s*=|db_pass|pwd\s*=|secret\s*=|token\s*=|"
    r"private key|authorization\s*[:=]|bearer\s+\S+|"
    r"sshpass\s+-p|mysql\s+-p|mysqldump\s+-p|curl\s+-u\s+\S+|wget\s+--password|"
    r"https?://[^/\s:@]+:[^/\s@]+@|"
    r"\bpasswd\b|\bchpasswd\b|read\s+-[sp]|"
    r"\b(?:api[_-]?key|access[_-]?key|client[_-]?secret)\s*[:=]"
    r")"
)


def looks_like_secret_input(command: object) -> bool:
    """True when a terminal line probably contains interactive credentials."""
    text = "" if command is None else str(command)
    if not text.strip():
        return False
    return bool(_SENSITIVE_COMMAND_RE.search(text))

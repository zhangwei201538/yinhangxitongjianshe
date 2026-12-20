"""Interactive Web SSH command guard (bastion audit hook).

The guard reconstructs terminal command lines from the same key stream already
used for command auditing, neutralizes high-risk lines with Ctrl-C before the
shell can execute them, and records only the matched rule/session metadata —
never the raw command text (which may embed passwords or other secrets).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from backend.core.database import SessionLocal
from backend.services.audit_service import record_audit
from backend.services.command_guard import BLOCK_RULES, CONFIRM_RULES
from backend.services.terminal_audit import TerminalCommandAssembler


@dataclass(frozen=True)
class TerminalRuleHit:
    rule_id: str
    reason: str
    audit_tag: str = ""


SSH_HIGH_RISK_RULES: tuple[tuple[str, object, str], ...] = tuple(
    (f"SSH-BLOCK-{index:02d}", regex, reason)
    for index, (regex, reason) in enumerate(BLOCK_RULES, start=1)
) + tuple(
    (f"SSH-CONFIRM-{index:02d}", regex, reason)
    for index, (regex, reason) in enumerate(CONFIRM_RULES, start=1)
)

# Obfuscated download-and-execute / inline interpreter bypasses. They are evaluated
# before the ordinary confirm rules so they are blocked even with dual-control consent
# and carry an explicit machine-readable audit tag.
SSH_BYPASS_RULES: tuple[tuple[str, re.Pattern[str], str, str], ...] = (
    (
        "SSH-BYPASS-BASE64",
        re.compile(
            r"\bbase64\b[^\r\n;|&]*(?:\s-[a-z]*d[a-z]*\b|\s--decode\b)[^\r\n;|&]*"
            r"\|\s*(?:sudo\s+)?(?:env\s+)?(?:\w+=\S+\s+)*(?:bash|sh|zsh|dash|ksh|python[0-9.]*)\b",
            re.IGNORECASE,
        ),
        "base64 解码后管道执行脚本（编码绕过）",
        "BYPASS_BASE64_PIPE_EXEC",
    ),
    (
        "SSH-BYPASS-DOWNLOAD",
        re.compile(
            r"\b(?:curl|wget)\b[^\r\n|]*\|\s*(?:sudo\s+)?(?:env\s+)?(?:\w+=\S+\s+)*"
            r"(?:bash|sh|zsh|dash|ksh|python[0-9.]*|perl|ruby)\b",
            re.IGNORECASE,
        ),
        "下载脚本后直接管道执行（curl/wget pipe shell）",
        "BYPASS_DOWNLOAD_PIPE_EXEC",
    ),
    (
        "SSH-BYPASS-INLINE",
        re.compile(
            r"\b(?:python[0-9.]*|pypy[0-9.]*|perl|ruby)\b[^\r\n]*(?:^|\s)-(?:c|e)\s+",
            re.IGNORECASE,
        ),
        "解释器内联代码执行（python -c / perl -e 等绕过）",
        "BYPASS_INLINE_INTERPRETER",
    ),
    (
        "SSH-BYPASS-SHELL-C",
        re.compile(
            r"\b(?:bash|sh|zsh|dash|ksh)\b[^\r\n]*\s-c\s+[^\r\n]+",
            re.IGNORECASE,
        ),
        "子 shell 内联命令执行（shell -c 绕过）",
        "BYPASS_SHELL_C",
    ),
)


def match_ssh_high_risk(command: str) -> Optional[TerminalRuleHit]:
    text = command or ""
    for rule_id, regex, reason, audit_tag in SSH_BYPASS_RULES:
        if regex.search(text):
            return TerminalRuleHit(rule_id=rule_id, reason=reason, audit_tag=audit_tag)
    for rule_id, regex, reason in SSH_HIGH_RISK_RULES:
        if regex.search(text):
            return TerminalRuleHit(rule_id=rule_id, reason=reason)
    return None


class TerminalInputGuard:
    """Filter client keystrokes before forwarding to local PTY/Paramiko/simulated shell."""

    def __init__(self, *, confirm_allowed: bool = False) -> None:
        self._assembler = TerminalCommandAssembler()
        self._skip_lf_after_blocked_cr = False
        # A separately verified dual-control token may release only confirm-level rules.
        # Catastrophic SSH-BLOCK rules can never be released through this switch.
        self._confirm_allowed = bool(confirm_allowed)

    def set_confirm_allowed(self, allowed: bool) -> None:
        """Release/withdraw confirm-level only; catastrophic block rules stay active."""
        self._confirm_allowed = bool(allowed)

    def filter(self, data: str) -> tuple[str, list[TerminalRuleHit]]:
        output: list[str] = []
        hits: list[TerminalRuleHit] = []
        for ch in data or "":
            if ch == "\n" and self._skip_lf_after_blocked_cr:
                self._skip_lf_after_blocked_cr = False
                continue
            self._skip_lf_after_blocked_cr = False
            events = self._assembler.feed(ch)
            hit: Optional[TerminalRuleHit] = None
            if ch in ("\r", "\n"):
                for event in events:
                    if event.eof:
                        continue
                    hit = match_ssh_high_risk(event.text)
                    if hit is not None:
                        break
            if hit is not None and hit.rule_id.startswith("SSH-CONFIRM") and self._confirm_allowed:
                # Confirm-level dangerous command approved by the external two-person hook.
                hit = None
            if hit is not None:
                # Replace Enter with Ctrl-C: the shell discards the line instead of
                # executing it. The substituted byte is also what handlers audit.
                output.append("\x03")
                hits.append(hit)
                if ch == "\r":
                    self._skip_lf_after_blocked_cr = True
            else:
                output.append(ch)
        return "".join(output), hits


def record_blocked_terminal_command(
    *,
    username: str,
    hostname: str,
    session_id: str,
    hit: TerminalRuleHit,
    client_ip: str,
) -> None:
    """Persist a blocked-command audit record without any raw command/input text."""
    db = SessionLocal()
    try:
        record_audit(
            db,
            username=username,
            module="SSH",
            action="SSH_COMMAND_BLOCKED",
            target=hostname,
            detail=(
                f"命中高危命令规则 {hit.rule_id}（{hit.reason}）；"
                f"session_id={session_id or 'unknown'}；"
                + (f"审计标记={hit.audit_tag}；" if hit.audit_tag else "")
                + "输入原文已省略"
            ),
            client_ip=client_ip,
            status="failed",
        )
    finally:
        db.close()

"""Interactive Web SSH command guard (bastion audit hook).

The guard reconstructs terminal command lines from the same key stream already
used for command auditing, neutralizes high-risk lines with Ctrl-C before the
shell can execute them, and records only the matched rule/session metadata —
never the raw command text (which may embed passwords or other secrets).
"""
from __future__ import annotations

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


SSH_HIGH_RISK_RULES: tuple[tuple[str, object, str], ...] = tuple(
    (f"SSH-BLOCK-{index:02d}", regex, reason)
    for index, (regex, reason) in enumerate(BLOCK_RULES, start=1)
) + tuple(
    (f"SSH-CONFIRM-{index:02d}", regex, reason)
    for index, (regex, reason) in enumerate(CONFIRM_RULES, start=1)
)


def match_ssh_high_risk(command: str) -> Optional[TerminalRuleHit]:
    text = command or ""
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
                f"session_id={session_id or 'unknown'}；输入原文已省略"
            ),
            client_ip=client_ip,
            status="failed",
        )
    finally:
        db.close()

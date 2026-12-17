import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

_TAB_TOKEN = "<TAB>"
_DROP_PREFIXES = ("OPS_", "CELERY_", "POSTGRES_", "REDIS_")
_DROP_SUBSTRINGS = ("SECRET", "PASSWORD", "PASSWD", "PWD", "TOKEN", "KEY", "CREDENTIAL")
_URL_CREDENTIAL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://[^/\s:@]*:[^/\s@]+@")
_TIMESTAMP_LINE_RE = re.compile(r"^#\d+\n$")


def _is_sensitive_env_name(name: str) -> bool:
    upper = name.upper()
    if any(upper.startswith(prefix) for prefix in _DROP_PREFIXES):
        return True
    return any(fragment in upper for fragment in _DROP_SUBSTRINGS)


def _has_url_credentials(value: str) -> bool:
    return bool(_URL_CREDENTIAL_RE.match(value))


def sanitize_exec_env(base: Mapping[str, str]) -> Dict[str, str]:
    """Copy a safe subset of the service environment for a child process.

    Credentials and service-internal variables are removed by name; values that
    embed URL userinfo (`scheme://user:password@host`) are removed by value.
    PATH/HOME/LANG and other operator tooling variables survive.
    """
    env: Dict[str, str] = {}
    for name, value in base.items():
        name_str, value_str = str(name), str(value)
        if _is_sensitive_env_name(name_str) or _has_url_credentials(value_str):
            continue
        env[name_str] = value_str
    return env


def build_pty_env(base: Mapping[str, str], prompt_host: str = "") -> Dict[str, str]:
    """Copy only a small allowlist of environment variables into the local PTY.

    Do not inherit arbitrary non-secret service variables either: an internal URL or
    feature flag may still reveal control-plane details. TERM/PS1 are always overridden.
    """
    allow_exact = {"PATH", "HOME", "LANG", "USER", "LOGNAME", "SHELL", "TMPDIR", "TZ"}
    env: Dict[str, str] = {}
    for name, value in base.items():
        name_str = str(name)
        if name_str in allow_exact or name_str.startswith("LC_"):
            value_str = str(value)
            if not _has_url_credentials(value_str):
                env[name_str] = value_str
    env["TERM"] = "xterm-256color"
    env["PS1"] = f"\\u@{prompt_host}:\\w# " if prompt_host else "\\u@\\h:\\w# "
    return env


@dataclass(frozen=True)
class TerminalCommandEvent:
    text: str
    markers: Tuple[str, ...] = ()
    eof: bool = False

    @property
    def exact(self) -> bool:
        return not self.markers


class TerminalCommandAssembler:
    """Turn a terminal key stream into auditable command-line events.

    The buffer is reconstructed with a tracked cursor. Only keys whose effect
    is fully deterministic from the byte stream may produce an `exact` event;
    anything uncertain leaves a marker (history/completion/paste/edit/untracked).
    """

    def __init__(self) -> None:
        self._buf: List[str] = []
        self._cursor = 0
        self._markers: List[str] = []
        self._esc_state: Optional[str] = None
        self._csi: str = ""
        self._paste_active = False
        self._line_had_paste = False
        self._last_was_cr = False
        self._last_kill = ""

    # ----- buffer helpers -----
    def _mark(self, marker: str) -> None:
        if marker not in self._markers:
            self._markers.append(marker)

    def _insert(self, text: str) -> None:
        for ch in text:
            self._buf.insert(self._cursor, ch)
            self._cursor += 1

    def _insert_tab(self) -> None:
        for ch in _TAB_TOKEN:
            self._buf.insert(self._cursor, ch)
            self._cursor += 1

    def _clear_markers_if_empty(self) -> None:
        # A modelled edit that empties the line makes its content fully known.
        if not self._buf:
            self._markers.clear()
            self._line_had_paste = self._paste_active

    def _backspace(self) -> None:
        if self._cursor == 0:
            return
        prefix = "".join(self._buf[: self._cursor])
        if prefix.endswith(_TAB_TOKEN):
            del self._buf[self._cursor - len(_TAB_TOKEN) : self._cursor]
            self._cursor -= len(_TAB_TOKEN)
        else:
            self._cursor -= 1
            del self._buf[self._cursor]
        self._clear_markers_if_empty()

    def _delete_at_cursor(self) -> None:
        if self._cursor >= len(self._buf):
            return
        if "".join(self._buf[self._cursor : self._cursor + len(_TAB_TOKEN)]) == _TAB_TOKEN:
            del self._buf[self._cursor : self._cursor + len(_TAB_TOKEN)]
        else:
            del self._buf[self._cursor]
        self._clear_markers_if_empty()

    def _kill_to_start(self) -> None:
        if self._cursor == 0:
            return
        removed = "".join(self._buf[: self._cursor])
        self._last_kill = removed
        del self._buf[: self._cursor]
        self._cursor = 0
        self._clear_markers_if_empty()

    def _kill_to_end(self) -> None:
        if self._cursor >= len(self._buf):
            return
        self._last_kill = "".join(self._buf[self._cursor :])
        del self._buf[self._cursor :]
        self._clear_markers_if_empty()

    def _delete_word_back(self, keep_space: bool) -> None:
        text = "".join(self._buf[: self._cursor])
        index = len(text)
        if keep_space:
            while index > 0 and not text[index - 1].isspace():
                index -= 1
        else:
            while index > 0 and text[index - 1].isspace():
                index -= 1
            while index > 0 and not text[index - 1].isspace():
                index -= 1
            while index > 0 and text[index - 1].isspace():
                index -= 1
        removed = text[index:]
        self._last_kill = removed
        self._buf = list(text[:index])
        self._cursor = len(self._buf)
        self._mark("edit")
        self._clear_markers_if_empty()

    def _delete_word_forward(self) -> None:
        text = "".join(self._buf)
        index = self._cursor
        while index < len(text) and text[index].isspace():
            index += 1
        end = index
        while end < len(text) and not text[end].isspace():
            end += 1
        if end > self._cursor:
            self._last_kill = text[self._cursor : end]
            self._buf = list(text[: self._cursor] + text[end:])
        self._mark("edit")
        self._clear_markers_if_empty()

    def _yank(self) -> None:
        if self._last_kill:
            self._insert(self._last_kill)
        # Kill-ring semantics cannot be reconstructed with certainty.
        self._mark("edit")

    def _finish_line(self) -> List[TerminalCommandEvent]:
        text = "".join(self._buf)
        if any(token.startswith("!") for token in text.split()):
            self._mark("history")
        markers = list(self._markers)
        if (self._paste_active or self._line_had_paste) and "paste" not in markers:
            markers.append("paste")
        events: List[TerminalCommandEvent] = []
        if text or markers:
            events.append(TerminalCommandEvent(text=text, markers=tuple(markers)))
        self._buf = []
        self._cursor = 0
        self._markers = []
        self._line_had_paste = self._paste_active
        return events

    def _apply_csi(self, sequence: str) -> List[TerminalCommandEvent]:
        final = sequence[-1]
        params = sequence[:-1]
        if final in ("A", "B"):
            if params in ("", "1"):
                self._mark("history")
            else:
                self._mark("untracked")
        elif final == "C":
            if params == "":
                self._cursor = min(len(self._buf), self._cursor + 1)
            else:
                self._mark("untracked")
        elif final == "D":
            if params == "":
                self._cursor = max(0, self._cursor - 1)
            else:
                self._mark("untracked")
        elif final == "H":
            self._cursor = 0
        elif final == "F":
            self._cursor = len(self._buf)
        elif final == "~":
            if params == "200":
                self._paste_active = True
                self._line_had_paste = True
            elif params == "201":
                self._paste_active = False
            elif params == "3":
                self._delete_at_cursor()
            elif params in ("1", "7"):
                self._cursor = 0
            elif params in ("4", "8"):
                self._cursor = len(self._buf)
            else:
                self._mark("untracked")
        else:
            self._mark("untracked")
        return []

    def _handle_escape(self, ch: str) -> List[TerminalCommandEvent]:
        if self._esc_state == "esc":
            if ch == "[":
                self._esc_state = "csi"
                self._csi = ""
            elif ch == "O":
                self._esc_state = "ss3"
            elif ch == "]":
                self._esc_state = "osc"
                self._mark("untracked")
            elif ch == "\x7f":
                self._esc_state = None
                self._delete_word_back(keep_space=True)
            elif ch == "d":
                self._esc_state = None
                self._delete_word_forward()
            else:
                self._esc_state = None
                self._mark("untracked")
            return []
        if self._esc_state == "csi":
            self._csi += ch
            if 0x40 <= ord(ch) <= 0x7E:
                sequence = self._csi
                self._csi = ""
                self._esc_state = None
                return self._apply_csi(sequence)
            if len(self._csi) > 64:
                self._csi = ""
                self._esc_state = None
                self._mark("untracked")
            return []
        if self._esc_state == "ss3":
            self._esc_state = None
            if ch in ("A", "B"):
                self._mark("history")
            elif ch == "C":
                self._cursor = min(len(self._buf), self._cursor + 1)
            elif ch == "D":
                self._cursor = max(0, self._cursor - 1)
            elif ch == "H":
                self._cursor = 0
            elif ch == "F":
                self._cursor = len(self._buf)
            elif ch == "M":
                return self._finish_line()
            else:
                self._mark("untracked")
            return []
        if self._esc_state == "osc":
            if ch == "\x07":
                self._esc_state = None
            elif ch == "\x1b":
                self._esc_state = "osc_esc"
            return []
        if self._esc_state == "osc_esc":
            self._esc_state = None if ch == "\\" else "osc"
            return []
        self._esc_state = None
        return []

    def feed(self, text: str) -> List[TerminalCommandEvent]:
        events: List[TerminalCommandEvent] = []
        for ch in text:
            if self._esc_state is not None:
                events.extend(self._handle_escape(ch))
                continue
            if ch == "\x1b":
                self._esc_state = "esc"
                self._last_was_cr = False
                continue
            if ch == "\t":
                self._insert_tab()
                self._mark("completion")
                self._last_was_cr = False
                continue
            if ch in ("\r", "\n"):
                if ch == "\n" and self._last_was_cr:
                    self._last_was_cr = False
                    continue
                self._last_was_cr = ch == "\r"
                events.extend(self._finish_line())
                continue
            self._last_was_cr = False

            code = ord(ch)
            if ch in ("\x7f", "\x08"):
                self._backspace()
            elif code == 0x03:  # Ctrl-C: discard line, no command event
                self._buf = []
                self._cursor = 0
                self._markers = []
                self._line_had_paste = False
            elif code == 0x04:  # Ctrl-D: EOF only on an empty line
                if not self._buf and not self._markers:
                    events.append(TerminalCommandEvent(text="", eof=True))
            elif code == 0x01:  # Ctrl-A home
                self._cursor = 0
            elif code == 0x02:  # Ctrl-B left
                self._cursor = max(0, self._cursor - 1)
            elif code == 0x05:  # Ctrl-E end
                self._cursor = len(self._buf)
            elif code == 0x06:  # Ctrl-F right
                self._cursor = min(len(self._buf), self._cursor + 1)
            elif code == 0x0B:  # Ctrl-K kill to end
                self._kill_to_end()
            elif code == 0x0C:  # Ctrl-L clear screen: no text effect
                pass
            elif code in (0x0E, 0x10, 0x12, 0x13):  # Ctrl-N/P/R/S: history
                self._mark("history")
            elif code == 0x15:  # Ctrl-U kill to start
                self._kill_to_start()
            elif code == 0x17:  # Ctrl-W delete previous word
                self._delete_word_back(keep_space=False)
            elif code == 0x19:  # Ctrl-Y yank
                self._yank()
            elif code < 0x20 or 0x80 <= code <= 0x9F:
                self._mark("untracked")
            elif ch.isprintable():
                self._insert(ch)
            else:
                self._mark("untracked")
        return events


def _complete_history_text(content: str) -> str:
    """Drop the trailing partial line (a record is only complete after \\n)."""
    if content.endswith("\n"):
        return content
    last_newline = content.rfind("\n")
    return content[: last_newline + 1] if last_newline >= 0 else ""


def parse_bash_history(content: str) -> List[str]:
    """Parse HISTTIMEFORMAT-style bash history.

    `#<epoch>` lines delimit entries; entries may span multiple lines. A
    trailing unterminated line is ignored until it is fully written.
    """
    content = _complete_history_text(content)
    lines = content.split("\n")
    if lines and lines[-1] == "":
        lines.pop()

    commands: List[str] = []
    current: List[str] = []
    timestamped = False
    for line in lines:
        if line.startswith("#") and line[1:].isdigit():
            if current:
                commands.append("\n".join(current))
                current = []
            timestamped = True
            continue
        if timestamped:
            current.append(line)
        elif line:
            # Plain history file without timestamps: one command per line.
            commands.append(line)
    if current:
        commands.append("\n".join(current))
    return [command for command in commands if command.strip()]


def _split_history_blocks(content: str) -> List[str]:
    """Split complete timestamped content into raw blocks beginning at #epoch."""
    blocks: List[str] = []
    current: List[str] = []
    for line in content.splitlines(keepends=True):
        if _TIMESTAMP_LINE_RE.match(line):
            if current:
                blocks.append("".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        blocks.append("".join(current))
    return blocks


class BashHistoryReader:
    """Incrementally read bash history without splitting multi-line entries.

    Non-final reads withhold the last block until a following `#<epoch>` marker
    proves it is complete. `final=True` flushes the remaining complete blocks
    (called after the shell process has been terminated).
    """

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._offset = 0
        self._partial = ""
        self._held = ""

    def _read_chunk(self) -> str:
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as handle:
                handle.seek(self._offset)
                chunk = handle.read()
                self._offset = handle.tell()
        except (FileNotFoundError, OSError):
            return ""
        self._partial += chunk
        if "\n" not in self._partial:
            return ""
        complete, _, self._partial = self._partial.rpartition("\n")
        return complete + "\n"

    def read_new(self, final: bool = False) -> List[str]:
        content = self._held + self._read_chunk()
        if not content:
            return []
        timestamped = any(_TIMESTAMP_LINE_RE.match(line) for line in content.splitlines(keepends=True))
        if timestamped:
            blocks = _split_history_blocks(content)
            if not blocks:
                self._held = content
                return []
            emit = blocks if final else blocks[:-1]
            self._held = "" if final else blocks[-1]
            commands: List[str] = []
            for block in emit:
                commands.extend(parse_bash_history(block))
            return commands
        # Plain history (no timestamps): one record per complete line.
        lines = content.splitlines(keepends=True)
        if not lines:
            self._held = content
            return []
        emit_lines = lines if final else lines[:-1]
        self._held = "" if final else lines[-1]
        return [line.rstrip("\n") for line in emit_lines if line.strip()]

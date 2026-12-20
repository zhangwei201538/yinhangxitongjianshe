"""Typed WebSocket frame protocol for interactive terminals.

Accepted client frames (JSON text):
  {"type": "input",  "data": "<keystrokes>"}
  {"type": "resize", "cols": <int>, "rows": <int>}
  {"type": "auth",   "dual_control_token": "<opaque token>"}

Any other text frame is treated as literal terminal input for backwards compatibility
with clients that still send raw keystrokes.
"""
import json
from typing import Any, Dict, Tuple

MAX_FRAME_CHARS = 65536
MAX_COLS = 1000
MAX_ROWS = 1000


def _clamp_int(value: Any, minimum: int, maximum: int, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def parse_client_frame(raw: str) -> Tuple[str, Dict[str, Any]]:
    """Parse one client frame into (kind, payload) where kind is 'input' or 'resize'."""
    if not isinstance(raw, str) or not raw:
        return "input", {"data": ""}
    if len(raw) > MAX_FRAME_CHARS:
        raw = raw[:MAX_FRAME_CHARS]

    # Fast path: the vast majority of keystrokes are not JSON.
    if not (raw.startswith("{") and raw.endswith("}")):
        return "input", {"data": raw}
    try:
        msg = json.loads(raw)
    except Exception:  # noqa: BLE001 - invalid JSON is literal input
        return "input", {"data": raw}
    if not isinstance(msg, dict):
        return "input", {"data": raw}

    msg_type = msg.get("type")
    if msg_type == "resize":
        return "resize", {
            "cols": _clamp_int(msg.get("cols"), 1, MAX_COLS, 120),
            "rows": _clamp_int(msg.get("rows"), 1, MAX_ROWS, 32),
        }
    if msg_type == "input" and isinstance(msg.get("data"), str):
        return "input", {"data": msg["data"][:MAX_FRAME_CHARS]}
    if msg_type == "auth":
        token = msg.get("dual_control_token")
        return "auth", {"dual_control_token": token[:512] if isinstance(token, str) else ""}
    return "input", {"data": raw}

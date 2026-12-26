"""In-process registry of authenticated WebSocket connections, indexed by session id.

The shared state store (Redis or memory) carries the authoritative revocation signal;
this registry provides immediate same-process closure and lets HTTP handlers request
closure of connections they can see.
"""
import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Set

from fastapi import WebSocket

logger = logging.getLogger("uvicorn.error")

WS_SESSION_REVOKED = 4410
CLOSE_REASON = "session revoked"
SESSION_REVOKED_MESSAGE = "会话已失效（已在别处登出或权限变更）"
CONTROL_FRAME = (
    '{"type":"ws_control","event":"session_revoked","message":"' + SESSION_REVOKED_MESSAGE + '"}'
)


@dataclass(eq=False)
class WSConnection:
    sid: str
    username: str
    required_role: str
    role: str
    epoch: int
    pv: str
    websocket: WebSocket
    loop: asyncio.AbstractEventLoop
    token_version: int = 0
    asset_id: Optional[int] = None
    asset_auth_type: Optional[str] = None
    closing: bool = False
    close_sent: bool = False
    revocation_detail: Optional[str] = None
    revoke_event: Optional[asyncio.Event] = None
    connected_at: float = field(default_factory=time.time)


class ConnectionRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._by_sid: Dict[str, Set[WSConnection]] = {}
        self._by_user: Dict[str, Set[WSConnection]] = {}

    def register(self, connection: WSConnection) -> WSConnection:
        connection.revoke_event = asyncio.Event()
        with self._lock:
            self._by_sid.setdefault(connection.sid, set()).add(connection)
            self._by_user.setdefault(connection.username, set()).add(connection)
        return connection

    def unregister(self, connection: WSConnection) -> None:
        with self._lock:
            group = self._by_sid.get(connection.sid)
            if group:
                group.discard(connection)
                if not group:
                    self._by_sid.pop(connection.sid, None)
            group = self._by_user.get(connection.username)
            if group:
                group.discard(connection)
                if not group:
                    self._by_user.pop(connection.username, None)

    def _live_records_locked(self, records: list[WSConnection]) -> list[WSConnection]:
        """Prune dead event loops and return only connections that can be closed."""
        live = []
        for record in records:
            if record.loop is None or record.loop.is_closed():
                self.unregister(record)
            elif not record.closing:
                live.append(record)
        return live

    def close_sid(self, sid: Optional[str], detail: str) -> int:
        if not sid:
            return 0
        with self._lock:
            records = self._live_records_locked(list(self._by_sid.get(str(sid), set())))
        return self._request_close(records, detail)

    def close_user(self, username: str, detail: str) -> int:
        with self._lock:
            records = self._live_records_locked(list(self._by_user.get(username, set())))
        return self._request_close(records, detail)

    def active_count(self) -> int:
        with self._lock:
            return sum(
                len(self._live_records_locked(list(group)))
                for group in list(self._by_sid.values())
            )

    def list_active(self, *, ssh_only: bool = False) -> list[dict]:
        """Snapshot live, non-closing connections for operator monitoring."""
        with self._lock:
            records = self._live_records_locked(
                [record for group in self._by_sid.values() for record in group]
            )
        rows: list[dict] = []
        for record in records:
            if record.closing:
                continue
            if ssh_only and record.asset_id is None:
                continue
            rows.append(
                {
                    "session_id": record.sid,
                    "username": record.username,
                    "role": record.role,
                    "asset_id": record.asset_id,
                    "asset_auth_type": record.asset_auth_type,
                    "required_role": record.required_role,
                    "connected_at": record.connected_at,
                }
            )
        return sorted(rows, key=lambda row: (row["connected_at"], row["session_id"]))

    def _request_close(self, records: list, detail: str) -> int:
        closed = 0
        for record in records:
            if self.request_close_record(record, detail):
                closed += 1
        return closed

    def request_close_record(self, record: WSConnection, detail: str) -> bool:
        """Mark for closure and wake the handler's receive loop (no cross-task close)."""
        with self._lock:
            if record.loop is None or record.loop.is_closed():
                self.unregister(record)
                return False
            if record.closing:
                return False
            record.closing = True
            record.revocation_detail = detail
            event = record.revoke_event
        if event is not None:
            try:
                record.loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                with self._lock:
                    self.unregister(record)
                return False
        return True

    @staticmethod
    async def _send_control_then_close(websocket) -> None:
        try:
            await websocket.send_text(CONTROL_FRAME)
        except Exception:  # noqa: BLE001 - transport already gone
            pass
        try:
            await websocket.close(code=WS_SESSION_REVOKED, reason=CLOSE_REASON)
        except Exception:  # noqa: BLE001 - already closed / transport gone
            pass

    async def close_from_handler(self, record: WSConnection, detail: Optional[str] = None) -> bool:
        """Run inside the WS handler task after its receive wait was cancelled."""
        with self._lock:
            if record.close_sent:
                return False
            record.close_sent = True
            record.closing = True
            if detail and not record.revocation_detail:
                record.revocation_detail = detail
        await self._send_control_then_close(record.websocket)
        return True


registry = ConnectionRegistry()

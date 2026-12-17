"""Per-message and periodic revalidation for authenticated WebSockets.

Per-message checks are O(1) state-store reads (sid revocation + per-user security epoch),
so keystrokes never trigger a database query. A background task performs the full DB
check (active flag, password fingerprint, role, local-exec policy) every
`OPS_WS_REVALIDATE_SECONDS` seconds, which also covers out-of-band database changes.
"""
import asyncio
import logging
from typing import Optional

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import (
    current_user_security_epoch,
    is_session_revoked,
    password_fingerprint,
    role_at_least,
    WsIdentity,
)
from backend.models.models import ServerAsset
from backend.services.ws_registry import WSConnection, registry

logger = logging.getLogger("uvicorn.error")


async def _await_cancelled(*tasks: asyncio.Task) -> None:
    """Cancel tasks and wait for their cleanup before returning."""
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def register_ws_connection(
    websocket,
    identity: WsIdentity,
    required_role: str,
    asset: Optional[ServerAsset] = None,
) -> WSConnection:
    record = WSConnection(
        sid=identity.sid,
        username=identity.username,
        required_role=required_role,
        role=identity.role,
        epoch=identity.epoch,
        pv=identity.pv,
        token_version=identity.token_version,
        websocket=websocket,
        loop=asyncio.get_running_loop(),
        asset_id=asset.id if asset is not None else None,
        asset_auth_type=asset.auth_type if asset is not None else None,
    )
    return registry.register(record)


class SessionGuard:
    def __init__(self, record: WSConnection):
        self.record = record

    def cheap_failure(self) -> Optional[str]:
        if self.record.closing:
            return self.record.revocation_detail or "会话已失效"
        if is_session_revoked(self.record.sid):
            return "会话已失效（已在别处登出）"
        if current_user_security_epoch(self.record.username) != self.record.epoch:
            return "会话已失效（账号密码或权限已变更）"
        return None

    async def before_message(self) -> bool:
        """Hard gate: called before every client message is parsed or executed."""
        # cheap_failure reads the shared state store (Redis or memory), which may
        # block; keep it off the event loop like the periodic full check.
        reason = await asyncio.to_thread(self.cheap_failure)
        if reason:
            await registry.close_from_handler(self.record, reason)
            return False
        return True

    async def receive(self, websocket):
        """Receive one client message, or return None when the session is revoked.

        The external revocation path only sets an event. Cancelling the receive here and
        closing from the handler task lets uvicorn deliver the control frame and close
        code 4410 cleanly (a cross-task close can surface as 1006 in browsers).
        """
        event = self.record.revoke_event
        if event is None:
            return await websocket.receive_text()
        if self.record.closing or event.is_set():
            await registry.close_from_handler(self.record)
            return None
        receive_task = asyncio.create_task(websocket.receive_text())
        revoke_task = asyncio.create_task(event.wait())
        try:
            done, pending = await asyncio.wait(
                {receive_task, revoke_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
        except asyncio.CancelledError:
            receive_task.cancel()
            revoke_task.cancel()
            await _await_cancelled(receive_task, revoke_task)
            raise
        await _await_cancelled(*pending)
        if revoke_task in done:
            # If the websocket receive finished in the same tick (often with a
            # WebSocketDisconnect), retrieve its exception so asyncio does not
            # log "Task exception was never retrieved" during shutdown.
            if receive_task.done() and not receive_task.cancelled():
                receive_task.exception()
            await registry.close_from_handler(self.record)
            return None
        return receive_task.result()

    def full_check(self) -> Optional[str]:
        reason = self.cheap_failure()
        if reason:
            return reason
        db = SessionLocal()
        try:
            from backend.models.models import User

            user = (
                db.query(User)
                .filter(User.username == self.record.username, User.is_active == True)  # noqa: E712
                .first()
            )
            if not user:
                return "账号已被禁用或删除"
            if password_fingerprint(user.password_hash) != self.record.pv:
                return "密码已变更，会话已失效"
            if int(getattr(user, "token_version", 0) or 0) != self.record.token_version:
                return "登录凭据已失效，会话已失效"
            if not role_at_least(user.role, self.record.required_role):
                return "角色权限不足，会话已失效"
            if self.record.asset_auth_type == "local":
                if not role_at_least(user.role, "admin"):
                    return "本机执行需要 admin 角色，会话已失效"
                if not settings.ALLOW_LOCAL_EXEC:
                    return "本机执行已被全局禁用，会话已失效"
            return None
        except Exception:  # noqa: BLE001 - fail closed when security state is unreadable
            logger.exception("WS periodic revalidation failed")
            return "会话安全校验失败，已断开"
        finally:
            db.close()

    def revoke(self, reason: str) -> None:
        """Wake the handler; it closes from its own task with the control frame/code."""
        registry.request_close_record(self.record, reason)


async def watch_session(record: WSConnection, guard: SessionGuard) -> None:
    """Periodic full revalidation. Cross-worker closure bound = interval + check latency."""
    interval = max(1.0, float(settings.WS_REVALIDATE_SECONDS))
    try:
        while not record.closing:
            await asyncio.sleep(interval)
            if record.closing:
                return
            reason = await asyncio.to_thread(guard.full_check)
            if reason:
                guard.revoke(reason)
                return
    except asyncio.CancelledError:
        pass

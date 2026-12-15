"""Invalidate REST sessions and close associated WebSocket connections."""
from backend.core.security import bump_user_security_epoch, revoke_session
from backend.services.ws_registry import registry


def invalidate_session(sid: str | None, detail: str) -> None:
    """Logout: revoke the whole login session and close its WS connections."""
    revoke_session(sid)
    registry.close_sid(sid, detail)


def invalidate_user_sessions(username: str, detail: str) -> None:
    """Password/role/active changes: sessions on every worker learn through the epoch."""
    bump_user_security_epoch(username)
    registry.close_user(username, detail)

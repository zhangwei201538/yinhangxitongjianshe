import asyncio
import logging

from fastapi import APIRouter, WebSocket

from backend.core.database import SessionLocal
from backend.core.config import settings
from backend.core.security import consume_ws_ticket, role_at_least
from backend.models.models import ServerAsset
from backend.services.audit_service import record_audit
from backend.services.ssh_service import (
    handle_local_pty_session,
    handle_paramiko_ssh_session,
    handle_simulated_ssh_session,
)
from backend.services.ws_registry import registry
from backend.services.ws_session import SessionGuard, register_ws_connection, watch_session

router = APIRouter(tags=["Web SSH 交互终端"])
logger = logging.getLogger("uvicorn.error")


def _authorize_terminal(ticket: str | None, asset_id: int, client_ip: str):
    """Synchronous ticket/role/asset authorization (runs in a worker thread).

    Returns (identity, asset, denial) where denial is None on success or one of
    invalid_ticket / role_denied / asset_missing / local_denied.
    """
    db = SessionLocal()
    try:
        identity = consume_ws_ticket(ticket, db, purpose="ssh", asset_id=int(asset_id))
        if not identity:
            return None, None, "invalid_ticket"
        username = identity.username
        if not role_at_least(identity.role, "operator"):
            try:
                record_audit(
                    db,
                    username=username,
                    module="SSH",
                    action="SSH_SESSION_DENIED",
                    target=f"asset#{asset_id}",
                    detail="角色不足：Web SSH 需要 operator 及以上角色",
                    client_ip=client_ip,
                    status="failed",
                )
            except Exception:
                logger.error("SSH_SESSION_DENIED 审计写入失败 username=%s", username, exc_info=True)
            return identity, None, "role_denied"

        asset = db.query(ServerAsset).filter(ServerAsset.id == asset_id).first()
        if not asset:
            return identity, None, "asset_missing"

        # Local PTY gives a shell on the control-plane host itself: admin only, and can be disabled globally.
        if asset.auth_type == "local" and (
            not settings.ALLOW_LOCAL_EXEC or not role_at_least(identity.role, "admin")
        ):
            if not settings.ALLOW_LOCAL_EXEC:
                reason_detail = "本机 PTY 执行已被全局禁用 (OPS_ALLOW_LOCAL_EXEC=false)"
            else:
                reason_detail = "本机 PTY 仅 admin 可用（当前角色不足）"
            try:
                record_audit(
                    db,
                    username=username,
                    module="SSH",
                    action="SSH_SESSION_DENIED",
                    target=f"{asset.hostname} ({asset.ip}:{asset.port})",
                    detail=reason_detail,
                    client_ip=client_ip,
                    status="failed",
                )
            except Exception:
                logger.error("SSH_SESSION_DENIED 审计写入失败 username=%s", username, exc_info=True)
            return identity, None, "local_denied"

        # Detach values before long-lived WS session
        db.expunge(asset)
        record_audit(
            db,
            username=username,
            module="SSH",
            action="SSH_SESSION_OPEN",
            target=f"{asset.hostname} ({asset.ip}:{asset.port})",
            detail=f"建立 Web SSH 交互终端会话 (mode={asset.auth_type})",
            client_ip=client_ip,
        )
        return identity, asset, None
    finally:
        db.close()


def _record_terminal_close(connection, asset, username: str, client_ip: str) -> None:
    """Synchronous close/revoke audit (runs in a worker thread)."""
    db = SessionLocal()
    try:
        if connection.revocation_detail:
            record_audit(
                db,
                username=username,
                module="SSH",
                action="SSH_SESSION_REVOKED",
                target=f"{asset.hostname} ({asset.ip})",
                detail=f"会话被服务端主动断开: {connection.revocation_detail}",
                client_ip=client_ip,
                status="failed",
            )
        else:
            record_audit(
                db,
                username=username,
                module="SSH",
                action="SSH_SESSION_CLOSE",
                target=f"{asset.hostname} ({asset.ip})",
                detail="关闭 Web SSH 交互终端会话",
                client_ip=client_ip,
            )
    finally:
        db.close()


@router.websocket("/ws/ssh/{asset_id}")
async def websocket_ssh_terminal(websocket: WebSocket, asset_id: int):
    ticket = websocket.query_params.get("ticket")
    client_ip = websocket.client.host if websocket.client else "127.0.0.1"

    identity, asset, denial = await asyncio.to_thread(
        _authorize_terminal, ticket, asset_id, client_ip
    )
    if denial == "invalid_ticket":
        logger.warning(
            "WebSocket ticket rejected path=%s client_ip=%s",
            websocket.url.path,
            client_ip,
        )
        await websocket.accept()
        await websocket.close(code=4401, reason="invalid or expired ticket")
        return
    if denial == "role_denied":
        await websocket.accept()
        await websocket.close(code=4403, reason="operator role required")
        return
    if denial == "asset_missing":
        await websocket.accept()
        await websocket.send_text("\x1b[1;31m[ERROR] 目标服务器资产不存在\x1b[0m\r\n")
        await websocket.close()
        return
    if denial == "local_denied":
        await websocket.accept()
        await websocket.close(code=4403, reason="local PTY access denied")
        return
    assert identity is not None and asset is not None
    username = identity.username

    await websocket.accept()
    connection = register_ws_connection(websocket, identity, required_role="operator", asset=asset)
    guard = SessionGuard(connection)
    watcher = asyncio.create_task(watch_session(connection, guard))

    try:
        if asset.auth_type == "local":
            await handle_local_pty_session(websocket, asset, username, client_ip, guard)
        elif asset.auth_type in ("password", "key"):
            await handle_paramiko_ssh_session(websocket, asset, username, client_ip, guard)
        else:
            await handle_simulated_ssh_session(websocket, asset, username, client_ip, guard)
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
        registry.unregister(connection)
        await asyncio.to_thread(_record_terminal_close, connection, asset, username, client_ip)

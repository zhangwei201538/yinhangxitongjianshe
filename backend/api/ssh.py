import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket

from backend.core.database import SessionLocal
from backend.core.config import settings
from backend.core.security import consume_ws_ticket, role_at_least
from backend.infra_ops.bastion_guard import (
    TerminalInputGuard,
    record_blocked_terminal_command,
)
from backend.models.models import ServerAsset
from backend.services.audit_service import record_audit
from backend.services.dual_control import DualControlError, verify_dual_control
from backend.services.session_recording import AsciicastRecorder
from backend.services.ssh_service import (
    handle_local_pty_session,
    handle_paramiko_ssh_session,
    handle_simulated_ssh_session,
)
from backend.services.ws_registry import registry
from backend.services.ws_session import SessionGuard, register_ws_connection, watch_session
from backend.services.ws_protocol import parse_client_frame

router = APIRouter(tags=["Web SSH 交互终端"])
logger = logging.getLogger("uvicorn.error")


class _GuardedTerminalWebSocket:
    """WebSocket proxy that filters high-risk terminal input before any shell sees it."""

    def __init__(
        self,
        websocket: WebSocket,
        *,
        username: str,
        hostname: str,
        session_id: str,
        client_ip: str,
        recorder: AsciicastRecorder | None = None,
        confirm_allowed: bool = False,
    ) -> None:
        self._websocket = websocket
        self._username = username
        self._hostname = hostname
        self._session_id = session_id
        self._client_ip = client_ip
        self._guard = TerminalInputGuard(confirm_allowed=confirm_allowed)
        self._recorder = recorder

    def __getattr__(self, name):
        return getattr(self._websocket, name)

    async def send_text(self, data: str):
        if self._recorder is not None:
            self._recorder.record_output(data)
        return await self._websocket.send_text(data)

    async def receive_text(self):
        raw = await self._websocket.receive_text()
        kind, msg = parse_client_frame(raw)
        if kind != "input":
            return raw
        data = msg.get("data", "")
        filtered, hits = self._guard.filter(data)
        if self._recorder is not None:
            # Record the post-guard stream: a blocked command's original Enter never executes.
            self._recorder.record_input(filtered)
        if not hits:
            return raw if filtered == data else filtered
        for hit in hits:
            try:
                await asyncio.to_thread(
                    record_blocked_terminal_command,
                    username=self._username,
                    hostname=self._hostname,
                    session_id=self._session_id,
                    hit=hit,
                    client_ip=self._client_ip,
                )
            except Exception:
                logger.error(
                    "SSH_COMMAND_BLOCKED 审计写入失败 session_id=%s rule=%s",
                    self._session_id,
                    hit.rule_id,
                    exc_info=True,
                )
        rules = ", ".join(hit.rule_id for hit in hits)
        await self._websocket.send_text(
            f"\r\n\x1b[1;31m[SECURITY] 高危命令已被堡垒机规则拦截 ({rules})；输入原文不写入审计。\x1b[0m\r\n"
        )
        if raw.lstrip().startswith("{") and raw.rstrip().endswith("}"):
            return json.dumps({"type": "input", "data": filtered}, ensure_ascii=False)
        return filtered


def _verify_ssh_dual_control(
    token: str | None, username: str, hostname: str, client_ip: str
) -> tuple[bool, dict]:
    """Run optional SSH confirm-command dual control off the event loop and audit the result."""
    db = SessionLocal()
    try:
        try:
            decision = verify_dual_control(
                token,
                username=username,
                operation="ssh.command.confirm",
                target=hostname,
            )
        except DualControlError as exc:
            record_audit(
                db,
                username=username,
                module="SSH",
                action="SSH_DUAL_CONTROL_DENIED",
                target=hostname,
                detail=f"{exc.code}: {exc}",
                client_ip=client_ip,
                status="failed",
            )
            return False, {"code": exc.code, "message": str(exc)}
        if not decision.get("skipped", True):
            record_audit(
                db,
                username=username,
                module="SSH",
                action="SSH_DUAL_CONTROL_VERIFIED",
                target=hostname,
                detail=f"高风险确认命令已通过双人复核 ticket={decision.get('ticket_id', '')}",
                client_ip=client_ip,
            )
        return True, decision
    finally:
        db.close()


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
    confirm_allowed, _dual_decision = await asyncio.to_thread(
        _verify_ssh_dual_control,
        websocket.query_params.get("dual_control_token"),
        username,
        asset.hostname,
        client_ip,
    )
    if not confirm_allowed:
        await websocket.accept()
        await websocket.close(code=4403, reason="dual control verification required or invalid")
        return

    await websocket.accept()
    connection = register_ws_connection(websocket, identity, required_role="operator", asset=asset)
    guard = SessionGuard(connection)
    watcher = asyncio.create_task(watch_session(connection, guard))
    recorder = AsciicastRecorder(
        session_id=identity.sid,
        username=username,
        asset_id=asset.id,
        asset_name=asset.hostname,
        client_ip=client_ip,
    )
    terminal_ws = _GuardedTerminalWebSocket(
        websocket,
        username=username,
        hostname=asset.hostname,
        session_id=identity.sid,
        client_ip=client_ip,
        recorder=recorder,
        confirm_allowed=confirm_allowed,
    )

    try:
        if asset.auth_type == "local":
            await handle_local_pty_session(terminal_ws, asset, username, client_ip, guard)
        elif asset.auth_type in ("password", "key"):
            await handle_paramiko_ssh_session(terminal_ws, asset, username, client_ip, guard)
        else:
            await handle_simulated_ssh_session(terminal_ws, asset, username, client_ip, guard)
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
        registry.unregister(connection)
        recorder.close()
        await asyncio.to_thread(_record_terminal_close, connection, asset, username, client_ip)

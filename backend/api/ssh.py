import asyncio
import errno
import json
import logging
import posixpath
import secrets
import stat
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from backend.core.database import SessionLocal
from backend.core.config import settings
from backend.core.database import get_db
from backend.core.redaction import redact_sensitive_text
from backend.core.security import VALID_ROLES, consume_ws_ticket, get_current_user, resolve_download_user, role_at_least
from backend.infra_ops.bastion_guard import (
    TerminalInputGuard,
    record_blocked_terminal_command,
)
from backend.models.models import ServerAsset, User
from backend.services.audit_service import record_audit
from backend.services.dual_control import DualControlError, verify_dual_control
from backend.services.prod_gate import ProdGateError, evaluate_prod_gate
from backend.services.session_recording import AsciicastRecorder
from backend.services import sftp_service
from backend.services.sftp_service import (
    SFTP_CHUNK_SIZE,
    SftpPathError,
    SftpTooLargeError,
    audit_path_snippet,
    max_upload_bytes,
    normalize_remote_path,
    safe_upload_name,
    serialize_entries,
)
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
        dual_ready: bool = True,
    ) -> None:
        self._websocket = websocket
        self._username = username
        self._hostname = hostname
        self._session_id = session_id
        self._client_ip = client_ip
        self._guard = TerminalInputGuard(confirm_allowed=confirm_allowed)
        self._recorder = recorder
        self._dual_ready = bool(dual_ready)
        self._seen_client_frame = False

    def __getattr__(self, name):
        return getattr(self._websocket, name)

    async def send_text(self, data: str):
        if self._recorder is not None:
            self._recorder.record_output(data)
        return await self._websocket.send_text(data)

    async def receive_text(self):
        raw = await self._websocket.receive_text()
        kind, msg = parse_client_frame(raw)
        if kind == "auth":
            if self._seen_client_frame:
                await self._websocket.close(code=4403, reason="auth frame must be the first client frame")
                raise WebSocketDisconnect(code=4403)
            token = str(msg.get("dual_control_token") or "")
            allowed, _decision = await asyncio.to_thread(
                _verify_ssh_dual_control,
                token or None,
                self._username,
                self._hostname,
                self._client_ip,
            )
            if not allowed:
                await self._websocket.close(code=4403, reason="dual control verification required or invalid")
                raise WebSocketDisconnect(code=4403)
            self._dual_ready = True
            self._guard.set_confirm_allowed(True)
            await self._websocket.send_text(
                json.dumps(
                    {"type": "ws_control", "event": "auth_ok", "message": "双人复核握手验证通过"},
                    ensure_ascii=False,
                )
            )
            return ""
        self._seen_client_frame = True
        if not self._dual_ready:
            await self._websocket.close(code=4403, reason="dual control auth handshake required")
            raise WebSocketDisconnect(code=4403)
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
    """Verify the SSH production-login dual-control token off the event loop and audit the result."""
    db = SessionLocal()
    try:
        try:
            decision = verify_dual_control(
                token,
                username=username,
                operation="ssh:prod_login",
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


def _authorize_terminal(
    ticket: str | None,
    asset_id: int,
    client_ip: str,
    query_change_ticket: str | None = None,
):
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

        # Production-change hard gate: approved ITSM change in window + PAM JIT grant
        # when the target is production or OPS_REQUIRE_CHANGE_TICKET is enabled.
        hostname, asset_ip, asset_port = asset.hostname, asset.ip, asset.port
        try:
            evaluate_prod_gate(
                db,
                username=identity.username,
                operation="ssh.connect",
                change_ticket=identity.change_ticket or query_change_ticket,
                asset_ids=[asset.id],
                target_label=f"{hostname} ({asset_ip}:{asset_port})",
                client_ip=client_ip,
            )
        except ProdGateError as exc:
            return identity, None, f"prod_gate_denied:{exc.code}:{exc.message}"
        # The gate's success audit commits, which expires ORM instances; reload before
        # detaching the asset for the long-lived terminal session.
        db.refresh(asset)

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
    query_change_ticket = websocket.query_params.get("change_ticket")
    legacy_query_token = websocket.query_params.get("dual_control_token")
    client_ip = websocket.client.host if websocket.client else "127.0.0.1"

    identity, asset, denial = await asyncio.to_thread(
        _authorize_terminal, ticket, asset_id, client_ip, query_change_ticket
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
    if denial and denial.startswith("prod_gate_denied:"):
        _, code, message = denial.split(":", 2)
        await websocket.accept()
        await websocket.send_text(
            json.dumps(
                {"type": "ws_control", "event": "prod_gate_denied", "code": code, "message": message},
                ensure_ascii=False,
            )
        )
        await websocket.close(code=4409, reason=f"prod gate denied: {code}"[:120])
        return
    assert identity is not None and asset is not None
    username = identity.username
    if legacy_query_token:
        logger.warning(
            "[SECURITY] WebSocket URL query dual_control_token 已废弃，请改用 ws-ticket 绑定或首帧 auth 握手"
        )
    effective_token = identity.dual_control_token or legacy_query_token
    dual_required = bool(settings.DUAL_CONTROL_REQUIRED)
    confirm_allowed, dual_ready = False, False
    if effective_token:
        confirm_allowed, _dual_decision = await asyncio.to_thread(
            _verify_ssh_dual_control, effective_token, username, asset.hostname, client_ip
        )
        dual_ready = True
    elif not dual_required:
        # No token and no requirement: old clients keep opening directly.
        confirm_allowed, dual_ready = True, True
    if effective_token and not confirm_allowed:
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
        dual_ready=dual_ready,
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


# ---------------------------------------------------------------------------
# D-41: Web SFTP list/download/upload
# ---------------------------------------------------------------------------


def _sftp_client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _sftp_target(asset: Optional[ServerAsset], asset_id: int, remote_path: object) -> str:
    host = asset.hostname if asset is not None else f"asset#{asset_id}"
    return f"{host}:{audit_path_snippet(remote_path, 100)}"


def _sftp_audit(
    db: Session,
    user: User,
    request: Request,
    *,
    action: str,
    target: str,
    detail: str,
    status: str = "success",
) -> None:
    record_audit(
        db,
        username=user.username,
        module="SSH",
        action=action,
        target=target,
        detail=redact_sensitive_text(detail),
        client_ip=_sftp_client_ip(request),
        status=status,
    )


def _sftp_authorize(
    db: Session,
    user: User,
    request: Request,
    asset_id: int,
    remote_path: object,
) -> ServerAsset:
    """Authorize SFTP with the same ladder as Web SSH and audit every denial."""
    asset = db.query(ServerAsset).filter(ServerAsset.id == asset_id).first()
    if asset is None:
        _sftp_audit(
            db,
            user,
            request,
            action="SFTP_DENIED",
            target=_sftp_target(None, asset_id, remote_path),
            detail="目标服务器资产不存在",
            status="failed",
        )
        raise HTTPException(status_code=404, detail="目标服务器资产不存在")
    target = _sftp_target(asset, asset_id, remote_path)
    if not role_at_least(user.role, "operator"):
        _sftp_audit(
            db, user, request, action="SFTP_DENIED", target=target,
            detail=f"角色不足：Web SFTP 需要 operator 及以上角色（当前 {user.role}）", status="failed",
        )
        raise HTTPException(status_code=403, detail="权限不足：Web SFTP 需要 operator 及以上角色")
    if asset.auth_type == "local":
        if not settings.ALLOW_LOCAL_EXEC:
            _sftp_audit(
                db, user, request, action="SFTP_DENIED", target=target,
                detail="本机资产 SFTP 访问已被全局禁用 (OPS_ALLOW_LOCAL_EXEC=false)", status="failed",
            )
            raise HTTPException(status_code=403, detail="本机资产 SFTP 访问已被全局禁用 (OPS_ALLOW_LOCAL_EXEC=false)")
        if not role_at_least(user.role, "admin"):
            _sftp_audit(
                db, user, request, action="SFTP_DENIED", target=target,
                detail="本机资产 SFTP 访问仅 admin 可用", status="failed",
            )
            raise HTTPException(status_code=403, detail="本机资产 SFTP 访问仅 admin 可用")
    elif asset.auth_type not in {"password", "key"}:
        _sftp_audit(
            db, user, request, action="SFTP_DENIED", target=target,
            detail=f"非 SSH 资产不支持 SFTP（auth_type={asset.auth_type}）", status="failed",
        )
        raise HTTPException(status_code=400, detail=f"非 SSH 资产不支持 SFTP（auth_type={asset.auth_type}）")
    return asset


def _sftp_error_detail(exc: Exception) -> str:
    return f"SFTP 操作失败（{type(exc).__name__}）"


def _is_remote_missing(exc: Exception) -> bool:
    return isinstance(exc, FileNotFoundError) or getattr(exc, "errno", None) == errno.ENOENT


def _sftp_audit_failure(
    db: Session, user: User, request: Request, target: str, detail: str, *, action: str = "SFTP_DENIED"
) -> None:
    _sftp_audit(db, user, request, action=action, target=target, detail=detail, status="failed")


@router.get("/api/v1/ssh/{asset_id}/sftp/list")
def sftp_list(
    asset_id: int,
    request: Request,
    path: str = Query("/", max_length=4096),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    asset: Optional[ServerAsset] = None
    target = _sftp_target(None, asset_id, path)
    try:
        asset = _sftp_authorize(db, user, request, asset_id, path)
        target = _sftp_target(asset, asset_id, path)
        remote_dir = normalize_remote_path(path)
        target = _sftp_target(asset, asset_id, remote_dir)
        with sftp_service.open_sftp_session(asset) as sftp:
            attrs = sftp.listdir_attr(remote_dir)
        entries = serialize_entries(remote_dir, attrs)
    except HTTPException:
        raise
    except SftpPathError as exc:
        _sftp_audit_failure(db, user, request, target, f"SFTP_LIST_INVALID_PATH: {exc}")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - upstream SFTP/Paramiko failures are explicit
        logger.error("SFTP_LIST failed target=%s error=%s", target, type(exc).__name__)
        if _is_remote_missing(exc):
            _sftp_audit_failure(db, user, request, target, f"SFTP_LIST_NOT_FOUND: {_sftp_error_detail(exc)}")
            raise HTTPException(status_code=404, detail="远端目录不存在") from exc
        _sftp_audit_failure(db, user, request, target, f"SFTP_LIST_FAILED: {_sftp_error_detail(exc)}")
        raise HTTPException(status_code=502, detail=_sftp_error_detail(exc)) from exc
    _sftp_audit(db, user, request, action="SFTP_LIST", target=target, detail=f"列出远端目录，共 {len(entries)} 项")
    return {"path": remote_dir, "entries": entries}


def _safe_content_disposition(filename: str) -> str:
    fallback = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in filename)
    if not fallback or fallback in {".", ".."}:
        fallback = "download.bin"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


@router.get("/api/v1/ssh/{asset_id}/sftp/download")
def sftp_download(
    asset_id: int,
    request: Request,
    path: str = Query(..., max_length=4096),
    ticket: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    try:
        user = resolve_download_user(request, ticket, db, allowed_roles=VALID_ROLES)
    except HTTPException as exc:
        denied_asset = db.query(ServerAsset).filter(ServerAsset.id == asset_id).first()
        record_audit(
            db,
            username="anonymous",
            module="SSH",
            action="SFTP_DENIED",
            target=_sftp_target(denied_asset, asset_id, path),
            detail=f"SFTP 下载认证失败（HTTP {exc.status_code}）",
            client_ip=_sftp_client_ip(request),
            status="failed",
        )
        raise
    asset: Optional[ServerAsset] = None
    target = _sftp_target(None, asset_id, path)
    session = None
    remote_file = None
    try:
        asset = _sftp_authorize(db, user, request, asset_id, path)
        target = _sftp_target(asset, asset_id, path)
        remote_path = normalize_remote_path(path)
        target = _sftp_target(asset, asset_id, remote_path)
        session = sftp_service.open_sftp_session(asset)
        sftp = session.__enter__()
        try:
            attrs = sftp.stat(remote_path)
            if stat.S_ISDIR(int(getattr(attrs, "st_mode", 0) or 0)):
                raise SftpPathError("不能下载目录")
            remote_file = sftp.open(remote_path, "rb")
        except BaseException:
            if session is not None:
                session.__exit__(None, None, None)
                session = None
            raise
    except HTTPException:
        raise
    except SftpPathError as exc:
        _sftp_audit_failure(db, user, request, target, f"SFTP_DOWNLOAD_INVALID_PATH: {exc}")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.error("SFTP_DOWNLOAD open failed target=%s error=%s", target, type(exc).__name__)
        if _is_remote_missing(exc):
            _sftp_audit_failure(db, user, request, target, f"SFTP_DOWNLOAD_NOT_FOUND: {_sftp_error_detail(exc)}")
            raise HTTPException(status_code=404, detail="远端文件不存在") from exc
        _sftp_audit_failure(db, user, request, target, f"SFTP_DOWNLOAD_FAILED: {_sftp_error_detail(exc)}")
        raise HTTPException(status_code=502, detail=_sftp_error_detail(exc)) from exc

    assert remote_file is not None and session is not None
    # Use the normalized remote basename (never a raw request path) for the header.
    filename = posixpath.basename(remote_path)

    def stream():
        ok = False
        try:
            while True:
                chunk = remote_file.read(SFTP_CHUNK_SIZE)
                if not chunk:
                    break
                yield chunk
            ok = True
        finally:
            try:
                remote_file.close()
            finally:
                session.__exit__(None, None, None)
            if ok:
                _sftp_audit(
                    db, user, request, action="SFTP_DOWNLOAD", target=target,
                    detail=f"下载远端文件：{audit_path_snippet(remote_path, 160)}",
                )
            else:
                _sftp_audit_failure(db, user, request, target, "SFTP_DOWNLOAD_ABORTED: 下载流未完成")

    return StreamingResponse(
        stream(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": _safe_content_disposition(filename),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/api/v1/ssh/{asset_id}/sftp/upload")
def sftp_upload(
    asset_id: int,
    request: Request,
    path: str = Form(..., max_length=4096),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    asset: Optional[ServerAsset] = None
    target = _sftp_target(None, asset_id, path)
    remote_path: Optional[str] = None
    try:
        asset = _sftp_authorize(db, user, request, asset_id, path)
        target = _sftp_target(asset, asset_id, path)
        remote_dir = normalize_remote_path(path)
        filename = safe_upload_name(file.filename if file is not None else None)
        final_path = posixpath.join(remote_dir, filename)
        remote_path = final_path
        target = _sftp_target(asset, asset_id, final_path)
        limit = max_upload_bytes()
        temp_path = posixpath.join(remote_dir, f".{filename}.{secrets.token_hex(8)}.sftp-upload")
        written = 0
        with sftp_service.open_sftp_session(asset) as sftp:
            remote_file = sftp.open(temp_path, "wb")
            completed = False
            try:
                while True:
                    chunk = file.file.read(SFTP_CHUNK_SIZE)
                    if not chunk:
                        break
                    if written + len(chunk) > limit:
                        raise SftpTooLargeError(f"上传文件超过大小上限 {limit} 字节")
                    remote_file.write(chunk)
                    written += len(chunk)
                remote_file.close()
                sftp.rename(temp_path, final_path)
                completed = True
            finally:
                try:
                    remote_file.close()
                except Exception:
                    pass
                if not completed:
                    try:
                        sftp.remove(temp_path)
                    except Exception:
                        pass
    except HTTPException:
        raise
    except SftpPathError as exc:
        _sftp_audit_failure(db, user, request, target, f"SFTP_UPLOAD_INVALID_PATH: {exc}")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SftpTooLargeError as exc:
        _sftp_audit_failure(db, user, request, target, f"SFTP_UPLOAD_TOO_LARGE: {exc}")
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.error("SFTP_UPLOAD failed target=%s error=%s", target, type(exc).__name__)
        if _is_remote_missing(exc):
            _sftp_audit_failure(db, user, request, target, f"SFTP_UPLOAD_NOT_FOUND: {_sftp_error_detail(exc)}")
            raise HTTPException(status_code=404, detail="远端目录不存在") from exc
        _sftp_audit_failure(db, user, request, target, f"SFTP_UPLOAD_FAILED: {_sftp_error_detail(exc)}")
        raise HTTPException(status_code=502, detail=_sftp_error_detail(exc)) from exc
    finally:
        try:
            if file is not None and file.file is not None:
                file.file.close()
        except Exception:
            pass
    _sftp_audit(
        db, user, request, action="SFTP_UPLOAD", target=target,
        detail=f"上传远端文件：{audit_path_snippet(remote_path, 160)}，大小={written} 字节",
    )
    return {"name": filename, "path": final_path, "size": written}

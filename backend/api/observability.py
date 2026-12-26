import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from backend.core.database import SessionLocal, get_db
from backend.core.security import consume_ws_ticket, get_current_user, require_operator
from backend.models.models import MetricSnapshot, ServerAsset, User
from backend.schemas.schemas import LogCreate
from backend.services.audit_service import record_audit
from backend.services.log_federation import project_system_log, search_federated_logs
from backend.services.log_service import append_log, broadcast_log_events, log_hub
from backend.services.ws_registry import registry
from backend.services.ws_session import SessionGuard, register_ws_connection, watch_session

router = APIRouter(prefix="/observability", tags=["全方位可观测性 (Metrics & Logs)"])
logger = logging.getLogger("uvicorn.error")


@router.get("/metrics/history")
def get_metrics_history(
    asset_id: Optional[int] = Query(None),
    limit: int = Query(30, ge=5, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    q = db.query(MetricSnapshot)
    if asset_id:
        q = q.filter(MetricSnapshot.asset_id == asset_id)
    rows = q.order_by(MetricSnapshot.recorded_at.desc()).limit(limit).all()
    rows.reverse()
    return [
        {
            "id": r.id,
            "asset_id": r.asset_id,
            "hostname": r.hostname,
            "cpu_usage": r.cpu_usage,
            "mem_usage": r.mem_usage,
            "disk_usage": r.disk_usage,
            "disk_io_mbps": r.disk_io_mbps,
            "net_in_kbps": r.net_in_kbps,
            "net_out_kbps": r.net_out_kbps,
            "load_avg": r.load_avg,
            "recorded_at": (r.recorded_at.isoformat(timespec="seconds") + "Z") if r.recorded_at else "",
        }
        for r in rows
    ]


@router.get("/logs")
def search_logs(
    hostname: Optional[str] = Query(None),
    level: Optional[str] = Query(None),
    service: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    trace_id: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    limit: int = Query(100, ge=10, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        return search_federated_logs(
            db,
            hostname=hostname,
            service=service,
            level=level,
            keyword=keyword,
            trace_id=trace_id,
            source=source,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/logs")
async def ingest_log(
    req: LogCreate,
    request: Request,
    current_user: User = Depends(require_operator),
):
    """Sync SQLAlchemy work runs in a worker thread; the event loop only broadcasts."""

    def _persist() -> dict:
        db = SessionLocal()
        try:
            asset = db.query(ServerAsset).filter(ServerAsset.hostname == req.hostname).first()
            entry = append_log(
                db,
                hostname=req.hostname,
                service=req.service,
                level=req.level,
                message=req.message,
                source=req.source,
                asset_id=asset.id if asset else None,
            )
            return project_system_log(entry)
        finally:
            db.close()

    data = await asyncio.to_thread(_persist)
    db = SessionLocal()
    try:
        record_audit(
            db,
            username=current_user.username,
            module="SYSTEM",
            action="LOG_INGEST",
            target=f"{req.hostname}/{req.service}",
            detail=f"手动写入日志 level={req.level}; message={req.message[:300]}",
            client_ip=request.client.host if request.client else "127.0.0.1",
        )
    finally:
        db.close()
    # With Redis this publishes to the log channel (all API workers get it);
    # otherwise it degrades to the local hub.
    await broadcast_log_events([data])
    return data


def _consume_log_ticket(ticket: Optional[str]):
    db = SessionLocal()
    try:
        return consume_ws_ticket(ticket, db, purpose="logs")
    finally:
        db.close()


def _record_log_stream_close(connection, username: str, client_ip: str) -> None:
    db = SessionLocal()
    try:
        record_audit(
            db,
            username=username,
            module="SYSTEM",
            action="LOG_STREAM_REVOKED",
            target="observability/logs",
            detail=f"日志流会话被服务端主动断开: {connection.revocation_detail}",
            client_ip=client_ip,
            status="failed",
        )
    finally:
        db.close()


@router.websocket("/ws/logs")
async def websocket_log_stream(websocket: WebSocket):
    ticket = websocket.query_params.get("ticket")
    client_ip = websocket.client.host if websocket.client else "127.0.0.1"
    identity = await asyncio.to_thread(_consume_log_ticket, ticket)
    if not identity:
        logger.warning(
            "WebSocket ticket rejected path=%s client_ip=%s",
            websocket.url.path,
            client_ip,
        )
        await websocket.accept()
        await websocket.close(code=4401, reason="invalid or expired ticket")
        return
    await log_hub.connect(websocket)
    connection = register_ws_connection(websocket, identity, required_role="viewer")
    guard = SessionGuard(connection)
    watcher = asyncio.create_task(watch_session(connection, guard))
    try:
        while True:
            # Keepalive ping/pong; receive() wakes on revocation and closes cleanly.
            raw = await guard.receive(websocket)
            if raw is None:
                return
            if not await guard.before_message():
                return
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
        log_hub.disconnect(websocket)
        registry.unregister(connection)
        if connection.revocation_detail:
            await asyncio.to_thread(
                _record_log_stream_close, connection, identity.username, client_ip
            )

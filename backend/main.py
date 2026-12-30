import asyncio
from contextlib import asynccontextmanager
import hmac
import ipaddress
import logging
import math
import os
import posixpath
import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from backend.api import alerts, apps, audit, auth, batch, cmdb, collaborations, compliance, dashboard, directory, metrics, observability, paas, packages, pam, permissions, pipelines, registries, release_audit, ssh, system, users, variables, wiki
from backend.aam_portal.router import aam_api_router, oidc_router
from backend.bank_governance.router import router as bank_governance_router
from backend.dr_bcm.router import router as dr_bcm_router
from backend.finops.router import router as finops_router
from backend.infra_ops.router import router as infra_ops_router
from backend.itsm_hub.router import router as itsm_router
from backend.qa_gate.router import router as qa_gate_router
from backend.secrets_center.router import router as secrets_router
from backend.obs_collab.aiops import router as aiops_router
from backend.obs_collab.handover import router as obs_handover_router
from backend.obs_collab.router import router as obs_collab_router
from backend.service_portal.router import router as service_portal_router
from backend.core.config import BASE_DIR, settings
from backend.core.correlation import install_correlation_middleware
from backend.core.crypto import encrypt_legacy_credentials
from backend.core.database import SessionLocal, init_db
from backend.core.security import get_optional_user, role_at_least
from backend.core.state_store import state_backend_is_shared
from backend.models.models import User
from backend.services.log_service import log_relay_loop
from backend.services.monitor_service import background_monitor_loop, get_prometheus_metrics_bytes
from backend.services.seed_service import seed_initial_data
from backend.services.syslog_service import start_syslog_receiver
from backend.services.visual_pipeline_service import (
    mark_interrupted_runs,
    shutdown_pipeline_executor,
)

logger = logging.getLogger("uvicorn.error")


def legacy_monolith_explicitly_enabled() -> bool:
    """Return whether the retiring monolith was explicitly acknowledged via env."""
    return os.getenv("OPS_LEGACY_MONOLITH", "").strip().lower() in {"1", "true", "yes", "on"}


def log_legacy_monolith_deprecation() -> None:
    if not legacy_monolith_explicitly_enabled():
        logger.warning(
            "[DEPRECATION] 旧单体入口 aether-api 正在退出投产路径：请迁移至 aether-portal / "
            "dev-release-hub / release-audit / infra-ops / obs-collab 五子系统权威入口；"
            "仅本地兼容或回滚时可显式设置 OPS_LEGACY_MONOLITH=true 临时保留旧单体。"
        )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log_legacy_monolith_deprecation()
    fatal_security_error = settings.fatal_security_error()
    if fatal_security_error:
        # 非演示模式拒绝带默认 OPS_SECRET_KEY 启动（字段加密密钥由它派生）。
        raise RuntimeError(fatal_security_error)
    init_db()
    for w in settings.insecure_defaults():
        logger.warning("[SECURITY] %s", w)
    db = SessionLocal()
    try:
        seed_initial_data(db)
        encrypt_legacy_credentials(db)
        # Runs that were executing when this process last stopped are nobody's to finish.
        interrupted = mark_interrupted_runs(db)
        if interrupted:
            logger.warning("[PIPELINE] 服务启动时发现 %s 个运行仍处于 running，已标记为 failed", interrupted)
    finally:
        db.close()

    # The collector/alert loop must run in exactly one process. API workers default to off;
    # the dedicated scheduler service (or local start.sh) enables it explicitly.
    _app.state.monitor_task = None
    if settings.RUN_COLLECTOR:
        _app.state.monitor_task = asyncio.create_task(background_monitor_loop())
        logger.info("[SCHEDULER] 采集/告警循环已在本进程启用")
    else:
        logger.info("[SCHEDULER] 本进程不运行采集/告警循环（由独立 scheduler 服务负责）")
    logger.info(
        "[STATE] 共享状态后端: %s",
        "Redis" if state_backend_is_shared() else "进程内内存（单 Worker）",
    )

    # Syslog 接收器跟随采集者：容器里在独立 scheduler 进程，本地单进程在 API 进程。
    _app.state.syslog_receiver = None
    _app.state.log_relay_task = None
    if settings.SYSLOG_ENABLED:
        if settings.RUN_COLLECTOR:
            _app.state.syslog_receiver = await start_syslog_receiver()
        else:
            logger.info("[SYSLOG] 本进程不运行接收器（由独立 scheduler 服务负责）")
    if state_backend_is_shared():
        # scheduler（syslog/采集日志）写入后经 Redis pub/sub 推送，本进程订阅并
        # 转发给本地 WS 客户端；手动写入的日志也因此能实时到达各 API Worker。
        _app.state.log_relay_task = asyncio.create_task(log_relay_loop())
    elif settings.SYSLOG_ENABLED:
        logger.warning("[SYSLOG] 未配置 Redis：API 仅能查看已入库的历史日志（无跨进程实时转发）")

    try:
        yield
    finally:
        # Let a run that is executing finish its current step before the process goes away.
        await asyncio.to_thread(shutdown_pipeline_executor, wait=True)
        relay_task = _app.state.log_relay_task
        if relay_task is not None:
            relay_task.cancel()
            try:
                await relay_task
            except asyncio.CancelledError:
                pass
        receiver = _app.state.syslog_receiver
        if receiver is not None:
            await receiver.stop()
        monitor_task = _app.state.monitor_task
        if monitor_task is not None:
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass


_docs_enabled = settings.docs_enabled()
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="可观测性、运维管控与发布审核中心 REST & WebSocket API",
    lifespan=lifespan,
    docs_url="/docs" if _docs_enabled else None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
)
app.state.monitor_task = None
app.state.syslog_receiver = None
app.state.log_relay_task = None
install_correlation_middleware(app)


def _json_safe(value):
    """Make validation-error payloads serializable when inputs are NaN/Infinity."""
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def _validation_error_handler(_request: Request, exc: RequestValidationError):
    # Same envelope as FastAPI's default handler, but non-finite numeric inputs
    # (e.g. an alert threshold of NaN) would otherwise crash JSON serialization.
    return JSONResponse(status_code=422, content={"detail": _json_safe(jsonable_encoder(exc.errors()))})


allow_wildcard = "*" in settings.CORS_ORIGINS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=not allow_wildcard,
    allow_methods=["*"],
    allow_headers=["*"],
)

# `add_middleware` prepends, so registering gzip before add_security_headers below
# puts it *inside* that BaseHTTPMiddleware. Ordering matters: BaseHTTPMiddleware
# re-streams every response with more_body=True, which would make GZipMiddleware
# compress even sub-threshold payloads (e.g. /health). Level 6 is materially cheaper
# on the event loop than Starlette's default 9 for a few percent larger payloads.
GZIP_MINIMUM_SIZE = 1000
GZIP_COMPRESSLEVEL = 6
app.add_middleware(
    GZipMiddleware,
    minimum_size=GZIP_MINIMUM_SIZE,
    compresslevel=GZIP_COMPRESSLEVEL,
)


# Serve the built Vite SPA. `npm run build` writes to frontend/dist.
FRONTEND_DIST: Path = BASE_DIR / "frontend" / "dist"
_EXCLUDED_SPA_PREFIXES = (
    "api/",
    "ws/",
    "metrics",
    "health",
    "docs",
    "redoc",
    "openapi.json",
    "static/",
)
_EXCLUDED_SPA_SEGMENTS = tuple(prefix.rstrip("/") for prefix in _EXCLUDED_SPA_PREFIXES)
_EXCLUDED_SPA_PATH_PREFIXES = tuple(f"/{prefix}" for prefix in _EXCLUDED_SPA_PREFIXES)
_HOST_HEADER_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]+$")


def _safe_host_header(request: Request) -> str:
    """Return a validated Host value, or "" when it must not enter a CSP header.

    The Host header is attacker-controlled on direct connections; without this
    check a value containing `;`, spaces or quotes could inject CSP directives.
    """
    raw = (request.headers.get("host") or "").strip()
    if not raw or len(raw) > 255 or not _HOST_HEADER_RE.match(raw):
        return ""
    try:
        parsed = urlsplit(f"//{raw}")
        if not parsed.hostname:
            return ""
        # Accessing .port validates the numeric port (raises ValueError).
        parsed.port
    except ValueError:
        return ""
    return raw

# Vite names every bundle under /static/assets/ with a content hash, so a
# successful fetch can be pinned for a year; the SPA shell and other unhashed
# frontend files must revalidate so the next release is picked up immediately.
_IMMUTABLE_ASSET_CACHE = "public, max-age=31536000, immutable"
_REVALIDATE_CACHE = "no-cache"
_STATIC_ASSETS_PREFIX = "/static/assets/"


def _cache_control_for(path: str, status_code: int) -> Optional[str]:
    """Return the Cache-Control value for a frontend-served path, if one applies.

    Only successful/304 responses are annotated: a missing asset (404) or an API
    error must never inherit the immutable policy. Unknown non-API paths resolve
    to the history-mode SPA shell, so they revalidate like index.html.
    """
    # Normalize first so `/static/assets/../index.html` cannot masquerade as an
    # immutable asset while StaticFiles happily serves a different file.
    normalized = posixpath.normpath(path)
    if normalized.startswith(_STATIC_ASSETS_PREFIX):
        if status_code == 304 or 200 <= status_code < 300:
            return _IMMUTABLE_ASSET_CACHE
        return None
    if normalized.startswith("/static/"):
        return _REVALIDATE_CACHE if status_code == 200 else None
    if status_code == 200 and not normalized.startswith(_EXCLUDED_SPA_PATH_PREFIXES):
        return _REVALIDATE_CACHE
    return None


def _content_security_policy(request: Request) -> str:
    """Route-specific CSP: strict for the SPA, CDN allowances only for Swagger/ReDoc."""
    path = request.url.path
    if path.startswith(("/docs", "/redoc")) or path == "/openapi.json":
        return (
            "default-src 'self' https://cdn.jsdelivr.net; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "img-src 'self' data: https://fastapi.tiangolo.com; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
    host = _safe_host_header(request)
    connect_sources = ["'self'"]
    if host:
        connect_sources.extend([f"ws://{host}", f"wss://{host}"])
    return (
        "default-src 'self'; "
        "base-uri 'self'; "
        "object-src 'none'; "
        "frame-ancestors 'none'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "font-src 'self' data:; "
        "form-action 'self'; "
        f"connect-src {' '.join(connect_sources)}"
    )


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Content-Security-Policy", _content_security_policy(request))
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if request.url.scheme == "https" or forwarded_proto == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    cache_control = _cache_control_for(request.url.path, response.status_code)
    if cache_control is not None:
        response.headers.setdefault("Cache-Control", cache_control)
    return response


# Register REST API Routers
app.include_router(auth.router, prefix=settings.API_PREFIX)
app.include_router(dashboard.router, prefix=settings.API_PREFIX)
app.include_router(cmdb.router, prefix=settings.API_PREFIX)
app.include_router(observability.router, prefix=settings.API_PREFIX)
app.include_router(alerts.router, prefix=settings.API_PREFIX)
app.include_router(batch.router, prefix=settings.API_PREFIX)
app.include_router(audit.router, prefix=settings.API_PREFIX)
app.include_router(users.router, prefix=settings.API_PREFIX)
app.include_router(release_audit.router, prefix=settings.API_PREFIX)
app.include_router(apps.router, prefix=settings.API_PREFIX)
app.include_router(permissions.router, prefix=settings.API_PREFIX)
app.include_router(variables.router, prefix=settings.API_PREFIX)
app.include_router(registries.router, prefix=settings.API_PREFIX)
app.include_router(pipelines.router, prefix=settings.API_PREFIX)
app.include_router(collaborations.router, prefix=settings.API_PREFIX)
app.include_router(collaborations.notifications_router, prefix=settings.API_PREFIX)
app.include_router(wiki.router, prefix=settings.API_PREFIX)
app.include_router(packages.router, prefix=settings.API_PREFIX)
app.include_router(paas.router, prefix=settings.API_PREFIX)
app.include_router(system.router, prefix=settings.API_PREFIX)
app.include_router(aam_api_router)
app.include_router(oidc_router)
app.include_router(infra_ops_router, prefix=settings.API_PREFIX)
app.include_router(obs_collab_router, prefix=settings.API_PREFIX)
app.include_router(itsm_router, prefix=settings.API_PREFIX)
app.include_router(pam.router, prefix=settings.API_PREFIX)
app.include_router(qa_gate_router, prefix=settings.API_PREFIX)
app.include_router(metrics.router, prefix=settings.API_PREFIX)
app.include_router(directory.router, prefix=settings.API_PREFIX)
app.include_router(compliance.router, prefix=settings.API_PREFIX)
app.include_router(dr_bcm_router, prefix=settings.API_PREFIX)
app.include_router(service_portal_router, prefix=settings.API_PREFIX)
app.include_router(obs_handover_router, prefix=settings.API_PREFIX)
app.include_router(aiops_router, prefix=settings.API_PREFIX)
app.include_router(finops_router, prefix=settings.API_PREFIX)
app.include_router(secrets_router, prefix=settings.API_PREFIX)
app.include_router(bank_governance_router, prefix=settings.API_PREFIX)

# Register WebSocket Routers
app.include_router(ssh.router)


@app.get("/health", tags=["系统状态"])
def health_check():
    return {"status": "healthy", "app": settings.APP_NAME, "version": settings.APP_VERSION}


@app.get("/health/ready", tags=["系统状态"])
def readiness_check():
    """Readiness probe: verifies database connectivity."""
    from sqlalchemy import text

    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "ok"}
    except Exception as exc:  # noqa: BLE001
        return Response(content=f'{{"status":"not_ready","error":"{type(exc).__name__}"}}', status_code=503, media_type="application/json")
    finally:
        db.close()


@app.get("/metrics", tags=["Prometheus 指标导出"])
def prometheus_metrics(
    request: Request,
    current_user: Optional[User] = Depends(get_optional_user),
):
    """Prometheus scrape endpoint.

    Secure default: with no OPS_METRICS_TOKEN configured, every request is denied.
    When configured, either the scrape token or a logged-in UI access token is accepted
    (the browser cannot attach custom headers to a new tab, so the SPA fetches with a header).
    """
    if settings.METRICS_ALLOWED_IPS:
        client_host = request.client.host if request.client else ""
        allowed = False
        try:
            address = ipaddress.ip_address(client_host)
            for cidr in settings.METRICS_ALLOWED_IPS:
                try:
                    if address in ipaddress.ip_network(cidr, strict=False):
                        allowed = True
                        break
                except ValueError:
                    continue
        except ValueError:
            allowed = False
        if not allowed:
            raise HTTPException(status_code=403, detail="来源 IP 不在 OPS_METRICS_ALLOWED_IPS 允许列表")

    configured = settings.METRICS_TOKEN
    if not configured:
        raise HTTPException(status_code=403, detail="OPS_METRICS_TOKEN 未配置，指标端点已禁用")
    authorization = request.headers.get("authorization", "")
    expected = f"Bearer {configured}"
    if not hmac.compare_digest(authorization.encode("utf-8"), expected.encode("utf-8")):
        if current_user is None or not role_at_least(current_user.role, "admin"):
            raise HTTPException(
                status_code=401 if current_user is None else 403,
                detail="指标端点需要独立 metrics token 或 admin 身份",
                headers={"WWW-Authenticate": "Bearer"},
            )
    return Response(content=get_prometheus_metrics_bytes(), media_type="text/plain; version=0.0.4; charset=utf-8")


# Serve the built Vite SPA (`frontend/dist`, produced by `npm run build`).
def _spa_index_response():
    index_file = FRONTEND_DIST / "index.html"
    if index_file.is_file():
        return FileResponse(str(index_file))
    return HTMLResponse(
        "<html><body style='background:#040914;color:#e2e8f0;font-family:sans-serif;padding:40px'>"
        "<h1>AETHER-OPS 前端尚未构建</h1>"
        "<p>请在 frontend/ 下执行 <code>npm ci &amp;&amp; npm run build</code> 后重启服务。</p>"
        "</body></html>",
        status_code=200,
    )


if FRONTEND_DIST.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIST)), name="static")


@app.get("/", include_in_schema=False)
def serve_index():
    return _spa_index_response()


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa_fallback(full_path: str):
    """History-mode SPA fallback that never swallows API/WS/metrics/docs routes."""
    # Compare by first path segment so `/api` (no trailing slash), `/ws` and
    # `/static` also 404 instead of being served as the SPA shell.
    if full_path.split("/", 1)[0] in _EXCLUDED_SPA_SEGMENTS:
        raise HTTPException(status_code=404, detail="Not Found")
    candidate = (FRONTEND_DIST / full_path).resolve()
    dist_root = FRONTEND_DIST.resolve()
    if candidate.is_file() and candidate.is_relative_to(dist_root):
        return FileResponse(str(candidate))
    return _spa_index_response()

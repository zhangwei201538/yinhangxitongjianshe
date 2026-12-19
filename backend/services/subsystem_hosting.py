"""Shared HTTP hosting for the standalone dsh subsystems (infra-ops / obs-collab).

Implements the common static-delivery contract: per-app dist directory,
hashed assets immutable, SPA shell no-cache, gzip inside the security-header
middleware and a catch-all that never swallows API/WS/health/docs routes.
"""

from __future__ import annotations

import hmac
import ipaddress
import math
import os
import posixpath
import re
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from backend.core.config import BASE_DIR, settings
from backend.services.monitor_service import get_prometheus_metrics_bytes

GZIP_MINIMUM_SIZE = 1000
GZIP_COMPRESSLEVEL = 6
IMMUTABLE_ASSET_CACHE = "public, max-age=31536000, immutable"
REVALIDATE_CACHE = "no-cache"
STATIC_ASSETS_PREFIX = "/static/assets/"
BUILD_HINT = (
    "前端尚未构建：请先执行 <code>cd frontend &amp;&amp; npm ci &amp;&amp; npm run build</code>，"
    "确认对应的 <code>frontend/dist/&lt;app&gt;/index.html</code> 产出后重启本服务。"
)
_EXCLUDED_SPA_SEGMENTS = {
    "api",
    "ws",
    "metrics",
    "health",
    "docs",
    "redoc",
    "openapi.json",
    "static",
    "oauth",
    ".well-known",
}
_HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]+$")


def frontend_dist_path(app_key: str, explicit: Optional[Path] = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    override = os.getenv("OPS_FRONTEND_DIST", "").strip()
    if override:
        # OPS_FRONTEND_DIST is set per container and points to that one app's dist.
        return Path(override)
    return BASE_DIR / "frontend" / "dist" / app_key


def _safe_host(request) -> str:
    raw = (request.headers.get("host") or "").strip()
    if not raw or len(raw) > 255 or not _HOST_RE.match(raw):
        return ""
    try:
        parsed = urlsplit(f"//{raw}")
        if not parsed.hostname:
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    return raw


def _content_security_policy(request) -> str:
    path = request.url.path
    if path.startswith(("/docs", "/redoc")) or path == "/openapi.json":
        return (
            "default-src 'self' https://cdn.jsdelivr.net; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "img-src 'self' data: https://fastapi.tiangolo.com; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
    host = _safe_host(request)
    connect = ["'self'"]
    if host:
        connect.extend([f"ws://{host}", f"wss://{host}"])
    style_src = "style-src 'self'" if settings.CSP_STRICT_STYLE else "style-src 'self' 'unsafe-inline'"
    return (
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        f"script-src 'self'; {style_src}; img-src 'self' data:; "
        f"font-src 'self' data:; form-action 'self'; connect-src {' '.join(connect)}"
    )


def _cache_control_for(path: str, status_code: int) -> Optional[str]:
    normalized = posixpath.normpath(path)
    if normalized.startswith(STATIC_ASSETS_PREFIX):
        if status_code == 304 or 200 <= status_code < 300:
            return IMMUTABLE_ASSET_CACHE
        return None
    if normalized.startswith("/static/"):
        return REVALIDATE_CACHE if status_code == 200 else None
    first = normalized.lstrip("/").split("/", 1)[0]
    if status_code == 200 and first not in _EXCLUDED_SPA_SEGMENTS:
        return REVALIDATE_CACHE
    return None


def api_docs_kwargs() -> dict:
    """FastAPI docs options following settings.docs_enabled() (production: disabled)."""
    if not settings.docs_enabled():
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {}


_DOCS_PATHS = {"/docs", "/redoc", "/openapi.json"}


def _json_safe(value: Any) -> Any:
    """Make validation-error input values JSON-safe (NaN/Infinity are valid Python JSON inputs)."""
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


async def _validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # Same envelope as FastAPI's default 422 response, without crashing while encoding
    # non-finite numeric inputs that Pydantic includes in ``exc.errors()``.
    return JSONResponse(status_code=422, content={"detail": _json_safe(jsonable_encoder(exc.errors()))})


def _metrics_client_allowed(request: Request) -> bool:
    if not settings.METRICS_ALLOWED_IPS:
        return True
    client_host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(client_host)
    except ValueError:
        return False
    for cidr in settings.METRICS_ALLOWED_IPS:
        try:
            if address in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


def install_subsystem_metrics(app: FastAPI) -> None:
    """Mount shared read-only ``GET /metrics`` on a standalone subsystem app.

    Side-effect free at registration time. Each scrape reads current DB-backed metrics
    via ``monitor_service.get_prometheus_metrics_bytes``. Authentication is exclusively
    ``Authorization: Bearer <OPS_METRICS_TOKEN>``; an empty configured token denies all.
    ``OPS_METRICS_ALLOWED_IPS`` is an optional direct-peer CIDR allowlist (X-Forwarded-For
    is intentionally not trusted here). Call once after creating the FastAPI instance and
    before installing the SPA catch-all.
    """

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics(request: Request) -> Response:
        if not _metrics_client_allowed(request):
            raise HTTPException(status_code=403, detail="来源 IP 不在 OPS_METRICS_ALLOWED_IPS 允许列表")
        configured = (settings.METRICS_TOKEN or "").strip()
        if not configured:
            raise HTTPException(status_code=403, detail="OPS_METRICS_TOKEN 未配置，指标端点已禁用")
        authorization = request.headers.get("authorization", "")
        expected = f"Bearer {configured}"
        if not hmac.compare_digest(authorization.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(
                status_code=401,
                detail="指标端点需要有效的 OPS_METRICS_TOKEN Bearer 凭据",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return Response(
            content=get_prometheus_metrics_bytes(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )


def install_subsystem_http(app: FastAPI) -> None:
    """CORS + gzip + security headers/cache policy for a standalone subsystem app."""
    allow_wildcard = "*" in settings.CORS_ORIGINS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=not allow_wildcard,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Register gzip before the BaseHTTPMiddleware decorator below so gzip sits inside it.
    app.add_middleware(GZipMiddleware, minimum_size=GZIP_MINIMUM_SIZE, compresslevel=GZIP_COMPRESSLEVEL)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)

    @app.middleware("http")
    async def add_security_headers(request, call_next):
        path = request.url.path
        if not settings.docs_enabled() and (path in _DOCS_PATHS or path.startswith(("/docs/", "/redoc/"))):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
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


def _build_error_response(app_key: str, dist: Path) -> HTMLResponse:
    body = (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>前端尚未构建</title></head>"
        "<body>"
        f"<h1>{app_key} 子系统前端尚未构建</h1><p>{BUILD_HINT}</p>"
        f"<p>期望目录：<code>{dist}</code></p></body></html>"
    )
    return HTMLResponse(body, status_code=503)


def install_subsystem_frontend(app: FastAPI, app_key: str, dist: Optional[Path] = None) -> Path:
    """Mount /static and register SPA fallback for this app's own dist directory.

    Must be called after all API/WebSocket routers are registered. Missing dist
    returns an explicit 503 build hint (never a misleading empty 200 page).
    """
    dist_path = frontend_dist_path(app_key, dist)

    def _spa_index():
        if not dist_path.is_dir() or not (dist_path / "index.html").is_file():
            return _build_error_response(app_key, dist_path)
        return FileResponse(str(dist_path / "index.html"), media_type="text/html")

    if dist_path.is_dir():
        app.mount("/static", StaticFiles(directory=str(dist_path)), name="static")
    else:

        @app.get("/static/{full_path:path}", include_in_schema=False)
        def missing_static(full_path: str):
            return _build_error_response(app_key, dist_path)

    @app.get("/", include_in_schema=False)
    def serve_index():
        return _spa_index()

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa_fallback(full_path: str):
        if full_path.split("/", 1)[0] in _EXCLUDED_SPA_SEGMENTS:
            raise HTTPException(status_code=404, detail="Not Found")
        if not dist_path.is_dir() or not (dist_path / "index.html").is_file():
            return _build_error_response(app_key, dist_path)
        candidate = (dist_path / full_path).resolve()
        if candidate.is_file() and candidate.is_relative_to(dist_path.resolve()):
            return FileResponse(str(candidate))
        return _spa_index()

    return dist_path

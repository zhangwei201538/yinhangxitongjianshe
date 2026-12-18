"""Static delivery of one standalone subsystem frontend (Vite build of a single app).

Every standalone subsystem backend (`aam_portal`, `dev_release_hub`, `release_audit_hub`, ...)
serves exactly one app's `dist` under the shared contract:

* directory: env ``OPS_FRONTEND_DIST`` or ``<repo>/frontend/dist/<app>``;
* ``/static`` -> files; ``/static/assets/*`` (content-hashed) are immutable for a year,
  every other frontend file revalidates (``no-cache``);
* ``/`` and unknown non-API paths -> ``index.html`` (SPA history fallback, ``no-cache``),
  never swallowing ``/api``, ``/ws``, ``/health``, ``/docs``, ``/openapi.json``,
  ``/metrics``, ``/oauth``, ``/.well-known`` or ``/static``;
* gzip sits *inside* the security-headers middleware (see backend/main.py for why).

Call :func:`install_frontend_hosting` **after** all routers/health routes are registered:
the SPA catch-all route must be the last route.
"""
from __future__ import annotations

import os
import posixpath
import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from backend.core.config import settings

BASE_DIR = Path(__file__).resolve().parent.parent.parent

GZIP_MINIMUM_SIZE = 1000
GZIP_COMPRESSLEVEL = 6

IMMUTABLE_ASSET_CACHE = "public, max-age=31536000, immutable"
REVALIDATE_CACHE = "no-cache"
STATIC_ASSETS_PREFIX = "/static/assets/"

EXCLUDED_SPA_PREFIXES = (
    "api/",
    "ws/",
    "metrics",
    "health",
    "docs",
    "redoc",
    "openapi.json",
    "static/",
    "oauth/",
    ".well-known/",
)
_EXCLUDED_SEGMENTS = tuple(prefix.rstrip("/") for prefix in EXCLUDED_SPA_PREFIXES)
_EXCLUDED_PATH_PREFIXES = tuple(f"/{prefix}" for prefix in EXCLUDED_SPA_PREFIXES)
_HOST_HEADER_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]+$")


def resolve_frontend_dist(app_name: str) -> Path:
    """`OPS_FRONTEND_DIST` wins; otherwise the default build dir of this app."""
    configured = os.getenv("OPS_FRONTEND_DIST", "").strip()
    if configured:
        return Path(configured).expanduser()
    return BASE_DIR / "frontend" / "dist" / app_name


def _safe_host_header(request: Request) -> str:
    """Validated Host value, or "" when it must not enter a CSP header."""
    raw = (request.headers.get("host") or "").strip()
    if not raw or len(raw) > 255 or not _HOST_HEADER_RE.match(raw):
        return ""
    try:
        parsed = urlsplit(f"//{raw}")
        if not parsed.hostname:
            return ""
        parsed.port  # noqa: B018 - validates the numeric port (raises ValueError)
    except ValueError:
        return ""
    return raw


def cache_control_for(path: str, status_code: int) -> Optional[str]:
    """Cache-Control for a frontend-served path; only 2xx/304 are annotated."""
    normalized = posixpath.normpath(path)
    if normalized.startswith(STATIC_ASSETS_PREFIX):
        if status_code == 304 or 200 <= status_code < 300:
            return IMMUTABLE_ASSET_CACHE
        return None
    if normalized.startswith("/static/"):
        return REVALIDATE_CACHE if status_code == 200 else None
    if status_code == 200 and not normalized.startswith(_EXCLUDED_PATH_PREFIXES):
        return REVALIDATE_CACHE
    return None


def content_security_policy(request: Request) -> str:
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
    directives = [
        "default-src 'self'",
        "base-uri 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self' data:",
    ]
    # The AAM login form POSTs same-origin and is answered with a 302 to the relying
    # party; browsers apply `form-action` to that redirect hop too, so omit it there.
    if not path.startswith("/oauth/"):
        directives.append("form-action 'self'")
    directives.append(f"connect-src {' '.join(connect_sources)}")
    return "; ".join(directives)


def api_docs_kwargs() -> dict[str, Optional[str]]:
    """Disable FastAPI Swagger/ReDoc/OpenAPI routes when docs are disabled."""
    if settings.docs_enabled():
        return {}
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


def install_security_and_gzip(app: FastAPI) -> None:
    """gzip first (innermost), then the security-headers middleware wrapping it."""
    app.add_middleware(
        GZipMiddleware,
        minimum_size=GZIP_MINIMUM_SIZE,
        compresslevel=GZIP_COMPRESSLEVEL,
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        path = request.url.path
        if not settings.docs_enabled() and (
            path in ("/docs", "/redoc", "/openapi.json")
            or path.startswith(("/docs/", "/redoc/"))
        ):
            response: Response = JSONResponse({"detail": "Not Found"}, status_code=404)
        else:
            response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Content-Security-Policy", content_security_policy(request))
        forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if request.url.scheme == "https" or forwarded == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        cache_control = cache_control_for(request.url.path, response.status_code)
        if cache_control is not None:
            response.headers.setdefault("Cache-Control", cache_control)
        return response


def _missing_build_page(app_name: str) -> HTMLResponse:
    return HTMLResponse(
        "<html><body style='background:#120708;color:#f1e6e6;font-family:sans-serif;padding:40px'>"
        f"<h1>\u524d\u7aef\u5c1a\u672a\u6784\u5efa ({app_name})</h1>"
        "<p>\u8bf7\u5148\u6267\u884c <code>cd frontend &amp;&amp; npm ci &amp;&amp; npm run build</code> "
        f"\u751f\u6210 <code>frontend/dist/{app_name}</code> \u540e\u91cd\u542f\u670d\u52a1\u3002</p>"
        "</body></html>",
        status_code=200,
    )


def install_frontend_hosting(app: FastAPI, app_name: str, *, service_name: str) -> Path:
    """Add gzip/security headers, `/health/ready`, `/static` and the SPA fallback.

    Returns the resolved dist directory (also stored on ``app.state.frontend_dist``).
    """
    from sqlalchemy import text

    from backend.core.database import SessionLocal

    dist = resolve_frontend_dist(app_name)
    app.state.frontend_dist = dist
    install_security_and_gzip(app)

    @app.get("/health/ready", include_in_schema=False)
    def readiness_check():
        db = SessionLocal()
        try:
            db.execute(text("SELECT 1"))
            return {"status": "ready", "database": "ok", "service": service_name}
        except Exception as exc:  # noqa: BLE001 - readiness must report, not raise
            return Response(
                content=f'{{"status":"not_ready","error":"{type(exc).__name__}"}}',
                status_code=503,
                media_type="application/json",
            )
        finally:
            db.close()

    # `check_dir=False`: a missing build gives 404s / the build hint page, not a crash.
    app.mount("/static", StaticFiles(directory=str(dist), check_dir=False), name="static")

    def spa_index():
        index_file = dist / "index.html"
        if index_file.is_file():
            return FileResponse(str(index_file))
        return _missing_build_page(app_name)

    @app.get("/", include_in_schema=False)
    def serve_index():
        return spa_index()

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa_fallback(full_path: str):
        if full_path.split("/", 1)[0] in _EXCLUDED_SEGMENTS:
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (dist / full_path).resolve()
        if candidate.is_file() and candidate.is_relative_to(dist.resolve()):
            return FileResponse(str(candidate))
        return spa_index()

    return dist

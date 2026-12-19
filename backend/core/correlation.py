"""Request correlation IDs: context, structured-log filter, response and outbound headers."""

from __future__ import annotations

import contextvars
import logging
import re
import uuid
from contextlib import contextmanager
from typing import Iterator, Optional

from fastapi import FastAPI
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CORRELATION_HEADER = "X-Correlation-ID"
_VALID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_correlation_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("aether_correlation_id", default=None)
_logger = logging.getLogger("aether.correlation")


def normalize_correlation_id(raw: object) -> str:
    value = str(raw or "").strip()
    return value if _VALID_RE.match(value) else uuid.uuid4().hex


def get_correlation_id() -> Optional[str]:
    return _correlation_id.get()


def correlation_headers(base: Optional[dict[str, str]] = None) -> dict[str, str]:
    headers = dict(base or {})
    value = get_correlation_id()
    if value:
        headers[CORRELATION_HEADER] = value
    return headers


@contextmanager
def correlation_scope(correlation_id: Optional[str] = None) -> Iterator[str]:
    value = normalize_correlation_id(correlation_id)
    token = _correlation_id.set(value)
    try:
        yield value
    finally:
        _correlation_id.reset(token)


class CorrelationIdFilter(logging.Filter):
    """Attach ``record.correlation_id`` so JSON/text log formatters can index every line."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = get_correlation_id() or "-"
        return True


_FILTER = CorrelationIdFilter()


def _attach_log_filter() -> None:
    for handler in logging.getLogger().handlers:
        if not any(isinstance(item, CorrelationIdFilter) for item in handler.filters):
            handler.addFilter(_FILTER)
    if not any(isinstance(item, CorrelationIdFilter) for item in _logger.filters):
        _logger.addFilter(_FILTER)


class CorrelationIdMiddleware:
    """Pure ASGI middleware: adds headers without re-streaming bodies (keeps gzip thresholds intact)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        raw_header = next(
            (value for key, value in scope.get("headers", []) if key.lower() == b"x-correlation-id"),
            b"",
        )
        correlation_id = normalize_correlation_id(raw_header.decode("latin-1"))
        token = _correlation_id.set(correlation_id)
        state = scope.get("state")
        if not isinstance(state, dict):
            state = {}
            scope["state"] = state
        state["correlation_id"] = correlation_id
        if scope["type"] == "websocket":
            try:
                await self.app(scope, receive, send)
            finally:
                _correlation_id.reset(token)
            return

        async def _send_with_correlation(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"x-correlation-id"
                ]
                headers.append((b"x-correlation-id", correlation_id.encode("ascii")))
                message["headers"] = headers
                _logger.info(
                    "http_request correlation_id=%s method=%s path=%s status=%s",
                    correlation_id,
                    scope.get("method", ""),
                    scope.get("path", ""),
                    message.get("status", 0),
                )
            await send(message)

        try:
            await self.app(scope, receive, _send_with_correlation)
        finally:
            _correlation_id.reset(token)


def install_correlation_middleware(app: FastAPI) -> None:
    """Install once per FastAPI app. Preserve valid inbound ids and generate on absence."""
    if getattr(app.state, "correlation_middleware_installed", False):
        return
    _attach_log_filter()
    # Structured request lines are an operational signal, not debug chatter.
    _logger.setLevel(logging.INFO)
    app.state.correlation_middleware_installed = True

    app.add_middleware(CorrelationIdMiddleware)

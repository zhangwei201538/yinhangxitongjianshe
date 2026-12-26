"""Small HTTP-edge helpers shared by the new ITSM MVP route modules."""

from __future__ import annotations

from fastapi import Request

from backend.core.correlation import get_correlation_id, normalize_correlation_id


def request_correlation_id(request: Request) -> str:
    context_value = get_correlation_id()
    if context_value:
        return normalize_correlation_id(context_value)
    return normalize_correlation_id(request.headers.get("X-Correlation-ID", ""))


def request_client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


__all__ = ["request_client_ip", "request_correlation_id"]

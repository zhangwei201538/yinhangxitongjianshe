"""One-way audit hash-chain export adapter to an external SIEM webhook.

Outbound delivery reuses the existing SSRF validation/pinned-IP transport helpers
and redacts every text field again before leaving the platform. The adapter never
accepts inbound commands: it only pushes audit events and returns delivery status.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional, Protocol, Sequence

import httpx
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.correlation import correlation_headers
from backend.core.redaction import redact_sensitive_text
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import AuditLog
from backend.services.alert_service import (
    _pinned_url,
    _safe_dispatch_error,
    _validate_webhook_url,
)

logger = logging.getLogger("uvicorn.error")
SIEM_SCHEMA = "aether.audit.v1"


@dataclass(frozen=True)
class SiemDeliveryResult:
    ok: bool
    status_code: Optional[int] = None
    detail: str = ""
    delivered_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class SiemExportBatchResult:
    ok: bool
    scanned: int
    exported: int
    next_cursor: int
    status_code: Optional[int] = None
    detail: str = ""


class AuditSiemAdapter(Protocol):
    def send(self, events: Sequence[dict[str, Any]]) -> SiemDeliveryResult: ...


def _clean(value: object, limit: int) -> str:
    return redact_sensitive_text("" if value is None else str(value))[:limit]


def audit_event_to_siem(row: AuditLog) -> dict[str, Any]:
    """Serialize one hash-chained audit row with defense-in-depth redaction."""
    created = row.created_at
    created_at = utc_iso_z(created) if created is not None else None
    return {
        "schema": SIEM_SCHEMA,
        "id": row.id,
        "created_at": created_at,
        "username": _clean(row.username, 64),
        "module": _clean(row.module, 32),
        "action": _clean(row.action, 64),
        "target": _clean(row.target, 256),
        "detail": _clean(row.detail, 2000),
        "client_ip": _clean(row.client_ip, 64),
        "status": _clean(row.status, 16),
        "app_id": row.app_id,
        "prev_hash": row.prev_hash,
        "entry_hash": row.entry_hash,
    }


def _post_siem_json_pinned(
    url: str,
    payload: dict[str, Any],
    *,
    scheme: str,
    hostname: str,
    port: int,
    resolved_ips: Sequence[str],
    headers: dict[str, str],
    timeout: Optional[float] = None,
) -> httpx.Response:
    """POST JSON to a pre-validated IP with Host/SNI preserved and redirects disabled."""
    default_port = 443 if scheme == "https" else 80
    host_literal = f"[{hostname}]" if ":" in hostname else hostname
    host_header = host_literal if port == default_port else f"{host_literal}:{port}"
    extensions = {"sni_hostname": hostname} if scheme == "https" else {}
    effective_timeout = (
        float(timeout)
        if timeout is not None
        else float(max(1, int(settings.WEBHOOK_TIMEOUT_SECONDS)))
    )
    last_exc: Optional[Exception] = None
    for ip in resolved_ips:
        try:
            with httpx.Client(timeout=effective_timeout, follow_redirects=False, trust_env=False) as client:
                pinned = _pinned_url(url, scheme, ip, port)
                response = client.post(
                    pinned,
                    json=payload,
                    headers=correlation_headers({**headers, "Host": host_header}),
                    extensions=extensions,
                )
                max_bytes = max(1, int(settings.WEBHOOK_MAX_RESPONSE_BYTES))
                content = getattr(response, "content", b"") or b""
                if len(content) > max_bytes:
                    raise RuntimeError("SIEM response exceeded size limit")
                return response
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("没有可用的校验地址")


class WebhookSiemAdapter:
    """Push redacted audit events to a pre-approved HTTPS SIEM/Webhook endpoint."""

    def __init__(
        self,
        url: str,
        *,
        bearer_token: str = "",
        timeout: Optional[float] = None,
    ) -> None:
        self.url = (url or "").strip()
        self._bearer_token = (bearer_token or "").strip()
        self.timeout = timeout

    def send(self, events: Sequence[dict[str, Any]]) -> SiemDeliveryResult:
        items = list(events)
        ids = tuple(int(e["id"]) for e in items if isinstance(e.get("id"), int))
        if not items:
            return SiemDeliveryResult(ok=True, detail="没有待外送的审计事件", delivered_ids=())
        ok, reason, target = _validate_webhook_url(self.url)
        if not ok or target is None:
            return SiemDeliveryResult(ok=False, detail=reason or "SIEM Webhook 目标未通过 SSRF 校验", delivered_ids=())
        scheme, hostname, port, resolved_ips = target
        headers = {"Content-Type": "application/json"}
        if self._bearer_token:
            headers["Authorization"] = f"Bearer {self._bearer_token}"
        payload = {
            "source": "aether-ops",
            "schema": SIEM_SCHEMA,
            "sent_at": utc_iso_z(utc_now()),
            "events": items,
        }
        try:
            response = _post_siem_json_pinned(
                self.url,
                payload,
                scheme=scheme,
                hostname=hostname,
                port=port,
                resolved_ips=resolved_ips,
                headers=headers,
                timeout=self.timeout,
            )
        except Exception as exc:  # noqa: BLE001 - adapter returns sanitized delivery error
            return SiemDeliveryResult(ok=False, detail=_safe_dispatch_error(exc), delivered_ids=())
        if 200 <= int(response.status_code) < 300:
            return SiemDeliveryResult(
                ok=True,
                status_code=int(response.status_code),
                detail=f"HTTP {response.status_code}",
                delivered_ids=ids,
            )
        return SiemDeliveryResult(
            ok=False,
            status_code=int(response.status_code),
            detail=f"HTTP {response.status_code}",
            delivered_ids=(),
        )


def export_pending_audit_events(
    db: Session,
    adapter: AuditSiemAdapter,
    *,
    after_id: int = 0,
    limit: int = 100,
) -> SiemExportBatchResult:
    """Push hash-chained audit rows with id > after_id; advance cursor only on success."""
    batch_size = max(1, min(int(limit), 500))
    rows = (
        db.query(AuditLog)
        .filter(
            AuditLog.id > int(after_id),
            AuditLog.prev_hash.isnot(None),
            AuditLog.entry_hash.isnot(None),
        )
        .order_by(AuditLog.id.asc())
        .limit(batch_size)
        .all()
    )
    if not rows:
        return SiemExportBatchResult(ok=True, scanned=0, exported=0, next_cursor=int(after_id))
    events = [audit_event_to_siem(row) for row in rows]
    delivery = adapter.send(events)
    if not delivery.ok:
        return SiemExportBatchResult(
            ok=False,
            scanned=len(events),
            exported=0,
            next_cursor=int(after_id),
            status_code=delivery.status_code,
            detail=delivery.detail,
        )
    return SiemExportBatchResult(
        ok=True,
        scanned=len(events),
        exported=len(events),
        next_cursor=max(int(row.id) for row in rows),
        status_code=delivery.status_code,
        detail=delivery.detail,
    )


def export_pending_to_configured_siem(db: Session, *, after_id: int = 0) -> SiemExportBatchResult:
    """Convenience entry point using OPS_SIEM_WEBHOOK_URL/TOKEN and batch-size settings."""
    if not (settings.SIEM_WEBHOOK_URL or "").strip():
        return SiemExportBatchResult(
            ok=False,
            scanned=0,
            exported=0,
            next_cursor=int(after_id),
            detail="未配置/待接入：OPS_SIEM_WEBHOOK_URL 为空",
        )
    adapter = WebhookSiemAdapter(
        settings.SIEM_WEBHOOK_URL,
        bearer_token=settings.SIEM_WEBHOOK_TOKEN,
    )
    return export_pending_audit_events(
        db,
        adapter,
        after_id=after_id,
        limit=settings.SIEM_EXPORT_BATCH_SIZE,
    )

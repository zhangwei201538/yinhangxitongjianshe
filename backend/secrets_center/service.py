"""Secrets-ledger core service: CRUD, read-only verification and access events.

Design rules:
  * No function in this module reads, decrypts, copies or returns secret material. The only
    certificate-like payload is the *public* PEM of a ``tls_cert`` asset, never serialized.
  * Every mutation and verification appends a ``secrets_access_events`` row whose
    ``evidence_digest`` is a SHA-256 over non-secret metadata, and a hash-chained audit row.
  * Timestamps are stored as naive UTC and rendered as ISO-8601 with a trailing ``Z``.
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.secrets_center.certificates import CertificateInputError, ParsedCertificate, parse_public_certificate
from backend.secrets_center.models import SecretsAccessEvent, SecretsAsset
from backend.secrets_center.schemas import SecretAssetCreate, SecretAssetUpdate, SecretKind, SecretStatus
from backend.services import audit_service

TLS_PROBE_TIMEOUT_SECONDS = 5.0
INACTIVE_STATUSES = (SecretStatus.revoked.value, SecretStatus.disabled.value)
_CERT_LABEL_KEYS = ("cert_cn", "cert_san", "cert_serial")
_HOST_RE = re.compile(r"^[A-Za-z0-9._:-]+$")


class SecretError(Exception):
    """Base error for the secrets service layer."""


class SecretValidationError(SecretError):
    """Semantic validation failure (HTTP 400)."""


class SecretNotFoundError(SecretError):
    """Ledger asset not found (HTTP 404)."""


class SecretConflictError(SecretError):
    """Unique (provider, provider_ref, version) conflict (HTTP 409)."""


@dataclass(frozen=True)
class PeerCertProbe:
    ok: bool
    reason: str
    not_after: Optional[datetime] = None
    fingerprint_sha256: str = ""


# --------------------------------------------------------------------------- helpers


def to_naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    """Normalize an aware or naive datetime to naive UTC (the DB convention)."""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def iso_z(value: Optional[datetime]) -> Optional[str]:
    """Render a DB datetime (naive UTC) or aware datetime as ISO-8601 ending in ``Z``."""
    return utc_iso_z(to_naive_utc(value))


def evidence_digest(*parts: Any) -> str:
    """SHA-256 over non-secret metadata. Callers must never pass secret/PEM material."""
    payload = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_labels(asset: SecretsAsset) -> Dict[str, str]:
    try:
        raw = json.loads(asset.labels_json or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items()}


def _dump_labels(labels: Dict[str, str]) -> str:
    return json.dumps(labels, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def serialize_asset(asset: SecretsAsset) -> Dict[str, Any]:
    """Whitelist of the C1 item fields. Never includes PEM/ciphertext/plaintext/private keys."""
    return {
        "id": asset.id,
        "name": asset.name,
        "kind": asset.kind,
        "environment": asset.environment,
        "owner": asset.owner or "",
        "provider": asset.provider,
        "provider_ref": asset.provider_ref,
        "version": asset.version,
        "fingerprint": asset.fingerprint or "",
        "not_before": iso_z(asset.not_before),
        "not_after": iso_z(asset.not_after),
        "expires_at": iso_z(asset.expires_at),
        "rotation_days": asset.rotation_days,
        "status": asset.status,
        "last_rotated_at": iso_z(asset.last_rotated_at),
        "last_verified_at": iso_z(asset.last_verified_at),
        "labels": load_labels(asset),
        "source_table_ref": asset.source_table_ref or "",
    }


def metadata_digest(asset: SecretsAsset, *, action: str, extra: Optional[Dict[str, Any]] = None) -> str:
    return evidence_digest(
        action,
        asset.id,
        asset.kind,
        asset.environment,
        asset.provider,
        asset.provider_ref,
        asset.version,
        asset.fingerprint,
        iso_z(asset.expires_at),
        asset.status,
        extra or {},
    )


def add_access_event(
    db: Session,
    *,
    asset_id: Optional[int],
    actor: str,
    action: str,
    result: str,
    digest: str,
    created_at: Optional[datetime] = None,
) -> SecretsAccessEvent:
    """Append an access event (metadata + SHA-256 digest only, never secret material)."""
    event = SecretsAccessEvent(
        asset_id=asset_id,
        actor=(actor or "system")[:128],
        action=action[:32],
        result=result[:32],
        evidence_digest=digest[:64],
        created_at=to_naive_utc(created_at) or utc_now(),
    )
    db.add(event)
    return event


def record_secret_audit(
    db: Session,
    *,
    actor: str,
    action: str,
    target: str,
    detail: str,
    status: str = "success",
    client_ip: str = "127.0.0.1",
) -> None:
    """Append to the existing tamper-evident audit chain (module ``SECRETS``)."""
    audit_service.record_audit(
        db,
        username=actor,
        module="SECRETS",
        action=action,
        target=target[:250],
        detail=detail[:4000],
        client_ip=client_ip or "127.0.0.1",
        status=status,
    )


def _parse_pem_for_tls(pem: str) -> ParsedCertificate:
    try:
        return parse_public_certificate(pem)
    except CertificateInputError as exc:
        raise SecretValidationError(str(exc)) from exc


def _ensure_unique(
    db: Session, provider: str, provider_ref: str, version: str, *, exclude_id: Optional[int] = None
) -> None:
    query = db.query(SecretsAsset.id).filter(
        SecretsAsset.provider == provider,
        SecretsAsset.provider_ref == provider_ref,
        SecretsAsset.version == version,
    )
    if exclude_id is not None:
        query = query.filter(SecretsAsset.id != exclude_id)
    if query.first() is not None:
        raise SecretConflictError("相同 provider/provider_ref/version 的台账资产已存在")


# --------------------------------------------------------------------------- queries


def list_assets(
    db: Session,
    *,
    kind: Optional[str] = None,
    environment: Optional[str] = None,
    status: Optional[str] = None,
    expiring_within_days: Optional[int] = None,
    page: int = 1,
    page_size: int = 50,
    now: Optional[datetime] = None,
    order_by_expiry: bool = False,
) -> Tuple[List[SecretsAsset], int]:
    """Filtered/paged list. ``expiring_within_days`` includes already-expired (overdue) rows."""
    current = to_naive_utc(now) or utc_now()
    query = db.query(SecretsAsset)
    if kind is not None:
        query = query.filter(SecretsAsset.kind == kind)
    if environment is not None:
        query = query.filter(SecretsAsset.environment == environment)
    if status is not None:
        query = query.filter(SecretsAsset.status == status)
    if expiring_within_days is not None:
        cutoff = current + timedelta(days=int(expiring_within_days))
        query = query.filter(SecretsAsset.expires_at.isnot(None), SecretsAsset.expires_at <= cutoff)
        if status is None:
            query = query.filter(SecretsAsset.status.notin_(INACTIVE_STATUSES))

    total = int(query.order_by(None).count())
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), 1000))
    ordering: tuple[Any, ...]
    if order_by_expiry:
        ordering = (SecretsAsset.expires_at.asc(), SecretsAsset.id.asc())
    else:
        nulls_last = case((SecretsAsset.expires_at.is_(None), 1), else_=0)
        ordering = (nulls_last.asc(), SecretsAsset.expires_at.asc(), SecretsAsset.id.asc())
    rows = query.order_by(*ordering).offset((page - 1) * page_size).limit(page_size).all()
    return list(rows), total


def get_asset(db: Session, asset_id: int) -> SecretsAsset:
    asset = db.query(SecretsAsset).filter(SecretsAsset.id == asset_id).first()
    if asset is None:
        raise SecretNotFoundError("凭据台账资产不存在")
    return asset


def record_read_event(db: Session, asset: SecretsAsset, *, actor: str) -> None:
    """Record a detail read in the access ledger (metadata only)."""
    add_access_event(
        db,
        asset_id=asset.id,
        actor=actor,
        action="read",
        result="ok",
        digest=metadata_digest(asset, action="read"),
    )
    db.commit()


# --------------------------------------------------------------------------- mutations


def create_asset(db: Session, payload: SecretAssetCreate, *, actor: str, client_ip: str = "127.0.0.1") -> SecretsAsset:
    kind = payload.kind.value
    pem_supplied = payload.pem is not None
    if pem_supplied and kind != SecretKind.tls_cert.value:
        raise SecretValidationError("仅 kind=tls_cert 可导入 pem 公共证书")

    not_before = to_naive_utc(payload.not_before)
    not_after = to_naive_utc(payload.not_after)
    expires_at = to_naive_utc(payload.expires_at)
    fingerprint = (payload.fingerprint or "").strip()
    labels = dict(payload.labels)
    public_pem: Optional[str] = None

    if pem_supplied:
        parsed = _parse_pem_for_tls(payload.pem or "")
        for field_name, supplied, derived in (
            ("not_before", not_before, parsed.not_before),
            ("not_after", not_after, parsed.not_after),
            ("expires_at", expires_at, parsed.not_after),
        ):
            if supplied is not None and supplied != derived:
                raise SecretValidationError(f"{field_name} 与 PEM 证书解析结果冲突")
        if fingerprint and fingerprint != parsed.fingerprint_sha256:
            raise SecretValidationError("fingerprint 与 PEM 证书解析结果冲突")
        not_before = parsed.not_before
        not_after = parsed.not_after
        expires_at = parsed.not_after
        fingerprint = parsed.fingerprint_sha256
        labels.update(parsed.labels())
        public_pem = parsed.public_pem
    elif kind == SecretKind.tls_cert.value:
        if not_after is not None and expires_at is None:
            expires_at = not_after
        elif expires_at is not None and not_after is None:
            not_after = expires_at
        elif not_after is not None and expires_at is not None and not_after != expires_at:
            raise SecretValidationError("tls_cert 的 expires_at 必须等于 not_after")

    if not_before is not None and not_after is not None and not_after < not_before:
        raise SecretValidationError("not_after 不能早于 not_before")

    provider = payload.provider
    provider_ref = (payload.provider_ref or "").strip() or f"manual:{uuid4().hex}"
    _ensure_unique(db, provider, provider_ref, payload.version)

    now = utc_now()
    asset = SecretsAsset(
        name=payload.name,
        kind=kind,
        environment=payload.environment,
        owner=payload.owner,
        provider=provider,
        provider_ref=provider_ref,
        version=payload.version,
        fingerprint=fingerprint,
        not_before=not_before,
        not_after=not_after,
        expires_at=expires_at,
        rotation_days=payload.rotation_days,
        status=payload.status.value,
        last_rotated_at=to_naive_utc(payload.last_rotated_at),
        last_verified_at=None,
        labels_json=_dump_labels(labels),
        source_table_ref=payload.source_table_ref,
        public_cert_pem=public_pem,
        created_at=now,
        updated_at=now,
    )
    db.add(asset)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise SecretConflictError("相同 provider/provider_ref/version 的台账资产已存在") from exc
    add_access_event(
        db,
        asset_id=asset.id,
        actor=actor,
        action="create",
        result="ok",
        digest=metadata_digest(asset, action="create"),
        created_at=now,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SecretConflictError("相同 provider/provider_ref/version 的台账资产已存在") from exc
    db.refresh(asset)
    record_secret_audit(
        db,
        actor=actor,
        action="create_asset",
        target=f"secrets_asset:{asset.id}",
        detail=(
            f"kind={asset.kind}, environment={asset.environment}, provider={asset.provider}, "
            f"provider_ref={asset.provider_ref}, version={asset.version}, status={asset.status}"
        ),
        client_ip=client_ip,
    )
    return asset


def update_asset(
    db: Session,
    asset_id: int,
    payload: SecretAssetUpdate,
    *,
    actor: str,
    client_ip: str = "127.0.0.1",
) -> SecretsAsset:
    asset = get_asset(db, asset_id)
    previous_expires_at = asset.expires_at
    fields = set(payload.model_fields_set)
    for required_field in (
        "name",
        "kind",
        "environment",
        "owner",
        "provider",
        "provider_ref",
        "version",
        "status",
        "labels",
        "source_table_ref",
    ):
        if required_field in fields and getattr(payload, required_field) is None:
            raise SecretValidationError(f"{required_field} 不能为 null")

    new_kind = payload.kind.value if "kind" in fields and payload.kind is not None else asset.kind
    pem_value = payload.pem if "pem" in fields else None
    if pem_value is not None and new_kind != SecretKind.tls_cert.value:
        raise SecretValidationError("仅 kind=tls_cert 可导入 pem 公共证书")

    labels = load_labels(asset)
    fingerprint = asset.fingerprint or ""
    not_before = asset.not_before
    not_after = asset.not_after
    expires_at = asset.expires_at
    public_pem = asset.public_cert_pem

    if pem_value is not None:
        parsed = _parse_pem_for_tls(pem_value)
        for field_name, supplied, derived in (
            ("not_before", to_naive_utc(payload.not_before) if "not_before" in fields else None, parsed.not_before),
            ("not_after", to_naive_utc(payload.not_after) if "not_after" in fields else None, parsed.not_after),
            ("expires_at", to_naive_utc(payload.expires_at) if "expires_at" in fields else None, parsed.not_after),
        ):
            if field_name in fields and supplied != derived:
                raise SecretValidationError(f"{field_name} 与 PEM 证书解析结果冲突")
        if (
            "fingerprint" in fields
            and payload.fingerprint is not None
            and payload.fingerprint.strip() != parsed.fingerprint_sha256
        ):
            raise SecretValidationError("fingerprint 与 PEM 证书解析结果冲突")
        not_before = parsed.not_before
        not_after = parsed.not_after
        expires_at = parsed.not_after
        fingerprint = parsed.fingerprint_sha256
        for key in _CERT_LABEL_KEYS:
            labels.pop(key, None)
        if payload.labels is not None:
            labels.update(payload.labels)
        labels.update(parsed.labels())
        public_pem = parsed.public_pem
    else:
        if "fingerprint" in fields:
            fingerprint = (payload.fingerprint or "").strip()
        if "not_before" in fields:
            not_before = to_naive_utc(payload.not_before)
        if "not_after" in fields:
            not_after = to_naive_utc(payload.not_after)
        if "expires_at" in fields:
            expires_at = to_naive_utc(payload.expires_at)
        if payload.labels is not None:
            labels = dict(payload.labels)
        if new_kind != SecretKind.tls_cert.value:
            public_pem = None
        else:
            # Keep the C1 invariant: for tls_cert expires_at always equals not_after.
            # Changing only one of the two mirrors the supplied value to the other; supplying
            # both with different values is rejected.
            has_after = "not_after" in fields
            has_expires = "expires_at" in fields
            if has_after and has_expires:
                if not_after != expires_at:
                    raise SecretValidationError("tls_cert 的 expires_at 必须等于 not_after")
            elif has_after:
                expires_at = not_after
            elif has_expires:
                not_after = expires_at
            elif not_after != expires_at:
                if not_after is None:
                    not_after = expires_at
                elif expires_at is None:
                    expires_at = not_after
                else:
                    raise SecretValidationError("tls_cert 的 expires_at 必须等于 not_after")

    if not_before is not None and not_after is not None and not_after < not_before:
        raise SecretValidationError("not_after 不能早于 not_before")

    new_provider = payload.provider if payload.provider is not None else asset.provider
    new_ref = (payload.provider_ref if payload.provider_ref is not None else asset.provider_ref).strip()
    if not new_ref:
        raise SecretValidationError("provider_ref 不能为空")
    new_version = payload.version if payload.version is not None else asset.version
    if new_provider != asset.provider or new_ref != asset.provider_ref or new_version != asset.version:
        _ensure_unique(db, new_provider, new_ref, new_version, exclude_id=asset.id)

    now = utc_now()
    if payload.name is not None:
        asset.name = payload.name
    asset.kind = new_kind
    if payload.environment is not None:
        asset.environment = payload.environment
    if payload.owner is not None:
        asset.owner = payload.owner
    asset.provider = new_provider
    asset.provider_ref = new_ref
    asset.version = new_version
    asset.fingerprint = fingerprint
    asset.not_before = not_before
    asset.not_after = not_after
    asset.expires_at = expires_at
    if "rotation_days" in fields:
        asset.rotation_days = payload.rotation_days
    if payload.status is not None:
        asset.status = payload.status.value
    elif asset.status == SecretStatus.expired.value and expires_at is not None and expires_at > now:
        asset.status = SecretStatus.active.value
    if "last_rotated_at" in fields:
        asset.last_rotated_at = to_naive_utc(payload.last_rotated_at)
    asset.labels_json = _dump_labels(labels)
    if payload.source_table_ref is not None:
        asset.source_table_ref = payload.source_table_ref
    asset.public_cert_pem = public_pem
    asset.updated_at = now

    if asset.expires_at != previous_expires_at or asset.status in INACTIVE_STATUSES:
        from backend.services.alert_service import resolve_secret_expiry_events

        if asset.status == SecretStatus.revoked.value:
            reason = "秘密已吊销，关闭旧到期事件"
        elif asset.status == SecretStatus.disabled.value:
            reason = "秘密已禁用，关闭旧到期事件"
        elif (
            previous_expires_at is not None
            and asset.expires_at is not None
            and asset.expires_at > previous_expires_at
        ):
            reason = "秘密已延期，关闭旧到期事件"
        else:
            reason = "秘密到期时间已变更，关闭旧到期事件"
        resolve_secret_expiry_events(db, asset.id, reason=reason, now=now)

    add_access_event(
        db,
        asset_id=asset.id,
        actor=actor,
        action="update",
        result="ok",
        digest=metadata_digest(asset, action="update", extra={"fields": sorted(fields - {"pem"})}),
        created_at=now,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SecretConflictError("相同 provider/provider_ref/version 的台账资产已存在") from exc
    db.refresh(asset)
    record_secret_audit(
        db,
        actor=actor,
        action="update_asset",
        target=f"secrets_asset:{asset.id}",
        detail=(
            f"fields={','.join(sorted(fields))}, kind={asset.kind}, version={asset.version}, "
            f"expires_at={iso_z(asset.expires_at)}, status={asset.status}"
        ),
        client_ip=client_ip,
    )
    return asset


# --------------------------------------------------------------------------- read-only verification


def probe_tls_peer(host: str, port: int, timeout: float = TLS_PROBE_TIMEOUT_SECONDS) -> PeerCertProbe:
    """Open a read-only TLS connection with system trust store + hostname verification.

    Self-signed/untrusted chains, hostname mismatches, timeouts and unreachable hosts are
    reported honestly as failed probes; nothing is written to the peer.
    """
    context = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls_sock:
                cert = tls_sock.getpeercert()
                der = tls_sock.getpeercert(binary_form=True) or b""
                not_after: Optional[datetime] = None
                not_after_text = cert.get("notAfter") if isinstance(cert, dict) else None
                if isinstance(not_after_text, str) and not_after_text:
                    not_after = datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after_text), UTC).replace(
                        tzinfo=None
                    )
                return PeerCertProbe(
                    ok=True,
                    reason="TLS OK",
                    not_after=not_after,
                    fingerprint_sha256=hashlib.sha256(der).hexdigest() if der else "",
                )
    except ssl.SSLCertVerificationError:
        return PeerCertProbe(False, f"TLS 证书校验失败（{host}:{port} 为自签、证书链不受信任或主机名不匹配）")
    except TimeoutError:
        return PeerCertProbe(False, f"连接 {host}:{port} 超时（网络不可达或对端无响应）")
    except ssl.SSLError:
        return PeerCertProbe(False, f"TLS 握手失败（{host}:{port}）")
    except OSError:
        return PeerCertProbe(False, f"无法连接 {host}:{port}（网络不可达或对端拒绝）")


def _tls_target(labels: Dict[str, str]) -> Tuple[str, int, str]:
    host = (labels.get("verify_host") or labels.get("host") or "").strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    port_raw = (labels.get("verify_port") or labels.get("port") or "443").strip()
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        return host, 0, "连通检查端口配置无效（labels.verify_port）"
    if not 1 <= port <= 65535:
        return host, 0, "连通检查端口超出范围（1..65535）"
    if host and not _HOST_RE.match(host):
        return host, 0, "连通检查目标配置无效（labels.verify_host）"
    return host, port, ""


def _verify_tls_cert(asset: SecretsAsset, now: datetime) -> Tuple[str, str]:
    labels = load_labels(asset)
    host, port, config_error = _tls_target(labels)
    if config_error and host:
        return "failed", config_error
    has_pem = bool(asset.public_cert_pem)
    if not has_pem and not host:
        return (
            "unconfigured",
            "未导入公共证书 PEM 且未配置连通检查目标（labels.verify_host/verify_port），无法验活",
        )

    expiry = asset.not_after or asset.expires_at
    if has_pem:
        try:
            parsed = parse_public_certificate(asset.public_cert_pem or "")
        except CertificateInputError:
            return "failed", "台账登记的公共证书无法解析（仅支持 PEM 公共证书）"
        expiry = parsed.not_after
    if expiry is not None and expiry <= now:
        return "failed", f"证书已过期：not_after={iso_z(expiry)}"

    if not host:
        days = (expiry - now).total_seconds() / 86400.0 if expiry is not None else None
        detail = f"（剩余 {days:.1f} 天）" if days is not None else ""
        return "ok", f"本地有效期检查通过{detail}；未配置连通检查目标，仅完成本地到期检查"

    probe = probe_tls_peer(host, port)
    if not probe.ok:
        return "failed", probe.reason
    if probe.not_after is not None and probe.not_after <= now:
        return "failed", f"对端证书已过期：not_after={iso_z(probe.not_after)}"
    if probe.fingerprint_sha256 and asset.fingerprint and probe.fingerprint_sha256 != asset.fingerprint:
        return "failed", "对端证书指纹与台账登记不一致（可能已更换证书或存在中间人）"
    effective_expiry = probe.not_after or expiry
    days = (effective_expiry - now).total_seconds() / 86400.0 if effective_expiry is not None else None
    detail = f"，剩余 {days:.1f} 天" if days is not None else ""
    return "ok", f"TLS 连通正常且证书未到期（{host}:{port}{detail}）"


def evaluate_asset_verification(asset: SecretsAsset, now: Optional[datetime] = None) -> Tuple[str, str]:
    """Read-only liveness/expiry check. Returns ``(result, reason)`` with result in ok|failed|unconfigured."""
    current = to_naive_utc(now) or utc_now()
    if asset.kind == SecretKind.tls_cert.value:
        return _verify_tls_cert(asset, current)

    if asset.expires_at is not None and asset.expires_at <= current:
        return "failed", f"台账记录的到期时间已过（expires_at={iso_z(asset.expires_at)}）"
    if asset.kind == SecretKind.api_secret.value and asset.provider == "env":
        return (
            "unconfigured",
            "provider=env 的凭据不提供在线验活（不读取环境变量值），仅按台账到期时间治理",
        )
    if asset.kind == SecretKind.ssh_key.value:
        return "unconfigured", "ssh_key 暂未接入只读验活（不读取私钥材料），仅按台账到期时间治理"
    return "unconfigured", f"kind={asset.kind} 暂未接入只读验活实现，仅按台账到期时间治理"


def verify_asset(
    db: Session,
    asset_id: int,
    *,
    actor: str,
    client_ip: str = "127.0.0.1",
    now: Optional[datetime] = None,
) -> Dict[str, str]:
    asset = get_asset(db, asset_id)
    current = to_naive_utc(now) or utc_now()
    result, reason = evaluate_asset_verification(asset, current)
    asset.last_verified_at = current
    add_access_event(
        db,
        asset_id=asset.id,
        actor=actor,
        action="verify",
        result=result,
        digest=evidence_digest(
            "verify",
            asset.id,
            asset.kind,
            asset.provider,
            asset.provider_ref,
            asset.version,
            asset.fingerprint,
            iso_z(asset.expires_at) or "",
            result,
            reason,
            iso_z(current),
        ),
        created_at=current,
    )
    db.commit()
    db.refresh(asset)
    record_secret_audit(
        db,
        actor=actor,
        action="verify_asset",
        target=f"secrets_asset:{asset.id}",
        detail=f"kind={asset.kind}, result={result}, reason={reason[:400]}",
        status="failed" if result == "failed" else "success",
        client_ip=client_ip,
    )
    return {"result": result, "reason": reason, "checked_at": iso_z(current) or ""}


def count_verified_failures(db: Session) -> int:
    return int(
        db.query(func.count(SecretsAccessEvent.id))
        .filter(SecretsAccessEvent.action == "verify", SecretsAccessEvent.result == "failed")
        .scalar()
        or 0
    )

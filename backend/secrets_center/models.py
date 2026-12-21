"""ORM models for the D-52 secret/certificate ledger (migration v34).

``secrets_assets`` intentionally has no ciphertext/plaintext/private-key column. The only
credential-like payload is the *public* X.509 certificate PEM of a ``tls_cert`` asset, used
for honest local expiry checks; it is never serialized by the API.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base
from backend.core.time_utils import utc_now


class SecretsAsset(Base):
    __tablename__ = "secrets_assets"
    __table_args__ = (
        UniqueConstraint("provider", "provider_ref", "version", name="uq_secrets_assets_provider_ref_version"),
        Index("ix_secrets_assets_provider_ref", "provider", "provider_ref"),
        Index("ix_secrets_assets_kind_environment", "kind", "environment"),
        Index("ix_secrets_assets_status_expires", "status", "expires_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    environment: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    owner: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    provider: Mapped[str] = mapped_column(String(64), nullable=False, default="manual")
    provider_ref: Mapped[str] = mapped_column(String(256), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False, default="1")
    fingerprint: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    not_before: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    not_after: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # Authoritative field for expiry scanning; for tls_cert it always equals not_after.
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    rotation_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", index=True)
    last_rotated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # JSON object of non-secret labels (for tls_cert: cert_cn / cert_san / cert_serial / verify_host / verify_port).
    labels_json: Mapped[str] = mapped_column("labels", Text, nullable=False, default="{}")
    source_table_ref: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    # Public X.509 certificate PEM only (tls_cert). Never contains, or accepts, private key material.
    public_cert_pem: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class SecretsAccessEvent(Base):
    """Append-only access/verification ledger. Only metadata and a digest are stored."""

    __tablename__ = "secrets_access_events"
    __table_args__ = (Index("ix_secrets_access_events_action_result", "action", "result"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("secrets_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor: Mapped[str] = mapped_column(String(128), nullable=False, default="system")
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    result: Mapped[str] = mapped_column(String(32), nullable=False, default="ok")
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)

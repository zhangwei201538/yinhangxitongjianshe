"""Minimal safe synchronization from confirmed CMDB host keys to InfraHost ledgers."""
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.infra_ops import InfraHost


def sync_infra_host_fingerprint(
    db: Session,
    *,
    hostname: str,
    fingerprint: str,
    deleted: bool = False,
) -> Optional[InfraHost]:
    """Mirror one ServerAsset's pinned fingerprint onto an InfraHost with the same hostname.

    The CMDB asset is the authoritative source for the confirmed key. A confirmed
    fingerprint makes the InfraHost ``trusted``; an empty fingerprint or deleted asset
    clears it and forces ``pending``. The caller owns the transaction and commit so
    asset and ledger changes remain atomic.
    """
    name = (hostname or "").strip()
    if not name:
        return None
    host = db.query(InfraHost).filter(InfraHost.hostname == name).first()
    if host is None:
        return None
    cleaned_fp = "" if deleted else (fingerprint or "").strip()[:128]
    new_state = "pending" if not cleaned_fp else "trusted"
    if (host.fingerprint or "") != cleaned_fp or (host.key_state or "") != new_state:
        host.fingerprint = cleaned_fp
        host.key_state = new_state
        host.updated_at = utc_now()
        db.flush()
    return host

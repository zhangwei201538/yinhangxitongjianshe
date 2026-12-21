"""Explicit JWKS RS256 signing key inspection and rotation CLI (A-47).

Usage (manual operator action only; automatic rotation is intentionally disabled):
    python -m backend.aam_portal.scripts.rotate_jwks --list
    python -m backend.aam_portal.scripts.rotate_jwks --rotate --dry-run
    python -m backend.aam_portal.scripts.rotate_jwks --rotate --actor ops-admin
"""
from __future__ import annotations

import argparse
import json
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from backend.aam_portal.models import AamSigningKey
from backend.aam_portal.service import generate_rsa_signing_key, record_aam_audit
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_iso_z


def list_keys(db: Session) -> List[Dict[str, Any]]:
    rows = db.query(AamSigningKey).order_by(AamSigningKey.id.desc()).all()
    return [
        {
            "kid": k.kid,
            "algorithm": k.algorithm,
            "status": k.status,
            "fingerprint_sha256": k.fingerprint_sha256,
            "created_at": utc_iso_z(k.created_at),
            "rotated_at": utc_iso_z(k.rotated_at),
            "expires_at": utc_iso_z(k.expires_at),
        }
        for k in rows
    ]


def rotate_keys(db: Session, *, actor: str = "ops-cli", dry_run: bool = False) -> Dict[str, Any]:
    """Generate a new active RS256 key and retire previous active key(s), keeping both in JWKS."""
    current_active = (
        db.query(AamSigningKey)
        .filter(AamSigningKey.status == "active")
        .order_by(AamSigningKey.id.desc())
        .all()
    )
    retired_kids = [k.kid for k in current_active]
    if dry_run:
        return {
            "rotated": False,
            "dry_run": True,
            "would_retire_kids": retired_kids,
            "new_kid": None,
        }

    new_key = generate_rsa_signing_key(db, mark_active=True)
    record_aam_audit(
        db,
        event_type="KEY_ROTATED",
        actor=actor,
        client_id="aam-portal",
        status="success",
        detail=f"CLI 显式轮换 RS256 签名密钥：新 kid={new_key.kid}，retired={','.join(retired_kids) or 'none'}",
    )
    db.commit()
    return {
        "rotated": True,
        "dry_run": False,
        "retired_kids": retired_kids,
        "new_kid": new_key.kid,
        "fingerprint_sha256": new_key.fingerprint_sha256,
        "expires_at": utc_iso_z(new_key.expires_at),
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AAM JWKS RS256 signing key tool (explicit ops action)")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list", action="store_true", help="List active and retired signing keys")
    action.add_argument("--rotate", action="store_true", help="Rotate active RS256 signing key")
    parser.add_argument("--dry-run", action="store_true", help="Preview rotation without modifying DB")
    parser.add_argument("--actor", default="ops-cli", help="Operator username recorded in AAM audit log")
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        if args.list:
            print(json.dumps({"keys": list_keys(db)}, ensure_ascii=False, indent=2))
            return 0
        result = rotate_keys(db, actor=args.actor, dry_run=bool(args.dry_run))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())

"""Shared helpers for AAM Portal route modules."""
from __future__ import annotations

from fastapi import Request
from sqlalchemy.orm import Session

from backend.aam_portal.models import AamPolicyConfig
from backend.aam_portal.service import ensure_aam_essentials
from backend.core.config import settings


def issuer_base(request: Request) -> str:
    configured = (settings.AAM_ISSUER or "").strip().rstrip("/")
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


def ensure_seeded(db: Session) -> None:
    if db.query(AamPolicyConfig).first() is None:
        ensure_aam_essentials(db)

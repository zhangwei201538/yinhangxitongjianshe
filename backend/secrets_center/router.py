"""REST API for D-52 (prefix ``/api/v1/secrets`` when mounted with ``settings.API_PREFIX``).

Contract C1 routes:
  GET    /secrets/assets                      admin|sec_admin|auditor|sys_admin
  POST   /secrets/assets                      admin|sys_admin
  POST   /secrets/assets/backfill             admin|sys_admin  (explicit one-shot ledger backfill)
  GET    /secrets/assets/{id}                 admin|sec_admin|auditor|sys_admin (records a read event)
  PUT    /secrets/assets/{id}                 admin|sys_admin
  GET    /secrets/expiring?within_days=30     admin|sec_admin|auditor|sys_admin (ascending by expiry)
  POST   /secrets/assets/{id}/verify          admin|sec_admin|sys_admin (read-only liveness check)

viewer/operator are denied (403) everywhere. Responses never contain PEM, ciphertext, plaintext
or private key material; all request bodies reject unknown fields (extra=forbid -> 422).
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_role
from backend.models.models import User
from backend.secrets_center import service
from backend.secrets_center.backfill import backfill_secret_ledger
from backend.secrets_center.models import SecretsAsset
from backend.secrets_center.schemas import (
    SecretAssetCreate,
    SecretAssetListOut,
    SecretAssetOut,
    SecretAssetUpdate,
    SecretBackfillOut,
    SecretKind,
    SecretStatus,
    SecretVerifyOut,
)
from backend.secrets_center.service import (
    SecretConflictError,
    SecretError,
    SecretNotFoundError,
    SecretValidationError,
)
from backend.services import audit_service

router = APIRouter(prefix="/secrets", tags=["凭据与证书治理 (Secrets Governance)"])

require_secret_reader = require_role("auditor")
require_secret_admin = require_role("admin")
_SECRET_VERIFIER_ROLES = frozenset({"admin", "sys_admin", "sec_admin"})


def require_secret_verifier(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> User:
    """POST /assets/{id}/verify is limited to admin / sec_admin (and sys_admin alias)."""
    if user.role not in _SECRET_VERIFIER_ROLES:
        try:
            audit_service.record_audit(
                db,
                username=user.username,
                module="AUTH",
                action="PERMISSION_DENIED",
                target=f"{request.method} {request.url.path}",
                detail=f"角色 {user.role} 无权执行凭据只读验活（需要 admin 或 sec_admin）",
                client_ip=_client_ip(request),
                status="failed",
            )
        except Exception:  # noqa: BLE001 - authorization must fail closed even if audit fails
            db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：凭据/证书只读验活仅允许 admin 或 sec_admin",
        )
    return user


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _to_http(exc: SecretError) -> HTTPException:
    if isinstance(exc, SecretNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, SecretConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, SecretValidationError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _item(asset: SecretsAsset) -> dict:
    return service.serialize_asset(asset)


# --------------------------------------------------------------------------- collection


@router.get("/assets", response_model=SecretAssetListOut)
def list_secret_assets(
    kind: Optional[SecretKind] = Query(None),
    environment: Optional[str] = Query(None, max_length=64),
    status_filter: Optional[SecretStatus] = Query(None, alias="status"),
    expiring_within_days: Optional[int] = Query(None, ge=0, le=3650),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_secret_reader),
) -> dict:
    rows, total = service.list_assets(
        db,
        kind=kind.value if kind is not None else None,
        environment=environment,
        status=status_filter.value if status_filter is not None else None,
        expiring_within_days=expiring_within_days,
        page=page,
        page_size=page_size,
    )
    return {"items": [_item(row) for row in rows], "total": total}


@router.post("/assets", response_model=SecretAssetOut, status_code=status.HTTP_201_CREATED)
def create_secret_asset(
    payload: SecretAssetCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_secret_admin),
) -> dict:
    try:
        asset = service.create_asset(db, payload, actor=current_user.username, client_ip=_client_ip(request))
    except SecretError as exc:
        raise _to_http(exc) from exc
    return _item(asset)


@router.post("/assets/backfill", response_model=SecretBackfillOut)
def backfill_secrets(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_secret_admin),
) -> dict:
    """Explicit admin entry point for the idempotent backfill (also available as a CLI)."""
    try:
        return backfill_secret_ledger(db, actor=current_user.username, client_ip=_client_ip(request))
    except SecretError as exc:
        raise _to_http(exc) from exc


@router.get("/assets/{asset_id}", response_model=SecretAssetOut)
def get_secret_asset(
    asset_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_secret_reader),
) -> dict:
    try:
        asset = service.get_asset(db, asset_id)
    except SecretError as exc:
        raise _to_http(exc) from exc
    service.record_read_event(db, asset, actor=current_user.username)
    return _item(asset)


@router.put("/assets/{asset_id}", response_model=SecretAssetOut)
def update_secret_asset(
    asset_id: int,
    payload: SecretAssetUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_secret_admin),
) -> dict:
    try:
        asset = service.update_asset(db, asset_id, payload, actor=current_user.username, client_ip=_client_ip(request))
    except SecretError as exc:
        raise _to_http(exc) from exc
    return _item(asset)


@router.post("/assets/{asset_id}/verify", response_model=SecretVerifyOut)
def verify_secret_asset(
    asset_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_secret_verifier),
) -> dict:
    try:
        return service.verify_asset(db, asset_id, actor=current_user.username, client_ip=_client_ip(request))
    except SecretError as exc:
        raise _to_http(exc) from exc


@router.get("/expiring", response_model=SecretAssetListOut)
def list_expiring_secret_assets(
    within_days: int = Query(30, ge=0, le=3650),
    kind: Optional[SecretKind] = Query(None),
    environment: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_secret_reader),
) -> dict:
    """Assets expiring within ``within_days`` (overdue included), ascending by expires_at."""
    rows, total = service.list_assets(
        db,
        kind=kind.value if kind is not None else None,
        environment=environment,
        expiring_within_days=within_days,
        page=1,
        page_size=1000,
        order_by_expiry=True,
    )
    return {"items": [_item(row) for row in rows], "total": total}

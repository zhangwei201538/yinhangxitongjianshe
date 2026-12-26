"""Master-data registry REST API mounted at ``/master-data``.

Routes:
  GET/POST   /organizations            GET/PATCH /organizations/{organization_id}
  GET/POST   /vendors                  GET/PATCH /vendors/{vendor_id}
  GET/POST   /service-catalog          GET/PATCH /service-catalog/{service_id}

Every authenticated role may read. Writes require operator or above; viewer and
audit-only roles are rejected with 403. Lifecycle changes use PATCH ``status``;
there is deliberately no physical DELETE route.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id, normalize_correlation_id
from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.master_data import service as master_service
from backend.master_data.schemas import (
    MasterStatus,
    OrganizationCreate,
    OrganizationListOut,
    OrganizationOut,
    OrganizationUpdate,
    RiskLevel,
    ServiceCatalogCreate,
    ServiceCatalogListOut,
    ServiceCatalogOut,
    ServiceCatalogUpdate,
    ServiceCriticality,
    VendorCreate,
    VendorListOut,
    VendorOut,
    VendorUpdate,
)
from backend.master_data.service import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    MasterConflictError,
    MasterDataError,
    MasterHierarchyError,
    MasterNotFoundError,
    MasterValidationError,
)
from backend.models.models import User

router = APIRouter(prefix="/master-data", tags=["主数据登记表 (Master Data Registry)"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _request_correlation_id(request: Request) -> str:
    """Use middleware/context correlation, or preserve/generate one for direct mounts."""

    current = get_correlation_id()
    if current:
        return current
    return normalize_correlation_id(request.headers.get("x-correlation-id"))


def _to_http(exc: MasterDataError) -> HTTPException:
    if isinstance(exc, MasterNotFoundError):
        status_code = status.HTTP_404_NOT_FOUND
    elif isinstance(exc, (MasterHierarchyError, MasterConflictError)):
        status_code = status.HTTP_409_CONFLICT
    elif isinstance(exc, MasterValidationError):
        status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    else:
        status_code = status.HTTP_400_BAD_REQUEST
    return HTTPException(status_code=status_code, detail=str(exc))


# --------------------------------------------------------------------------- organizations


@router.get("/organizations", response_model=OrganizationListOut)
def list_organizations(
    status_filter: Optional[MasterStatus] = Query(None, alias="status"),
    parent_id: Optional[int] = Query(None, ge=1),
    q: Optional[str] = Query(None, max_length=128),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        rows, total = master_service.list_organizations(
            db,
            status=status_filter.value if status_filter is not None else None,
            parent_id=parent_id,
            q=q,
            page=page,
            page_size=page_size,
        )
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return {
        "items": [master_service.serialize_organization(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/organizations", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
def create_organization(
    payload: OrganizationCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
) -> dict[str, Any]:
    try:
        row = master_service.create_organization(
            db,
            payload,
            actor=current_user.username,
            client_ip=_client_ip(request),
            correlation_id=_request_correlation_id(request),
        )
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return master_service.serialize_organization(row)


@router.get("/organizations/{organization_id}", response_model=OrganizationOut)
def get_organization(
    organization_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        row = master_service.get_organization(db, organization_id)
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return master_service.serialize_organization(row)


@router.patch("/organizations/{organization_id}", response_model=OrganizationOut)
def patch_organization(
    payload: OrganizationUpdate,
    request: Request,
    organization_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
) -> dict[str, Any]:
    try:
        row = master_service.update_organization(
            db,
            organization_id,
            payload,
            actor=current_user.username,
            client_ip=_client_ip(request),
            correlation_id=_request_correlation_id(request),
        )
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return master_service.serialize_organization(row)


# --------------------------------------------------------------------------- vendors


@router.get("/vendors", response_model=VendorListOut)
def list_vendors(
    status_filter: Optional[MasterStatus] = Query(None, alias="status"),
    risk_level: Optional[RiskLevel] = Query(None),
    q: Optional[str] = Query(None, max_length=128),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        rows, total = master_service.list_vendors(
            db,
            status=status_filter.value if status_filter is not None else None,
            risk_level=risk_level.value if risk_level is not None else None,
            q=q,
            page=page,
            page_size=page_size,
        )
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return {
        "items": [master_service.serialize_vendor(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/vendors", response_model=VendorOut, status_code=status.HTTP_201_CREATED)
def create_vendor(
    payload: VendorCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
) -> dict[str, Any]:
    try:
        row = master_service.create_vendor(
            db,
            payload,
            actor=current_user.username,
            client_ip=_client_ip(request),
            correlation_id=_request_correlation_id(request),
        )
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return master_service.serialize_vendor(row)


@router.get("/vendors/{vendor_id}", response_model=VendorOut)
def get_vendor(
    vendor_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        row = master_service.get_vendor(db, vendor_id)
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return master_service.serialize_vendor(row)


@router.patch("/vendors/{vendor_id}", response_model=VendorOut)
def patch_vendor(
    payload: VendorUpdate,
    request: Request,
    vendor_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
) -> dict[str, Any]:
    try:
        row = master_service.update_vendor(
            db,
            vendor_id,
            payload,
            actor=current_user.username,
            client_ip=_client_ip(request),
            correlation_id=_request_correlation_id(request),
        )
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return master_service.serialize_vendor(row)


# --------------------------------------------------------------------------- service catalog


@router.get("/service-catalog", response_model=ServiceCatalogListOut)
def list_service_catalog(
    status_filter: Optional[MasterStatus] = Query(None, alias="status"),
    criticality: Optional[ServiceCriticality] = Query(None),
    owning_org_id: Optional[int] = Query(None, ge=1),
    vendor_id: Optional[int] = Query(None, ge=1),
    owner_username: Optional[str] = Query(None, max_length=128),
    q: Optional[str] = Query(None, max_length=128),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        rows, total = master_service.list_service_catalog(
            db,
            status=status_filter.value if status_filter is not None else None,
            criticality=criticality.value if criticality is not None else None,
            owning_org_id=owning_org_id,
            vendor_id=vendor_id,
            owner_username=owner_username,
            q=q,
            page=page,
            page_size=page_size,
        )
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return {
        "items": [master_service.serialize_service_catalog(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/service-catalog", response_model=ServiceCatalogOut, status_code=status.HTTP_201_CREATED)
def create_service_catalog(
    payload: ServiceCatalogCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
) -> dict[str, Any]:
    try:
        row = master_service.create_service_catalog(
            db,
            payload,
            actor=current_user.username,
            client_ip=_client_ip(request),
            correlation_id=_request_correlation_id(request),
        )
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return master_service.serialize_service_catalog(row)


@router.get("/service-catalog/{service_id}", response_model=ServiceCatalogOut)
def get_service_catalog(
    service_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        row = master_service.get_service_catalog(db, service_id)
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return master_service.serialize_service_catalog(row)


@router.patch("/service-catalog/{service_id}", response_model=ServiceCatalogOut)
def patch_service_catalog(
    payload: ServiceCatalogUpdate,
    request: Request,
    service_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
) -> dict[str, Any]:
    try:
        row = master_service.update_service_catalog(
            db,
            service_id,
            payload,
            actor=current_user.username,
            client_ip=_client_ip(request),
            correlation_id=_request_correlation_id(request),
        )
    except MasterDataError as exc:
        raise _to_http(exc) from exc
    return master_service.serialize_service_catalog(row)


__all__ = ["router"]

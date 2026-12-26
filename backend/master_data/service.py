"""Master-data registry service: strict ID resolution, lifecycle and audited writes.

No helper in this module resolves an organization, vendor or service by display name
or business code. References are always positive integer IDs matching the immutable
primary key. List ``q`` filters are for discovery only and are never used to resolve
or authorize a reference.
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Any, NoReturn, Optional

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id, normalize_correlation_id
from backend.core.time_utils import utc_iso_z, utc_now
from backend.master_data.models import MasterOrganization, MasterServiceCatalog, MasterVendor
from backend.master_data.schemas import (
    MasterStatus,
    OrganizationCreate,
    OrganizationUpdate,
    RiskLevel,
    ServiceCatalogCreate,
    ServiceCatalogUpdate,
    ServiceCriticality,
    VendorCreate,
    VendorUpdate,
)
from backend.services import audit_service

AUDIT_MODULE = "MASTER_DATA"
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
MAX_SEARCH_LENGTH = 128
STATUS_VALUES = frozenset(item.value for item in MasterStatus)
RISK_LEVEL_VALUES = frozenset(item.value for item in RiskLevel)
CRITICALITY_VALUES = frozenset(item.value for item in ServiceCriticality)

ACTION_ORGANIZATION_CREATE = "MASTER_ORGANIZATION_CREATE"
ACTION_ORGANIZATION_UPDATE = "MASTER_ORGANIZATION_UPDATE"
ACTION_VENDOR_CREATE = "MASTER_VENDOR_CREATE"
ACTION_VENDOR_UPDATE = "MASTER_VENDOR_UPDATE"
ACTION_SERVICE_CREATE = "MASTER_SERVICE_CREATE"
ACTION_SERVICE_UPDATE = "MASTER_SERVICE_UPDATE"


class MasterDataError(Exception):
    """Base error for master-data service operations."""


class MasterValidationError(MasterDataError):
    """Invalid caller input or semantic value (HTTP 422)."""


class MasterReferenceError(MasterValidationError):
    """A referenced master record does not exist or is inactive (HTTP 422)."""


class MasterInactiveReferenceError(MasterReferenceError):
    """A reference explicitly required to be active points at an inactive record."""


class MasterNotFoundError(MasterDataError):
    """Requested master record does not exist by ID (HTTP 404)."""


class MasterConflictError(MasterDataError):
    """Unique-code or lifecycle conflict (HTTP 409)."""


class MasterHierarchyError(MasterConflictError):
    """Organization parent assignment would create a self-reference or cycle (HTTP 409)."""


# --------------------------------------------------------------------------- validation helpers


def _require_positive_id(value: object, label: str) -> int:
    """Accept only real positive integers; names, codes, bools and strings never resolve."""

    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise MasterValidationError(f"{label} 必须是正整数 ID，不接受名称或编码")
    return value


def _normalize_actor(actor: object) -> str:
    if not isinstance(actor, str) or not actor.strip():
        raise MasterValidationError("审计操作者不能为空")
    normalized = actor.strip()
    if len(normalized) > 64:
        raise MasterValidationError("审计操作者长度不能超过 64")
    return normalized


def _normalize_filter(value: object, allowed: frozenset[str], label: str) -> Optional[str]:
    if value is None:
        return None
    raw = value.value if isinstance(value, StrEnum) else value
    if not isinstance(raw, str) or raw not in allowed:
        raise MasterValidationError(f"{label} 枚举值无效")
    return raw


def _normalize_paging(page: object, page_size: object) -> tuple[int, int]:
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise MasterValidationError("page 必须是大于等于 1 的整数")
    if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= MAX_PAGE_SIZE:
        raise MasterValidationError(f"page_size 必须是 1..{MAX_PAGE_SIZE} 的整数")
    return page, page_size


def _normalize_search(q: object) -> Optional[str]:
    if q is None:
        return None
    if not isinstance(q, str):
        raise MasterValidationError("q 必须是字符串")
    normalized = q.strip()
    if len(normalized) > MAX_SEARCH_LENGTH:
        raise MasterValidationError(f"q 长度不能超过 {MAX_SEARCH_LENGTH}")
    return normalized or None


def _normalize_owner_filter(owner_username: object) -> Optional[str]:
    if owner_username is None:
        return None
    if not isinstance(owner_username, str):
        raise MasterValidationError("owner_username 必须是字符串")
    normalized = owner_username.strip()
    if len(normalized) > 128:
        raise MasterValidationError("owner_username 长度不能超过 128")
    return normalized or None


# --------------------------------------------------------------------------- ID resolution helpers


def get_organization(db: Session, organization_id: int) -> MasterOrganization:
    """Fetch an organization strictly by primary key (HTTP 404 if absent)."""

    oid = _require_positive_id(organization_id, "organization_id")
    row = db.get(MasterOrganization, oid)
    if row is None:
        raise MasterNotFoundError(f"组织主数据不存在: id={oid}")
    return row


def resolve_organization_by_id(
    db: Session, organization_id: int, *, require_active: bool = False
) -> MasterOrganization:
    """Resolve an organization by integer ID only; never falls back to name or code."""

    row = get_organization(db, organization_id)
    if require_active and row.status != MasterStatus.active.value:
        raise MasterInactiveReferenceError(f"组织主数据未启用: id={row.id}, status={row.status}")
    return row


def get_vendor(db: Session, vendor_id: int) -> MasterVendor:
    """Fetch a vendor strictly by primary key (HTTP 404 if absent)."""

    vid = _require_positive_id(vendor_id, "vendor_id")
    row = db.get(MasterVendor, vid)
    if row is None:
        raise MasterNotFoundError(f"供应商主数据不存在: id={vid}")
    return row


def resolve_vendor_by_id(db: Session, vendor_id: int, *, require_active: bool = False) -> MasterVendor:
    """Resolve a vendor by integer ID only; never falls back to name or code."""

    row = get_vendor(db, vendor_id)
    if require_active and row.status != MasterStatus.active.value:
        raise MasterInactiveReferenceError(f"供应商主数据未启用: id={row.id}, status={row.status}")
    return row


def get_service_catalog(db: Session, service_id: int) -> MasterServiceCatalog:
    """Fetch a service-catalog entry strictly by primary key (HTTP 404 if absent)."""

    sid = _require_positive_id(service_id, "service_id")
    row = db.get(MasterServiceCatalog, sid)
    if row is None:
        raise MasterNotFoundError(f"服务目录主数据不存在: id={sid}")
    return row


def resolve_service_by_id(db: Session, service_id: int, *, require_active: bool = False) -> MasterServiceCatalog:
    """Resolve a service-catalog entry by integer ID only; never by name or code."""

    row = get_service_catalog(db, service_id)
    if require_active and row.status != MasterStatus.active.value:
        raise MasterInactiveReferenceError(f"服务目录主数据未启用: id={row.id}, status={row.status}")
    return row


def resolve_organization(db: Session, organization_id: int, *, require_active: bool = False) -> MasterOrganization:
    """Readable alias for :func:`resolve_organization_by_id`."""

    return resolve_organization_by_id(db, organization_id, require_active=require_active)


def resolve_vendor(db: Session, vendor_id: int, *, require_active: bool = False) -> MasterVendor:
    """Readable alias for :func:`resolve_vendor_by_id`."""

    return resolve_vendor_by_id(db, vendor_id, require_active=require_active)


def resolve_service(db: Session, service_id: int, *, require_active: bool = False) -> MasterServiceCatalog:
    """Readable alias for :func:`resolve_service_by_id`."""

    return resolve_service_by_id(db, service_id, require_active=require_active)


def validate_service_references(
    db: Session,
    *,
    owning_org_id: int,
    vendor_id: int,
    require_active: bool = False,
) -> tuple[MasterOrganization, MasterVendor]:
    """Resolve and validate both mandatory service-catalog references by stable ID."""

    oid = _require_positive_id(owning_org_id, "owning_org_id")
    vid = _require_positive_id(vendor_id, "vendor_id")
    try:
        organization = resolve_organization_by_id(db, oid, require_active=require_active)
    except MasterNotFoundError as exc:
        raise MasterReferenceError(f"owning_org_id 引用的组织主数据不存在: id={oid}") from exc
    try:
        vendor = resolve_vendor_by_id(db, vid, require_active=require_active)
    except MasterNotFoundError as exc:
        raise MasterReferenceError(f"vendor_id 引用的供应商主数据不存在: id={vid}") from exc
    return organization, vendor


def validate_organization_parent(
    db: Session,
    *,
    organization_id: Optional[int],
    parent_id: Optional[int],
) -> Optional[MasterOrganization]:
    """Validate a parent FK and reject self-parenting or any ancestor cycle.

    ``organization_id`` is ``None`` for creation. For an update it identifies the row
    being moved, so walking upward from ``parent_id`` detects both two-node loops and
    longer cycles. A parent of ``None`` clears the hierarchy link.
    """

    if parent_id is None:
        return None
    oid = _require_positive_id(organization_id, "organization_id") if organization_id is not None else None
    pid = _require_positive_id(parent_id, "parent_id")
    if oid is not None and pid == oid:
        raise MasterHierarchyError(f"组织不能将自身设为上级: id={oid}")
    try:
        parent = resolve_organization_by_id(db, pid)
    except MasterNotFoundError as exc:
        raise MasterReferenceError(f"parent_id 引用的上级组织不存在: id={pid}") from exc

    visited: set[int] = set()
    current: Optional[MasterOrganization] = parent
    while current is not None:
        if oid is not None and current.id == oid:
            raise MasterHierarchyError(f"组织上级关系会形成循环: organization_id={oid}, parent_id={pid}")
        if current.id in visited:
            raise MasterHierarchyError(f"组织上级关系已存在循环: ancestor_id={current.id}")
        visited.add(current.id)
        if current.parent_id is None:
            break
        ancestor = db.get(MasterOrganization, current.parent_id)
        if ancestor is None:
            raise MasterReferenceError(f"组织上级链引用不存在: ancestor_id={current.parent_id}")
        current = ancestor
    return parent


# --------------------------------------------------------------------------- serializers


def _iso(value: Optional[Any]) -> str:
    return utc_iso_z(value) or ""


def serialize_organization(row: MasterOrganization) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "parent_id": row.parent_id,
        "status": row.status,
        "owner": row.owner or "",
        "description": row.description or "",
        "created_by": row.created_by or "",
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def serialize_vendor(row: MasterVendor) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "status": row.status,
        "risk_level": row.risk_level,
        "contact_ref": row.contact_ref or "",
        "description": row.description or "",
        "created_by": row.created_by or "",
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def serialize_service_catalog(row: MasterServiceCatalog) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "description": row.description or "",
        "criticality": row.criticality,
        "status": row.status,
        "owning_org_id": row.owning_org_id,
        "vendor_id": row.vendor_id,
        "owner_username": row.owner_username or "",
        "created_by": row.created_by or "",
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


# Backwards-friendly short aliases.
serialize_service = serialize_service_catalog


# --------------------------------------------------------------------------- persistence helpers


def _ensure_code_available(
    db: Session,
    model: type[MasterOrganization] | type[MasterVendor] | type[MasterServiceCatalog],
    code: str,
    *,
    exclude_id: Optional[int] = None,
) -> None:
    query = db.query(model.id).filter(model.code == code)
    if exclude_id is not None:
        query = query.filter(model.id != exclude_id)
    if query.first() is not None:
        raise MasterConflictError(f"主数据编码已存在: {code}")


def _raise_integrity_error(db: Session, exc: IntegrityError, *, conflict_message: str) -> NoReturn:
    db.rollback()
    raw = str(exc.orig).lower()
    if "unique" in raw or "duplicate key" in raw:
        raise MasterConflictError(conflict_message) from exc
    if "foreign key" in raw:
        raise MasterReferenceError("引用的主数据不存在或已被移除") from exc
    raise MasterConflictError("写入主数据违反数据完整性约束") from exc


def _flush_or_conflict(db: Session, *, conflict_message: str) -> None:
    try:
        db.flush()
    except IntegrityError as exc:
        _raise_integrity_error(db, exc, conflict_message=conflict_message)


def _commit_write(
    db: Session,
    *,
    row: MasterOrganization | MasterVendor | MasterServiceCatalog,
    actor: str,
    action: str,
    entity: str,
    target: str,
    detail: dict[str, Any],
    client_ip: str,
    correlation_id: Optional[str],
    conflict_message: str,
) -> None:
    """Commit the entity mutation and its audit row in one transaction."""

    effective_correlation_id = normalize_correlation_id(
        correlation_id if correlation_id is not None else get_correlation_id()
    )
    detail_payload = {"entity": entity, **detail}
    detail_text = json.dumps(detail_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    try:
        audit_service.record_audit(
            db,
            username=actor,
            module=AUDIT_MODULE,
            action=action,
            target=target,
            detail=detail_text,
            client_ip=str(client_ip or "127.0.0.1")[:64],
            status="success",
            correlation_id=effective_correlation_id,
            commit=False,
        )
        db.commit()
    except IntegrityError as exc:
        _raise_integrity_error(db, exc, conflict_message=conflict_message)
    except Exception:
        db.rollback()
        raise
    db.refresh(row)


# --------------------------------------------------------------------------- list queries


def list_organizations(
    db: Session,
    *,
    status: Optional[str] = None,
    parent_id: Optional[int] = None,
    q: Optional[str] = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> tuple[list[MasterOrganization], int]:
    status_value = _normalize_filter(status, STATUS_VALUES, "status")
    parent_value = _require_positive_id(parent_id, "parent_id") if parent_id is not None else None
    search = _normalize_search(q)
    page, page_size = _normalize_paging(page, page_size)
    query = db.query(MasterOrganization)
    if status_value is not None:
        query = query.filter(MasterOrganization.status == status_value)
    if parent_value is not None:
        query = query.filter(MasterOrganization.parent_id == parent_value)
    if search is not None:
        pattern = f"%{search}%"
        query = query.filter(or_(MasterOrganization.code.ilike(pattern), MasterOrganization.name.ilike(pattern)))
    total = int(query.order_by(None).count())
    rows = query.order_by(MasterOrganization.id.asc()).offset((page - 1) * page_size).limit(page_size).all()
    return list(rows), total


def list_vendors(
    db: Session,
    *,
    status: Optional[str] = None,
    risk_level: Optional[str] = None,
    q: Optional[str] = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> tuple[list[MasterVendor], int]:
    status_value = _normalize_filter(status, STATUS_VALUES, "status")
    risk_value = _normalize_filter(risk_level, RISK_LEVEL_VALUES, "risk_level")
    search = _normalize_search(q)
    page, page_size = _normalize_paging(page, page_size)
    query = db.query(MasterVendor)
    if status_value is not None:
        query = query.filter(MasterVendor.status == status_value)
    if risk_value is not None:
        query = query.filter(MasterVendor.risk_level == risk_value)
    if search is not None:
        pattern = f"%{search}%"
        query = query.filter(or_(MasterVendor.code.ilike(pattern), MasterVendor.name.ilike(pattern)))
    total = int(query.order_by(None).count())
    rows = query.order_by(MasterVendor.id.asc()).offset((page - 1) * page_size).limit(page_size).all()
    return list(rows), total


def list_service_catalog(
    db: Session,
    *,
    status: Optional[str] = None,
    criticality: Optional[str] = None,
    owning_org_id: Optional[int] = None,
    vendor_id: Optional[int] = None,
    owner_username: Optional[str] = None,
    q: Optional[str] = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> tuple[list[MasterServiceCatalog], int]:
    status_value = _normalize_filter(status, STATUS_VALUES, "status")
    criticality_value = _normalize_filter(criticality, CRITICALITY_VALUES, "criticality")
    org_value = _require_positive_id(owning_org_id, "owning_org_id") if owning_org_id is not None else None
    vendor_value = _require_positive_id(vendor_id, "vendor_id") if vendor_id is not None else None
    owner_value = _normalize_owner_filter(owner_username)
    search = _normalize_search(q)
    page, page_size = _normalize_paging(page, page_size)
    query = db.query(MasterServiceCatalog)
    if status_value is not None:
        query = query.filter(MasterServiceCatalog.status == status_value)
    if criticality_value is not None:
        query = query.filter(MasterServiceCatalog.criticality == criticality_value)
    if org_value is not None:
        query = query.filter(MasterServiceCatalog.owning_org_id == org_value)
    if vendor_value is not None:
        query = query.filter(MasterServiceCatalog.vendor_id == vendor_value)
    if owner_value is not None:
        query = query.filter(MasterServiceCatalog.owner_username == owner_value)
    if search is not None:
        pattern = f"%{search}%"
        query = query.filter(
            or_(
                MasterServiceCatalog.code.ilike(pattern),
                MasterServiceCatalog.name.ilike(pattern),
            )
        )
    total = int(query.order_by(None).count())
    rows = query.order_by(MasterServiceCatalog.id.asc()).offset((page - 1) * page_size).limit(page_size).all()
    return list(rows), total


# --------------------------------------------------------------------------- organization writes


def create_organization(
    db: Session,
    payload: OrganizationCreate,
    *,
    actor: str,
    client_ip: str = "127.0.0.1",
    correlation_id: Optional[str] = None,
) -> MasterOrganization:
    actor_value = _normalize_actor(actor)
    parent = validate_organization_parent(db, organization_id=None, parent_id=payload.parent_id)
    _ensure_code_available(db, MasterOrganization, payload.code)
    now = utc_now()
    row = MasterOrganization(
        code=payload.code,
        name=payload.name,
        parent_id=parent.id if parent is not None else None,
        status=payload.status.value,
        owner=payload.owner,
        description=payload.description,
        created_by=actor_value,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    conflict_message = f"组织主数据编码已存在: {payload.code}"
    _flush_or_conflict(db, conflict_message=conflict_message)
    _commit_write(
        db,
        row=row,
        actor=actor_value,
        action=ACTION_ORGANIZATION_CREATE,
        entity="master_organization",
        target=f"master_organization:{row.id}",
        detail={
            "event": "create",
            "id": row.id,
            "code": row.code,
            "name": row.name,
            "parent_id": row.parent_id,
            "status": row.status,
        },
        client_ip=client_ip,
        correlation_id=correlation_id,
        conflict_message=conflict_message,
    )
    return row


def update_organization(
    db: Session,
    organization_id: int,
    payload: OrganizationUpdate,
    *,
    actor: str,
    client_ip: str = "127.0.0.1",
    correlation_id: Optional[str] = None,
) -> MasterOrganization:
    actor_value = _normalize_actor(actor)
    row = get_organization(db, organization_id)
    fields = payload.model_fields_set

    if "parent_id" in fields:
        validate_organization_parent(db, organization_id=row.id, parent_id=payload.parent_id)
    if "code" in fields and payload.code is not None:
        _ensure_code_available(db, MasterOrganization, payload.code, exclude_id=row.id)

    changes: dict[str, dict[str, Any]] = {}
    if "code" in fields and payload.code is not None and payload.code != row.code:
        changes["code"] = {"from": row.code, "to": payload.code}
        row.code = payload.code
    if "name" in fields and payload.name is not None and payload.name != row.name:
        changes["name"] = {"from": row.name, "to": payload.name}
        row.name = payload.name
    if "parent_id" in fields and payload.parent_id != row.parent_id:
        changes["parent_id"] = {"from": row.parent_id, "to": payload.parent_id}
        row.parent_id = payload.parent_id
    if "status" in fields and payload.status is not None and payload.status.value != row.status:
        changes["status"] = {"from": row.status, "to": payload.status.value}
        row.status = payload.status.value
    if "owner" in fields and payload.owner is not None and payload.owner != row.owner:
        changes["owner"] = {"from": row.owner, "to": payload.owner}
        row.owner = payload.owner
    if "description" in fields and payload.description is not None and payload.description != row.description:
        changes["description"] = {"from": row.description, "to": payload.description}
        row.description = payload.description
    row.updated_at = utc_now()
    conflict_message = "组织主数据编码冲突"
    _flush_or_conflict(db, conflict_message=conflict_message)
    _commit_write(
        db,
        row=row,
        actor=actor_value,
        action=ACTION_ORGANIZATION_UPDATE,
        entity="master_organization",
        target=f"master_organization:{row.id}",
        detail={
            "event": "update",
            "id": row.id,
            "code": row.code,
            "changed_fields": sorted(changes),
            "changes": changes,
        },
        client_ip=client_ip,
        correlation_id=correlation_id,
        conflict_message=conflict_message,
    )
    return row


# --------------------------------------------------------------------------- vendor writes


def create_vendor(
    db: Session,
    payload: VendorCreate,
    *,
    actor: str,
    client_ip: str = "127.0.0.1",
    correlation_id: Optional[str] = None,
) -> MasterVendor:
    actor_value = _normalize_actor(actor)
    _ensure_code_available(db, MasterVendor, payload.code)
    now = utc_now()
    row = MasterVendor(
        code=payload.code,
        name=payload.name,
        status=payload.status.value,
        risk_level=payload.risk_level.value,
        contact_ref=payload.contact_ref,
        description=payload.description,
        created_by=actor_value,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    conflict_message = f"供应商主数据编码已存在: {payload.code}"
    _flush_or_conflict(db, conflict_message=conflict_message)
    _commit_write(
        db,
        row=row,
        actor=actor_value,
        action=ACTION_VENDOR_CREATE,
        entity="master_vendor",
        target=f"master_vendor:{row.id}",
        detail={
            "event": "create",
            "id": row.id,
            "code": row.code,
            "name": row.name,
            "status": row.status,
            "risk_level": row.risk_level,
        },
        client_ip=client_ip,
        correlation_id=correlation_id,
        conflict_message=conflict_message,
    )
    return row


def update_vendor(
    db: Session,
    vendor_id: int,
    payload: VendorUpdate,
    *,
    actor: str,
    client_ip: str = "127.0.0.1",
    correlation_id: Optional[str] = None,
) -> MasterVendor:
    actor_value = _normalize_actor(actor)
    row = get_vendor(db, vendor_id)
    fields = payload.model_fields_set
    if "code" in fields and payload.code is not None:
        _ensure_code_available(db, MasterVendor, payload.code, exclude_id=row.id)

    changes: dict[str, dict[str, Any]] = {}
    if "code" in fields and payload.code is not None and payload.code != row.code:
        changes["code"] = {"from": row.code, "to": payload.code}
        row.code = payload.code
    if "name" in fields and payload.name is not None and payload.name != row.name:
        changes["name"] = {"from": row.name, "to": payload.name}
        row.name = payload.name
    if "status" in fields and payload.status is not None and payload.status.value != row.status:
        changes["status"] = {"from": row.status, "to": payload.status.value}
        row.status = payload.status.value
    if "risk_level" in fields and payload.risk_level is not None and payload.risk_level.value != row.risk_level:
        changes["risk_level"] = {"from": row.risk_level, "to": payload.risk_level.value}
        row.risk_level = payload.risk_level.value
    if "contact_ref" in fields and payload.contact_ref is not None and payload.contact_ref != row.contact_ref:
        changes["contact_ref"] = {"from": row.contact_ref, "to": payload.contact_ref}
        row.contact_ref = payload.contact_ref
    if "description" in fields and payload.description is not None and payload.description != row.description:
        changes["description"] = {"from": row.description, "to": payload.description}
        row.description = payload.description
    row.updated_at = utc_now()
    conflict_message = "供应商主数据编码冲突"
    _flush_or_conflict(db, conflict_message=conflict_message)
    _commit_write(
        db,
        row=row,
        actor=actor_value,
        action=ACTION_VENDOR_UPDATE,
        entity="master_vendor",
        target=f"master_vendor:{row.id}",
        detail={
            "event": "update",
            "id": row.id,
            "code": row.code,
            "changed_fields": sorted(changes),
            "changes": changes,
        },
        client_ip=client_ip,
        correlation_id=correlation_id,
        conflict_message=conflict_message,
    )
    return row


# --------------------------------------------------------------------------- service-catalog writes


def create_service_catalog(
    db: Session,
    payload: ServiceCatalogCreate,
    *,
    actor: str,
    client_ip: str = "127.0.0.1",
    correlation_id: Optional[str] = None,
) -> MasterServiceCatalog:
    actor_value = _normalize_actor(actor)
    organization, vendor = validate_service_references(
        db,
        owning_org_id=payload.owning_org_id,
        vendor_id=payload.vendor_id,
    )
    _ensure_code_available(db, MasterServiceCatalog, payload.code)
    now = utc_now()
    row = MasterServiceCatalog(
        code=payload.code,
        name=payload.name,
        description=payload.description,
        criticality=payload.criticality.value,
        status=payload.status.value,
        owning_org_id=organization.id,
        vendor_id=vendor.id,
        owner_username=payload.owner_username,
        created_by=actor_value,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    conflict_message = f"服务目录主数据编码已存在: {payload.code}"
    _flush_or_conflict(db, conflict_message=conflict_message)
    _commit_write(
        db,
        row=row,
        actor=actor_value,
        action=ACTION_SERVICE_CREATE,
        entity="master_service_catalog",
        target=f"master_service_catalog:{row.id}",
        detail={
            "event": "create",
            "id": row.id,
            "code": row.code,
            "name": row.name,
            "status": row.status,
            "criticality": row.criticality,
            "owning_org_id": row.owning_org_id,
            "vendor_id": row.vendor_id,
        },
        client_ip=client_ip,
        correlation_id=correlation_id,
        conflict_message=conflict_message,
    )
    return row


def update_service_catalog(
    db: Session,
    service_id: int,
    payload: ServiceCatalogUpdate,
    *,
    actor: str,
    client_ip: str = "127.0.0.1",
    correlation_id: Optional[str] = None,
) -> MasterServiceCatalog:
    actor_value = _normalize_actor(actor)
    row = get_service_catalog(db, service_id)
    fields = payload.model_fields_set

    reference_fields = {"owning_org_id", "vendor_id"} & fields
    if reference_fields:
        if "owning_org_id" in fields:
            if payload.owning_org_id is None:
                raise MasterValidationError("owning_org_id 不能为 null")
            target_org_id = payload.owning_org_id
        else:
            target_org_id = row.owning_org_id
        if "vendor_id" in fields:
            if payload.vendor_id is None:
                raise MasterValidationError("vendor_id 不能为 null")
            target_vendor_id = payload.vendor_id
        else:
            target_vendor_id = row.vendor_id
        validate_service_references(
            db,
            owning_org_id=target_org_id,
            vendor_id=target_vendor_id,
        )
    if "code" in fields and payload.code is not None:
        _ensure_code_available(db, MasterServiceCatalog, payload.code, exclude_id=row.id)

    changes: dict[str, dict[str, Any]] = {}
    if "code" in fields and payload.code is not None and payload.code != row.code:
        changes["code"] = {"from": row.code, "to": payload.code}
        row.code = payload.code
    if "name" in fields and payload.name is not None and payload.name != row.name:
        changes["name"] = {"from": row.name, "to": payload.name}
        row.name = payload.name
    if "description" in fields and payload.description is not None and payload.description != row.description:
        changes["description"] = {"from": row.description, "to": payload.description}
        row.description = payload.description
    if "criticality" in fields and payload.criticality is not None and payload.criticality.value != row.criticality:
        changes["criticality"] = {"from": row.criticality, "to": payload.criticality.value}
        row.criticality = payload.criticality.value
    if "status" in fields and payload.status is not None and payload.status.value != row.status:
        changes["status"] = {"from": row.status, "to": payload.status.value}
        row.status = payload.status.value
    if "owning_org_id" in fields and payload.owning_org_id is not None and payload.owning_org_id != row.owning_org_id:
        changes["owning_org_id"] = {"from": row.owning_org_id, "to": payload.owning_org_id}
        row.owning_org_id = payload.owning_org_id
    if "vendor_id" in fields and payload.vendor_id is not None and payload.vendor_id != row.vendor_id:
        changes["vendor_id"] = {"from": row.vendor_id, "to": payload.vendor_id}
        row.vendor_id = payload.vendor_id
    if (
        "owner_username" in fields
        and payload.owner_username is not None
        and payload.owner_username != row.owner_username
    ):
        changes["owner_username"] = {"from": row.owner_username, "to": payload.owner_username}
        row.owner_username = payload.owner_username
    row.updated_at = utc_now()
    conflict_message = "服务目录主数据编码冲突"
    _flush_or_conflict(db, conflict_message=conflict_message)
    _commit_write(
        db,
        row=row,
        actor=actor_value,
        action=ACTION_SERVICE_UPDATE,
        entity="master_service_catalog",
        target=f"master_service_catalog:{row.id}",
        detail={
            "event": "update",
            "id": row.id,
            "code": row.code,
            "changed_fields": sorted(changes),
            "changes": changes,
        },
        client_ip=client_ip,
        correlation_id=correlation_id,
        conflict_message=conflict_message,
    )
    return row


# Short aliases for integration code that uses the domain name without the table suffix.
list_services = list_service_catalog
get_service = get_service_catalog
create_service = create_service_catalog
update_service = update_service_catalog

__all__ = [
    "AUDIT_MODULE",
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "ACTION_ORGANIZATION_CREATE",
    "ACTION_ORGANIZATION_UPDATE",
    "ACTION_VENDOR_CREATE",
    "ACTION_VENDOR_UPDATE",
    "ACTION_SERVICE_CREATE",
    "ACTION_SERVICE_UPDATE",
    "MasterDataError",
    "MasterValidationError",
    "MasterReferenceError",
    "MasterInactiveReferenceError",
    "MasterNotFoundError",
    "MasterConflictError",
    "MasterHierarchyError",
    "get_organization",
    "get_vendor",
    "get_service_catalog",
    "get_service",
    "resolve_organization_by_id",
    "resolve_vendor_by_id",
    "resolve_service_by_id",
    "resolve_organization",
    "resolve_vendor",
    "resolve_service",
    "validate_service_references",
    "validate_organization_parent",
    "serialize_organization",
    "serialize_vendor",
    "serialize_service_catalog",
    "serialize_service",
    "list_organizations",
    "list_vendors",
    "list_service_catalog",
    "list_services",
    "create_organization",
    "update_organization",
    "create_vendor",
    "update_vendor",
    "create_service_catalog",
    "update_service_catalog",
    "create_service",
    "update_service",
]

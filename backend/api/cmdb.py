import json
import re
from typing import List, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from backend.core.database import get_db
from backend.core.pagination import paged_envelope, wants_paging
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_now
from backend.infra_ops.ledger_sync import sync_infra_host_fingerprint
from backend.models.infra_ops import CmdbDependency
from backend.models.models import MetricSnapshot, ServerAsset, User
from backend.schemas.schemas import ServerAssetCreate, ServerAssetOut, ServerAssetUpdate
from backend.service_portal.service import (
    build_topology_impact_graph,
    list_discovery_providers,
    query_topology_impact,
    sync_discovered_assets,
)
from backend.services.audit_service import record_audit
from backend.services.cmdb_topology import normalize_node_type, query_impact, resolve_node, serialize_dependency
from backend.services.monitor_service import probe_assets_concurrently, probe_single_asset

router = APIRouter(prefix="/cmdb", tags=["资产与大规模集群管理 (CMDB)"])


def _serialize_asset(a: ServerAsset) -> ServerAssetOut:
    try:
        tags = json.loads(a.tags or "[]")
    except Exception:
        tags = []
    try:
        services = json.loads(a.services_json or "{}")
    except Exception:
        services = {}
    return ServerAssetOut(
        id=a.id,
        hostname=a.hostname,
        ip=a.ip,
        port=a.port,
        ssh_user=a.ssh_user,
        auth_type=a.auth_type,
        ssh_host_key_fingerprint=a.ssh_host_key_fingerprint or "",
        group_name=a.group_name,
        region=a.region,
        os_info=a.os_info,
        cpu_cores=a.cpu_cores,
        memory_gb=a.memory_gb,
        disk_gb=a.disk_gb,
        tags=tags,
        status=a.status,
        cpu_usage=a.cpu_usage,
        mem_usage=a.mem_usage,
        disk_usage=a.disk_usage,
        disk_io_mbps=a.disk_io_mbps,
        net_in_kbps=a.net_in_kbps,
        net_out_kbps=a.net_out_kbps,
        load_avg=a.load_avg,
        services=services,
        description=a.description or "",
        last_heartbeat=a.last_heartbeat,
        created_at=a.created_at,
    )


ASSET_SORT_FIELDS = {
    "id": "id",
    "hostname": "hostname",
    "ip": "ip",
    "group_name": "group_name",
    "region": "region",
    "status": "status",
    "cpu_usage": "cpu_usage",
    "mem_usage": "mem_usage",
    "disk_usage": "disk_usage",
}


@router.get("/assets")
def list_assets(
    group: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    sort_by: str = Query("id"),
    sort_order: str = Query("asc"),
    limit: int = Query(500, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    # List-only projection: never decrypt SSH secrets for a read-only listing.
    q = db.query(ServerAsset).options(
        defer(ServerAsset.ssh_password), defer(ServerAsset.ssh_key)
    )
    if group and group != "ALL":
        q = q.filter(ServerAsset.group_name == group)
    if status and status != "ALL":
        q = q.filter(ServerAsset.status == status)
    if tag and tag != "ALL":
        # tags 以 JSON 文本存储；按 JSON 编码后的完整标签做子串匹配，
        # 在 SQLite/PostgreSQL 上行为一致（避免只匹配标签前缀）。
        q = q.filter(ServerAsset.tags.like(f"%{json.dumps(tag, ensure_ascii=False)}%"))
    if keyword:
        pattern = f"%{keyword}%"
        q = q.filter(
            or_(
                ServerAsset.hostname.ilike(pattern),
                ServerAsset.ip.ilike(pattern),
                ServerAsset.group_name.ilike(pattern),
                ServerAsset.region.ilike(pattern),
                ServerAsset.description.ilike(pattern),
                ServerAsset.tags.ilike(pattern),
            )
        )

    field = ASSET_SORT_FIELDS.get(sort_by, "id")
    column = getattr(ServerAsset, field)
    order = column.desc() if sort_order.lower() != "asc" else column.asc()
    q = q.order_by(order, ServerAsset.id.asc())

    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        total = q.count()
        rows = q.offset((current_page - 1) * size).limit(size).all()
        return paged_envelope([_serialize_asset(asset) for asset in rows], current_page, size, total)
    return [_serialize_asset(asset) for asset in q.limit(limit).all()]


@router.get("/meta")
def get_cmdb_meta(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    assets = (
        db.query(ServerAsset)
        .options(defer(ServerAsset.ssh_password), defer(ServerAsset.ssh_key))
        .all()
    )
    groups = sorted(list({a.group_name for a in assets}))
    regions = sorted(list({a.region for a in assets}))
    tags = set()
    for a in assets:
        try:
            for t in json.loads(a.tags or "[]"):
                tags.add(t)
        except Exception:
            pass
    return {"groups": groups, "regions": regions, "tags": sorted(list(tags))}


VALID_AUTH_TYPES = ("local", "password", "key", "simulated")
_FINGERPRINT_RE = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}$")
SECRET_PLACEHOLDERS = {"", "******"}


class HostKeyConfirmRequest(BaseModel):
    fingerprint: str = Field(..., max_length=128)
    confirm_change: bool = False


def _normalize_fingerprint(raw: str) -> str:
    value = (raw or "").strip()
    if not _FINGERPRINT_RE.fullmatch(value):
        raise HTTPException(status_code=400, detail="SSH 主机密钥指纹格式应为 SHA256:<base64>")
    return value


def _confirm_asset_host_key(
    db: Session,
    asset: ServerAsset,
    fingerprint_value: str,
    confirm_change: bool,
    admin: User,
    request: Request,
) -> ServerAsset:
    new_fp = _normalize_fingerprint(fingerprint_value)
    old_fp = (asset.ssh_host_key_fingerprint or "").strip()
    if old_fp and old_fp != new_fp and not confirm_change:
        raise HTTPException(
            status_code=409,
            detail="SSH 主机密钥指纹将发生变化，需要显式 confirm_change=true 确认",
        )
    if old_fp != new_fp:
        asset.ssh_host_key_fingerprint = new_fp
        asset.updated_at = utc_now()
    sync_infra_host_fingerprint(db, hostname=asset.hostname, fingerprint=new_fp)
    db.commit()
    db.refresh(asset)
    if old_fp != new_fp:
        record_audit(
            db,
            username=admin.username,
            module="CMDB",
            action="CONFIRM_SSH_HOST_KEY",
            target=f"{asset.hostname} ({asset.ip}:{asset.port})",
            detail=f"admin 确认 SSH 主机指纹: {old_fp or '(未设置)'} -> {new_fp}",
            client_ip=request.client.host if request.client else "127.0.0.1",
        )
    return asset
LOCAL_ASSET_FORBIDDEN_DETAIL = "修改管控机本机节点 (auth_type=local) 需要 admin 角色"
LOCAL_ASSET_CREATE_FORBIDDEN_DETAIL = "纳管管控机本机节点 (auth_type=local) 需要 admin 角色"
# 远程资产（password/key）的连接端点决定库中已存 SSH 凭据会被发往哪里；
# operator 改动端点即可把 admin 录入的凭据引向自己的主机，因此仅 admin 可改。
REMOTE_AUTH_TYPES = ("password", "key")
REMOTE_ENDPOINT_FIELDS = ("ip", "port", "ssh_user", "auth_type")
REMOTE_ENDPOINT_FORBIDDEN_DETAIL = (
    "修改远程资产 (auth_type=password/key) 的连接端点 (ip/port/ssh_user/auth_type) 需要 admin 角色："
    "已存 SSH 凭据会被调度器用于新目标地址"
)


def _record_local_forbidden(db: Session, current_user: User, request: Request, target: str, detail: str) -> None:
    record_audit(
        db,
        username=current_user.username,
        module="CMDB",
        action="LOCAL_ASSET_FORBIDDEN",
        target=target,
        detail=detail,
        client_ip=request.client.host if request.client else "127.0.0.1",
        status="failed",
    )


def _record_remote_endpoint_forbidden(
    db: Session, current_user: User, request: Request, target: str, detail: str
) -> None:
    record_audit(
        db,
        username=current_user.username,
        module="CMDB",
        action="REMOTE_ASSET_ENDPOINT_FORBIDDEN",
        target=target,
        detail=detail,
        client_ip=request.client.host if request.client else "127.0.0.1",
        status="failed",
    )


@router.post("/assets", response_model=ServerAssetOut)
def create_asset(
    req: ServerAssetCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    if req.auth_type not in VALID_AUTH_TYPES:
        raise HTTPException(status_code=400, detail=f"接入模式必须是 {VALID_AUTH_TYPES} 之一")
    if db.query(ServerAsset).filter(ServerAsset.hostname == req.hostname).first():
        raise HTTPException(status_code=409, detail=f"主机名 {req.hostname} 已存在")

    # password/key 是真实远程资产：首次探测前状态为 unknown、指标为 0；
    # simulated 节点才保留演示用的模拟初值。
    if req.auth_type != "simulated":
        initial_status = "unknown"
        initial_usage = dict(
            cpu_usage=0.0,
            mem_usage=0.0,
            disk_usage=0.0,
            disk_io_mbps=0.0,
            net_in_kbps=0.0,
            net_out_kbps=0.0,
            load_avg=0.0,
        )
        initial_services = "{}"
    else:
        initial_status = "online"
        initial_usage = dict(
            cpu_usage=18.5,
            mem_usage=34.2,
            disk_usage=25.0,
            disk_io_mbps=12.0,
            net_in_kbps=640.0,
            net_out_kbps=480.0,
            load_avg=0.65,
        )
        initial_services = json.dumps({"sshd": "up", "node-exporter": "up"})

    confirmed_fp = (
        _normalize_fingerprint(req.ssh_host_key_fingerprint)
        if req.ssh_host_key_fingerprint
        else ""
    )
    asset = ServerAsset(
        hostname=req.hostname,
        ip=req.ip,
        port=req.port,
        ssh_user=req.ssh_user,
        auth_type=req.auth_type,
        ssh_password=req.ssh_password,
        ssh_key=req.ssh_key,
        ssh_host_key_fingerprint=confirmed_fp,
        group_name=req.group_name,
        region=req.region,
        os_info=req.os_info,
        cpu_cores=req.cpu_cores,
        memory_gb=req.memory_gb,
        disk_gb=req.disk_gb,
        tags=json.dumps(req.tags, ensure_ascii=False),
        description=req.description,
        status=initial_status,
        services_json=initial_services,
        last_heartbeat=utc_now(),
        **initial_usage,
    )
    # Sync first: querying InfraHost would otherwise autoflush a pending duplicate asset
    # before the IntegrityError handler below. Both writes share the same transaction.
    sync_infra_host_fingerprint(db, hostname=asset.hostname, fingerprint=confirmed_fp)
    db.add(asset)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"主机名 {req.hostname} 已存在") from None
    db.refresh(asset)

    record_audit(
        db,
        username=current_user.username,
        module="CMDB",
        action="CREATE_ASSET",
        target=f"{asset.hostname} ({asset.ip}:{asset.port})",
        detail=(
            f"新增纳管节点，分组={asset.group_name}, 认证方式={asset.auth_type}, 标签={req.tags}, "
            f"host_key_confirmed={bool(confirmed_fp)}"
        ),
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return _serialize_asset(asset)


@router.put("/assets/{asset_id}", response_model=ServerAssetOut)
def update_asset(
    asset_id: int,
    req: ServerAssetUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    asset = db.query(ServerAsset).filter(ServerAsset.id == asset_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="服务器资产不存在")
    old_hostname = asset.hostname

    data = req.model_dump(exclude_unset=True)
    if "auth_type" in data and data["auth_type"] not in VALID_AUTH_TYPES:
        raise HTTPException(status_code=400, detail=f"接入模式必须是 {VALID_AUTH_TYPES} 之一")
    if "hostname" in data and data["hostname"] != asset.hostname:
        if db.query(ServerAsset).filter(ServerAsset.hostname == data["hostname"]).first():
            raise HTTPException(status_code=409, detail=f"主机名 {data['hostname']} 已存在")
    # Preserve existing encrypted credentials when client leaves secret fields blank during edit.
    for secret_field in ("ssh_password", "ssh_key"):
        if secret_field in data and data[secret_field] in SECRET_PLACEHOLDERS:
            data.pop(secret_field)
    confirm_host_key_change = bool(data.pop("confirm_host_key_change", False))
    new_host_fp = data.pop("ssh_host_key_fingerprint", None)
    if isinstance(new_host_fp, str) and not new_host_fp.strip():
        # Blank echoed by a full-object edit form means "keep the existing confirmation".
        new_host_fp = None
    host_fp_change: Optional[tuple[str, str]] = None
    if new_host_fp is not None:
        normalized_fp = _normalize_fingerprint(new_host_fp)
        old_fp = (asset.ssh_host_key_fingerprint or "").strip()
        if old_fp and old_fp != normalized_fp and not confirm_host_key_change:
            raise HTTPException(
                status_code=409,
                detail=(
                    "SSH 主机密钥指纹将发生变化，需要 confirm_host_key_change=true "
                    "或调用 host-key/confirm 接口显式确认"
                ),
            )
        if old_fp != normalized_fp:
            host_fp_change = (old_fp, normalized_fp)
            data["ssh_host_key_fingerprint"] = normalized_fp
    if "tags" in data:
        data["tags"] = json.dumps(data["tags"], ensure_ascii=False)
    for k, v in data.items():
        setattr(asset, k, v)
    asset.updated_at = utc_now()
    confirmed_fingerprint = (asset.ssh_host_key_fingerprint or "").strip()
    if asset.hostname != old_hostname:
        sync_infra_host_fingerprint(db, hostname=old_hostname, fingerprint="", deleted=True)
    sync_infra_host_fingerprint(db, hostname=asset.hostname, fingerprint=confirmed_fingerprint)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"主机名 {data.get('hostname', asset.hostname)} 已存在") from None
    db.refresh(asset)
    if host_fp_change is not None:
        record_audit(
            db,
            username=current_user.username,
            module="CMDB",
            action="CONFIRM_SSH_HOST_KEY",
            target=f"{asset.hostname} ({asset.ip}:{asset.port})",
            detail=f"admin 确认 SSH 主机指纹: {host_fp_change[0] or '(未设置)'} -> {host_fp_change[1]}",
            client_ip=request.client.host if request.client else "127.0.0.1",
        )

    record_audit(
        db,
        username=current_user.username,
        module="CMDB",
        action="UPDATE_ASSET",
        target=f"{asset.hostname} ({asset.ip})",
        detail=f"更新资产配置字段: {list(data.keys())}",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return _serialize_asset(asset)


@router.post("/assets/{asset_id}/host-key/confirm", response_model=ServerAssetOut)
def confirm_asset_host_key(
    asset_id: int,
    req: HostKeyConfirmRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Admin explicitly pins a first host key or confirms a changed fingerprint."""
    asset = db.query(ServerAsset).filter(ServerAsset.id == asset_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="服务器资产不存在")
    asset = _confirm_asset_host_key(
        db, asset, req.fingerprint, req.confirm_change, current_user, request
    )
    return _serialize_asset(asset)


@router.delete("/assets/{asset_id}")
def delete_asset(
    asset_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    asset = db.query(ServerAsset).filter(ServerAsset.id == asset_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="服务器资产不存在")

    target = f"{asset.hostname} ({asset.ip})"
    hostname = asset.hostname
    db.query(MetricSnapshot).filter(MetricSnapshot.asset_id == asset_id).delete(synchronize_session=False)
    db.delete(asset)
    sync_infra_host_fingerprint(db, hostname=hostname, fingerprint="", deleted=True)
    db.commit()

    record_audit(
        db,
        username=current_user.username,
        module="CMDB",
        action="DELETE_ASSET",
        target=target,
        detail="从 CMDB 移除纳管服务器资产",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"status": "deleted", "target": target}


@router.post("/assets/{asset_id}/probe")
def probe_asset(
    asset_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    asset = db.query(ServerAsset).filter(ServerAsset.id == asset_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="服务器资产不存在")
    res = probe_single_asset(db, asset)
    record_audit(
        db,
        username=current_user.username,
        module="CMDB",
        action="PROBE_ASSET",
        target=asset.hostname,
        detail=f"手动健康探测完成: status={res['status']}, CPU={res['cpu_usage']}%, MEM={res['mem_usage']}%",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return res


@router.post("/probe-all")
def probe_all_assets(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    assets = db.query(ServerAsset).all()
    # 有界并发：TCP 探活与远程 SSH 采集复用采集循环的并发策略，
    # DB 写回仍在当前 session 内一次性提交，避免逐台串行超时。
    results = probe_assets_concurrently(db, assets)
    record_audit(
        db,
        username=current_user.username,
        module="CMDB",
        action="PROBE_ALL",
        target=f"{len(results)} 台节点",
        detail="执行全集群健康状态与硬件指标实时探测",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"probed": len(results), "results": results}


class CmdbDependencyIn(BaseModel):
    source_type: str = Field(..., max_length=24)
    source_id: Union[int, str] = Field(...)
    source_name: str = Field("", max_length=160)
    target_type: str = Field(..., max_length=24)
    target_id: Union[int, str] = Field(...)
    target_name: str = Field("", max_length=160)
    relation_type: str = Field("depends_on", max_length=32)
    criticality: str = Field("medium", max_length=16)
    description: str = Field("", max_length=2000)


@router.get("/dependencies")
def list_cmdb_dependencies(
    source_type: Optional[str] = Query(None, max_length=24),
    source_id: Optional[str] = Query(None, max_length=160),
    target_type: Optional[str] = Query(None, max_length=24),
    target_id: Optional[str] = Query(None, max_length=160),
    limit: int = Query(300, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = db.query(CmdbDependency)
    if source_type:
        query = query.filter(CmdbDependency.source_type == normalize_node_type(source_type))
    if source_id:
        query = query.filter(CmdbDependency.source_id == source_id.strip())
    if target_type:
        query = query.filter(CmdbDependency.target_type == normalize_node_type(target_type))
    if target_id:
        query = query.filter(CmdbDependency.target_id == target_id.strip())
    rows = query.order_by(CmdbDependency.id.asc()).limit(limit).all()
    return {"items": [serialize_dependency(row) for row in rows], "total": len(rows)}


@router.post("/dependencies", status_code=201)
def create_cmdb_dependency(
    payload: CmdbDependencyIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        source_type = normalize_node_type(payload.source_type)
        target_type = normalize_node_type(payload.target_type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _, _, source_app = resolve_node(db, source_type, payload.source_id)
    _, _, target_app = resolve_node(db, target_type, payload.target_id)
    source_id = str(source_app.id) if source_app is not None else str(payload.source_id).strip()
    target_id = str(target_app.id) if target_app is not None else str(payload.target_id).strip()
    if not source_id or not target_id:
        raise HTTPException(status_code=400, detail="依赖边的 source_id / target_id 不能为空")
    if source_type == target_type and source_id == target_id:
        raise HTTPException(status_code=400, detail="节点不能依赖自身")
    source_name = payload.source_name.strip() or (source_app.code if source_app is not None else source_id)
    target_name = payload.target_name.strip() or (target_app.code if target_app is not None else target_id)
    if payload.criticality not in {"low", "medium", "high", "critical"}:
        raise HTTPException(status_code=400, detail="criticality 只能是 low / medium / high / critical")
    row = CmdbDependency(
        source_type=source_type,
        source_id=source_id,
        source_name=source_name[:160],
        target_type=target_type,
        target_id=target_id,
        target_name=target_name[:160],
        relation_type=payload.relation_type.strip() or "depends_on",
        criticality=payload.criticality,
        description=payload.description.strip(),
        created_by=user.username,
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        username=user.username,
        module="CMDB",
        action="CMDB_DEPENDENCY_CREATE",
        target=f"{source_type}:{source_name}->{target_type}:{target_name}",
        detail=f"登记 CMDB 有向依赖 relation={row.relation_type}, criticality={row.criticality}",
        client_ip=request.client.host if request.client else "127.0.0.1",
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_dependency(row)}


@router.delete("/dependencies/{dependency_id}")
def delete_cmdb_dependency(
    dependency_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(CmdbDependency, dependency_id)
    if row is None:
        raise HTTPException(status_code=404, detail="CMDB 依赖边不存在")
    target = (
        f"{row.source_type}:{row.source_name or row.source_id}->"
        f"{row.target_type}:{row.target_name or row.target_id}"
    )
    db.delete(row)
    db.flush()
    record_audit(
        db,
        username=user.username,
        module="CMDB",
        action="CMDB_DEPENDENCY_DELETE",
        target=target,
        detail=f"删除 CMDB 依赖边 #{dependency_id}",
        client_ip=request.client.host if request.client else "127.0.0.1",
        commit=False,
    )
    db.commit()
    return {"deleted": True, "id": dependency_id}


@router.get("/impact")
def get_cmdb_impact(
    node_type: Optional[str] = Query(None, max_length=24),
    node_id: Optional[str] = Query(None, max_length=160),
    target_type: Optional[str] = Query(None, max_length=24),
    target_id: Optional[str] = Query(None, max_length=160),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    effective_type = node_type or target_type
    effective_id = node_id or target_id
    if not effective_type or not effective_id:
        raise HTTPException(status_code=400, detail="需要提供 node_type 与 node_id（或 target_type/target_id）")
    try:
        return query_impact(db, node_type=effective_type, node_id=effective_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/impact/{node_type}/{node_id}")
def get_cmdb_impact_path(
    node_type: str,
    node_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        return query_impact(db, node_type=node_type, node_id=node_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Enriched recursive topology impact and pluggable asset discovery
# ---------------------------------------------------------------------------


@router.get("/topology/impact")
def get_cmdb_topology_impact(
    asset_id: Optional[int] = Query(None, ge=1),
    node_id: Optional[str] = Query(None, max_length=160),
    generic_id: Optional[str] = Query(None, alias="id", max_length=160),
    node_type: Optional[str] = Query(None, max_length=24),
    mode: Optional[str] = Query(None, max_length=24),
    focus: Optional[str] = Query(None, max_length=160),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Return the recursive upstream financial product lines/apps affected by a node.

    Exactly one of ``asset_id``, ``node_id`` or ``id`` is required. ``asset_id`` resolves
    a ServerAsset primary key; ``node_id``/``id`` resolve host assets by id/hostname/IP or
    middleware nodes referenced by CMDB dependencies. ``node_type`` disambiguates numeric
    collisions (for example ``node_type=middleware&node_id=42``).

    ``mode=graph`` returns the C2 graph payload for the topology tab and uses ``focus``
    as the reverse-BFS starting node. All other modes keep the legacy payload.
    """
    if mode == "graph":
        return build_topology_impact_graph(db, focus=focus)
    try:
        return query_topology_impact(
            db,
            asset_id=asset_id,
            node_id=node_id,
            generic_id=generic_id,
            node_type=node_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/discovery/providers")
def get_cmdb_discovery_providers(
    _: User = Depends(get_current_user),
):
    providers = list_discovery_providers()
    return {"providers": providers, "total": len(providers)}


class DiscoverySyncIn(BaseModel):
    model_config = {"extra": "forbid"}

    provider: str = Field("", max_length=32)
    dry_run: bool = False


@router.post("/discovery/sync")
def sync_cmdb_discovery(
    payload: DiscoverySyncIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    return sync_discovered_assets(
        db,
        provider_name=payload.provider,
        actor=user,
        dry_run=payload.dry_run,
        client_ip=request.client.host if request.client else "127.0.0.1",
    )


@router.post("/discovery/{provider}/sync")
def sync_cmdb_discovery_by_provider(
    provider: str,
    request: Request,
    dry_run: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    return sync_discovered_assets(
        db,
        provider_name=provider,
        actor=user,
        dry_run=dry_run,
        client_ip=request.client.host if request.client else "127.0.0.1",
    )

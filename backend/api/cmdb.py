import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import or_
from sqlalchemy.orm import Session, defer

from backend.core.database import get_db
from backend.core.pagination import paged_envelope, wants_paging
from backend.core.security import get_current_user, require_admin, require_operator, role_at_least
from backend.core.time_utils import utc_now
from backend.models.models import ServerAsset, User
from backend.schemas.schemas import ServerAssetCreate, ServerAssetOut, ServerAssetUpdate
from backend.services.audit_service import record_audit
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
    return [_serialize_asset(asset) for asset in q.all()]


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
    current_user: User = Depends(require_operator),
):
    if req.auth_type not in VALID_AUTH_TYPES:
        raise HTTPException(status_code=400, detail=f"接入模式必须是 {VALID_AUTH_TYPES} 之一")
    if req.auth_type == "local" and not role_at_least(current_user.role, "admin"):
        _record_local_forbidden(
            db,
            current_user,
            request,
            target=f"{req.hostname} ({req.ip})",
            detail="尝试纳管管控机本机节点 (auth_type=local)",
        )
        raise HTTPException(status_code=403, detail=LOCAL_ASSET_CREATE_FORBIDDEN_DETAIL)
    if db.query(ServerAsset).filter(ServerAsset.hostname == req.hostname).first():
        raise HTTPException(status_code=400, detail=f"主机名 {req.hostname} 已存在")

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

    asset = ServerAsset(
        hostname=req.hostname,
        ip=req.ip,
        port=req.port,
        ssh_user=req.ssh_user,
        auth_type=req.auth_type,
        ssh_password=req.ssh_password,
        ssh_key=req.ssh_key,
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
    db.add(asset)
    db.commit()
    db.refresh(asset)

    record_audit(
        db,
        username=current_user.username,
        module="CMDB",
        action="CREATE_ASSET",
        target=f"{asset.hostname} ({asset.ip}:{asset.port})",
        detail=f"新增纳管节点，分组={asset.group_name}, 认证方式={asset.auth_type}, 标签={req.tags}",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return _serialize_asset(asset)


@router.put("/assets/{asset_id}", response_model=ServerAssetOut)
def update_asset(
    asset_id: int,
    req: ServerAssetUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    asset = db.query(ServerAsset).filter(ServerAsset.id == asset_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="服务器资产不存在")

    data = req.model_dump(exclude_unset=True)
    if not role_at_least(current_user.role, "admin") and (
        asset.auth_type == "local" or data.get("auth_type") == "local"
    ):
        if asset.auth_type == "local":
            detail = f"尝试修改现有本机资产，字段: {list(data.keys())}"
        else:
            detail = f"尝试将资产接入方式改为 local，字段: {list(data.keys())}"
        _record_local_forbidden(
            db,
            current_user,
            request,
            target=f"{asset.hostname} ({asset.ip})",
            detail=detail,
        )
        raise HTTPException(status_code=403, detail=LOCAL_ASSET_FORBIDDEN_DETAIL)
    if not role_at_least(current_user.role, "admin"):
        # 只有真正变更端点的请求才拦截：前端编辑表单会回传未改动的 ip/port 等字段，
        # 按值比较才能让 operator 继续修改分组、地域、备注等非连接类字段。
        touches_remote = asset.auth_type in REMOTE_AUTH_TYPES or data.get(
            "auth_type", asset.auth_type
        ) in REMOTE_AUTH_TYPES
        if touches_remote:
            changed_fields = [
                field
                for field in REMOTE_ENDPOINT_FIELDS
                if field in data and data[field] != getattr(asset, field)
            ]
            if changed_fields:
                _record_remote_endpoint_forbidden(
                    db,
                    current_user,
                    request,
                    target=f"{asset.hostname} ({asset.ip})",
                    detail=f"尝试修改远程资产连接端点，字段: {changed_fields}",
                )
                raise HTTPException(status_code=403, detail=REMOTE_ENDPOINT_FORBIDDEN_DETAIL)
    if "auth_type" in data and data["auth_type"] not in VALID_AUTH_TYPES:
        raise HTTPException(status_code=400, detail=f"接入模式必须是 {VALID_AUTH_TYPES} 之一")
    if "hostname" in data and data["hostname"] != asset.hostname:
        if db.query(ServerAsset).filter(ServerAsset.hostname == data["hostname"]).first():
            raise HTTPException(status_code=400, detail=f"主机名 {data['hostname']} 已存在")
    # Preserve existing encrypted credentials when client leaves secret fields blank during edit.
    for secret_field in ("ssh_password", "ssh_key"):
        if secret_field in data and not data[secret_field]:
            data.pop(secret_field)
    if "tags" in data:
        data["tags"] = json.dumps(data["tags"], ensure_ascii=False)
    for k, v in data.items():
        setattr(asset, k, v)
    asset.updated_at = utc_now()
    db.commit()
    db.refresh(asset)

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
    db.delete(asset)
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

"""Resolve CMDB hosts, applications and dependency edges into impact graph nodes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models.bank_platform import Application
from backend.models.models import ServerAsset
from backend.services.cmdb_topology import normalize_node_type


@dataclass(frozen=True)
class _GraphEdge:
    source_type: str
    source_id: str
    source_name: str
    target_type: str
    target_id: str
    target_name: str
    relation_type: str
    criticality: str
    origin: str


@dataclass
class _ImpactNode:
    node_type: str
    canonical_id: str
    aliases: set[str] = field(default_factory=set)
    display: str = ""
    asset: Optional[ServerAsset] = None
    application: Optional[Application] = None

    @property
    def key(self) -> tuple[str, str]:
        return self.node_type, self.canonical_id.lower()


def _safe_node_type(raw: str) -> str:
    try:
        return normalize_node_type(raw)
    except ValueError:
        return str(raw or "").strip().lower() or "middleware"


def _extended_aliases(*values: Any) -> set[str]:
    result = {str(value).strip() for value in values if value is not None and str(value).strip()}
    return result | {item.casefold() for item in result}


def _resolve_asset_node(asset: ServerAsset) -> _ImpactNode:
    return _ImpactNode(
        node_type="host",
        canonical_id=str(asset.id),
        aliases=_extended_aliases(asset.id, asset.hostname, asset.ip),
        display=str(asset.hostname or asset.ip or asset.id),
        asset=asset,
    )


def _resolve_app_node(app: Application) -> _ImpactNode:
    return _ImpactNode(
        node_type="application",
        canonical_id=str(app.id),
        aliases=_extended_aliases(app.id, app.code, app.name),
        display=str(app.name or app.code),
        application=app,
    )


def _resolve_graph_source(
    edge: _GraphEdge,
    *,
    assets: list[ServerAsset],
    apps_by_alias: dict[str, Application],
) -> _ImpactNode:
    node_type = _safe_node_type(edge.source_type)
    raw_aliases = _extended_aliases(edge.source_id, edge.source_name)
    if node_type == "application":
        for alias in (edge.source_id, edge.source_name):
            app_obj = apps_by_alias.get(str(alias or "").strip().casefold())
            if app_obj is not None:
                return _resolve_app_node(app_obj)
        return _ImpactNode(
            node_type="application",
            canonical_id=f"external:{edge.source_id}",
            aliases=raw_aliases,
            display=edge.source_name or edge.source_id,
        )
    if node_type == "host":
        for asset in assets:
            if raw_aliases & _extended_aliases(asset.id, asset.hostname, asset.ip):
                return _resolve_asset_node(asset)
        return _ImpactNode(
            node_type="host",
            canonical_id=edge.source_id,
            aliases=raw_aliases,
            display=edge.source_name or edge.source_id,
        )
    return _ImpactNode(
        node_type=node_type,
        canonical_id=edge.source_id,
        aliases=raw_aliases,
        display=edge.source_name or edge.source_id,
    )


def _resolve_impact_start(
    db: Session,
    *,
    asset_id: Optional[int],
    node_id: Optional[str],
    generic_id: Optional[str],
    node_type: Optional[str],
    assets: list[ServerAsset],
    applications: list[Application],
    edges: list[_GraphEdge],
) -> _ImpactNode:
    supplied = [
        ("asset_id", asset_id),
        ("node_id", node_id.strip() if isinstance(node_id, str) and node_id.strip() else None),
        ("id", generic_id.strip() if isinstance(generic_id, str) and generic_id.strip() else None),
    ]
    active = [(name, value) for name, value in supplied if value is not None]
    if not active:
        raise HTTPException(status_code=400, detail="需要提供 asset_id、node_id 或 id 之一")
    if len(active) > 1:
        raise HTTPException(status_code=400, detail="asset_id、node_id、id 一次只能提供一种，避免标识歧义")
    query_name, query_value = active[0]
    requested_type: Optional[str] = None
    if node_type:
        try:
            requested_type = normalize_node_type(node_type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    apps_by_alias: dict[str, Application] = {}
    for app in applications:
        for alias in _extended_aliases(app.id, app.code, app.name):
            apps_by_alias.setdefault(alias.casefold(), app)

    if query_name == "asset_id":
        if requested_type is not None and requested_type != "host":
            raise HTTPException(status_code=400, detail="asset_id 只能查询 host 类型节点")
        asset = next((item for item in assets if int(item.id) == int(query_value)), None)
        if asset is None:
            raise HTTPException(status_code=404, detail="CMDB 服务器资产不存在")
        return _resolve_asset_node(asset)

    raw = str(query_value).strip()
    if requested_type == "application":
        app_obj = apps_by_alias.get(raw.casefold())
        if app_obj is None:
            raise HTTPException(status_code=404, detail="CMDB 应用节点不存在")
        return _resolve_app_node(app_obj)
    if requested_type in (None, "host"):
        for asset in assets:
            aliases = _extended_aliases(asset.id, asset.hostname, asset.ip)
            if raw in aliases or raw.casefold() in aliases:
                return _resolve_asset_node(asset)
        if requested_type == "host":
            referenced = any(
                raw.casefold() in _extended_aliases(e.source_id, e.source_name, e.target_id, e.target_name)
                for e in edges
            )
            if referenced:
                return _ImpactNode("host", raw, _extended_aliases(raw), raw)
            raise HTTPException(status_code=404, detail="CMDB 主机节点不存在")
    if requested_type is None:
        app_obj = apps_by_alias.get(raw.casefold())
        if app_obj is not None and query_name == "node_id":
            return _resolve_app_node(app_obj)
    kind = requested_type or ("middleware" if query_name == "node_id" else "middleware")
    matching = [
        edge
        for edge in edges
        if edge.target_type == kind and raw.casefold() in _extended_aliases(edge.target_id, edge.target_name)
    ] + [
        edge
        for edge in edges
        if edge.source_type == kind and raw.casefold() in _extended_aliases(edge.source_id, edge.source_name)
    ]
    if not matching:
        raise HTTPException(status_code=404, detail="CMDB 节点不存在（未在资产或依赖关系中找到）")
    # Prefer target rows so the returned canonical id/name matches how consumers reference it.
    target_hit = next(
        (
            edge
            for edge in matching
            if edge.target_type == kind
            and raw.casefold() in _extended_aliases(edge.target_id, edge.target_name)
        ),
        None,
    )
    chosen = target_hit or matching[0]
    if chosen.target_type == kind and raw.casefold() in _extended_aliases(chosen.target_id, chosen.target_name):
        canonical = chosen.target_id if raw.casefold() == str(chosen.target_id).casefold() else chosen.target_name
        display = chosen.target_name or chosen.target_id
        aliases = _extended_aliases(chosen.target_id, chosen.target_name, raw)
    else:
        canonical = chosen.source_id if raw.casefold() == str(chosen.source_id).casefold() else chosen.source_name
        display = chosen.source_name or chosen.source_id
        aliases = _extended_aliases(chosen.source_id, chosen.source_name, raw)
    return _ImpactNode(kind, canonical, aliases, display)


def _application_owner_fields(app: Optional[Application], users_by_id: dict[int, str]) -> dict[str, Any]:
    if app is None:
        return {
            "id": None,
            "code": "",
            "name": "",
            "owner_user_id": None,
            "owner_username": "",
            "owner": "",
            "dev_owner_username": "",
            "qa_owner_username": "",
            "ops_owner_username": "",
            "owners": {"business": "", "dev": "", "qa": "", "ops": ""},
            "department": "",
            "product_line": "未归属产品线",
        }

    def _name(user_id: Any, snapshot: Optional[str]) -> str:
        if snapshot and str(snapshot).strip():
            return str(snapshot).strip()
        if user_id is not None:
            return users_by_id.get(int(user_id), "")
        return ""

    owner = _name(app.owner_user_id, app.owner_username)
    dev_owner = _name(app.dev_owner_user_id, app.dev_owner_username)
    qa_owner = _name(app.qa_owner_user_id, app.qa_owner_username)
    ops_owner = _name(app.ops_owner_user_id, app.ops_owner_username)
    return {
        "owner_user_id": int(app.owner_user_id) if app.owner_user_id is not None else None,
        "owner_username": owner,
        "owner": owner,
        "dev_owner_username": dev_owner,
        "qa_owner_username": qa_owner,
        "ops_owner_username": ops_owner,
        "owners": {"business": owner, "dev": dev_owner, "qa": qa_owner, "ops": ops_owner},
        "department": app.department or "",
        "product_line": (app.department or "").strip() or "未归属产品线",
    }

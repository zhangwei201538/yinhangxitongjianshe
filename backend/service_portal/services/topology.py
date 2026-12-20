"""CMDB recursive impact analysis (reverse BFS) and topology graph projection."""

from __future__ import annotations

import logging
from collections import deque
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models.bank_platform import Application, AppServer
from backend.models.infra_ops import CmdbDependency
from backend.models.models import ServerAsset, User
from backend.qa_gate.gate import application_class
from backend.service_portal.services.common import TIER_LABELS, TIER_ORDER
from backend.service_portal.services.impact_nodes import (
    _application_owner_fields,
    _extended_aliases,
    _GraphEdge,
    _ImpactNode,
    _resolve_graph_source,
    _resolve_impact_start,
    _safe_node_type,
)
from backend.services.cmdb_topology import canonical_tier

logger = logging.getLogger(__name__)


def _load_impact_graph_data(
    db: Session,
) -> tuple[list[ServerAsset], list[Application], list[_GraphEdge]]:
    """Load the canonical entities and every edge (explicit dependency + AppServer binding)."""
    assets = db.query(ServerAsset).order_by(ServerAsset.id.asc()).all()
    applications = db.query(Application).order_by(Application.id.asc()).all()
    edges: list[_GraphEdge] = []
    for row in db.query(CmdbDependency).order_by(CmdbDependency.id.asc()).all():
        edges.append(
            _GraphEdge(
                source_type=_safe_node_type(row.source_type),
                source_id=str(row.source_id),
                source_name=str(row.source_name or ""),
                target_type=_safe_node_type(row.target_type),
                target_id=str(row.target_id),
                target_name=str(row.target_name or ""),
                relation_type=str(row.relation_type or "depends_on"),
                criticality=str(row.criticality or "medium"),
                origin="dependency",
            )
        )
    # Explicit AppServer bindings are real CMDB edges even when nobody registered a
    # duplicate CmdbDependency row. They make host(outage) -> bound apps work out of the box.
    app_by_id = {int(app.id): app for app in applications}
    asset_by_id = {int(asset.id): asset for asset in assets}
    seen_bindings: set[tuple[int, int]] = set()
    for binding in db.query(AppServer).order_by(AppServer.id.asc()).all():
        app_obj = app_by_id.get(int(binding.app_id))
        asset = asset_by_id.get(int(binding.server_id))
        if app_obj is None or asset is None or (int(app_obj.id), int(asset.id)) in seen_bindings:
            continue
        seen_bindings.add((int(app_obj.id), int(asset.id)))
        edges.append(
            _GraphEdge(
                source_type="application",
                source_id=str(app_obj.id),
                source_name=str(app_obj.code or app_obj.name),
                target_type="host",
                target_id=str(asset.id),
                target_name=str(asset.hostname),
                relation_type="runs_on",
                criticality="critical" if canonical_tier(app_obj.tier) == "A" else "high",
                origin="app_server_binding",
            )
        )
    return assets, applications, edges


def _graph_node_id(node_type: str, canonical_id: Any) -> str:
    return f"{node_type}:{canonical_id}"


def _impact_node_graph_id(
    node: _ImpactNode,
    *,
    assets_by_id: dict[int, ServerAsset],
) -> Optional[str]:
    if node.application is not None:
        return _graph_node_id("application", int(node.application.id))
    if node.asset is not None:
        return _graph_node_id("host", int(node.asset.id))
    if node.node_type == "host":
        if node.canonical_id.isdigit() and int(node.canonical_id) in assets_by_id:
            return _graph_node_id("host", int(node.canonical_id))
        return None
    if node.node_type in ("middleware", "cluster"):
        return _graph_node_id(node.node_type, node.canonical_id)
    return None


def _resolve_graph_endpoint_id(
    *,
    node_type: str,
    raw_id: Any,
    raw_name: Any,
    assets: list[ServerAsset],
    apps_by_alias: dict[str, Application],
) -> Optional[str]:
    aliases = _extended_aliases(raw_id, raw_name)
    if node_type == "application":
        for alias in (str(raw_id or "").strip(), str(raw_name or "").strip()):
            app_obj = apps_by_alias.get(alias.casefold())
            if app_obj is not None:
                return _graph_node_id("application", int(app_obj.id))
        return None
    if node_type == "host":
        for asset in assets:
            if aliases & _extended_aliases(asset.id, asset.hostname, asset.ip):
                return _graph_node_id("host", int(asset.id))
        return None
    canonical = str(raw_id or "").strip() or str(raw_name or "").strip()
    if node_type in ("middleware", "cluster") and canonical:
        return _graph_node_id(node_type, canonical)
    return None


def build_topology_impact_graph(
    db: Session,
    *,
    focus: Optional[str] = None,
) -> dict[str, Any]:
    """Build C2 graph payload; ``focus`` reuses the existing reverse-BFS implementation."""
    assets, applications, edges = _load_impact_graph_data(db)
    apps_by_alias: dict[str, Application] = {}
    for app in applications:
        for alias in _extended_aliases(app.id, app.code, app.name):
            apps_by_alias.setdefault(alias.casefold(), app)

    nodes_by_id: dict[str, dict[str, Any]] = {}
    for asset in assets:
        node_id = _graph_node_id("host", int(asset.id))
        nodes_by_id[node_id] = {
            "id": node_id,
            "name": str(asset.hostname or asset.ip or asset.id),
            "category": "host",
            "node_type": "host",
            "type_id": str(int(asset.id)),
            "product_line": None,
            "tier": None,
            "asset_id": int(asset.id),
            "hostname": str(asset.hostname or ""),
        }
    for app in applications:
        node_id = _graph_node_id("application", int(app.id))
        nodes_by_id[node_id] = {
            "id": node_id,
            "name": str(app.name or app.code or app.id),
            "category": "application",
            "node_type": "application",
            "type_id": str(int(app.id)),
            "product_line": (app.department or "").strip() or "未归属产品线",
            "tier": canonical_tier(app.tier),
            "asset_id": None,
            "hostname": None,
        }

    links: list[dict[str, Any]] = []
    for edge in edges:
        source_id = _resolve_graph_endpoint_id(
            node_type=edge.source_type,
            raw_id=edge.source_id,
            raw_name=edge.source_name,
            assets=assets,
            apps_by_alias=apps_by_alias,
        )
        target_id = _resolve_graph_endpoint_id(
            node_type=edge.target_type,
            raw_id=edge.target_id,
            raw_name=edge.target_name,
            assets=assets,
            apps_by_alias=apps_by_alias,
        )
        if source_id is None or target_id is None:
            logger.debug(
                "skip dangling topology edge %s:%s -> %s:%s",
                edge.source_type,
                edge.source_id,
                edge.target_type,
                edge.target_id,
            )
            continue
        for endpoint_id, raw_id, raw_name in (
            (source_id, edge.source_id, edge.source_name),
            (target_id, edge.target_id, edge.target_name),
        ):
            if endpoint_id in nodes_by_id:
                continue
            node_type, _, canonical = endpoint_id.partition(":")
            nodes_by_id[endpoint_id] = {
                "id": endpoint_id,
                "name": str(raw_name or raw_id or canonical),
                "category": node_type,
                "node_type": node_type,
                "type_id": canonical,
                "product_line": None,
                "tier": None,
                "asset_id": None,
                "hostname": None,
            }
        links.append(
            {
                "source": source_id,
                "target": target_id,
                "relation_type": edge.relation_type,
                "criticality": edge.criticality,
            }
        )

    clean_focus = focus.strip() if isinstance(focus, str) else ""
    impacted_node_ids: list[str] = []
    impacted_business_lines: list[str] = []
    if clean_focus:
        if clean_focus not in nodes_by_id:
            raise HTTPException(status_code=404, detail="拓扑节点不存在")
        focus_type, _, focus_value = clean_focus.partition(":")
        impact_kwargs: dict[str, Any] = {}
        if focus_type == "host":
            if not focus_value.isdigit():
                raise HTTPException(status_code=404, detail="拓扑节点不存在")
            impact_kwargs["asset_id"] = int(focus_value)
        elif focus_type == "application":
            impact_kwargs["node_type"] = "application"
            impact_kwargs["node_id"] = focus_value
        else:
            impact_kwargs["node_type"] = focus_type
            impact_kwargs["node_id"] = focus_value
        impact = _query_topology_impact_core(db, include_impacted_node_ids=True, **impact_kwargs)
        impacted_node_ids = impact.pop("_impacted_node_ids")
        impacted_business_lines = sorted(
            {
                str(item["product_line"])
                for item in impact["affected_applications"]
                if str(item.get("product_line") or "").strip()
            }
        )

    return {
        "mode": "graph",
        "nodes": list(nodes_by_id.values()),
        "links": links,
        "impacted_node_ids": impacted_node_ids,
        "impacted_business_lines": impacted_business_lines,
        "focus_node_id": clean_focus or None,
        "data_source": "cmdb_dependency_graph",
    }


def _query_topology_impact_core(
    db: Session,
    *,
    include_impacted_node_ids: bool = False,
    asset_id: Optional[int] = None,
    node_id: Optional[str] = None,
    generic_id: Optional[str] = None,
    node_type: Optional[str] = None,
) -> dict[str, Any]:
    """Reverse BFS: ``source depends_on target`` means target failure affects sources."""
    assets, applications, edges = _load_impact_graph_data(db)
    explicit_edge_count = sum(1 for edge in edges if edge.origin == "dependency")
    start = _resolve_impact_start(
        db,
        asset_id=asset_id,
        node_id=node_id,
        generic_id=generic_id,
        node_type=node_type,
        assets=assets,
        applications=applications,
        edges=edges,
    )
    apps_by_alias: dict[str, Application] = {}
    for app in applications:
        for alias in _extended_aliases(app.id, app.code, app.name):
            apps_by_alias.setdefault(alias.casefold(), app)
    users_by_id: dict[int, str] = {}
    user_ids: set[int] = set()
    for app in applications:
        for value in (app.owner_user_id, app.dev_owner_user_id, app.qa_owner_user_id, app.ops_owner_user_id):
            if value is not None:
                user_ids.add(int(value))
    if user_ids:
        for user in db.query(User).filter(User.id.in_(sorted(user_ids))).all():
            users_by_id[int(user.id)] = str(user.username or "")

    affected: dict[str, dict[str, Any]] = {}
    if start.application is not None:
        app = start.application
        tier = canonical_tier(app.tier)
        affected[str(app.id)] = {
            "id": int(app.id),
            "code": app.code,
            "name": app.name,
            **{k: v for k, v in _application_owner_fields(app, users_by_id).items() if k != "id"},
            "tier": tier,
            "tier_label": TIER_LABELS.get(tier, tier),
            "classification": application_class(app.tier),
            "depth": 0,
            "path": [start.display],
            "criticality": "self",
            "via_relation": "self",
        }
    visited: set[tuple[str, str]] = {start.key}
    visited_nodes: dict[tuple[str, str], _ImpactNode] = {start.key: start}
    queue: deque[tuple[_ImpactNode, tuple[str, ...], int]] = deque([(start, (start.display,), 0)])
    traversed = 0
    while queue:
        current, path, depth = queue.popleft()
        current_aliases = current.aliases | {alias.casefold() for alias in current.aliases}
        for edge in edges:
            if edge.target_type != current.node_type:
                continue
            edge_target_aliases = _extended_aliases(edge.target_id, edge.target_name)
            if not (current_aliases & edge_target_aliases):
                continue
            source = _resolve_graph_source(edge, assets=assets, apps_by_alias=apps_by_alias)
            if source.key == current.key:
                continue
            traversed += 1
            next_path = (source.display,) + path
            if source.application is not None:
                app = source.application
                app_key = str(app.id)
                tier = canonical_tier(app.tier)
                candidate = {
                    "id": int(app.id),
                    "code": app.code,
                    "name": app.name,
                    **{k: v for k, v in _application_owner_fields(app, users_by_id).items() if k != "id"},
                    "tier": tier,
                    "tier_label": TIER_LABELS.get(tier, tier),
                    "classification": application_class(app.tier),
                    "depth": depth + 1,
                    "path": list(next_path),
                    "criticality": edge.criticality,
                    "via_relation": edge.relation_type,
                    "via_origin": edge.origin,
                }
                existing = affected.get(app_key)
                if existing is None or candidate["depth"] < existing["depth"]:
                    affected[app_key] = candidate
            if source.key in visited:
                continue
            visited.add(source.key)
            visited_nodes[source.key] = source
            queue.append((source, next_path, depth + 1))

    affected_apps = sorted(
        affected.values(),
        key=lambda item: (0 if item["depth"] == 0 else 1, int(item["depth"]), str(item["code"])),
    )
    highest = max(affected_apps, key=lambda item: TIER_ORDER.get(item["tier"], 0)) if affected_apps else None

    product_map: dict[str, list[dict[str, Any]]] = {}
    for item in affected_apps:
        product_map.setdefault(str(item["product_line"]), []).append(item)
    affected_product_lines: list[dict[str, Any]] = []
    for line in sorted(product_map):
        line_apps = product_map[line]
        line_highest = max(line_apps, key=lambda item: TIER_ORDER.get(item["tier"], 0))
        owners = {
            "business": sorted({str(item["owner_username"]) for item in line_apps if item["owner_username"]}),
            "dev": sorted({str(item["dev_owner_username"]) for item in line_apps if item["dev_owner_username"]}),
            "qa": sorted({str(item["qa_owner_username"]) for item in line_apps if item["qa_owner_username"]}),
            "ops": sorted({str(item["ops_owner_username"]) for item in line_apps if item["ops_owner_username"]}),
        }
        affected_product_lines.append(
            {
                "product_line": line,
                "department": line,
                "application_count": len(line_apps),
                "highest_tier": line_highest["tier"],
                "highest_classification": line_highest["classification"],
                "owners": owners,
                "applications": [
                    {
                        "id": item["id"],
                        "code": item["code"],
                        "name": item["name"],
                        "tier": item["tier"],
                        "depth": item["depth"],
                        "owner_username": item["owner_username"],
                    }
                    for item in sorted(line_apps, key=lambda entry: int(entry["depth"]))
                ],
            }
        )
    result: dict[str, Any] = {
        "node": {
            "type": start.node_type,
            "id": start.canonical_id,
            "name": start.display,
            "asset_id": int(start.asset.id) if start.asset is not None else None,
            "hostname": str(start.asset.hostname) if start.asset is not None else None,
            "resolved": True,
        },
        "affected_applications": affected_apps,
        "affected_product_lines": affected_product_lines,
        "affected_count": len(affected_apps),
        "highest_tier": highest["tier"] if highest is not None else None,
        "highest_classification": highest["classification"] if highest is not None else None,
        "edges_traversed": traversed,
        "edges_total": explicit_edge_count,
        "edges_with_bindings": len(edges),
        "data_source": "cmdb_dependency_graph",
    }
    if include_impacted_node_ids:
        assets_by_id = {int(asset.id): asset for asset in assets}
        result["_impacted_node_ids"] = [
            graph_id
            for node in visited_nodes.values()
            if (graph_id := _impact_node_graph_id(node, assets_by_id=assets_by_id)) is not None
        ]
    return result


def query_topology_impact(
    db: Session,
    *,
    asset_id: Optional[int] = None,
    node_id: Optional[str] = None,
    generic_id: Optional[str] = None,
    node_type: Optional[str] = None,
) -> dict[str, Any]:
    return _query_topology_impact_core(
        db,
        asset_id=asset_id,
        node_id=node_id,
        generic_id=generic_id,
        node_type=node_type,
    )

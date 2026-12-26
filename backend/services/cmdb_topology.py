"""CMDB dependency graph normalization and reverse impact traversal."""

from __future__ import annotations

from collections import deque
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z
from backend.models.bank_platform import Application
from backend.models.infra_ops import CmdbDependency
from backend.qa_gate.gate import application_class

NODE_TYPES = {"application", "middleware", "host", "cluster"}
TYPE_ALIASES = {
    "app": "application",
    "application": "application",
    "middleware": "middleware",
    "redis": "middleware",
    "kafka": "middleware",
    "host": "host",
    "server": "host",
    "node": "host",
    "cluster": "cluster",
}
TIER_ORDER = {"A": 3, "B": 2, "C": 1}


def normalize_node_type(raw: str) -> str:
    value = TYPE_ALIASES.get(str(raw or "").strip().lower())
    if value is None:
        raise ValueError("节点类型只能是 application / middleware / host / cluster")
    return value


def canonical_tier(raw: Optional[str]) -> str:
    return {"A": "A", "TIER1": "A", "1": "A", "B": "B", "TIER2": "B", "2": "B", "C": "C", "TIER3": "C", "3": "C"}.get(
        str(raw or "C").strip().upper(), "C"
    )


def resolve_node(db: Session, node_type: str, node_id: Any) -> tuple[str, list[str], Optional[Application]]:
    """Return canonical id, match aliases, and associated Application (if any)."""
    kind = normalize_node_type(node_type)
    raw = str(node_id).strip()
    if kind != "application":
        return kind, [raw], None
    app_obj = None
    if raw.isdigit():
        app_obj = db.get(Application, int(raw))
    if app_obj is None:
        app_obj = db.query(Application).filter((Application.code == raw) | (Application.name == raw)).first()
    if app_obj is None:
        return kind, [raw], None
    return kind, [str(app_obj.id), app_obj.code, app_obj.name], app_obj


def serialize_dependency(row: CmdbDependency) -> dict[str, Any]:
    return {
        "id": row.id,
        "source_type": row.source_type,
        "source_id": row.source_id,
        "source_name": row.source_name or "",
        "target_type": row.target_type,
        "target_id": row.target_id,
        "target_name": row.target_name or "",
        "relation_type": row.relation_type,
        "criticality": row.criticality,
        "description": row.description or "",
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def query_impact(db: Session, *, node_type: str, node_id: Any) -> dict[str, Any]:
    """Reverse-traverse ``source depends_on target`` edges to find affected upstream apps."""
    edges = db.query(CmdbDependency).order_by(CmdbDependency.id.asc()).all()
    app_aliases: dict[str, list[str]] = {}
    app_objects: dict[str, Application] = {}
    app_by_alias: dict[str, Application] = {}
    for app_obj in db.query(Application).all():
        key = str(app_obj.id)
        aliases = {key, app_obj.code, app_obj.name}
        app_aliases[key] = list(aliases)
        app_objects[key] = app_obj
        for alias in aliases:
            app_by_alias.setdefault(alias, app_obj)

    def resolve_loaded_node(raw_type: str, raw_id: Any) -> tuple[str, list[str], Optional[Application]]:
        kind = normalize_node_type(raw_type)
        raw = str(raw_id).strip()
        if kind != "application":
            return kind, [raw], None
        app_obj = app_objects.get(raw) if raw.isdigit() else None
        if app_obj is None:
            app_obj = app_by_alias.get(raw)
        if app_obj is None:
            return kind, [raw], None
        return kind, app_aliases[str(app_obj.id)], app_obj

    start_type, start_aliases, start_app = resolve_loaded_node(node_type, node_id)
    edges_by_target: dict[tuple[str, str], list[CmdbDependency]] = {}
    for row in edges:
        for target_alias in {row.target_id, row.target_name}:
            edges_by_target.setdefault((row.target_type, target_alias), []).append(row)

    start_names = {str(node_id).strip()}
    if start_app is not None:
        start_names.update(app_aliases[str(start_app.id)])
    start_display = start_app.name if start_app is not None else str(node_id).strip()

    # affected map key: (type, canonical-ish id)
    affected: dict[str, dict[str, Any]] = {}
    if start_type == "application" and start_app is not None:
        key = str(start_app.id)
        tier = canonical_tier(start_app.tier)
        affected[key] = {
            "id": start_app.id,
            "code": start_app.code,
            "name": start_app.name,
            "tier": tier,
            "classification": application_class(start_app.tier),
            "depth": 0,
            "path": [start_app.name],
            "criticality": "self",
        }
    queue: deque[tuple[str, str, tuple[str, ...], int]] = deque(
        [(start_type, str(node_id).strip(), (start_display,), 0)]
    )
    visited_nodes: set[tuple[str, str]] = {(start_type, "|".join(sorted(start_names)))}
    while queue:
        current_type, current_id, path, depth = queue.popleft()
        current_aliases = set(start_names) if depth == 0 else ({current_id} | set(app_aliases.get(current_id, [])))
        candidate_edges: dict[int, CmdbDependency] = {}
        for current_alias in current_aliases:
            for row in edges_by_target.get((current_type, current_alias), ()):
                candidate_edges[int(row.id)] = row
        for row in sorted(candidate_edges.values(), key=lambda edge: int(edge.id)):
            if depth > 0 and row.target_id != current_id and row.target_name != current_id:
                # An application may be referenced by code/name; anchor aliases to its canonical id.
                if row.target_id not in app_aliases.get(current_id, []):
                    continue
            next_type, next_id, next_app = resolve_loaded_node(row.source_type, row.source_id)
            if next_type == "application" and next_app is None:
                # Fall back to source row metadata for manually registered external apps.
                canonical = row.source_name or row.source_id
                app_key = canonical
            elif next_app is not None:
                canonical = str(next_app.id)
                app_key = canonical
            else:
                canonical = next_id
                app_key = canonical
            # Path is root -> ... -> upstream caller; each reverse edge prepends its source.
            next_path = (row.source_name or canonical,) + path
            if next_type == "application":
                tier = canonical_tier(next_app.tier) if next_app is not None else "C"
                existing = affected.get(app_key)
                candidate = {
                    "id": next_app.id if next_app is not None else None,
                    "code": next_app.code if next_app is not None else canonical,
                    "name": next_app.name if next_app is not None else (row.source_name or canonical),
                    "tier": tier,
                    "classification": application_class(next_app.tier) if next_app is not None else "general",
                    "depth": depth + 1,
                    "path": list(next_path),
                    "criticality": row.criticality,
                    "via_relation": row.relation_type,
                }
                if existing is None or candidate["depth"] < existing["depth"]:
                    affected[app_key] = candidate
            if (next_type, canonical) in visited_nodes:
                continue
            visited_nodes.add((next_type, canonical))
            # For non-app intermediate nodes use canonical id; all aliases are matched by name too.
            queue.append((next_type, canonical, tuple(next_path), depth + 1))

    affected_list = sorted(affected.values(), key=lambda x: (-int(x["depth"] == 0), x["depth"], x["code"]))
    highest = max(affected_list, key=lambda x: TIER_ORDER.get(x["tier"], 0)) if affected_list else None
    return {
        "node": {"type": start_type, "id": str(node_id), "name": start_display},
        "affected_applications": affected_list,
        "affected_count": len(affected_list),
        "highest_tier": highest["tier"] if highest else None,
        "highest_classification": highest["classification"] if highest else None,
        "edges_traversed": len(edges),
    }

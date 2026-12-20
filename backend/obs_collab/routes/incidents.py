"""Incident, timeline and responder routes for the observability and collaboration router."""

from __future__ import annotations

import json
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.core.time_utils import utc_now
from backend.models.models import User
from backend.models.obs_collab import (
    ObsAlertRule,
    ObsIncident,
    ObsIncidentResponder,
    ObsIncidentTimeline,
    ObsWikiDoc,
)
from backend.obs_collab.routes.common import (
    INCIDENT_STATUSES,
    SEVERITIES,
    TIMELINE_KINDS,
    _audit,
    _loads,
)
from backend.obs_collab.routes.schemas import (
    IncidentCreate,
    IncidentStatusUpdate,
    PromoteWikiBody,
    ResponderCreate,
    TimelineCreate,
)
from backend.obs_collab.routes.serializers import (
    _serialize_incident,
    _serialize_responder,
    _serialize_timeline,
    _serialize_wiki,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# Incidents & responders
# ---------------------------------------------------------------------------


def _create_incident_row(
    db: Session,
    *,
    title: str,
    severity: str,
    summary: str,
    commander: str,
    owner: str,
    impact: list[str],
    systems: list[str],
    alert_rule_id: Optional[int],
    responders: list[dict[str, str]],
    username: str,
) -> ObsIncident:
    if severity not in SEVERITIES:
        raise HTTPException(status_code=400, detail="事件级别只能是 P1 / P2 / P3 / P4")
    now = utc_now()
    row = ObsIncident(
        code=f"INC-{now:%Y%m%d}-{secrets.token_hex(2).upper()}",
        title=title.strip(),
        severity=severity,
        status="open",
        summary=summary.strip(),
        commander=commander.strip(),
        owner=owner.strip(),
        impact_json=json.dumps([str(x)[:128] for x in impact if str(x).strip()][:20], ensure_ascii=False),
        systems_json=json.dumps([str(x)[:64] for x in systems if str(x).strip()][:20], ensure_ascii=False),
        alert_rule_id=alert_rule_id,
        created_by=username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    db.add(
        ObsIncidentTimeline(
            incident_id=row.id,
            kind="system",
            actor=username,
            text=f"事件已创建：{row.title}（{row.severity}）",
            created_at=now,
        )
    )
    added: set[str] = set()
    for spec in responders[:20]:
        name = str(spec.get("name") or "").strip()[:64]
        if not name or name in added:
            continue
        added.add(name)
        db.add(
            ObsIncidentResponder(
                incident_id=row.id,
                name=name,
                role=str(spec.get("role") or "处置成员")[:64],
                team=str(spec.get("team") or "")[:64],
                state="pending",
            )
        )
    if username not in added:
        db.add(
            ObsIncidentResponder(
                incident_id=row.id,
                name=username,
                role="事件发起人",
                team="",
                state="acked",
                acked_at=now,
            )
        )
    db.flush()
    return row


@router.get("/incidents")
def list_incidents(
    status_filter: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(ObsIncident)
    if status_filter:
        query = query.filter(ObsIncident.status == status_filter)
    if severity:
        query = query.filter(ObsIncident.severity == severity)
    rows = query.order_by(ObsIncident.created_at.desc(), ObsIncident.id.desc()).all()
    return [_serialize_incident(r) for r in rows]


@router.post("/incidents", status_code=status.HTTP_201_CREATED)
def create_incident(
    payload: IncidentCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    if payload.alert_rule_id is not None and db.get(ObsAlertRule, payload.alert_rule_id) is None:
        raise HTTPException(status_code=404, detail="关联的告警规则不存在")
    row = _create_incident_row(
        db,
        title=payload.title,
        severity=payload.severity,
        summary=payload.summary,
        commander=payload.commander,
        owner=payload.owner,
        impact=payload.impact,
        systems=payload.systems,
        alert_rule_id=payload.alert_rule_id,
        responders=payload.responders,
        username=user.username,
    )
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "CREATE_INCIDENT", row.code, f"创建应急事件 {row.title}（{row.severity}）")
    return _serialize_incident(row, detail=True)


@router.get("/incidents/{incident_id}")
def get_incident(
    incident_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    return _serialize_incident(row, detail=True)


@router.post("/incidents/{incident_id}/status")
def update_incident_status(
    incident_id: int,
    payload: IncidentStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    new_status = payload.status.strip().lower()
    if new_status not in INCIDENT_STATUSES:
        raise HTTPException(status_code=400, detail="事件状态只能是 open / investigating / resolved")
    old_status = row.status
    row.status = new_status
    if payload.summary is not None:
        row.summary = payload.summary.strip()
    now = utc_now()
    row.resolved_at = now if new_status == "resolved" else None
    row.updated_at = now
    if new_status != old_status:
        label = {"open": "重新打开", "investigating": "进入处置中", "resolved": "确认恢复并关闭"}[new_status]
        db.add(
            ObsIncidentTimeline(
                incident_id=row.id,
                kind="system",
                actor=user.username,
                text=f"事件状态由 {old_status} 变更为 {new_status}（{label}）",
                created_at=now,
            )
        )
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "UPDATE_INCIDENT_STATUS", row.code, f"{old_status} → {new_status}")
    return _serialize_incident(row, detail=True)


@router.post("/incidents/{incident_id}/timeline", status_code=status.HTTP_201_CREATED)
def add_incident_timeline(
    incident_id: int,
    payload: TimelineCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    kind = payload.kind if payload.kind in TIMELINE_KINDS else "human"
    entry = ObsIncidentTimeline(
        incident_id=row.id, kind=kind, actor=user.username, text=payload.text.strip(), created_at=utc_now()
    )
    row.updated_at = utc_now()
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return _serialize_timeline(entry)


@router.post("/incidents/{incident_id}/responders", status_code=status.HTTP_201_CREATED)
def add_incident_responder(
    incident_id: int,
    payload: ResponderCreate,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    responder = ObsIncidentResponder(
        incident_id=row.id,
        name=payload.name.strip(),
        role=payload.role.strip() or "处置成员",
        team=payload.team.strip(),
        state="pending",
    )
    db.add(responder)
    db.commit()
    db.refresh(responder)
    return _serialize_responder(responder)


@router.post("/incidents/{incident_id}/responders/{responder_id}/ack")
def ack_incident_responder(
    incident_id: int,
    responder_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    responder = db.get(ObsIncidentResponder, responder_id)
    if responder is None or responder.incident_id != row.id:
        raise HTTPException(status_code=404, detail="处置成员不存在")
    if responder.state != "acked":
        now = utc_now()
        responder.state = "acked"
        responder.acked_at = now
        row.updated_at = now
        db.add(
            ObsIncidentTimeline(
                incident_id=row.id,
                kind="human",
                actor=user.username,
                text=f"{responder.name}（{responder.role}）已确认响应并加入处置",
                created_at=now,
            )
        )
    db.commit()
    db.refresh(responder)
    return _serialize_responder(responder)


@router.post("/incidents/{incident_id}/promote-to-wiki")
def promote_incident_to_wiki(
    incident_id: int,
    request: Request,
    response: Response,
    payload: Optional[PromoteWikiBody] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """告警/事件一键沉淀为复盘 Wiki 文档（幂等：已沉淀时返回原文档）。"""
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    if row.promoted_wiki_id:
        existing = db.get(ObsWikiDoc, row.promoted_wiki_id)
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return {
                "incident": _serialize_incident(row, detail=True),
                "wiki_doc": _serialize_wiki(existing),
                "created": False,
            }
    body = payload or PromoteWikiBody()
    now = utc_now()
    title = (body.title or f"[故障复盘] {row.title}").strip()[:200]
    systems = _loads(row.systems_json, [])
    impact = _loads(row.impact_json, [])
    lines = [
        f"# {title}",
        "",
        "## 基本信息",
        f"- 事件编号：`{row.code}`",
        f"- 严重级别：`{row.severity}`",
        f"- 当前状态：`{row.status}`",
        f"- 处置指挥：{row.commander or '—'}",
        f"- 责任人：{row.owner or '—'}",
        f"- 影响系统：{', '.join(systems) if systems else '—'}",
        f"- 影响业务：{', '.join(impact) if impact else '—'}",
        "",
        "## 事件摘要",
        row.summary or "（暂无摘要）",
        "",
        "## 处置时间线",
    ]
    for item in row.timeline:
        lines.append(f"- `{item.created_at:%Y-%m-%d %H:%M}` [{item.kind}] {item.actor or '系统'}：{item.text}")
    lines += ["", "## 响应人员"]
    for resp in row.responders:
        acked = f"已响应（{resp.acked_at:%H:%M}）" if resp.acked_at else "待响应"
        lines.append(f"- {resp.name} · {resp.role} · {resp.team or '—'} · {acked}")
    if body.extra_notes.strip():
        lines += ["", "## 复盘补充与改进项", body.extra_notes.strip()]
    doc = ObsWikiDoc(
        title=title,
        category="postmortem",
        tags_json=json.dumps([row.severity, *systems][:12], ensure_ascii=False),
        summary=(row.summary or row.title)[:500],
        content_md="\n".join(lines),
        source_incident_id=row.id,
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(doc)
    db.flush()
    row.promoted_wiki_id = doc.id
    row.updated_at = now
    db.add(
        ObsIncidentTimeline(
            incident_id=row.id,
            kind="system",
            actor=user.username,
            text=f"已沉淀为 Wiki 复盘文档 #{doc.id}《{doc.title}》",
            created_at=now,
        )
    )
    db.commit()
    db.refresh(doc)
    db.refresh(row)
    _audit(db, user, request, "PROMOTE_INCIDENT_WIKI", row.code, f"事件沉淀为 Wiki 文档 #{doc.id}《{doc.title}》")
    response.status_code = status.HTTP_201_CREATED
    return {"incident": _serialize_incident(row, detail=True), "wiki_doc": _serialize_wiki(doc), "created": True}

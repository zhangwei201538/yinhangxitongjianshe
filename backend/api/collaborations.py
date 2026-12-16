import json
import re
from typing import Dict, Iterable, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.permissions import assert_app_role, get_user_authorized_app_ids
from backend.api.wiki import make_unique_wiki_slug, serialize_wiki_page
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import (
    AlertCollaboration,
    AppServer,
    Application,
    CollaborationComment,
    Notification,
    WikiPage,
)
from backend.models.models import AlertEvent, User
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/collaborations", tags=["监控告警协同 (Collaborations)"])
notifications_router = APIRouter(prefix="/notifications", tags=["站内消息通知 (Notifications)"])

COLLAB_STATUSES = {"open", "investigating", "resolved"}
COLLAB_SEVERITIES = {"info", "warning", "critical"}
COLLAB_WRITE_ROLES = {"dev", "qa", "ops"}
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.-])@([A-Za-z0-9_.-]{2,64})")


def extract_mentions(text: str) -> List[str]:
    if not text:
        return []
    seen = set()
    result: List[str] = []
    for match in _MENTION_RE.finditer(text):
        uname = match.group(1)
        if uname not in seen:
            seen.add(uname)
            result.append(uname)
    return result


def _dispatch_mention_notifications(
    db: Session,
    *,
    mentioned_usernames: List[str],
    collab: AlertCollaboration,
    actor_username: str,
    snippet: str,
) -> tuple[List[str], List[int]]:
    if not mentioned_usernames:
        return [], []
    users = (
        db.query(User)
        .filter(User.username.in_(mentioned_usernames), User.is_active == True)  # noqa: E712
        .all()
    )
    user_by_name = {u.username: u for u in users}
    matched_names: List[str] = []
    notified_ids: List[int] = []
    now = utc_now()
    for uname in mentioned_usernames:
        target_user = user_by_name.get(uname)
        if not target_user:
            continue
        if target_user.role != "admin":
            allowed_app_ids = get_user_authorized_app_ids(db, target_user)
            if collab.app_id not in allowed_app_ids:
                continue
        matched_names.append(uname)
        notified_ids.append(target_user.id)
        db.add(
            Notification(
                user_id=target_user.id,
                category="mention",
                title=f"{actor_username} 在告警协同「{collab.title}」中 @了你",
                content=(snippet or "")[:1000],
                link_path=f"/monitor-collab?collab={collab.id}",
                is_read=False,
                created_at=now,
            )
        )
    return matched_names, notified_ids


def _load_user_map(db: Session, user_ids: Iterable[Optional[int]]) -> Dict[int, User]:
    ids = list({uid for uid in user_ids if uid is not None})
    if not ids:
        return {}
    return {u.id: u for u in db.query(User).filter(User.id.in_(ids)).all()}


def _load_app_map(db: Session, app_ids: Iterable[int]) -> Dict[int, Application]:
    ids = list(set(app_ids))
    if not ids:
        return {}
    return {a.id: a for a in db.query(Application).filter(Application.id.in_(ids)).all()}


def _serialize_comment(comment: CollaborationComment, user_map: Dict[int, User]) -> dict:
    author = user_map.get(comment.author_user_id) if comment.author_user_id else None
    try:
        mentions = json.loads(comment.mentions_json or "[]")
        if not isinstance(mentions, list):
            mentions = []
    except Exception:
        mentions = []
    return {
        "id": comment.id,
        "collaboration_id": comment.collaboration_id,
        "author_user_id": comment.author_user_id,
        "author_username": author.username if author else "",
        "content": comment.content,
        "mentions": mentions,
        "created_at": utc_iso_z(comment.created_at),
    }


def _serialize_collaboration(
    collab: AlertCollaboration,
    app_map: Dict[int, Application],
    user_map: Dict[int, User],
    *,
    include_comments: bool = False,
    alert_event: Optional[AlertEvent] = None,
) -> dict:
    app_obj = app_map.get(collab.app_id)
    assignee = user_map.get(collab.assignee_user_id) if collab.assignee_user_id else None
    data = {
        "id": collab.id,
        "app_id": collab.app_id,
        "app_code": app_obj.code if app_obj else "",
        "app_name": app_obj.name if app_obj else "",
        "alert_event_id": collab.alert_event_id,
        "title": collab.title,
        "severity": collab.severity,
        "status": collab.status,
        "summary": collab.summary or "",
        "assignee_user_id": collab.assignee_user_id,
        "assignee_username": assignee.username if assignee else "",
        "created_by": collab.created_by or "",
        "promoted_wiki_id": collab.promoted_wiki_id,
        "comment_count": len(collab.comments),
        "created_at": utc_iso_z(collab.created_at),
        "updated_at": utc_iso_z(collab.updated_at),
    }
    if include_comments:
        data["comments"] = [_serialize_comment(c, user_map) for c in collab.comments]
    if alert_event is not None:
        data["alert_event"] = {
            "id": alert_event.id,
            "rule_name": alert_event.rule_name,
            "hostname": alert_event.hostname,
            "severity": alert_event.severity,
            "metric": alert_event.metric,
            "current_value": alert_event.current_value,
            "threshold": alert_event.threshold,
            "message": alert_event.message,
            "status": alert_event.status,
            "fired_at": utc_iso_z(alert_event.fired_at),
        }
    return data


def _serialize_notification(notif: Notification) -> dict:
    return {
        "id": notif.id,
        "user_id": notif.user_id,
        "category": notif.category,
        "title": notif.title,
        "content": notif.content or "",
        "link_path": notif.link_path or "",
        "is_read": bool(notif.is_read),
        "created_at": utc_iso_z(notif.created_at),
    }


# ---- Schemas ---------------------------------------------------------------------------------

class CollaborationCreate(BaseModel):
    app_id: Optional[int] = None
    alert_event_id: Optional[int] = None
    title: Optional[str] = Field(None, max_length=200)
    severity: Optional[str] = Field(None, max_length=32)
    summary: str = Field("", max_length=4000)
    assignee_user_id: Optional[int] = None


class CollaborationCommentCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)


class CollaborationStatusUpdate(BaseModel):
    status: str = Field(..., min_length=2, max_length=32)
    summary: Optional[str] = Field(None, max_length=4000)
    assignee_user_id: Optional[int] = None


class PromoteToWikiBody(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    parent_id: Optional[int] = None
    extra_notes: str = Field("", max_length=10000)


# ---- Collaboration Endpoints -----------------------------------------------------------------

@router.get("")
def list_collaborations(
    app_id: Optional[int] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = Query(None),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(AlertCollaboration)
    if app_id is not None:
        assert_app_role(db, current_user, app_id)
        query = query.filter(AlertCollaboration.app_id == app_id)
    else:
        auth_app_ids = get_user_authorized_app_ids(db, current_user)
        if auth_app_ids is not None:
            if not auth_app_ids:
                if wants_paging(page, page_size):
                    return paged_envelope([], page or 1, page_size or 20, 0)
                return []
            query = query.filter(AlertCollaboration.app_id.in_(auth_app_ids))

    if status_filter:
        st = status_filter.strip().lower()
        if st not in COLLAB_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的协同状态: {status_filter}",
            )
        query = query.filter(AlertCollaboration.status == st)

    if severity:
        sev = severity.strip().lower()
        if sev not in COLLAB_SEVERITIES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的告警级别: {severity}",
            )
        query = query.filter(AlertCollaboration.severity == sev)

    query = query.order_by(AlertCollaboration.created_at.desc(), AlertCollaboration.id.desc())
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(query, current_page, size)
        app_map = _load_app_map(db, [r.app_id for r in rows])
        user_map = _load_user_map(db, [r.assignee_user_id for r in rows])
        return paged_envelope(
            [_serialize_collaboration(r, app_map, user_map) for r in rows], current_page, size, total
        )
    rows = query.all()
    app_map = _load_app_map(db, [r.app_id for r in rows])
    user_map = _load_user_map(db, [r.assignee_user_id for r in rows])
    return [_serialize_collaboration(r, app_map, user_map) for r in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_collaboration(
    payload: CollaborationCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    alert_ev: Optional[AlertEvent] = None
    if payload.alert_event_id is not None:
        alert_ev = db.query(AlertEvent).filter(AlertEvent.id == payload.alert_event_id).first()
        if not alert_ev:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联告警事件不存在")

    app_id = payload.app_id
    if app_id is None and alert_ev is not None and alert_ev.asset_id is not None:
        binding = db.query(AppServer).filter(AppServer.server_id == alert_ev.asset_id).first()
        if binding:
            app_id = binding.app_id
    if app_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请指定协同单所属应用 (app_id)",
        )

    assert_app_role(db, current_user, app_id)
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if not app_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    title = (payload.title or "").strip()
    if not title:
        if alert_ev is not None:
            host_part = f"[{alert_ev.hostname}] " if alert_ev.hostname else ""
            title = f"{host_part}{alert_ev.rule_name}"[:200]
        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="协同标题不能为空")

    severity = (payload.severity or (alert_ev.severity if alert_ev else "warning")).strip().lower()
    if severity not in COLLAB_SEVERITIES:
        severity = "warning"

    summary = (payload.summary or "").strip()
    if not summary and alert_ev is not None:
        summary = alert_ev.message or ""

    if payload.assignee_user_id is not None:
        assignee = db.query(User).filter(User.id == payload.assignee_user_id).first()
        if not assignee:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定处理人不存在")

    # Viewer can read collaborations but must not open one.
    assert_app_role(db, current_user, app_id, allowed_roles=COLLAB_WRITE_ROLES)

    now = utc_now()
    collab = AlertCollaboration(
        app_id=app_id,
        alert_event_id=alert_ev.id if alert_ev else None,
        title=title,
        severity=severity,
        status="open",
        summary=summary,
        assignee_user_id=payload.assignee_user_id,
        created_by=current_user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(collab)
    db.flush()

    mentions = extract_mentions(f"{title}\n{summary}")
    matched_names, _ = _dispatch_mention_notifications(
        db,
        mentioned_usernames=mentions,
        collab=collab,
        actor_username=current_user.username,
        snippet=summary or title,
    )
    db.commit()
    db.refresh(collab)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="COLLABORATION",
        action="create_collaboration",
        target=f"app:{app_obj.code}/collab:{collab.id}",
        detail=f"alert_event_id={collab.alert_event_id}, mentions={matched_names}",
        client_ip=client_ip,
    )

    user_map = _load_user_map(db, [collab.assignee_user_id])
    res = _serialize_collaboration(
        collab,
        {app_obj.id: app_obj},
        user_map,
        include_comments=True,
        alert_event=alert_ev,
    )
    res["mentions"] = matched_names
    return res


@router.get("/{collab_id}")
def get_collaboration(
    collab_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    collab = db.query(AlertCollaboration).filter(AlertCollaboration.id == collab_id).first()
    if not collab:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="告警协同单不存在")
    assert_app_role(db, current_user, collab.app_id, allowed_roles={"dev", "qa", "ops"})

    app_map = _load_app_map(db, [collab.app_id])
    user_ids = [collab.assignee_user_id] + [c.author_user_id for c in collab.comments]
    user_map = _load_user_map(db, user_ids)
    alert_ev = (
        db.query(AlertEvent).filter(AlertEvent.id == collab.alert_event_id).first()
        if collab.alert_event_id
        else None
    )
    return _serialize_collaboration(
        collab, app_map, user_map, include_comments=True, alert_event=alert_ev
    )


@router.post("/{collab_id}/comments", status_code=status.HTTP_201_CREATED)
def add_collaboration_comment(
    collab_id: int,
    payload: CollaborationCommentCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    collab = db.query(AlertCollaboration).filter(AlertCollaboration.id == collab_id).first()
    if not collab:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="告警协同单不存在")
    assert_app_role(db, current_user, collab.app_id, allowed_roles={"dev", "qa", "ops"})

    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="评论内容不能为空")

    raw_mentions = extract_mentions(content)
    matched_names, notified_ids = _dispatch_mention_notifications(
        db,
        mentioned_usernames=raw_mentions,
        collab=collab,
        actor_username=current_user.username,
        snippet=content,
    )

    now = utc_now()
    comment = CollaborationComment(
        collaboration_id=collab.id,
        author_user_id=current_user.id,
        content=content,
        mentions_json=json.dumps(matched_names, ensure_ascii=False),
        created_at=now,
    )
    collab.updated_at = now
    db.add(comment)
    db.commit()
    db.refresh(comment)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="COLLABORATION",
        action="comment_collaboration",
        target=f"collab:{collab.id}",
        detail=f"comment_id={comment.id}, mentions={matched_names}",
        client_ip=client_ip,
    )

    res = _serialize_comment(comment, {current_user.id: current_user})
    res["notified_user_ids"] = notified_ids
    return res


@router.patch("/{collab_id}/status")
def update_collaboration_status(
    collab_id: int,
    payload: CollaborationStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    collab = db.query(AlertCollaboration).filter(AlertCollaboration.id == collab_id).first()
    if not collab:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="告警协同单不存在")
    assert_app_role(db, current_user, collab.app_id, allowed_roles={"dev", "qa", "ops"})

    new_status = payload.status.strip().lower()
    if new_status not in COLLAB_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的协同状态: {payload.status}，允许值: open, investigating, resolved",
        )

    collab.status = new_status
    if payload.summary is not None:
        collab.summary = payload.summary.strip()
    if payload.assignee_user_id is not None:
        assignee = db.query(User).filter(User.id == payload.assignee_user_id).first()
        if not assignee:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定处理人不存在")
        collab.assignee_user_id = payload.assignee_user_id
    collab.updated_at = utc_now()
    db.commit()
    db.refresh(collab)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="COLLABORATION",
        action="update_collaboration_status",
        target=f"collab:{collab.id}",
        detail=f"status={collab.status}",
        client_ip=client_ip,
    )

    app_map = _load_app_map(db, [collab.app_id])
    user_map = _load_user_map(db, [collab.assignee_user_id])
    return _serialize_collaboration(collab, app_map, user_map)


@router.post("/{collab_id}/promote-to-wiki", status_code=status.HTTP_201_CREATED)
def promote_collaboration_to_wiki(
    collab_id: int,
    request: Request,
    payload: Optional[PromoteToWikiBody] = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    collab = db.query(AlertCollaboration).filter(AlertCollaboration.id == collab_id).first()
    if not collab:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="告警协同单不存在")
    assert_app_role(db, current_user, collab.app_id, allowed_roles={"dev", "qa", "ops"})

    body = payload or PromoteToWikiBody()
    if body.parent_id is not None:
        parent = (
            db.query(WikiPage)
            .filter(WikiPage.id == body.parent_id, WikiPage.app_id == collab.app_id)
            .first()
        )
        if not parent:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="父页面不存在或不属于同一应用",
            )

    alert_ev = (
        db.query(AlertEvent).filter(AlertEvent.id == collab.alert_event_id).first()
        if collab.alert_event_id
        else None
    )
    user_map = _load_user_map(db, [c.author_user_id for c in collab.comments])

    page_title = (body.title or f"[故障复盘] {collab.title}").strip()[:200]
    lines = [
        f"# {page_title}",
        "",
        "## 基本信息",
        f"- 协同单 ID: `#{collab.id}`",
        f"- 严重级别: `{collab.severity}`",
        f"- 发起人: `{collab.created_by}`",
        f"- 沉淀人: `{current_user.username}`",
    ]
    if alert_ev is not None:
        lines.extend(
            [
                f"- 关联告警规则: `{alert_ev.rule_name}`",
                f"- 告警主机: `{alert_ev.hostname}`",
                f"- 触发指标: `{alert_ev.metric}` = `{alert_ev.current_value}` (阈值 `{alert_ev.threshold}`)",
                f"- 原始告警: {alert_ev.message}",
            ]
        )

    lines.extend(["", "## 故障摘要", collab.summary or "（无）", "", "## 协同排障记录"])
    if collab.comments:
        for idx, c in enumerate(collab.comments, start=1):
            author = user_map.get(c.author_user_id) if c.author_user_id else None
            author_name = author.username if author else "unknown"
            ts = utc_iso_z(c.created_at) or ""
            lines.append(f"{idx}. **{author_name}** ({ts}): {c.content}")
    else:
        lines.append("（暂无协同评论）")

    if body.extra_notes and body.extra_notes.strip():
        lines.extend(["", "## 根因结论与改进措施", body.extra_notes.strip()])

    now = utc_now()
    slug = make_unique_wiki_slug(db, collab.app_id, f"postmortem-collab-{collab.id}", page_title)
    wiki_page = WikiPage(
        app_id=collab.app_id,
        parent_id=body.parent_id,
        title=page_title,
        slug=slug,
        category="postmortem",
        content_md="\n".join(lines),
        version=1,
        updated_by=current_user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(wiki_page)
    db.flush()

    collab.promoted_wiki_id = wiki_page.id
    collab.status = "resolved"
    collab.updated_at = now
    db.commit()
    db.refresh(wiki_page)
    db.refresh(collab)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="COLLABORATION",
        action="promote_collaboration_to_wiki",
        target=f"collab:{collab.id}->wiki:{wiki_page.id}",
        detail=f"app_id={collab.app_id}, slug={wiki_page.slug}",
        client_ip=client_ip,
    )

    return {
        "collaboration_id": collab.id,
        "status": collab.status,
        "promoted_wiki_id": wiki_page.id,
        "wiki_page": serialize_wiki_page(wiki_page),
    }


# ---- Notifications Endpoints -----------------------------------------------------------------

@notifications_router.get("")
def list_my_notifications(
    unread_only: bool = Query(False),
    category: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    base_q = db.query(Notification).filter(Notification.user_id == current_user.id)
    unread_count = base_q.filter(Notification.is_read == False).count()  # noqa: E712

    q = base_q
    if unread_only:
        q = q.filter(Notification.is_read == False)  # noqa: E712
    if category:
        q = q.filter(Notification.category == category.strip().lower())

    total = q.count()
    items = (
        q.order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit)
        .all()
    )
    return {
        "unread_count": unread_count,
        "total": total,
        "items": [_serialize_notification(n) for n in items],
    }


@notifications_router.post("/read-all")
def mark_all_notifications_read(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    updated = (
        db.query(Notification)
        .filter(Notification.user_id == current_user.id, Notification.is_read == False)  # noqa: E712
        .update({"is_read": True}, synchronize_session=False)
    )
    db.commit()
    return {"marked_read": int(updated or 0)}


@notifications_router.post("/{notif_id}/read")
def mark_notification_read(
    notif_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    notif = (
        db.query(Notification)
        .filter(Notification.id == notif_id, Notification.user_id == current_user.id)
        .first()
    )
    if not notif:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="站内通知不存在")
    notif.is_read = True
    db.commit()
    db.refresh(notif)
    return _serialize_notification(notif)

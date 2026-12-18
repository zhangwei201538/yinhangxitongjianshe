import re
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.api.permissions import assert_app_role
from backend.core.config import BASE_DIR, settings
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, wants_paging
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application, WikiImage, WikiPage, WikiPageVersion
from backend.models.models import User
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/wiki", tags=["独立业务 Wiki (App Wiki)"])

WIKI_CATEGORIES = {"overview", "api", "deploy", "runbook", "postmortem"}
WIKI_WRITE_ROLES = {"dev", "qa", "ops"}

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9\-]+")

MAX_WIKI_IMAGE_BYTES = 5 * 1024 * 1024
_IMAGE_NAME_RE = re.compile(r"^[0-9a-f]{16}\.(png|jpg|webp|svg)$")
# Type is decided by the bytes: (extension, content type).
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"


def _image_type(data: bytes) -> Optional[tuple[str, str]]:
    if data.startswith(_PNG_MAGIC):
        return "png", "image/png"
    if data.startswith(_JPEG_MAGIC):
        return "jpg", "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    head = data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return "svg", "image/svg+xml"
    return None


def _uploads_root() -> Path:
    """Resolved at call time so the configured (or test) upload directory always wins."""
    return Path(getattr(settings, "UPLOAD_DIR", Path(BASE_DIR) / "data" / "uploads"))


def _image_dir(app_id: int, page_id: int) -> Path:
    return _uploads_root() / "wiki" / str(app_id) / str(page_id)


def make_unique_wiki_slug(db: Session, app_id: int, raw_slug: Optional[str], title: str) -> str:
    base = (raw_slug or title or "page").strip().lower()
    base = _SLUG_CLEAN_RE.sub("-", base).strip("-")
    if not base:
        base = f"page-{uuid.uuid4().hex[:8]}"
    base = base[:120]

    candidate = base
    idx = 1
    while (
        db.query(WikiPage.id)
        .filter(WikiPage.app_id == app_id, WikiPage.slug == candidate)
        .first()
        is not None
    ):
        idx += 1
        candidate = f"{base}-{idx}"
    return candidate


def serialize_wiki_page(page: WikiPage, *, include_content: bool = True) -> dict:
    data = {
        "id": page.id,
        "app_id": page.app_id,
        "parent_id": page.parent_id,
        "title": page.title,
        "slug": page.slug,
        "category": page.category,
        "version": page.version,
        "content_size": len(page.content_md or ""),
        "updated_by": page.updated_by or "",
        "created_at": utc_iso_z(page.created_at),
        "updated_at": utc_iso_z(page.updated_at),
    }
    if include_content:
        data["content_md"] = page.content_md or ""
    return data


def _record_version(db: Session, page: WikiPage, *, created_at=None) -> None:
    """Keep an immutable snapshot of the page's current content as its current version."""
    content = page.content_md or ""
    db.add(
        WikiPageVersion(
            page_id=page.id,
            app_id=page.app_id,
            version=page.version,
            title=page.title,
            content_md=content,
            content_size=len(content),
            updated_by=page.updated_by or "",
            created_at=created_at or utc_now(),
        )
    )


def _load_wiki_page(db: Session, page_id: int) -> WikiPage:
    page = db.query(WikiPage).filter(WikiPage.id == page_id).first()
    if not page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wiki 页面不存在")
    return page


def _assert_no_parent_cycle(db: Session, page: WikiPage, new_parent: WikiPage) -> None:
    """Walking up from the proposed parent must never reach the page itself."""
    cursor: Optional[WikiPage] = new_parent
    visited = {page.id}
    while cursor is not None:
        if cursor.id in visited:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="父页面选择会造成循环引用：不能把页面移动到它自己或它的子页面之下",
            )
        visited.add(cursor.id)
        cursor = (
            db.query(WikiPage).filter(WikiPage.id == cursor.parent_id).first()
            if cursor.parent_id is not None
            else None
        )


def _build_wiki_tree(pages: List[WikiPage]) -> List[dict]:
    nodes: Dict[int, dict] = {}
    for page in pages:
        item = serialize_wiki_page(page, include_content=False)
        item["children"] = []
        nodes[page.id] = item

    roots: List[dict] = []
    for page in pages:
        node = nodes[page.id]
        if page.parent_id and page.parent_id in nodes and page.parent_id != page.id:
            nodes[page.parent_id]["children"].append(node)
        else:
            roots.append(node)
    return roots


class WikiPageCreate(BaseModel):
    app_id: int
    parent_id: Optional[int] = None
    title: str = Field(..., min_length=1, max_length=200)
    slug: Optional[str] = Field(None, max_length=160)
    category: str = Field("overview", max_length=32)
    content_md: str = Field("", max_length=200000)


class WikiPageUpdate(BaseModel):
    parent_id: Optional[int] = None
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    slug: Optional[str] = Field(None, max_length=160)
    category: Optional[str] = Field(None, max_length=32)
    content_md: Optional[str] = Field(None, max_length=200000)


@router.get("")
def list_wiki_pages(
    app_id: int = Query(..., description="目标应用 ID"),
    q: Optional[str] = Query(None, description="全文检索关键词（匹配标题与正文）"),
    category: Optional[str] = Query(None, description="页面分类筛选"),
    view: str = Query("list", description="返回形态: list | tree"),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id)
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if not app_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    query = db.query(WikiPage).filter(WikiPage.app_id == app_id)
    if category:
        cat = category.strip().lower()
        if cat not in WIKI_CATEGORIES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的 Wiki 分类: {category}",
            )
        query = query.filter(WikiPage.category == cat)

    keyword = (q or "").strip()
    if keyword:
        pattern = f"%{keyword}%"
        query = query.filter(
            or_(
                WikiPage.title.ilike(pattern),
                WikiPage.content_md.ilike(pattern),
            )
        )

    pages = query.order_by(WikiPage.updated_at.desc(), WikiPage.id.desc()).all()
    if view.strip().lower() == "tree":
        return {
            "app_id": app_id,
            "view": "tree",
            "total": len(pages),
            "items": _build_wiki_tree(pages),
        }
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        start = (current_page - 1) * size
        return paged_envelope(
            [serialize_wiki_page(p) for p in pages[start : start + size]], current_page, size, len(pages)
        )
    return {
        "app_id": app_id,
        "view": "list",
        "total": len(pages),
        "items": [serialize_wiki_page(p) for p in pages],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_wiki_page(
    payload: WikiPageCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, payload.app_id, allowed_roles=WIKI_WRITE_ROLES)
    app_obj = db.query(Application).filter(Application.id == payload.app_id).first()
    if not app_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    cat = payload.category.strip().lower()
    if cat not in WIKI_CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的 Wiki 分类: {payload.category}，允许值: {', '.join(sorted(WIKI_CATEGORIES))}",
        )

    if payload.parent_id is not None:
        parent = (
            db.query(WikiPage)
            .filter(WikiPage.id == payload.parent_id, WikiPage.app_id == payload.app_id)
            .first()
        )
        if not parent:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="父页面不存在或不属于同一应用",
            )

    now = utc_now()
    slug = make_unique_wiki_slug(db, payload.app_id, payload.slug, payload.title)
    page = WikiPage(
        app_id=payload.app_id,
        parent_id=payload.parent_id,
        title=payload.title.strip(),
        slug=slug,
        category=cat,
        content_md=payload.content_md or "",
        version=1,
        updated_by=current_user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(page)
    db.flush()
    _record_version(db, page, created_at=now)
    db.commit()
    db.refresh(page)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="WIKI",
        action="create_wiki_page",
        target=f"app:{app_obj.code}/wiki:{page.slug}",
        detail=f"page_id={page.id}, category={page.category}, title={page.title}",
        client_ip=client_ip,
        app_id=page.app_id,
    )
    return serialize_wiki_page(page)


@router.get("/{page_id}")
def get_wiki_page(
    page_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page = db.query(WikiPage).filter(WikiPage.id == page_id).first()
    if not page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wiki 页面不存在")
    assert_app_role(db, current_user, page.app_id)
    return serialize_wiki_page(page)


@router.put("/{page_id}")
def update_wiki_page(
    page_id: int,
    payload: WikiPageUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page = db.query(WikiPage).filter(WikiPage.id == page_id).first()
    if not page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wiki 页面不存在")
    assert_app_role(db, current_user, page.app_id, allowed_roles=WIKI_WRITE_ROLES)

    if payload.category is not None:
        cat = payload.category.strip().lower()
        if cat not in WIKI_CATEGORIES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的 Wiki 分类: {payload.category}",
            )
        page.category = cat

    if "parent_id" in payload.model_fields_set:
        # An explicit null moves the page to the root; leaving the field out keeps the parent.
        if payload.parent_id is None:
            page.parent_id = None
        else:
            if payload.parent_id == page.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="父页面不能指向自身",
                )
            parent = (
                db.query(WikiPage)
                .filter(WikiPage.id == payload.parent_id, WikiPage.app_id == page.app_id)
                .first()
            )
            if not parent:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="父页面不存在或不属于同一应用",
                )
            _assert_no_parent_cycle(db, page, parent)
            page.parent_id = payload.parent_id

    if payload.title is not None:
        page.title = payload.title.strip()
    if payload.content_md is not None:
        page.content_md = payload.content_md
    if payload.slug is not None and payload.slug.strip() != page.slug:
        page.slug = make_unique_wiki_slug(db, page.app_id, payload.slug, page.title)

    page.version = (page.version or 1) + 1
    page.updated_by = current_user.username
    page.updated_at = utc_now()
    _record_version(db, page, created_at=page.updated_at)
    db.commit()
    db.refresh(page)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="WIKI",
        action="update_wiki_page",
        target=f"app_id:{page.app_id}/wiki:{page.slug}",
        detail=f"page_id={page.id}, version={page.version}",
        client_ip=client_ip,
        app_id=page.app_id,
    )
    return serialize_wiki_page(page)


@router.delete("/{page_id}")
def delete_wiki_page(
    page_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page = db.query(WikiPage).filter(WikiPage.id == page_id).first()
    if not page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wiki 页面不存在")
    assert_app_role(db, current_user, page.app_id, allowed_roles=WIKI_WRITE_ROLES)

    slug = page.slug
    app_id = page.app_id
    db.delete(page)
    db.commit()

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="WIKI",
        action="delete_wiki_page",
        target=f"app_id:{app_id}/wiki:{slug}",
        detail=f"deleted page_id={page_id}",
        client_ip=client_ip,
        app_id=app_id,
    )
    return {"deleted": True, "id": page_id}


# ---- Version history -------------------------------------------------------------------------


@router.get("/{page_id}/versions")
def list_wiki_page_versions(
    page_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page = _load_wiki_page(db, page_id)
    assert_app_role(db, current_user, page.app_id)
    rows = (
        db.query(WikiPageVersion)
        .filter(WikiPageVersion.page_id == page.id)
        .order_by(WikiPageVersion.version.desc())
        .all()
    )
    return [
        {
            "version": row.version,
            "title": row.title,
            "updated_by": row.updated_by or "",
            "created_at": utc_iso_z(row.created_at),
            "content_size": row.content_size,
        }
        for row in rows
    ]


@router.get("/{page_id}/versions/{version}")
def get_wiki_page_version(
    page_id: int,
    version: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page = _load_wiki_page(db, page_id)
    assert_app_role(db, current_user, page.app_id)
    row = (
        db.query(WikiPageVersion)
        .filter(WikiPageVersion.page_id == page.id, WikiPageVersion.version == version)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该版本不存在")
    return {
        "page_id": row.page_id,
        "version": row.version,
        "title": row.title,
        "content_md": row.content_md or "",
        "content_size": row.content_size,
        "updated_by": row.updated_by or "",
        "created_at": utc_iso_z(row.created_at),
    }


@router.post("/{page_id}/versions/{version}/restore")
def restore_wiki_page_version(
    page_id: int,
    version: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Bring an old version back as a new version; history is never rewritten."""
    page = _load_wiki_page(db, page_id)
    assert_app_role(db, current_user, page.app_id, allowed_roles=WIKI_WRITE_ROLES)
    row = (
        db.query(WikiPageVersion)
        .filter(WikiPageVersion.page_id == page.id, WikiPageVersion.version == version)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该版本不存在")

    page.title = row.title
    page.content_md = row.content_md or ""
    page.version = (page.version or 1) + 1
    page.updated_by = current_user.username
    page.updated_at = utc_now()
    _record_version(db, page, created_at=page.updated_at)
    db.commit()
    db.refresh(page)

    record_audit(
        db,
        username=current_user.username,
        module="WIKI",
        action="restore_wiki_version",
        target=f"app:{page.app_id}/wiki:{page.slug}",
        detail=f"page_id={page.id}, restored_from={version}, version={page.version}",
        client_ip=request.client.host if request.client else "127.0.0.1",
        app_id=page.app_id,
    )
    return serialize_wiki_page(page)


# ---- Images ----------------------------------------------------------------------------------


@router.post("/{page_id}/images", status_code=status.HTTP_201_CREATED)
def upload_wiki_image(
    page_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page = _load_wiki_page(db, page_id)
    assert_app_role(db, current_user, page.app_id, allowed_roles=WIKI_WRITE_ROLES)

    collected = bytearray()
    while True:
        chunk = file.file.read(64 * 1024)
        if not chunk:
            break
        collected.extend(chunk)
        if len(collected) > MAX_WIKI_IMAGE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="图片大小不能超过 5 MB",
            )
    raw = bytes(collected)
    detected = _image_type(raw)
    if detected is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不支持的文件类型：仅允许 png / jpg / jpeg / svg / webp（按文件内容识别）",
        )
    ext, content_type = detected
    name = f"{uuid.uuid4().hex[:16]}.{ext}"
    directory = _image_dir(page.app_id, page.id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(raw)

    db.add(
        WikiImage(
            app_id=page.app_id,
            page_id=page.id,
            name=name,
            original_name=(file.filename or "")[:250],
            content_type=content_type,
            size=len(raw),
            uploaded_by=current_user.username,
            created_at=utc_now(),
        )
    )
    db.commit()
    record_audit(
        db,
        username=current_user.username,
        module="WIKI",
        action="upload_wiki_image",
        target=f"app:{page.app_id}/wiki:{page.slug}",
        detail=f"page_id={page.id}, name={name}, content_type={content_type}, size={len(raw)}",
        client_ip=request.client.host if request.client else "127.0.0.1",
        app_id=page.app_id,
    )
    url = f"{settings.API_PREFIX}/wiki/{page.id}/images/{name}"
    return {
        "url": url,
        "markdown": f"![]({url})",
        "name": name,
        "content_type": content_type,
        "size": len(raw),
    }


@router.get("/{page_id}/images/{name}")
def get_wiki_image(
    page_id: int,
    name: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page = _load_wiki_page(db, page_id)
    assert_app_role(db, current_user, page.app_id)
    if not _IMAGE_NAME_RE.match(name):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图片不存在")
    row = (
        db.query(WikiImage)
        .filter(WikiImage.page_id == page.id, WikiImage.name == name)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图片不存在")
    try:
        data = (_image_dir(row.app_id, row.page_id) / row.name).read_bytes()
    except OSError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图片文件不存在") from None
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=3600",
    }
    if row.content_type == "image/svg+xml":
        # An uploaded SVG must never run script or load remote resources in the app's origin.
        headers["Content-Security-Policy"] = "sandbox"
    return Response(content=data, media_type=row.content_type, headers=headers)

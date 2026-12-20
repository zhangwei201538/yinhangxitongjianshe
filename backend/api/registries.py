import re
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.permissions import assert_app_role, get_user_role_env_grants
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
from backend.core.security import VALID_ROLES, get_current_user, resolve_download_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application, ImagePromotion, ImageRecord, ReleaseBundle
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.registry_service import (
    VALID_ENVS,
    promote_image,
    register_dev_image,
    serialize_image_promotion,
    serialize_image_record,
)
from backend.services.release_bundle_service import (
    freeze_release_bundle,
    run_qa_secondary_diff,
    serialize_release_bundle,
    verify_bundle_integrity,
)

router = APIRouter(prefix="/registries", tags=["三环境镜像仓库与冻结发布包 (Registries & Bundles)"])

_UNSAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _can_read_bundle_content(db: Session, user: User, app_id: int) -> bool:
    """Frozen bundle contents need preprod access on the application (global admin sees all)."""
    grants = get_user_role_env_grants(db, user, app_id)
    if grants is None:
        return True
    return any(env == "preprod" for _role, env in grants)


def _safe_filename_part(value: str) -> str:
    return _UNSAFE_FILENAME_RE.sub("_", value or "").strip("_") or "x"


# ---- Schemas ---------------------------------------------------------------------------------

class DevImageRegisterBody(BaseModel):
    app_id: int
    env: str = Field("dev", min_length=2, max_length=32)
    image_name: str = Field(..., min_length=1, max_length=256)
    image_tag: str = Field(..., min_length=1, max_length=128)
    image_digest: str = Field(..., min_length=10, max_length=128)
    git_commit: Optional[str] = Field("", max_length=64)


class ImagePromoteBody(BaseModel):
    app_id: int
    source_image_id: int
    target_env: str = Field(..., min_length=2, max_length=32)
    bundle_id: Optional[int] = None
    expected_digest: Optional[str] = Field(None, max_length=128)


class QASecondaryDiffBody(BaseModel):
    app_id: int
    version_ref: str = Field(..., min_length=1, max_length=128)
    change_doc: str = ""
    target_env: str = Field("preprod", min_length=2, max_length=32)


class BundleFreezeBody(BaseModel):
    app_id: int
    version_ref: str = Field(..., min_length=1, max_length=128)
    image_record_id: int
    change_summary: str = Field("", max_length=4000)
    change_doc: str = ""
    package_media: Optional[List[dict]] = None


# ---- Image Registry Endpoints ----------------------------------------------------------------

@router.get("/images")
def list_registry_images(
    app_id: int = Query(..., ge=1),
    env: Optional[str] = Query(None),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    env_norm: Optional[str] = None
    if env is not None and env.strip() != "":
        env_norm = env.strip().lower()
        if env_norm not in VALID_ENVS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的环境标识: {env}，允许值: dev, preprod, prod",
            )

    assert_app_role(
        db,
        current_user,
        app_id,
        allowed_roles={"dev", "qa", "ops", "viewer"},
        env=env_norm,
    )

    q = db.query(ImageRecord).filter(ImageRecord.app_id == app_id)
    if env_norm is not None:
        q = q.filter(ImageRecord.env == env_norm)
    q = q.order_by(ImageRecord.created_at.desc(), ImageRecord.id.desc())
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([serialize_image_record(r) for r in rows], current_page, size, total)
    rows = q.all()
    return [serialize_image_record(r) for r in rows]


@router.post("/images", status_code=status.HTTP_201_CREATED)
def register_image_endpoint(
    payload: DevImageRegisterBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    env_norm = (payload.env or "").strip().lower()
    # Review Focus #3: Hard block manual registration/push to prod or preprod registries.
    if env_norm != "dev":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"严禁手工向 {env_norm} 镜像仓库直接注册或推送镜像，"
                "仅允许登记 dev 开发镜像并通过晋级流程流转"
            ),
        )

    assert_app_role(db, current_user, payload.app_id, allowed_roles={"dev", "ops"}, env="dev")

    record = register_dev_image(
        db,
        app_id=payload.app_id,
        image_name=payload.image_name,
        image_tag=payload.image_tag,
        image_digest=payload.image_digest,
        git_commit=payload.git_commit,
        actor=current_user,
    )

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="REGISTRY",
        action="register_dev_image",
        target=f"app:{payload.app_id}/{record.image_name}:{record.image_tag}",
        detail=f"env=dev, digest={record.image_digest}, git_commit={record.git_commit}",
        client_ip=client_ip,
        app_id=payload.app_id,
    )
    return serialize_image_record(record)


@router.post("/promote", status_code=status.HTTP_201_CREATED)
def promote_image_endpoint(
    payload: ImagePromoteBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target_norm = (payload.target_env or "").strip().lower()
    if target_norm == "prod":
        # 生产镜像只能由已通过测试签核 + 运维审批的流水线运行晋级。
        # 独立接口没有任何 SoD 记录，因此对所有人（含 admin）关闭。
        record_audit(
            db,
            username=current_user.username,
            module="REGISTRY",
            action="promote_denied",
            target=f"app:{payload.app_id}/image:{payload.source_image_id}->prod",
            detail="独立晋级接口不允许目标环境为 prod，生产晋级必须通过已审批的流水线运行",
            client_ip=request.client.host if request.client else "127.0.0.1",
            status="failed",
            app_id=payload.app_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="生产镜像晋级必须通过已审批的流水线运行，不允许在此直接晋级到 prod",
        )
    if target_norm != "preprod":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的晋级目标环境: {payload.target_env}，允许值: preprod, prod",
        )

    assert_app_role(
        db,
        current_user,
        payload.app_id,
        allowed_roles={"dev", "qa", "ops"},
        env="preprod",
    )

    promotion = promote_image(
        db,
        app_id=payload.app_id,
        source_image_id=payload.source_image_id,
        target_env=target_norm,
        actor=current_user,
        bundle_id=payload.bundle_id,
        expected_digest=payload.expected_digest,
    )

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="REGISTRY",
        action="promote_image",
        target=f"app:{payload.app_id}/image:{promotion.source_image_id}->{promotion.target_image_id}",
        detail=(
            f"{promotion.source_env}->{promotion.target_env}, "
            f"digest={promotion.image_digest}, bundle_id={promotion.bundle_id}, mode={promotion.mode}"
        ),
        client_ip=client_ip,
        app_id=payload.app_id,
    )
    return serialize_image_promotion(promotion)


@router.get("/promotions")
def list_image_promotions(
    app_id: int = Query(..., ge=1),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles={"dev", "qa", "ops", "viewer"})
    q = (
        db.query(ImagePromotion)
        .filter(ImagePromotion.app_id == app_id)
        .order_by(ImagePromotion.created_at.desc(), ImagePromotion.id.desc())
    )
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([serialize_image_promotion(r) for r in rows], current_page, size, total)
    rows = q.all()
    return [serialize_image_promotion(r) for r in rows]


# ---- QA Secondary Diff & Frozen Release Bundle Endpoints -------------------------------------

@router.post("/qa/secondary-diff")
def qa_secondary_diff_endpoint(
    payload: QASecondaryDiffBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    env_norm = (payload.target_env or "preprod").strip().lower()
    if env_norm not in VALID_ENVS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的目标环境: {payload.target_env}，允许值: dev, preprod, prod",
        )
    assert_app_role(db, current_user, payload.app_id, allowed_roles={"qa", "ops"}, env=env_norm)

    report = run_qa_secondary_diff(
        db,
        app_id=payload.app_id,
        change_doc=payload.change_doc,
        version_ref=payload.version_ref,
        target_env=env_norm,
    )

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="RELEASE_BUNDLE",
        action="qa_secondary_diff",
        target=f"app:{payload.app_id}/version:{payload.version_ref}",
        detail=f"env={env_norm}, verdict={report['verdict']}",
        client_ip=client_ip,
        app_id=payload.app_id,
    )
    return report


@router.post("/bundles/freeze", status_code=status.HTTP_201_CREATED)
def freeze_bundle_endpoint(
    payload: BundleFreezeBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Only QA role (or global admin via assert_app_role) can sign off and freeze a release bundle
    assert_app_role(db, current_user, payload.app_id, allowed_roles={"qa"}, env="preprod")

    change_doc = (payload.change_doc or "").strip()
    if not change_doc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="冻结发布包必须提供变更文档，变更文档是测试二次比对的依据",
        )
    # 比对结论为 BLOCK 时不得冻结：声明值与平台不一致、缺失或文档自相矛盾。
    pre_check = run_qa_secondary_diff(
        db,
        app_id=payload.app_id,
        change_doc=change_doc,
        version_ref=payload.version_ref,
        target_env="preprod",
    )
    if pre_check["verdict"] == "BLOCK":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="测试文档二次比对结论为 BLOCK（存在参数不一致、缺失或冲突），不能冻结发布包",
        )

    bundle = freeze_release_bundle(
        db,
        app_id=payload.app_id,
        version_ref=payload.version_ref,
        image_record_id=payload.image_record_id,
        change_summary=payload.change_summary,
        change_doc=change_doc,
        qa_user=current_user,
        package_media=payload.package_media,
    )

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="RELEASE_BUNDLE",
        action="freeze_release_bundle",
        target=f"app:{payload.app_id}/bundle:{bundle.id}",
        detail=(
            f"version={bundle.version_ref}, digest={bundle.image_digest}, "
            f"bundle_sha256={bundle.bundle_sha256}"
        ),
        client_ip=client_ip,
        app_id=payload.app_id,
    )
    return serialize_release_bundle(bundle)


@router.get("/bundles")
def list_release_bundles(
    app_id: int = Query(..., ge=1),
    version_ref: Optional[str] = Query(None),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles={"dev", "qa", "ops", "viewer"})
    restricted = not _can_read_bundle_content(db, current_user, app_id)
    q = db.query(ReleaseBundle).filter(ReleaseBundle.app_id == app_id)
    if version_ref is not None and version_ref.strip() != "":
        q = q.filter(ReleaseBundle.version_ref == version_ref.strip())
    q = q.order_by(ReleaseBundle.created_at.desc(), ReleaseBundle.id.desc())
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope(
            [serialize_release_bundle(b, restricted=restricted) for b in rows], current_page, size, total
        )
    rows = q.all()
    return [serialize_release_bundle(b, restricted=restricted) for b in rows]


@router.get("/bundles/{bundle_id}")
def get_release_bundle_detail(
    bundle_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    bundle = db.query(ReleaseBundle).filter(ReleaseBundle.id == bundle_id).first()
    if bundle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="冻结发布包不存在")
    assert_app_role(db, current_user, bundle.app_id, allowed_roles={"dev", "qa", "ops", "viewer"})
    restricted = not _can_read_bundle_content(db, current_user, bundle.app_id)
    return serialize_release_bundle(bundle, restricted=restricted)


@router.get("/bundles/{bundle_id}/export")
def export_release_bundle(
    bundle_id: int,
    request: Request,
    ticket: Optional[str] = Query(None, max_length=512),
    db: Session = Depends(get_db),
):
    """Download a frozen bundle as a JSON attachment (needs preprod access on the application)."""
    current_user = resolve_download_user(request, ticket, db, allowed_roles=VALID_ROLES)
    bundle = db.query(ReleaseBundle).filter(ReleaseBundle.id == bundle_id).first()
    if bundle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="冻结发布包不存在")
    assert_app_role(db, current_user, bundle.app_id, allowed_roles={"dev", "qa", "ops", "viewer"})
    if not _can_read_bundle_content(db, current_user, bundle.app_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="导出冻结发布包需要该应用 preprod 环境权限（文件包含冻结发布包内容）",
        )
    app_obj = db.query(Application).filter(Application.id == bundle.app_id).first()
    app_code = app_obj.code if app_obj else str(bundle.app_id)
    payload = {
        "exported_at": utc_iso_z(utc_now()),
        "app": {"id": bundle.app_id, "code": app_code, "name": app_obj.name if app_obj else ""},
        "integrity_valid": verify_bundle_integrity(bundle),
        "bundle": serialize_release_bundle(bundle),
    }
    filename = (
        f"bundle_{_safe_filename_part(app_code)}_{_safe_filename_part(bundle.version_ref)}_"
        f"{_safe_filename_part((bundle.bundle_sha256 or '')[:8])}.json"
    )
    record_audit(
        db,
        username=current_user.username,
        module="RELEASE_BUNDLE",
        action="export_release_bundle",
        target=f"app:{bundle.app_id}/bundle:{bundle.id}",
        detail=f"version={bundle.version_ref}, sha256={(bundle.bundle_sha256 or '')[:12]}",
        client_ip=request.client.host if request.client else "127.0.0.1",
        app_id=bundle.app_id,
    )
    return JSONResponse(
        content=jsonable_encoder(payload),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application, ImagePromotion, ImageRecord, ReleaseBundle
from backend.models.models import User
from backend.services.registry.harbor import HarborRegistryAdapter
from backend.services.registry.validation import (
    _DIGEST_RE,
    _IMAGE_NAME_RE,
    _IMAGE_TAG_RE,
    DEFAULT_TIMEOUT,
    VALID_ENVS,
    validate_registry_base,
)


def _facade():
    from backend.services import registry_service as facade

    return facade


def normalize_and_validate_digest(digest: str) -> str:
    cleaned = (digest or "").strip()
    if not _DIGEST_RE.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="无效的镜像 SHA256 Digest，格式必须为 sha256:<64位十六进制字符串>",
        )
    return "sha256:" + cleaned.split(":", 1)[1].lower()


def _registry_url_for_env(app_obj: Application, env: str) -> str:
    if env == "dev":
        return (app_obj.dev_registry or "").strip() or f"sim://dev-registry.bank.local/{app_obj.code}"
    if env == "preprod":
        return (app_obj.preprod_registry or "").strip() or f"sim://preprod-registry.bank.local/{app_obj.code}"
    if env == "prod":
        return (app_obj.prod_registry or "").strip() or f"sim://prod-registry.bank.local/{app_obj.code}"
    return ""


class SimulationRegistryAdapter:
    """内置本地模拟演练模式：模拟三环境 Harbor/Registry 跨库复制并严格保持 SHA256 Digest。"""

    mode = "simulation"

    def copy_manifest(
        self,
        *,
        source_registry: str,
        target_registry: str,
        image_name: str,
        image_tag: str,
        image_digest: str,
    ) -> str:
        # Simulation preserves the exact immutable SHA256 digest across registries.
        return image_digest



def _current_registry_mode() -> str:
    """Read the current mode on every call so monkeypatched settings work in tests."""
    raw = str(getattr(settings, "REGISTRY_MODE", "simulation") or "").strip().lower()
    return "harbor" if raw == "harbor" else "simulation"


def _make_harbor_adapter(
    source_registry: str,
    target_registry: str,
    *,
    source_env: str,
    target_env: str,
    timeout: float | None = None,
) -> HarborRegistryAdapter:
    src_env = str(source_env or "").strip().lower()
    tgt_env = str(target_env or "").strip().lower()
    validate_registry_base(source_registry, role="源")
    validate_registry_base(target_registry, role="目标")
    for env_name, role in ((src_env, "源"), (tgt_env, "目标")):
        if env_name not in VALID_ENVS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Harbor 真实模式缺少合法的{role}环境标识 (dev/preprod/prod)",
            )
    creds_map = getattr(settings, "REGISTRY_CREDENTIALS", {}) or {}
    source_creds = tuple(creds_map.get(src_env, ("", "")))
    target_creds = tuple(creds_map.get(tgt_env, ("", "")))
    for env_name, creds, role in ((src_env, source_creds, "源"), (tgt_env, target_creds, "目标")):
        if len(creds) != 2 or not str(creds[0]).strip() or not str(creds[1]):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"缺少{role}环境 {env_name} 的 Harbor 凭据（用户名/密码）",
            )
    return HarborRegistryAdapter(
        source_registry=source_registry,
        target_registry=target_registry,
        source_env=src_env,
        target_env=tgt_env,
        source_credentials=(str(source_creds[0]), str(source_creds[1])),
        target_credentials=(str(target_creds[0]), str(target_creds[1])),
        timeout=float(timeout) if timeout is not None else DEFAULT_TIMEOUT,
    )


def get_registry_adapter(source_registry: str, target_registry: str):
    """Return the simulation or Harbor adapter without changing the public signature.

    ``promote_image`` binds the source/target environment pair in a context variable
    before calling this function, so credentials always come from the matching
    ``settings.REGISTRY_CREDENTIALS`` entries.  A two-argument call outside a
    promotion still validates endpoints/allowlist and returns a lazy Harbor adapter;
    its ``copy_manifest`` fails closed if no environment context was bound.
    """
    facade = _facade()
    if facade._current_registry_mode() != "harbor":
        return SimulationRegistryAdapter()
    envs = facade._PROMOTION_CONTEXT.get()
    if envs is not None:
        return facade._make_harbor_adapter(
            source_registry,
            target_registry,
            source_env=envs[0],
            target_env=envs[1],
        )
    validate_registry_base(source_registry, role="源")
    validate_registry_base(target_registry, role="目标")
    return facade.HarborRegistryAdapter.unbound(source_registry, target_registry)


def register_dev_image(
    db: Session,
    app_id: int,
    image_name: str,
    image_tag: str,
    image_digest: str,
    git_commit: Optional[str],
    actor: User,
) -> ImageRecord:
    """仅允许登记开发环境 (dev) 镜像记录并锁定其 SHA256 Digest。"""
    facade = _facade()
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    name_norm = (image_name or "").strip()
    tag_norm = (image_tag or "").strip()
    if not name_norm or not _IMAGE_NAME_RE.match(name_norm):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"无效的镜像名称: {image_name}")
    if not tag_norm or not _IMAGE_TAG_RE.match(tag_norm):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"无效的镜像标签: {image_tag}")
    digest_norm = facade.normalize_and_validate_digest(image_digest)

    record = ImageRecord(
        app_id=app_id,
        env="dev",
        registry_url=facade._registry_url_for_env(app_obj, "dev"),
        image_name=name_norm,
        image_tag=tag_norm,
        image_digest=digest_norm,
        git_commit=(git_commit or "").strip(),
        source_image_id=None,
        pushed_by=actor.username,
        created_at=utc_now(),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def promote_image(
    db: Session,
    app_id: int,
    source_image_id: int,
    target_env: str,
    actor: User,
    bundle_id: Optional[int] = None,
    expected_digest: Optional[str] = None,
) -> ImagePromotion:
    """按三环境链路晋级镜像（dev -> preprod -> prod），严格保持原 SHA256 Digest。"""
    facade = _facade()
    target_norm = (target_env or "").strip().lower()
    if target_norm not in {"preprod", "prod"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的晋级目标环境: {target_env}，允许值: preprod, prod",
        )

    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    source_image = (
        db.query(ImageRecord)
        .filter(ImageRecord.id == source_image_id, ImageRecord.app_id == app_id)
        .first()
    )
    if source_image is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源镜像记录不存在")

    # Enforce strict 3-tier promotion order: dev -> preprod -> prod
    if target_norm == "preprod" and source_image.env != "dev":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"晋级准生产 (preprod) 必须源自 dev 镜像（当前源环境: {source_image.env}）",
        )
    if target_norm == "prod" and source_image.env != "preprod":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="严禁跳过准生产 (preprod) 直接晋级到生产 (prod) 镜像仓库",
        )

    # Optional caller-side digest pin check
    if expected_digest is not None and expected_digest.strip() != "":
        expected_norm = facade.normalize_and_validate_digest(expected_digest)
        if expected_norm != source_image.image_digest.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"镜像 SHA256 Digest 校验不一致：期望 {expected_norm}，"
                    f"实际 {source_image.image_digest}"
                ),
            )

    # Review Focus #3: preprod -> prod MUST carry a QA-signed frozen ReleaseBundle with matching digest
    if target_norm == "prod":
        if bundle_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="晋级生产 (prod) 镜像必须提供经测试签核的冻结发布包 (bundle_id)",
            )
        bundle = (
            db.query(ReleaseBundle)
            .filter(ReleaseBundle.id == bundle_id, ReleaseBundle.app_id == app_id)
            .first()
        )
        if bundle is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="关联的冻结发布包不存在或不属于当前应用",
            )
        if not bundle.is_frozen or not bundle.qa_signed_by or bundle.qa_signed_at is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="关联发布包尚未完成测试签核并冻结，禁止晋级生产镜像仓库",
            )
        if not facade.verify_bundle_integrity(bundle):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="冻结发布包完整性校验失败 (bundle_sha256 不匹配)，禁止晋级生产",
            )
        if bundle.image_digest.lower() != source_image.image_digest.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"源镜像 SHA256 Digest ({source_image.image_digest}) 与冻结发布包锁定摘要 "
                    f"({bundle.image_digest}) 不一致，拒绝晋级生产"
                ),
            )

    source_registry = source_image.registry_url or facade._registry_url_for_env(app_obj, source_image.env)
    target_registry = facade._registry_url_for_env(app_obj, target_norm)
    # Snapshot values before a failure rollback so the failed/rejected promotion row survives.
    source_image_id_value = source_image.id
    source_env_value = source_image.env
    source_digest_value = source_image.image_digest
    image_name_value = source_image.image_name
    image_tag_value = source_image.image_tag
    actor_username = actor.username
    bundle_for_record = bundle_id if target_norm == "prod" else None
    mode = facade._current_registry_mode()
    token = facade._PROMOTION_CONTEXT.set((source_env_value, target_norm))
    try:
        try:
            # Keep the original two-argument call: source/target environments are bound
            # in the context variable and consumed by get_registry_adapter.
            adapter = facade.get_registry_adapter(source_registry, target_registry)
            mode = adapter.mode
            promoted_digest = adapter.copy_manifest(
                source_registry=source_registry,
                target_registry=target_registry,
                image_name=image_name_value,
                image_tag=image_tag_value,
                image_digest=source_digest_value,
            )
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            rejected = isinstance(exc, HTTPException) and exc.status_code in (400, 403)
            failed_promotion = ImagePromotion(
                app_id=app_id,
                source_image_id=source_image_id_value,
                target_image_id=None,
                source_env=source_env_value,
                target_env=target_norm,
                image_digest=source_digest_value,
                bundle_id=bundle_for_record,
                mode=mode,
                status="rejected" if rejected else "failed",
                promoted_by=actor_username,
                created_at=utc_now(),
            )
            db.add(failed_promotion)
            db.commit()
            if isinstance(exc, HTTPException):
                raise HTTPException(
                    status_code=exc.status_code,
                    detail=exc.detail,
                    headers=getattr(exc, "headers", None),
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"镜像晋级失败：仓库适配器发生内部错误（{type(exc).__name__}）",
            ) from exc
    finally:
        facade._PROMOTION_CONTEXT.reset(token)

    now = utc_now()
    target_image = ImageRecord(
        app_id=app_id,
        env=target_norm,
        registry_url=target_registry,
        image_name=image_name_value,
        image_tag=image_tag_value,
        image_digest=promoted_digest,
        git_commit=source_image.git_commit or "",
        source_image_id=source_image_id_value,
        pushed_by=actor_username,
        created_at=now,
    )
    db.add(target_image)
    db.flush()

    promotion = ImagePromotion(
        app_id=app_id,
        source_image_id=source_image_id_value,
        target_image_id=target_image.id,
        source_env=source_env_value,
        target_env=target_norm,
        image_digest=promoted_digest,
        bundle_id=bundle_for_record,
        mode=adapter.mode,
        status="success",
        promoted_by=actor_username,
        created_at=now,
    )
    db.add(promotion)
    db.commit()
    db.refresh(promotion)
    return promotion


def serialize_image_record(record: ImageRecord) -> dict:
    registry_prefix = (record.registry_url or "").rstrip("/")
    image_ref = (
        f"{registry_prefix}/{record.image_name}:{record.image_tag}"
        if registry_prefix
        else f"{record.image_name}:{record.image_tag}"
    )
    return {
        "id": record.id,
        "app_id": record.app_id,
        "env": record.env,
        "registry_url": record.registry_url or "",
        "image_name": record.image_name,
        "image_tag": record.image_tag,
        "image_ref": image_ref,
        "image_digest": record.image_digest,
        "git_commit": record.git_commit or "",
        "source_image_id": record.source_image_id,
        "pushed_by": record.pushed_by or "",
        "created_at": utc_iso_z(record.created_at),
    }


def serialize_image_promotion(prom: ImagePromotion) -> dict:
    return {
        "id": prom.id,
        "app_id": prom.app_id,
        "source_image_id": prom.source_image_id,
        "target_image_id": prom.target_image_id,
        "source_env": prom.source_env,
        "target_env": prom.target_env,
        "image_digest": prom.image_digest,
        "bundle_id": prom.bundle_id,
        "mode": prom.mode,
        "status": prom.status,
        "promoted_by": prom.promoted_by or "",
        "created_at": utc_iso_z(prom.created_at),
    }

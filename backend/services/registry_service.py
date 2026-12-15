"""三环境容器镜像仓库与晋级服务（支持 Harbor/Registry v2 适配层 + 内置 simulation 演练模式）。"""
from __future__ import annotations

import os
import re
from typing import Optional
import urllib.error
import urllib.request

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application, ImagePromotion, ImageRecord, ReleaseBundle
from backend.models.models import User
from backend.services.release_bundle_service import verify_bundle_integrity

VALID_ENVS = {"dev", "preprod", "prod"}
_DIGEST_RE = re.compile(r"^sha256:[0-9a-fA-F]{64}$")
_IMAGE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/\-]{0,254}$")
_IMAGE_TAG_RE = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9._\-]{0,127}$")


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


class HarborRegistryAdapter:
    """标准 Harbor / OCI Registry v2 适配层：拉取源 Manifest 并推送至目标库，校验 Digest 不变。"""

    mode = "harbor"

    def __init__(self, username: str = "", password: str = "", timeout: int = 15) -> None:
        self.username = username
        self.password = password
        self.timeout = timeout

    def _auth_header(self) -> dict[str, str]:
        if not self.username:
            return {}
        import base64

        token = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
        return {"Authorization": f"Basic {token}"}

    @staticmethod
    def _build_manifest_url(registry_url: str, image_name: str, reference: str) -> str:
        from urllib.parse import urlsplit

        raw = registry_url.strip().rstrip("/")
        if "://" not in raw:
            raw = f"https://{raw}"
        parsed = urlsplit(raw)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        project_prefix = parsed.path.strip("/")
        repo_path = f"{project_prefix}/{image_name.lstrip('/')}" if project_prefix else image_name.lstrip("/")
        return f"{origin}/v2/{repo_path}/manifests/{reference}"

    def copy_manifest(
        self,
        *,
        source_registry: str,
        target_registry: str,
        image_name: str,
        image_tag: str,
        image_digest: str,
    ) -> str:
        headers = {
            "Accept": (
                "application/vnd.docker.distribution.manifest.v2+json, "
                "application/vnd.oci.image.manifest.v1+json"
            ),
            **self._auth_header(),
        }
        get_url = self._build_manifest_url(source_registry, image_name, image_digest)
        req_get = urllib.request.Request(get_url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req_get, timeout=self.timeout) as resp:
                manifest_bytes = resp.read()
                content_type = resp.headers.get(
                    "Content-Type", "application/vnd.docker.distribution.manifest.v2+json"
                )
        except urllib.error.URLError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"从源镜像仓库拉取 Manifest 失败: {exc}",
            ) from exc

        put_url = self._build_manifest_url(target_registry, image_name, image_tag)
        put_headers = {"Content-Type": content_type, **self._auth_header()}
        req_put = urllib.request.Request(put_url, data=manifest_bytes, headers=put_headers, method="PUT")
        try:
            with urllib.request.urlopen(req_put, timeout=self.timeout) as resp:
                returned_digest = (resp.headers.get("Docker-Content-Digest") or "").strip().lower()
        except urllib.error.URLError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"向目标镜像仓库推送 Manifest 失败: {exc}",
            ) from exc

        if returned_digest and returned_digest != image_digest.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"目标镜像仓库返回的 SHA256 Digest ({returned_digest}) "
                    f"与源镜像 Digest ({image_digest}) 不一致，晋级已中止"
                ),
            )
        return image_digest


def get_registry_adapter(source_registry: str, target_registry: str):
    """Select Harbor/Registry v2 adapter when explicitly enabled and using HTTP(S) endpoints; else simulation."""
    configured_mode = os.getenv("OPS_REGISTRY_MODE", "simulation").strip().lower()
    if (
        configured_mode == "harbor"
        and source_registry.startswith(("http://", "https://"))
        and target_registry.startswith(("http://", "https://"))
    ):
        return HarborRegistryAdapter(
            username=os.getenv("OPS_HARBOR_USER", ""),
            password=os.getenv("OPS_HARBOR_PASSWORD", ""),
        )
    return SimulationRegistryAdapter()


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
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    name_norm = (image_name or "").strip()
    tag_norm = (image_tag or "").strip()
    if not name_norm or not _IMAGE_NAME_RE.match(name_norm):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"无效的镜像名称: {image_name}")
    if not tag_norm or not _IMAGE_TAG_RE.match(tag_norm):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"无效的镜像标签: {image_tag}")
    digest_norm = normalize_and_validate_digest(image_digest)

    record = ImageRecord(
        app_id=app_id,
        env="dev",
        registry_url=_registry_url_for_env(app_obj, "dev"),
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
        expected_norm = normalize_and_validate_digest(expected_digest)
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
        if not verify_bundle_integrity(bundle):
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

    source_registry = source_image.registry_url or _registry_url_for_env(app_obj, source_image.env)
    target_registry = _registry_url_for_env(app_obj, target_norm)
    adapter = get_registry_adapter(source_registry, target_registry)
    promoted_digest = adapter.copy_manifest(
        source_registry=source_registry,
        target_registry=target_registry,
        image_name=source_image.image_name,
        image_tag=source_image.image_tag,
        image_digest=source_image.image_digest,
    )

    now = utc_now()
    target_image = ImageRecord(
        app_id=app_id,
        env=target_norm,
        registry_url=target_registry,
        image_name=source_image.image_name,
        image_tag=source_image.image_tag,
        image_digest=promoted_digest,
        git_commit=source_image.git_commit or "",
        source_image_id=source_image.id,
        pushed_by=actor.username,
        created_at=now,
    )
    db.add(target_image)
    db.flush()

    promotion = ImagePromotion(
        app_id=app_id,
        source_image_id=source_image.id,
        target_image_id=target_image.id,
        source_env=source_image.env,
        target_env=target_norm,
        image_digest=promoted_digest,
        bundle_id=bundle_id if target_norm == "prod" else None,
        mode=adapter.mode,
        status="success",
        promoted_by=actor.username,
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

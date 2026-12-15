"""测试文档二次比对签核与不可篡改冻结发布包服务。"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.core.crypto import decrypt_text
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import AppServer, AppVariable, Application, ImageRecord, ReleaseBundle
from backend.models.models import ServerAsset, User
from backend.release_audit.auditor import _parse_doc, canonical_config_value
from backend.services.variable_service import (
    MASKED_SECRET,
    build_variable_change_manual,
    resolve_effective_variables,
)

VALID_ENVS = {"dev", "preprod", "prod"}
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _load_app_or_404(db: Session, app_id: int) -> Application:
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")
    return app_obj


def _redact_secrets_in_text(db: Session, app_id: int, text: str) -> str:
    """Replace any known secret variable plaintext values for app_id with ***MASKED***."""
    if not text:
        return ""
    secret_rows = (
        db.query(AppVariable)
        .filter(AppVariable.app_id == app_id, AppVariable.is_secret == True)  # noqa: E712
        .all()
    )
    redacted = text
    secret_values: List[str] = []
    for row in secret_rows:
        plain = decrypt_text(row.value_enc or "")
        if plain and plain != MASKED_SECRET:
            secret_values.append(plain)
    # Replace longest secrets first to avoid partial substring issues
    for secret_val in sorted(set(secret_values), key=len, reverse=True):
        redacted = redacted.replace(secret_val, MASKED_SECRET)
    return redacted


def _collect_cmdb_servers(db: Session, app_id: int, target_env: str) -> List[dict]:
    rows = (
        db.query(AppServer, ServerAsset)
        .join(ServerAsset, AppServer.server_id == ServerAsset.id)
        .filter(AppServer.app_id == app_id, AppServer.env == target_env)
        .order_by(ServerAsset.hostname.asc())
        .all()
    )
    servers: List[dict] = []
    for binding, srv in rows:
        servers.append(
            {
                "server_id": srv.id,
                "hostname": srv.hostname,
                "ip": srv.ip,
                "env": binding.env,
                "role_label": binding.role_label or "",
                "status": srv.status,
                "os_info": srv.os_info or "",
            }
        )
    return servers


def run_qa_secondary_diff(
    db: Session,
    app_id: int,
    change_doc: str,
    version_ref: str,
    target_env: str = "preprod",
) -> dict:
    """测试角色执行文档二次比对：直连平台内 app_variables + app_servers/ServerAsset CMDB 资产。"""
    env_norm = (target_env or "preprod").strip().lower()
    if env_norm not in VALID_ENVS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的目标环境: {target_env}，允许值: dev, preprod, prod",
        )
    ver_norm = (version_ref or "").strip()
    if not ver_norm:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="version_ref 不能为空")

    app_obj = _load_app_or_404(db, app_id)

    # 1. Parse change document using release_audit parser
    doc_kv, raw_conflicts = _parse_doc(change_doc or "")

    # 2. Resolve live platform variables (unmasked internally for exact comparison; masked in output)
    effective_vars = resolve_effective_variables(
        db,
        app_id=app_id,
        env=env_norm,
        version_ref=ver_norm,
        mask_secrets=False,
    )
    effective_map: Dict[str, dict] = {item["key"]: item for item in effective_vars}

    # Build variable change manual to detect undocumented version changes
    variable_manual = build_variable_change_manual(
        db,
        app_id=app_id,
        env=env_norm,
        version_ref=ver_norm,
    )

    # Mask any secret keys inside doc_conflicts
    doc_conflicts: List[dict] = []
    for conflict in raw_conflicts:
        ckey = conflict["key"]
        eff = effective_map.get(ckey)
        is_sec = bool(eff and eff.get("is_secret"))
        doc_conflicts.append(
            {
                "key": ckey,
                "first": MASKED_SECRET if is_sec else conflict["first"],
                "second": MASKED_SECRET if is_sec else conflict["second"],
            }
        )

    matched: List[dict] = []
    mismatched: List[dict] = []
    missing_in_platform: List[dict] = []

    for key, doc_val in sorted(doc_kv.items()):
        eff = effective_map.get(key)
        if eff is None:
            missing_in_platform.append(
                {
                    "key": key,
                    "doc_value": doc_val,
                    "actual_value": None,
                    "reason": f"文档声明变量 {key} 在平台 {env_norm}/{ver_norm} 中不存在",
                }
            )
            continue

        actual_val = str(eff.get("effective_value", ""))
        is_secret = bool(eff.get("is_secret"))
        display_doc = MASKED_SECRET if is_secret else doc_val
        display_actual = MASKED_SECRET if is_secret else actual_val

        # Exact comparison for secrets; canonical comparison for non-secrets
        if is_secret:
            is_equal = doc_val == actual_val or doc_val == MASKED_SECRET
        else:
            is_equal = canonical_config_value(doc_val) == canonical_config_value(actual_val)

        if is_equal:
            matched.append(
                {
                    "key": key,
                    "doc_value": display_doc,
                    "actual_value": display_actual,
                    "var_type": eff.get("var_type", ""),
                    "source_layer": eff.get("source_layer", ""),
                    "is_secret": is_secret,
                }
            )
        else:
            mismatched.append(
                {
                    "key": key,
                    "doc_value": display_doc,
                    "actual_value": display_actual,
                    "var_type": eff.get("var_type", ""),
                    "source_layer": eff.get("source_layer", ""),
                    "is_secret": is_secret,
                    "reason": f"文档值与平台生效变量不一致 ({key})",
                }
            )

    # Check undocumented version changes (present in variable_manual but absent from change_doc)
    undocumented_changes: List[dict] = []
    for bucket_name in ("added", "modified", "deleted"):
        for entry in variable_manual["changes"].get(bucket_name, []):
            if entry["key"] not in doc_kv:
                undocumented_changes.append(
                    {
                        "key": entry["key"],
                        "change_type": entry["change_type"],
                        "var_type": entry["var_type"],
                        "level": entry["level"],
                        "old_value": entry["old_value"],
                        "new_value": entry["new_value"],
                        "is_secret": entry["is_secret"],
                        "reason": "版本变量存在变更但变更文档未声明",
                    }
                )

    # 3. Direct CMDB asset lookup via app_servers + ServerAsset
    cmdb_servers = _collect_cmdb_servers(db, app_id=app_id, target_env=env_norm)
    offline_servers = [srv for srv in cmdb_servers if srv["status"] != "online"]

    # 4. Deterministic verdict
    if mismatched or missing_in_platform or doc_conflicts:
        verdict = "BLOCK"
    elif undocumented_changes or offline_servers:
        verdict = "WARN"
    else:
        verdict = "PASS"

    return {
        "app_id": app_id,
        "app_code": app_obj.code,
        "version_ref": ver_norm,
        "target_env": env_norm,
        "verdict": verdict,
        "summary": {
            "doc_keys_count": len(doc_kv),
            "matched_count": len(matched),
            "mismatched_count": len(mismatched),
            "missing_in_platform_count": len(missing_in_platform),
            "undocumented_changes_count": len(undocumented_changes),
            "doc_conflicts_count": len(doc_conflicts),
            "cmdb_server_count": len(cmdb_servers),
            "offline_server_count": len(offline_servers),
        },
        "diffs": {
            "matched": matched,
            "mismatched": mismatched,
            "missing_in_platform": missing_in_platform,
            "undocumented_changes": undocumented_changes,
            "doc_conflicts": doc_conflicts,
        },
        "cmdb_assets": {
            "env": env_norm,
            "bound_server_count": len(cmdb_servers),
            "servers": cmdb_servers,
            "offline_servers": offline_servers,
        },
        "checked_at": utc_iso_z(utc_now()),
    }


def _normalize_package_media(package_media: Optional[List[dict]]) -> List[dict]:
    if not package_media:
        return []
    normalized: List[dict] = []
    for idx, item in enumerate(package_media):
        if not isinstance(item, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"package_media[{idx}] 必须为对象",
            )
        name = str(item.get("name") or "").strip()
        if not name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"package_media[{idx}] 缺少 name 字段",
            )
        raw_sha = str(item.get("sha256") or "").strip()
        if raw_sha.startswith("sha256:"):
            raw_sha = raw_sha[len("sha256:") :]
        if raw_sha and not _SHA256_HEX_RE.match(raw_sha):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"package_media[{idx}] 的 sha256 格式无效，必须为 64 位十六进制字符串",
            )
        normalized.append(
            {
                "name": name,
                "media_type": str(item.get("media_type") or "non_paas_package").strip(),
                "version": str(item.get("version") or "").strip(),
                "url": str(item.get("url") or item.get("path") or "").strip(),
                "sha256": raw_sha.lower(),
                "description": str(item.get("description") or "").strip(),
            }
        )
    return normalized


def compute_bundle_sha256(
    *,
    app_id: int,
    version_ref: str,
    image_digest: str,
    variable_manual: dict,
    change_content: dict,
    artifact_media: dict,
    qa_diff_report: dict,
) -> str:
    canonical = json.dumps(
        {
            "app_id": app_id,
            "version_ref": version_ref,
            "image_digest": image_digest,
            "variable_manual": variable_manual,
            "change_content": change_content,
            "artifact_media": artifact_media,
            "qa_diff_report": qa_diff_report,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_bundle_integrity(bundle: ReleaseBundle) -> bool:
    """Verify frozen ReleaseBundle content has not been tampered with since QA sign-off."""
    try:
        variable_manual = json.loads(bundle.variable_manual_json or "{}")
        change_content = json.loads(bundle.change_content_json or "{}")
        artifact_media = json.loads(bundle.artifact_media_json or "{}")
        qa_diff_report = json.loads(bundle.qa_diff_report_json or "{}")
    except json.JSONDecodeError:
        return False

    expected = compute_bundle_sha256(
        app_id=bundle.app_id,
        version_ref=bundle.version_ref,
        image_digest=bundle.image_digest,
        variable_manual=variable_manual,
        change_content=change_content,
        artifact_media=artifact_media,
        qa_diff_report=qa_diff_report,
    )
    return expected == (bundle.bundle_sha256 or "")


def freeze_release_bundle(
    db: Session,
    app_id: int,
    version_ref: str,
    image_record_id: int,
    change_summary: str,
    change_doc: str,
    qa_user: User,
    package_media: Optional[List[dict]] = None,
) -> ReleaseBundle:
    """测试角色签核并冻结不可篡改 ReleaseBundle（包含三大强制件及 bundle_sha256）。"""
    _load_app_or_404(db, app_id)
    ver_norm = (version_ref or "").strip()
    if not ver_norm:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="version_ref 不能为空")

    image_record = (
        db.query(ImageRecord)
        .filter(ImageRecord.id == image_record_id, ImageRecord.app_id == app_id)
        .first()
    )
    if image_record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标镜像记录不存在")
    if image_record.env != "preprod":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="冻结发布包必须基于准生产 (preprod) 镜像进行测试签核",
        )

    qa_diff_report = run_qa_secondary_diff(
        db,
        app_id=app_id,
        change_doc=change_doc or "",
        version_ref=ver_norm,
        target_env="preprod",
    )
    if qa_diff_report["verdict"] == "BLOCK":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="测试文档二次比对结论为 BLOCK（存在参数不一致、缺失或文档冲突），请修正后再签核冻结",
        )

    now = utc_now()
    # Mandatory Section 1: variable_manual (auto-generated with secret masking)
    variable_manual = build_variable_change_manual(
        db,
        app_id=app_id,
        env="preprod",
        version_ref=ver_norm,
    )

    # Mandatory Section 2: change_content (summary, redacted change_doc, diff summary & QA sign-off)
    redacted_doc = _redact_secrets_in_text(db, app_id, change_doc or "")
    redacted_summary = _redact_secrets_in_text(db, app_id, (change_summary or "").strip())
    change_content = {
        "version_ref": ver_norm,
        "change_summary": redacted_summary,
        "change_doc": redacted_doc,
        "qa_diff_verdict": qa_diff_report["verdict"],
        "qa_diff_summary": qa_diff_report["summary"],
        "qa_signed_by": qa_user.username,
        "qa_signed_at": utc_iso_z(now),
    }

    # Mandatory Section 3: artifact_media (locked container image digest + optional non-PaaS packages)
    registry_prefix = (image_record.registry_url or "").rstrip("/")
    image_ref = (
        f"{registry_prefix}/{image_record.image_name}:{image_record.image_tag}"
        if registry_prefix
        else f"{image_record.image_name}:{image_record.image_tag}"
    )
    artifact_media = {
        "container_image": {
            "image_record_id": image_record.id,
            "env": image_record.env,
            "registry_url": image_record.registry_url or "",
            "image_name": image_record.image_name,
            "image_tag": image_record.image_tag,
            "image_ref": image_ref,
            "image_digest": image_record.image_digest,
            "git_commit": image_record.git_commit or "",
        },
        "package_media": _normalize_package_media(package_media),
    }

    bundle_sha256 = compute_bundle_sha256(
        app_id=app_id,
        version_ref=ver_norm,
        image_digest=image_record.image_digest,
        variable_manual=variable_manual,
        change_content=change_content,
        artifact_media=artifact_media,
        qa_diff_report=qa_diff_report,
    )

    bundle = ReleaseBundle(
        app_id=app_id,
        version_ref=ver_norm,
        image_record_id=image_record.id,
        image_digest=image_record.image_digest,
        change_content_json=json.dumps(change_content, ensure_ascii=False),
        variable_manual_json=json.dumps(variable_manual, ensure_ascii=False),
        artifact_media_json=json.dumps(artifact_media, ensure_ascii=False),
        qa_diff_report_json=json.dumps(qa_diff_report, ensure_ascii=False),
        qa_signed_by=qa_user.username,
        qa_signed_at=now,
        bundle_sha256=bundle_sha256,
        is_frozen=True,
        created_at=now,
    )
    db.add(bundle)
    db.commit()
    db.refresh(bundle)
    return bundle


def serialize_release_bundle(bundle: ReleaseBundle) -> dict:
    def _safe_load(raw: str) -> Any:
        try:
            return json.loads(raw or "{}")
        except json.JSONDecodeError:
            return {}

    return {
        "id": bundle.id,
        "app_id": bundle.app_id,
        "version_ref": bundle.version_ref,
        "image_record_id": bundle.image_record_id,
        "image_digest": bundle.image_digest,
        "variable_manual": _safe_load(bundle.variable_manual_json),
        "change_content": _safe_load(bundle.change_content_json),
        "artifact_media": _safe_load(bundle.artifact_media_json),
        "qa_diff_report": _safe_load(bundle.qa_diff_report_json),
        "qa_signed_by": bundle.qa_signed_by,
        "qa_signed_at": utc_iso_z(bundle.qa_signed_at),
        "bundle_sha256": bundle.bundle_sha256,
        "is_frozen": bool(bundle.is_frozen),
        "integrity_valid": verify_bundle_integrity(bundle),
        "created_at": utc_iso_z(bundle.created_at),
    }

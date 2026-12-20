import re
from typing import Optional, Set

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.api.permissions import _perm_env_set, assert_app_role, get_user_active_permissions
from backend.core.crypto import encrypt_text
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
from backend.core.security import VALID_ROLES, get_current_user, resolve_download_user
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application, AppVariable
from backend.models.models import ServerAsset, User
from backend.services.audit_service import record_audit
from backend.services.variable_service import (
    MASKED_SECRET,
    VALID_ENVS,
    VALID_LEVELS,
    VALID_SCOPE_TYPES,
    VALID_VAR_TYPES,
    build_excel_template,
    commit_variables_excel,
    export_variables_excel,
    load_import_preview,
    preview_variables_excel,
    resolve_effective_variables,
    serialize_variable,
)

router = APIRouter(prefix="/variables", tags=["分层分级变量管理 (Variables)"])

_XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_MAX_EXCEL_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def _user_authorized_envs(db: Session, user: User, app_id: int) -> Optional[Set[str]]:
    if user.role == "admin":
        return None
    perms = get_user_active_permissions(db, user.id, app_id=app_id)
    envs: Set[str] = set()
    for perm in perms:
        envs |= _perm_env_set(perm.envs)
    return envs


# ---- Helpers ---------------------------------------------------------------------------------

def _require_app(db: Session, app_id: int) -> Application:
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if not app_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")
    return app_obj


def _validate_scope(scope_type: str, scope_ref: str) -> tuple[str, str]:
    st = (scope_type or "").strip().lower()
    sr = (scope_ref or "").strip()
    if st not in VALID_SCOPE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的 scope_type: {scope_type}，允许值: env, version",
        )
    if not sr:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="scope_ref 不能为空")
    if st == "env":
        sr = sr.lower()
        if sr not in VALID_ENVS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的环境标识: {scope_ref}，允许值: dev, preprod, prod",
            )
    return st, sr


def _validate_var_fields(
    db: Session,
    *,
    var_type: str,
    level: str,
    target_node_id: Optional[int],
) -> tuple[str, str, Optional[int]]:
    vt = (var_type or "").strip().lower()
    if vt not in VALID_VAR_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的 var_type: {var_type}，允许值: dynamic, paas, non_paas",
        )
    lvl = (level or "").strip().lower()
    if lvl not in VALID_LEVELS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的 level: {level}，允许值: common, node",
        )
    if lvl == "node":
        if target_node_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="节点级变量 (level=node) 必须指定 target_node_id",
            )
        srv = db.query(ServerAsset).filter(ServerAsset.id == target_node_id).first()
        if not srv:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"目标节点不存在: target_node_id={target_node_id}",
            )
    else:
        if target_node_id is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="公共级变量 (level=common) 不允许指定 target_node_id",
            )
    return vt, lvl, target_node_id


def _assert_variable_write_permission(
    db: Session,
    user: User,
    app_id: int,
    scope_type: str,
    scope_ref: str,
    change_reason: Optional[str] = None,
) -> str:
    """Enforce strict role & environment write boundaries:
    - dev: only env=dev or scope_type=version (NEVER env=preprod or env=prod)
    - ops: allowed envs + version; modifying env=prod requires non-empty change_reason
    - qa / viewer: 403
    - global admin: allowed everywhere
    """
    if user.role == "admin":
        return "admin"

    if scope_type == "env":
        if scope_ref in {"preprod", "prod"}:
            # dev is strictly forbidden from directly mutating preprod/prod env variables
            assert_app_role(db, user, app_id, allowed_roles={"ops"}, env=scope_ref)
            if scope_ref == "prod" and not (change_reason or "").strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="修改生产环境 (prod) 变量必须填写变更原因 (change_reason)",
                )
            return "ops"
        perm = assert_app_role(db, user, app_id, allowed_roles={"dev", "ops"}, env=scope_ref)
        return perm.role if perm else "admin"

    perm = assert_app_role(db, user, app_id, allowed_roles={"dev", "ops"})
    return perm.role if perm else "admin"


# ---- Schemas ---------------------------------------------------------------------------------

class VariableCreate(BaseModel):
    app_id: int
    var_type: str = Field("paas", max_length=32)
    level: str = Field("common", max_length=32)
    target_node_id: Optional[int] = None
    paas_group: str = Field("", max_length=64)
    scope_type: str = Field("env", max_length=32)
    scope_ref: str = Field(..., min_length=1, max_length=128)
    key: str = Field(..., min_length=1, max_length=256)
    value: str = ""
    is_secret: bool = False
    description: str = Field("", max_length=2000)
    change_reason: str = Field("", max_length=1000)


class VariableUpdate(BaseModel):
    var_type: Optional[str] = Field(None, max_length=32)
    paas_group: Optional[str] = Field(None, max_length=64)
    value: Optional[str] = None
    is_secret: Optional[bool] = None
    description: Optional[str] = Field(None, max_length=2000)
    change_reason: str = Field("", max_length=1000)


class ExcelImportCommitBody(BaseModel):
    preview_token: str = Field(..., min_length=8, max_length=128)
    change_reason: str = Field("", max_length=1000)
    ignore_errors: bool = False


# ---- Endpoints -------------------------------------------------------------------------------

@router.get("")
def list_variables(
    app_id: int = Query(...),
    scope_type: Optional[str] = Query(None),
    scope_ref: Optional[str] = Query(None),
    var_type: Optional[str] = Query(None),
    level: Optional[str] = Query(None),
    target_node_id: Optional[int] = Query(None),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_app(db, app_id)
    st = scope_type.strip().lower() if scope_type else None
    sr = scope_ref.strip() if scope_ref else None
    if st is not None and st not in VALID_SCOPE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的 scope_type: {scope_type}，允许值: env, version",
        )

    env_check: Optional[str] = None
    if st == "env" and sr:
        sr = sr.lower()
        if sr not in VALID_ENVS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的环境标识: {scope_ref}，允许值: dev, preprod, prod",
            )
        env_check = sr

    assert_app_role(
        db,
        current_user,
        app_id,
        allowed_roles={"dev", "qa", "ops", "viewer"},
        env=env_check,
    )

    q = db.query(AppVariable).filter(AppVariable.app_id == app_id)
    if st:
        q = q.filter(AppVariable.scope_type == st)
    if sr:
        q = q.filter(AppVariable.scope_ref == sr)

    # For non-admin users, when listing without a specific verified env, restrict
    # env-scoped rows to the user's authorized environments on this app.
    if current_user.role != "admin" and env_check is None:
        allowed_envs = _user_authorized_envs(db, current_user, app_id) or set()
        if allowed_envs:
            q = q.filter(
                or_(
                    AppVariable.scope_type != "env",
                    AppVariable.scope_ref.in_(allowed_envs),
                )
            )
        else:
            q = q.filter(AppVariable.scope_type != "env")

    if var_type:
        q = q.filter(AppVariable.var_type == var_type.strip().lower())
    if level:
        q = q.filter(AppVariable.level == level.strip().lower())
    if target_node_id is not None:
        q = q.filter(AppVariable.target_node_id == target_node_id)

    q = q.order_by(AppVariable.var_type.asc(), AppVariable.level.asc(), AppVariable.key.asc())
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([serialize_variable(r, mask_secrets=True) for r in rows], current_page, size, total)
    rows = q.all()
    return [serialize_variable(r, mask_secrets=True) for r in rows]


@router.get("/effective")
def get_effective_variables(
    app_id: int = Query(...),
    env: str = Query(...),
    version_ref: Optional[str] = Query(None),
    node_id: Optional[int] = Query(None),
    deploy_date: Optional[str] = Query(None),
    build_id: Optional[str] = Query(None),
    image_digest: Optional[str] = Query(None),
    git_commit: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_app(db, app_id)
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

    context = {}
    if deploy_date is not None:
        context["DEPLOY_DATE"] = deploy_date
    if build_id is not None:
        context["BUILD_ID"] = build_id
    if image_digest is not None:
        context["IMAGE_DIGEST"] = image_digest
    if git_commit is not None:
        context["GIT_COMMIT"] = git_commit

    return resolve_effective_variables(
        db,
        app_id=app_id,
        env=env_norm,
        version_ref=version_ref,
        node_id=node_id,
        context=context or None,
        mask_secrets=True,
    )


@router.get("/excel/template")
def download_excel_template(
    request: Request,
    ticket: Optional[str] = Query(None, max_length=512),
    db: Session = Depends(get_db),
):
    resolve_download_user(request, ticket, db, allowed_roles=VALID_ROLES)
    content = build_excel_template()
    return Response(
        content=content,
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="variables_template.xlsx"'},
    )


@router.get("/excel/export")
def export_variables_as_excel(
    request: Request,
    app_id: int = Query(...),
    scope_type: str = Query("env"),
    scope_ref: str = Query(...),
    var_type: Optional[str] = Query(None),
    level: Optional[str] = Query(None),
    target_node_id: Optional[int] = Query(None),
    ticket: Optional[str] = Query(None, max_length=512),
    db: Session = Depends(get_db),
):
    current_user = resolve_download_user(request, ticket, db, allowed_roles=VALID_ROLES)
    app_obj = _require_app(db, app_id)
    st, sr = _validate_scope(scope_type, scope_ref)
    assert_app_role(
        db,
        current_user,
        app_id,
        allowed_roles={"dev", "qa", "ops", "viewer"},
        env=sr if st == "env" else None,
    )

    content = export_variables_excel(
        db,
        app_id=app_id,
        scope_type=st,
        scope_ref=sr,
        var_type=var_type.strip().lower() if var_type else None,
        level=level.strip().lower() if level else None,
        target_node_id=target_node_id,
    )
    raw_name = f"variables_{app_obj.code}_{st}_{sr}.xlsx"
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", raw_name)
    return Response(
        content=content,
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


@router.post("/excel/import/preview")
def preview_excel_import(
    request: Request,
    file: UploadFile = File(...),
    app_id: Optional[int] = Form(None),
    scope_type: Optional[str] = Form(None),
    scope_ref: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    raw_app_id = app_id if app_id is not None else request.query_params.get("app_id")
    raw_scope_type = scope_type if scope_type is not None else request.query_params.get("scope_type", "env")
    raw_scope_ref = scope_ref if scope_ref is not None else request.query_params.get("scope_ref")

    if raw_app_id is None or not raw_scope_ref:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="缺少必要参数 app_id 或 scope_ref",
        )
    try:
        parsed_app_id = int(raw_app_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的 app_id") from exc

    _require_app(db, parsed_app_id)
    st, sr = _validate_scope(raw_scope_type or "env", raw_scope_ref)

    # Preview still enforces role boundary (dev cannot preview-import into preprod/prod).
    # change_reason is enforced at commit time for ops on prod.
    if current_user.role != "admin":
        if st == "env" and sr in {"preprod", "prod"}:
            assert_app_role(db, current_user, parsed_app_id, allowed_roles={"ops"}, env=sr)
        elif st == "env":
            assert_app_role(db, current_user, parsed_app_id, allowed_roles={"dev", "ops"}, env=sr)
        else:
            assert_app_role(db, current_user, parsed_app_id, allowed_roles={"dev", "ops"})

    file_bytes = file.file.read(_MAX_EXCEL_UPLOAD_BYTES + 1)
    if not file_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传的 Excel 文件为空")
    if len(file_bytes) > _MAX_EXCEL_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="上传的 Excel 文件大小超过 10MB 限制",
        )

    try:
        return preview_variables_excel(
            db,
            app_id=parsed_app_id,
            scope_type=st,
            scope_ref=sr,
            file_bytes=file_bytes,
            filename=file.filename or "import.xlsx",
            operator_user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/excel/import/commit")
def commit_excel_import(
    payload: ExcelImportCommitBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    preview_data = load_import_preview(payload.preview_token)
    if not preview_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="导入预检令牌不存在或已过期，请重新上传预检",
        )

    if current_user.role != "admin" and preview_data.get("operator_user_id") != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅发起预检的操作人或管理员可提交该导入批次",
        )

    app_id = int(preview_data["app_id"])
    app_obj = _require_app(db, app_id)
    st = preview_data["scope_type"]
    sr = preview_data["scope_ref"]

    _assert_variable_write_permission(
        db,
        current_user,
        app_id,
        st,
        sr,
        change_reason=payload.change_reason,
    )

    try:
        result = commit_variables_excel(
            db,
            preview_token=payload.preview_token,
            preview_data=preview_data,
            operator_username=current_user.username,
            change_reason=(payload.change_reason or "").strip(),
            ignore_errors=payload.ignore_errors,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="VARIABLE",
        action="excel_import_commit",
        target=f"app:{app_obj.code}/{st}:{sr}",
        detail=(
            f"log_id={result['import_log_id']}, added={result['added_count']}, "
            f"updated={result['updated_count']}, skipped={result['skipped_count']}, "
            f"reason={(payload.change_reason or '').strip()}"
        ),
        client_ip=client_ip,
    )
    return result


@router.post("", status_code=status.HTTP_201_CREATED)
def create_variable(
    payload: VariableCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    app_obj = _require_app(db, payload.app_id)
    st, sr = _validate_scope(payload.scope_type, payload.scope_ref)
    vt, lvl, target_node_id = _validate_var_fields(
        db,
        var_type=payload.var_type,
        level=payload.level,
        target_node_id=payload.target_node_id,
    )
    _assert_variable_write_permission(
        db,
        current_user,
        payload.app_id,
        st,
        sr,
        change_reason=payload.change_reason,
    )

    key = payload.key.strip()
    if not key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="变量 key 不能为空")
    if payload.is_secret and payload.value == MASKED_SECRET:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="新增敏感变量不允许使用掩码占位符 ***MASKED***",
        )

    dup = (
        db.query(AppVariable)
        .filter(
            AppVariable.app_id == payload.app_id,
            AppVariable.scope_type == st,
            AppVariable.scope_ref == sr,
            AppVariable.level == lvl,
            AppVariable.target_node_id == target_node_id,
            AppVariable.key == key,
        )
        .first()
    )
    if dup:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"该作用域与层级下已存在同名变量: {key}",
        )

    now = utc_now()
    var = AppVariable(
        app_id=payload.app_id,
        var_type=vt,
        level=lvl,
        target_node_id=target_node_id,
        paas_group=(payload.paas_group or "").strip(),
        scope_type=st,
        scope_ref=sr,
        key=key,
        value_enc=encrypt_text(payload.value or ""),
        is_secret=bool(payload.is_secret),
        description=(payload.description or "").strip(),
        updated_by=current_user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(var)
    db.commit()
    db.refresh(var)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="VARIABLE",
        action="create_variable",
        target=f"app:{app_obj.code}/{st}:{sr}/{key}",
        detail=f"var_type={vt}, level={lvl}, node={target_node_id}, is_secret={var.is_secret}, reason={(payload.change_reason or '').strip()}",
        client_ip=client_ip,
    )
    return serialize_variable(var, mask_secrets=True)


@router.put("/{var_id}")
def update_variable(
    var_id: int,
    payload: VariableUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    var = db.query(AppVariable).filter(AppVariable.id == var_id).first()
    if not var:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="变量不存在")

    app_obj = _require_app(db, var.app_id)
    _assert_variable_write_permission(
        db,
        current_user,
        var.app_id,
        var.scope_type,
        var.scope_ref,
        change_reason=payload.change_reason,
    )

    if var.is_secret and payload.is_secret is False:
        if payload.value is None or payload.value == MASKED_SECRET:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="降级敏感变量为普通变量时必须显式提供新的明文值，不可沿用原加密值或 ***MASKED***",
            )

    if payload.var_type is not None:
        vt = payload.var_type.strip().lower()
        if vt not in VALID_VAR_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的 var_type: {payload.var_type}",
            )
        var.var_type = vt
    if payload.paas_group is not None:
        var.paas_group = payload.paas_group.strip()
    if payload.is_secret is not None:
        var.is_secret = bool(payload.is_secret)
    if payload.description is not None:
        var.description = payload.description.strip()
    if payload.value is not None:
        # Preserve existing encrypted secret if caller sends back the mask placeholder
        if not (var.is_secret and payload.value == MASKED_SECRET):
            var.value_enc = encrypt_text(payload.value)

    var.updated_by = current_user.username
    var.updated_at = utc_now()
    db.commit()
    db.refresh(var)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="VARIABLE",
        action="update_variable",
        target=f"app:{app_obj.code}/{var.scope_type}:{var.scope_ref}/{var.key}",
        detail=f"var_id={var.id}, is_secret={var.is_secret}, reason={(payload.change_reason or '').strip()}",
        client_ip=client_ip,
    )
    return serialize_variable(var, mask_secrets=True)


@router.delete("/{var_id}", status_code=status.HTTP_200_OK)
def delete_variable(
    var_id: int,
    request: Request,
    change_reason: str = Query("", max_length=1000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    var = db.query(AppVariable).filter(AppVariable.id == var_id).first()
    if not var:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="变量不存在")

    app_obj = _require_app(db, var.app_id)
    _assert_variable_write_permission(
        db,
        current_user,
        var.app_id,
        var.scope_type,
        var.scope_ref,
        change_reason=change_reason,
    )

    target = f"app:{app_obj.code}/{var.scope_type}:{var.scope_ref}/{var.key}"
    db.delete(var)
    db.commit()

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="VARIABLE",
        action="delete_variable",
        target=target,
        detail=f"var_id={var_id}, reason={(change_reason or '').strip()}",
        client_ip=client_ip,
    )
    return {"deleted": True, "id": var_id}

from io import BytesIO
import json
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from openpyxl import Workbook, load_workbook
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from backend.core.crypto import decrypt_text, encrypt_text
from backend.core.state_store import get_state_store
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import AppVariable, VariableImportLog
from backend.models.models import ServerAsset

MASKED_SECRET = "***MASKED***"
DELETE_SENTINEL = "__DELETE__"

VALID_VAR_TYPES = {"dynamic", "paas", "non_paas"}
VALID_LEVELS = {"common", "node"}
VALID_SCOPE_TYPES = {"env", "version"}
VALID_ENVS = {"dev", "preprod", "prod"}

EXCEL_HEADERS = [
    "key",
    "value",
    "var_type",
    "level",
    "target_node_id",
    "paas_group",
    "is_secret",
    "description",
]

_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.\-/]+$")
_PLACEHOLDER_PATTERN = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
_PREVIEW_KEY_PREFIX = "var:import:preview:"
_PREVIEW_TTL_SECONDS = 1800


def evaluate_dynamic_value(raw_value: str, context: Optional[Dict[str, Any]] = None) -> str:
    """Evaluate dynamic placeholders like {{DEPLOY_DATE}}, {{BUILD_ID}}, {{IMAGE_DIGEST}}, {{GIT_COMMIT}}."""
    if not raw_value:
        return ""
    merged: Dict[str, str] = {
        "DEPLOY_DATE": utc_now().strftime("%Y%m%d"),
        "BUILD_ID": "0",
        "IMAGE_DIGEST": "",
        "GIT_COMMIT": "HEAD",
    }
    if context:
        for k, v in context.items():
            if v is not None:
                merged[str(k)] = str(v)

    def _replace(match: re.Match) -> str:
        token = match.group(1)
        if token in merged:
            return merged[token]
        return match.group(0)

    return _PLACEHOLDER_PATTERN.sub(_replace, raw_value)


def serialize_variable(var: AppVariable, *, mask_secrets: bool = True) -> dict:
    plain = decrypt_text(var.value_enc or "")
    display_val = MASKED_SECRET if (var.is_secret and mask_secrets) else plain
    return {
        "id": var.id,
        "app_id": var.app_id,
        "var_type": var.var_type,
        "level": var.level,
        "target_node_id": var.target_node_id,
        "paas_group": var.paas_group or "",
        "scope_type": var.scope_type,
        "scope_ref": var.scope_ref,
        "key": var.key,
        "value": display_val,
        "is_secret": bool(var.is_secret),
        "description": var.description or "",
        "updated_by": var.updated_by or "",
        "created_at": utc_iso_z(var.created_at),
        "updated_at": utc_iso_z(var.updated_at),
    }


def resolve_effective_variables(
    db: Session,
    app_id: int,
    env: str,
    version_ref: Optional[str] = None,
    node_id: Optional[int] = None,
    context: Optional[Dict[str, Any]] = None,
    *,
    mask_secrets: bool = True,
) -> List[dict]:
    """Resolve effective variables using strict override priority:

    版本-节点级 (version_node) > 版本-公共级 (version_common) > 环境-节点级 (env_node) > 环境-公共级 (env_common).
    """
    env_norm = (env or "").strip().lower()
    ver_norm = (version_ref or "").strip()

    scope_filters = [
        and_(AppVariable.scope_type == "env", AppVariable.scope_ref == env_norm)
    ]
    if ver_norm:
        scope_filters.append(
            and_(AppVariable.scope_type == "version", AppVariable.scope_ref == ver_norm)
        )

    rows = (
        db.query(AppVariable)
        .filter(AppVariable.app_id == app_id, or_(*scope_filters))
        .all()
    )

    # Group into the 4 priority buckets: 1 (lowest) -> 4 (highest)
    buckets: Dict[int, List[Tuple[str, AppVariable]]] = {1: [], 2: [], 3: [], 4: []}
    for row in rows:
        if row.scope_type == "env" and row.scope_ref == env_norm:
            if row.level == "common" and row.target_node_id is None:
                buckets[1].append(("env_common", row))
            elif row.level == "node" and node_id is not None and row.target_node_id == node_id:
                buckets[2].append(("env_node", row))
        elif ver_norm and row.scope_type == "version" and row.scope_ref == ver_norm:
            if row.level == "common" and row.target_node_id is None:
                buckets[3].append(("version_common", row))
            elif row.level == "node" and node_id is not None and row.target_node_id == node_id:
                buckets[4].append(("version_node", row))

    resolved_map: Dict[str, Tuple[str, AppVariable, List[str]]] = {}
    for priority in (1, 2, 3, 4):
        for layer_name, var in buckets[priority]:
            prev = resolved_map.get(var.key)
            if prev is None:
                resolved_map[var.key] = (layer_name, var, [layer_name])
            else:
                chain = prev[2] + [layer_name]
                resolved_map[var.key] = (layer_name, var, chain)

    result: List[dict] = []
    for key in sorted(resolved_map.keys()):
        layer_name, winner, chain = resolved_map[key]
        raw_val = decrypt_text(winner.value_enc or "")
        if raw_val == DELETE_SENTINEL:
            continue
        if winner.var_type == "dynamic":
            evaluated = evaluate_dynamic_value(raw_val, context=context)
        else:
            evaluated = raw_val
        display_val = MASKED_SECRET if (winner.is_secret and mask_secrets) else evaluated
        result.append(
            {
                "id": winner.id,
                "app_id": app_id,
                "key": winner.key,
                "value": display_val,
                "effective_value": display_val,
                "var_type": winner.var_type,
                "level": winner.level,
                "target_node_id": winner.target_node_id,
                "paas_group": winner.paas_group or "",
                "scope_type": winner.scope_type,
                "scope_ref": winner.scope_ref,
                "is_secret": bool(winner.is_secret),
                "description": winner.description or "",
                "source_layer": layer_name,
                "overridden": len(chain) > 1,
                "override_chain": chain,
                "updated_by": winner.updated_by or "",
                "updated_at": utc_iso_z(winner.updated_at),
            }
        )

    result.sort(key=lambda item: (item["var_type"], item["key"]))
    return result


def build_variable_change_manual(
    db: Session,
    app_id: int,
    env: str,
    version_ref: str,
) -> dict:
    """Build structured '变量修改手册' comparing env baseline against version overrides.

    Groups entries by added/modified/deleted as well as var_type (dynamic|paas|non_paas)
    and level (common|node). Secret values are always masked as '***MASKED***'.
    """
    env_norm = (env or "").strip().lower()
    ver_norm = (version_ref or "").strip()

    env_rows = (
        db.query(AppVariable)
        .filter(
            AppVariable.app_id == app_id,
            AppVariable.scope_type == "env",
            AppVariable.scope_ref == env_norm,
        )
        .all()
    )
    ver_rows = (
        db.query(AppVariable)
        .filter(
            AppVariable.app_id == app_id,
            AppVariable.scope_type == "version",
            AppVariable.scope_ref == ver_norm,
        )
        .all()
    )

    env_map: Dict[Tuple[str, Optional[int], str], AppVariable] = {
        (r.level, r.target_node_id, r.key): r for r in env_rows
    }

    added: List[dict] = []
    modified: List[dict] = []
    deleted: List[dict] = []
    by_var_type: Dict[str, List[dict]] = {"dynamic": [], "paas": [], "non_paas": []}
    by_level: Dict[str, List[dict]] = {"common": [], "node": []}

    for vrow in sorted(ver_rows, key=lambda r: (r.var_type, r.level, r.target_node_id or 0, r.key)):
        ident = (vrow.level, vrow.target_node_id, vrow.key)
        base = env_map.get(ident)
        new_plain = decrypt_text(vrow.value_enc or "")
        is_secret = bool(vrow.is_secret or (base is not None and base.is_secret))

        if base is None:
            if new_plain == DELETE_SENTINEL:
                continue
            entry = {
                "key": vrow.key,
                "change_type": "added",
                "var_type": vrow.var_type,
                "level": vrow.level,
                "target_node_id": vrow.target_node_id,
                "paas_group": vrow.paas_group or "",
                "is_secret": is_secret,
                "old_value": None,
                "new_value": MASKED_SECRET if is_secret else new_plain,
                "description": vrow.description or "",
            }
            added.append(entry)
        else:
            old_plain = decrypt_text(base.value_enc or "")
            if new_plain == DELETE_SENTINEL:
                entry = {
                    "key": vrow.key,
                    "change_type": "deleted",
                    "var_type": vrow.var_type,
                    "level": vrow.level,
                    "target_node_id": vrow.target_node_id,
                    "paas_group": vrow.paas_group or base.paas_group or "",
                    "is_secret": is_secret,
                    "old_value": MASKED_SECRET if is_secret else old_plain,
                    "new_value": None,
                    "description": vrow.description or base.description or "",
                }
                deleted.append(entry)
            elif (
                new_plain != old_plain
                or vrow.var_type != base.var_type
                or (vrow.paas_group or "") != (base.paas_group or "")
                or bool(vrow.is_secret) != bool(base.is_secret)
            ):
                entry = {
                    "key": vrow.key,
                    "change_type": "modified",
                    "var_type": vrow.var_type,
                    "level": vrow.level,
                    "target_node_id": vrow.target_node_id,
                    "paas_group": vrow.paas_group or "",
                    "is_secret": is_secret,
                    "old_value": MASKED_SECRET if is_secret else old_plain,
                    "new_value": MASKED_SECRET if is_secret else new_plain,
                    "description": vrow.description or "",
                }
                modified.append(entry)
            else:
                continue

        by_var_type.setdefault(entry["var_type"], []).append(entry)
        by_level.setdefault(entry["level"], []).append(entry)

    return {
        "app_id": app_id,
        "env": env_norm,
        "version_ref": ver_norm,
        "summary": {
            "added": len(added),
            "modified": len(modified),
            "deleted": len(deleted),
            "total": len(added) + len(modified) + len(deleted),
        },
        "changes": {
            "added": added,
            "modified": modified,
            "deleted": deleted,
        },
        "by_var_type": by_var_type,
        "by_level": by_level,
    }


def _parse_bool(raw: Any) -> Tuple[bool, Optional[str]]:
    if raw is None or raw == "":
        return False, None
    if isinstance(raw, bool):
        return raw, None
    if isinstance(raw, (int, float)):
        if raw in (0, 1):
            return bool(int(raw)), None
        return False, f"无效布尔值: {raw}"
    text = str(raw).strip().lower()
    if text in {"true", "1", "yes", "y", "是"}:
        return True, None
    if text in {"false", "0", "no", "n", "否", ""}:
        return False, None
    return False, f"无效布尔值: {raw}"


def build_excel_template() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "variables"
    ws.append(EXCEL_HEADERS)

    guide = wb.create_sheet("说明")
    guide.append(["字段名", "是否必填", "说明"])
    guide.append(["key", "是", "变量名，仅允许字母、数字及 _ . - /"])
    guide.append(["value", "是", "变量值；敏感变量导出时为 ***MASKED***，重新导入若未修改将自动跳过并保留原加密值"])
    guide.append(["var_type", "是", "dynamic | paas | non_paas"])
    guide.append(["level", "是", "common (公共级) | node (节点级)"])
    guide.append(["target_node_id", "节点级必填", "CMDB 服务器资产 ID；common 级请留空"])
    guide.append(["paas_group", "否", "PaaS 分组标签（如 jvm / db / redis / gateway）"])
    guide.append(["is_secret", "否", "true / false，默认 false"])
    guide.append(["description", "否", "变量说明"])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_variables_excel(
    db: Session,
    app_id: int,
    scope_type: str = "env",
    scope_ref: Optional[str] = None,
    var_type: Optional[str] = None,
    level: Optional[str] = None,
    target_node_id: Optional[int] = None,
) -> bytes:
    q = db.query(AppVariable).filter(AppVariable.app_id == app_id)
    if scope_type:
        q = q.filter(AppVariable.scope_type == scope_type)
    if scope_ref:
        q = q.filter(AppVariable.scope_ref == scope_ref)
    if var_type:
        q = q.filter(AppVariable.var_type == var_type)
    if level:
        q = q.filter(AppVariable.level == level)
    if target_node_id is not None:
        q = q.filter(AppVariable.target_node_id == target_node_id)

    rows = q.order_by(AppVariable.var_type.asc(), AppVariable.level.asc(), AppVariable.key.asc()).all()

    wb = Workbook()
    ws = wb.active
    ws.title = "variables"
    ws.append(EXCEL_HEADERS)
    for var in rows:
        plain = decrypt_text(var.value_enc or "")
        export_val = MASKED_SECRET if var.is_secret else plain
        ws.append(
            [
                var.key,
                export_val,
                var.var_type,
                var.level,
                var.target_node_id,
                var.paas_group or "",
                bool(var.is_secret),
                var.description or "",
            ]
        )

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def preview_variables_excel(
    db: Session,
    *,
    app_id: int,
    scope_type: str,
    scope_ref: str,
    file_bytes: bytes,
    filename: str,
    operator_user_id: int,
) -> dict:
    try:
        # Read-only: stream rows from the workbook instead of building the whole cell model.
        wb = load_workbook(BytesIO(file_bytes), data_only=True, read_only=True)
    except Exception as exc:
        raise ValueError(f"无法解析 Excel 文件: {exc}") from exc
    try:
        ws = wb["variables"] if "variables" in wb.sheetnames else wb.active
        all_rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    if not all_rows:
        raise ValueError("Excel 文件为空，缺少表头行")

    header_row = [str(c).strip().lower() if c is not None else "" for c in all_rows[0]]
    col_idx: Dict[str, int] = {name: i for i, name in enumerate(header_row) if name}
    required_cols = {"key", "value", "var_type", "level"}
    missing_cols = required_cols - set(col_idx.keys())
    if missing_cols:
        raise ValueError(f"Excel 缺少必要列: {', '.join(sorted(missing_cols))}")

    existing_rows = (
        db.query(AppVariable)
        .filter(
            AppVariable.app_id == app_id,
            AppVariable.scope_type == scope_type,
            AppVariable.scope_ref == scope_ref,
        )
        .all()
    )
    existing_map: Dict[Tuple[str, Optional[int], str], AppVariable] = {
        (r.level, r.target_node_id, r.key): r for r in existing_rows
    }

    valid_server_ids = {row[0] for row in db.query(ServerAsset.id).all()}

    def _cell(row_vals: tuple, col_name: str):
        idx = col_idx.get(col_name)
        if idx is None or idx >= len(row_vals):
            return None
        return row_vals[idx]

    seen_idents: set = set()
    preview_rows: List[dict] = []
    commit_rows: List[dict] = []
    counts = {"add": 0, "update": 0, "skip": 0, "error": 0}

    for row_num, raw_row in enumerate(all_rows[1:], start=2):
        if raw_row is None or all(c is None or str(c).strip() == "" for c in raw_row):
            continue

        key_raw = _cell(raw_row, "key")
        val_raw = _cell(raw_row, "value")
        vt_raw = _cell(raw_row, "var_type")
        lvl_raw = _cell(raw_row, "level")
        node_raw = _cell(raw_row, "target_node_id")
        group_raw = _cell(raw_row, "paas_group")
        secret_raw = _cell(raw_row, "is_secret")
        desc_raw = _cell(raw_row, "description")

        key = str(key_raw).strip() if key_raw is not None else ""
        value_str = "" if val_raw is None else str(val_raw)
        var_type = str(vt_raw).strip().lower() if vt_raw is not None else ""
        level = str(lvl_raw).strip().lower() if lvl_raw is not None else ""
        paas_group = str(group_raw).strip() if group_raw is not None else ""
        description = str(desc_raw).strip() if desc_raw is not None else ""

        errors: List[str] = []
        if not key:
            errors.append("变量 key 不能为空")
        elif len(key) > 256 or not _KEY_PATTERN.match(key):
            errors.append(f"非法变量 key: {key}")

        if var_type not in VALID_VAR_TYPES:
            errors.append(f"不支持的 var_type: {var_type}（允许值: dynamic, paas, non_paas）")

        if level not in VALID_LEVELS:
            errors.append(f"不支持的 level: {level}（允许值: common, node）")

        is_secret, bool_err = _parse_bool(secret_raw)
        if bool_err:
            errors.append(bool_err)

        target_node_id: Optional[int] = None
        if node_raw is not None and str(node_raw).strip() != "":
            if isinstance(node_raw, bool):
                errors.append(f"target_node_id 必须为整数: {node_raw}")
            elif isinstance(node_raw, int):
                target_node_id = node_raw
            elif isinstance(node_raw, float):
                if node_raw.is_integer():
                    target_node_id = int(node_raw)
                else:
                    errors.append(f"target_node_id 必须为整数: {node_raw}")
            else:
                node_str = str(node_raw).strip()
                try:
                    target_node_id = int(node_str)
                except ValueError:
                    try:
                        node_float = float(node_str)
                        if node_float.is_integer():
                            target_node_id = int(node_float)
                        else:
                            errors.append(f"target_node_id 必须为整数: {node_raw}")
                    except ValueError:
                        errors.append(f"target_node_id 必须为整数: {node_raw}")

        if level == "node":
            if target_node_id is None:
                errors.append("节点级变量必须提供 target_node_id")
            elif target_node_id not in valid_server_ids:
                errors.append(f"目标节点不存在: target_node_id={target_node_id}")
        elif level == "common" and target_node_id is not None:
            errors.append("公共级变量 (common) 不允许指定 target_node_id")

        ident = (level, target_node_id, key)
        if not errors:
            if ident in seen_idents:
                errors.append(f"Excel 中存在重复变量定义: {key}")
            else:
                seen_idents.add(ident)

        existing = existing_map.get(ident) if not errors else None

        if errors:
            action = "error"
            old_display = None
            new_display = MASKED_SECRET if is_secret else value_str
            err_msg = "; ".join(errors)
            preserve_secret = False
        elif existing is None:
            if is_secret and value_str == MASKED_SECRET:
                action = "error"
                old_display = None
                new_display = MASKED_SECRET
                err_msg = "新增敏感变量不能使用占位符 ***MASKED***"
                preserve_secret = False
            else:
                action = "add"
                old_display = None
                new_display = MASKED_SECRET if is_secret else value_str
                err_msg = None
                preserve_secret = False
        else:
            existing_plain = decrypt_text(existing.value_enc or "")
            old_display = MASKED_SECRET if existing.is_secret else existing_plain
            err_msg = None

            # Review Focus #1: Never overwrite an existing encrypted secret with '***MASKED***'
            # And never allow downgrading is_secret: True -> False without an explicit new plaintext value
            if existing.is_secret and value_str == MASKED_SECRET:
                if not bool(is_secret):
                    action = "error"
                    preserve_secret = False
                    new_display = MASKED_SECRET
                    err_msg = "降级敏感变量为普通变量时必须显式提供新的明文值，不可使用占位符 ***MASKED***"
                else:
                    preserve_secret = True
                    meta_same = (
                        var_type == existing.var_type
                        and paas_group == (existing.paas_group or "")
                        and description == (existing.description or "")
                    )
                    if meta_same:
                        action = "skip"
                        new_display = MASKED_SECRET
                    else:
                        action = "update"
                        new_display = MASKED_SECRET
            else:
                preserve_secret = False
                if (
                    value_str == existing_plain
                    and var_type == existing.var_type
                    and paas_group == (existing.paas_group or "")
                    and bool(is_secret) == bool(existing.is_secret)
                    and description == (existing.description or "")
                ):
                    action = "skip"
                    new_display = MASKED_SECRET if is_secret else value_str
                else:
                    action = "update"
                    new_display = MASKED_SECRET if is_secret else value_str

        counts[action] += 1
        preview_row = {
            "row_num": row_num,
            "key": key,
            "var_type": var_type,
            "level": level,
            "target_node_id": target_node_id,
            "paas_group": paas_group,
            "is_secret": is_secret,
            "description": description,
            "action": action,
            "old_value": old_display,
            "new_value": new_display,
            "error": err_msg,
        }
        preview_rows.append(preview_row)

        commit_rows.append(
            {
                "row_num": row_num,
                "key": key,
                "var_type": var_type,
                "level": level,
                "target_node_id": target_node_id,
                "paas_group": paas_group,
                "is_secret": is_secret,
                "description": description,
                "action": action,
                "preserve_secret": preserve_secret,
                "value_enc": "" if preserve_secret or action in {"skip", "error"} else encrypt_text(value_str),
                "existing_id": existing.id if existing is not None else None,
            }
        )

    preview_token = uuid.uuid4().hex
    summary = {
        "total": len(preview_rows),
        "add": counts["add"],
        "update": counts["update"],
        "skip": counts["skip"],
        "error": counts["error"],
    }

    stored_payload = {
        "app_id": app_id,
        "scope_type": scope_type,
        "scope_ref": scope_ref,
        "filename": filename or "import.xlsx",
        "operator_user_id": operator_user_id,
        "summary": summary,
        "rows": commit_rows,
    }
    get_state_store().set(
        f"{_PREVIEW_KEY_PREFIX}{preview_token}",
        json.dumps(stored_payload, ensure_ascii=False),
        ttl_seconds=_PREVIEW_TTL_SECONDS,
    )

    return {
        "preview_token": preview_token,
        "app_id": app_id,
        "scope_type": scope_type,
        "scope_ref": scope_ref,
        "filename": filename or "import.xlsx",
        "summary": summary,
        "rows": preview_rows,
    }


def load_import_preview(preview_token: str) -> Optional[dict]:
    raw = get_state_store().get(f"{_PREVIEW_KEY_PREFIX}{preview_token}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def commit_variables_excel(
    db: Session,
    *,
    preview_token: str,
    preview_data: dict,
    operator_username: str,
    change_reason: str = "",
    ignore_errors: bool = False,
) -> dict:
    error_count = int(preview_data["summary"].get("error", 0))
    if error_count > 0 and not ignore_errors:
        raise ValueError(f"预检结果包含 {error_count} 条错误行，请修正后重新上传（或显式启用 ignore_errors）")

    app_id = int(preview_data["app_id"])
    scope_type = preview_data["scope_type"]
    scope_ref = preview_data["scope_ref"]
    now = utc_now()

    added_count = 0
    updated_count = 0
    skipped_count = 0

    for item in preview_data["rows"]:
        action = item["action"]
        if action == "error":
            continue
        if action == "skip":
            skipped_count += 1
            continue

        if action == "add":
            # Guard against race condition if inserted between preview and commit
            dup = (
                db.query(AppVariable)
                .filter(
                    AppVariable.app_id == app_id,
                    AppVariable.scope_type == scope_type,
                    AppVariable.scope_ref == scope_ref,
                    AppVariable.level == item["level"],
                    AppVariable.target_node_id == item["target_node_id"],
                    AppVariable.key == item["key"],
                )
                .first()
            )
            if dup is None:
                var = AppVariable(
                    app_id=app_id,
                    var_type=item["var_type"],
                    level=item["level"],
                    target_node_id=item["target_node_id"],
                    paas_group=item["paas_group"],
                    scope_type=scope_type,
                    scope_ref=scope_ref,
                    key=item["key"],
                    value_enc=item["value_enc"],
                    is_secret=bool(item["is_secret"]),
                    description=item["description"],
                    updated_by=operator_username,
                    created_at=now,
                    updated_at=now,
                )
                db.add(var)
                added_count += 1
            else:
                dup.var_type = item["var_type"]
                dup.paas_group = item["paas_group"]
                dup.is_secret = bool(item["is_secret"])
                dup.description = item["description"]
                if not item.get("preserve_secret"):
                    dup.value_enc = item["value_enc"]
                dup.updated_by = operator_username
                dup.updated_at = now
                updated_count += 1
        elif action == "update":
            existing = None
            if item.get("existing_id"):
                existing = db.query(AppVariable).filter(AppVariable.id == item["existing_id"]).first()
            if existing is None:
                existing = (
                    db.query(AppVariable)
                    .filter(
                        AppVariable.app_id == app_id,
                        AppVariable.scope_type == scope_type,
                        AppVariable.scope_ref == scope_ref,
                        AppVariable.level == item["level"],
                        AppVariable.target_node_id == item["target_node_id"],
                        AppVariable.key == item["key"],
                    )
                    .first()
                )
            if existing is None:
                continue
            existing.var_type = item["var_type"]
            existing.paas_group = item["paas_group"]
            existing.description = item["description"]
            # Review Focus #1: never overwrite encrypted secret or downgrade is_secret when preserve_secret is True
            if item.get("preserve_secret"):
                existing.is_secret = True
            else:
                existing.is_secret = bool(item["is_secret"])
                existing.value_enc = item["value_enc"]
            existing.updated_by = operator_username
            existing.updated_at = now
            updated_count += 1

    log = VariableImportLog(
        app_id=app_id,
        scope_type=scope_type,
        scope_ref=scope_ref,
        filename=preview_data.get("filename", ""),
        operator=operator_username,
        added_count=added_count,
        updated_count=updated_count,
        skipped_count=skipped_count,
        error_count=error_count,
        change_reason=change_reason,
        summary_json=json.dumps(
            {
                "added": added_count,
                "updated": updated_count,
                "skipped": skipped_count,
                "error": error_count,
            },
            ensure_ascii=False,
        ),
        created_at=now,
    )
    db.add(log)
    db.commit()
    db.refresh(log)

    get_state_store().delete(f"{_PREVIEW_KEY_PREFIX}{preview_token}")

    return {
        "import_log_id": log.id,
        "app_id": app_id,
        "scope_type": scope_type,
        "scope_ref": scope_ref,
        "added_count": added_count,
        "updated_count": updated_count,
        "skipped_count": skipped_count,
        "error_count": error_count,
    }

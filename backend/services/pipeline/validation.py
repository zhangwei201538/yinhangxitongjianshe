from __future__ import annotations

from copy import deepcopy
from typing import Any, List, Optional

from fastapi import HTTPException, status

from backend.services.command_guard import assess_command
from backend.services.pipeline.catalog import (
    BANK_TEMPLATES_MAP,
    PROMOTION_SOURCE_ENVS,
    STEP_CATALOG_MAP,
    STEP_CONFIG_SCHEMAS,
)


def _validate_step_config(step_type: str, raw_cfg: Any, *, where: str) -> dict:
    """Reject keys the engine does not read and values outside the allowed set; fill in defaults."""
    schema = STEP_CONFIG_SCHEMAS[step_type]
    cfg = dict(raw_cfg)
    unknown = sorted(str(k) for k in cfg if k not in schema)
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{where} ({step_type}) 含不支持的配置键: {', '.join(unknown)}；"
                f"允许的键: {', '.join(schema)}"
            ),
        )
    for key, rule in schema.items():
        if key not in cfg:
            cfg[key] = rule["default"]
            continue
        value = cfg[key]
        rule_type = rule["type"]
        if rule_type == "bool":
            if not isinstance(value, bool):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{where} ({step_type}) 配置 {key} 必须为布尔值",
                )
            continue
        if rule_type == "int":
            if value is None and rule.get("default", 0) is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int) or not (
                rule["min_value"] <= value <= rule["max_value"]
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"{where} ({step_type}) 配置 {key} 必须为 {rule['min_value']} 到 "
                        f"{rule['max_value']} 之间的整数"
                    ),
                )
            continue
        if rule_type == "text":
            if not isinstance(value, str) or len(value) > rule["max_length"]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{where} ({step_type}) 配置 {key} 必须为不超过 {rule['max_length']} 字的文本",
                )
            if key == "deploy_command" and value.strip():
                # A deploy command runs unattended: it cannot be one the batch engine would hold
                # back for an interactive confirmation, nor one it refuses outright.
                level, reasons = assess_command(value)
                if level != "ok":
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"{where} 部署命令不可用：" + "；".join(reasons),
                    )
            cfg[key] = value.strip()
            continue
        norm = str(value).strip().lower()
        if norm not in rule["values"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"{where} ({step_type}) 配置 {key} 不支持取值: {value}；"
                    f"允许值: {', '.join(rule['values'])}"
                ),
            )
        cfg[key] = norm
    if step_type == "promote_image" and PROMOTION_SOURCE_ENVS.get(cfg["target_env"]) != cfg["source_env"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{where} 晋级路径不合法: {cfg['source_env']} -> {cfg['target_env']}；"
                "仅支持 dev -> preprod 或 preprod -> prod"
            ),
        )
    return cfg


def validate_and_normalize_stages(stages: Any) -> List[dict]:
    """Validate structured JSON stages/steps definition (no YAML)."""
    if not isinstance(stages, list) or len(stages) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="流水线 stages 必须为非空阶段数组",
        )
    normalized: List[dict] = []
    for s_idx, stage in enumerate(stages):
        if not isinstance(stage, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"stages[{s_idx}] 必须为对象",
            )
        stage_name = str(stage.get("name") or f"阶段 {s_idx + 1}").strip()
        raw_steps = stage.get("steps")
        if not isinstance(raw_steps, list) or len(raw_steps) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"stages[{s_idx}] ({stage_name}) 必须包含至少一个步骤",
            )
        norm_steps: List[dict] = []
        for st_idx, step in enumerate(raw_steps):
            if not isinstance(step, dict):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"stages[{s_idx}].steps[{st_idx}] 必须为对象",
                )
            step_type = str(step.get("step_type") or "").strip()
            if step_type not in STEP_CATALOG_MAP:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"不支持的积木步骤类型: {step_type}，允许值: {', '.join(sorted(STEP_CATALOG_MAP))}",
                )
            where = f"stages[{s_idx}].steps[{st_idx}]"
            step_name = str(step.get("step_name") or STEP_CATALOG_MAP[step_type]["label"]).strip()
            raw_cfg = step.get("config")
            if raw_cfg is not None and not isinstance(raw_cfg, dict):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{where} 的 config 必须为对象",
                )
            cfg = _validate_step_config(step_type, raw_cfg or {}, where=where)
            norm_steps.append(
                {
                    "step_type": step_type,
                    "step_name": step_name,
                    "config": cfg,
                }
            )
        normalized.append({"name": stage_name, "steps": norm_steps})
    return normalized


def resolve_stages_from_input(
    *,
    template_key: Optional[str],
    stages: Optional[List[dict]],
) -> tuple[str, List[dict]]:
    tpl_key = (template_key or "").strip()
    if stages is not None:
        return tpl_key, validate_and_normalize_stages(stages)
    if tpl_key:
        tpl = BANK_TEMPLATES_MAP.get(tpl_key)
        if tpl is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"未知的银行流水线模板: {tpl_key}，可选: {', '.join(sorted(BANK_TEMPLATES_MAP))}",
            )
        # 模板与自定义 stages 走同一套校验：模板不可能绕过配置白名单。
        return tpl_key, validate_and_normalize_stages(deepcopy(tpl["stages"]))
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="创建流水线必须指定 template_key 或自定义 stages 结构",
    )

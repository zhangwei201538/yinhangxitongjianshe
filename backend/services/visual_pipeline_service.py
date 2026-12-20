"""兼容门面：可视化流水线编排与执行引擎。

实现按职责拆分在 :mod:`backend.services.pipeline`：
``support``（共用常量与通知）、``catalog``（步骤目录与模板）、``validation``（定义校验）、
``records``（步骤记录与失败审计）、``engine``（步骤推进与门禁）、``runtime``（租约与后台池）、
``lifecycle``（创建、签核、审批、取消/回滚）与 ``serialization``（响应组装）。

本模块保留原有导入路径并 re-export 全部既有公共符号及兼容用私有符号；新代码可直接从子模块导入。
"""
from __future__ import annotations

from backend.core.config import settings as settings
from backend.core.state_store import state_backend_is_shared as state_backend_is_shared
from backend.services.audit_service import record_audit as record_audit
from backend.services.command_guard import assess_command as assess_command
from backend.services.executors import (
    EXECUTOR_SIMULATION as EXECUTOR_SIMULATION,
    build_runtime_context as build_runtime_context,
    get_executor as get_executor,
    not_configured_outcome as not_configured_outcome,
    safe_json_loads as safe_json_loads,
)
from backend.services.executors.base import manual_output as manual_output
from backend.services.pipeline.catalog import (
    BANK_PIPELINE_TEMPLATES,
    BANK_TEMPLATES_MAP,
    PROMOTION_SOURCE_ENVS,
    STEP_CATALOG,
    STEP_CATALOG_MAP,
    STEP_CONFIG_SCHEMAS,
    list_pipeline_templates,
)
from backend.services.pipeline.engine import (
    _advance_pipeline_steps as _advance_pipeline_steps,
    _execute_single_step as _execute_single_step,
)
from backend.services.pipeline.lifecycle import (
    _skip_unfinished_steps as _skip_unfinished_steps,
    abandon_pipeline_run,
    cancel_pipeline_run,
    create_pipeline_run,
    enforce_sod_for_ops,
    enforce_sod_for_qa,
    ops_approve_pipeline_run,
    qa_signoff_pipeline_run,
    rollback_pipeline_run,
)
from backend.services.pipeline.records import (
    _append_log as _append_log,
    _fail_run as _fail_run,
    _fail_step as _fail_step,
    _finish_step as _finish_step,
    _safe_json_loads as _safe_json_loads,
    _stage_step_config_map as _stage_step_config_map,
    load_run_steps,
)
from backend.services.pipeline.runtime import (
    _PIPELINE_LEASE_MANAGER as _PIPELINE_LEASE_MANAGER,
    _RUN_EXECUTOR as _RUN_EXECUTOR,
    _RUN_INFLIGHT as _RUN_INFLIGHT,
    _RUN_INFLIGHT_LOCK as _RUN_INFLIGHT_LOCK,
    _RUN_POOL_LOCK as _RUN_POOL_LOCK,
    PipelineLeaseGuard,
    _fail_run_in_fresh_session as _fail_run_in_fresh_session,
    _get_run_executor as _get_run_executor,
    _lease_from_payload as _lease_from_payload,
    _pipeline_lease_manager_for_owner as _pipeline_lease_manager_for_owner,
    _run_in_background as _run_in_background,
    dispatch_pipeline_run,
    get_inflight_run_count,
    get_pipeline_lease_manager,
    mark_interrupted_runs,
    pipeline_lease_name,
    recover_expired_pipeline_runs,
    release_run_slot,
    reserve_run_slot,
    run_queue_limit,
    shutdown_pipeline_executor,
)
from backend.services.pipeline.serialization import (
    _was_interrupted as _was_interrupted,
    mask_prod_targets,
    serialize_pipeline,
    serialize_pipeline_run,
    serialize_step_run,
)
from backend.services.pipeline.support import (
    IMAGE_PRODUCING_STEP_TYPES,
    ROLLBACKABLE_RUN_STATUSES,
    UNFINISHED_STEP_STATUSES,
    VALID_EXECUTION_MODES,
    _app_code as _app_code,
    app_role_member_ids,
    logger,
    notify_users,
    pipeline_live_enabled,
    run_link_path,
)
from backend.services.pipeline.validation import (
    _validate_step_config as _validate_step_config,
    resolve_stages_from_input,
    validate_and_normalize_stages,
)
from backend.services.release_bundle_service import (
    _redact_secrets_in_text as _redact_secrets_in_text,
    freeze_release_bundle as freeze_release_bundle,
    redact_change_doc as redact_change_doc,
    run_qa_secondary_diff as run_qa_secondary_diff,
    serialize_release_bundle as serialize_release_bundle,
)

__all__ = [
    "BANK_PIPELINE_TEMPLATES",
    "BANK_TEMPLATES_MAP",
    "IMAGE_PRODUCING_STEP_TYPES",
    "PipelineLeaseGuard",
    "PROMOTION_SOURCE_ENVS",
    "ROLLBACKABLE_RUN_STATUSES",
    "STEP_CATALOG",
    "STEP_CATALOG_MAP",
    "STEP_CONFIG_SCHEMAS",
    "UNFINISHED_STEP_STATUSES",
    "VALID_EXECUTION_MODES",
    "abandon_pipeline_run",
    "app_role_member_ids",
    "cancel_pipeline_run",
    "create_pipeline_run",
    "dispatch_pipeline_run",
    "enforce_sod_for_ops",
    "enforce_sod_for_qa",
    "get_inflight_run_count",
    "get_pipeline_lease_manager",
    "list_pipeline_templates",
    "load_run_steps",
    "logger",
    "mark_interrupted_runs",
    "mask_prod_targets",
    "notify_users",
    "ops_approve_pipeline_run",
    "pipeline_live_enabled",
    "pipeline_lease_name",
    "qa_signoff_pipeline_run",
    "recover_expired_pipeline_runs",
    "release_run_slot",
    "reserve_run_slot",
    "resolve_stages_from_input",
    "rollback_pipeline_run",
    "run_link_path",
    "run_queue_limit",
    "serialize_pipeline",
    "serialize_pipeline_run",
    "serialize_step_run",
    "shutdown_pipeline_executor",
    "validate_and_normalize_stages",
]

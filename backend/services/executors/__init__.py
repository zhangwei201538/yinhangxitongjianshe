"""流水线步骤执行器注册表。

一个步骤在某一种执行模式下要么有执行器（真实执行或演练），要么没有。没有时步骤必须失败并标记
``not_configured``；引擎不得替它编造成功结果。
"""
from __future__ import annotations

from typing import Callable, Dict, Optional

from backend.services.executors import batch_deploy, common, simulation
from backend.services.executors.base import (
    EXECUTOR_LIVE,
    EXECUTOR_MANUAL,
    EXECUTOR_NOT_CONFIGURED,
    EXECUTOR_SIMULATION,
    StepOutcome,
    live_output,
    not_configured_outcome,
    simulation_output,
)
from backend.services.executors.context import build_runtime_context, safe_json_loads

StepExecutor = Callable[..., StepOutcome]

# 只在演练模式有意义的步骤：真实执行模式下尚无可用的执行器。
SIMULATION_ONLY_EXECUTORS: Dict[str, StepExecutor] = {
    "git_build": simulation.git_build,
    "push_dev_image": simulation.push_dev_image,
    "paas_or_batch_deploy": simulation.paas_or_batch_deploy,
}

# 两种模式下都真实执行的步骤：它们产生真实记录或完成真实比对。
SHARED_EXECUTORS: Dict[str, StepExecutor] = {
    "ai_doc_audit": common.ai_doc_audit,
    "promote_image": common.promote_image_step,
    "publish_announcement": common.publish_announcement,
}

# 仅真实执行模式可用的执行器（接入新的真实执行器时在这里登记）。
# 批量部署在真实模式下真的会到主机上执行；K8s 滚动发布尚无执行器，按未接入处理。
LIVE_ONLY_EXECUTORS: Dict[str, StepExecutor] = {
    "paas_or_batch_deploy": batch_deploy.live_batch_deploy,
}

EXECUTION_MODES = ("simulation", "live")

_REGISTRY: Dict[tuple, StepExecutor] = {}
for _mode in EXECUTION_MODES:
    for _step_type, _executor in SHARED_EXECUTORS.items():
        _REGISTRY[(_step_type, _mode)] = _executor
for _step_type, _executor in SIMULATION_ONLY_EXECUTORS.items():
    _REGISTRY[(_step_type, "simulation")] = _executor
for _step_type, _executor in LIVE_ONLY_EXECUTORS.items():
    _REGISTRY[(_step_type, "live")] = _executor


def get_executor(step_type: str, mode: str) -> Optional[StepExecutor]:
    """Return the executor for a step in a mode, or None when nothing can run it."""
    return _REGISTRY.get((step_type, mode))


def executor_label(step_type: str, mode: str) -> str:
    """How a step is carried out in a mode: manual / live / simulation / not_configured."""
    if step_type in common.GATE_STEP_TYPES:
        return EXECUTOR_MANUAL
    if get_executor(step_type, mode) is None:
        return EXECUTOR_NOT_CONFIGURED
    if step_type in SIMULATION_ONLY_EXECUTORS:
        return EXECUTOR_SIMULATION
    return EXECUTOR_LIVE

__all__ = [
    "EXECUTION_MODES",
    "EXECUTOR_LIVE",
    "EXECUTOR_MANUAL",
    "EXECUTOR_NOT_CONFIGURED",
    "EXECUTOR_SIMULATION",
    "LIVE_ONLY_EXECUTORS",
    "SHARED_EXECUTORS",
    "SIMULATION_ONLY_EXECUTORS",
    "StepOutcome",
    "build_runtime_context",
    "executor_label",
    "get_executor",
    "live_output",
    "not_configured_outcome",
    "safe_json_loads",
    "simulation_output",
]

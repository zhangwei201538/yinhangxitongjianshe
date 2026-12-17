"""Step executor contract for the visual pipeline engine.

An executor is a callable ``executor(db, *, run, step_config, app_obj, actor, ctx) -> StepOutcome``.
Every executor leaves a label in its output:

* ``executor="live"``       real work was performed (a record written, a check computed, a host changed);
* ``executor="simulation"``  nothing external happened, the step only demonstrates the flow;
* ``executor="not_configured"`` the platform has no implementation for this step in the requested mode.

Gates (QA sign-off, ops approval) are carried by people, not by executors; their output is labelled
``executor="manual"``.

An executor must never report success for work it did not do. When nothing real can run, say so
through :func:`not_configured_outcome` and let the engine fail the step.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

EXECUTOR_LIVE = "live"
EXECUTOR_SIMULATION = "simulation"
EXECUTOR_NOT_CONFIGURED = "not_configured"
EXECUTOR_MANUAL = "manual"

# Per-step hints shown when a live run reaches a step without a real implementation.
NOT_CONFIGURED_HINTS: Dict[str, str] = {
    "git_build": "平台尚未接入 CI 构建器，无法拉取源码或构建镜像",
    "push_dev_image": "平台尚未接入镜像库推送，无法向开发镜像库推送镜像",
    "paas_or_batch_deploy": "平台尚未接入该部署方式对应的执行器（PaaS 滚动发布需要 K8s，批量升级需要配置部署命令）",
}


@dataclass
class StepOutcome:
    """Result of one executed step.

    ``status`` is ``succeeded`` or ``failed``. A failed step may say how the engine should refuse
    it: ``failure_status`` is the HTTP status and ``failure_detail`` the message for the caller.
    """

    status: str
    logs: str
    output: Dict[str, Any] = field(default_factory=dict)
    failure_status: int = 501
    failure_detail: Optional[str] = None


def live_output(log_lines: List[str], output: Dict[str, Any]) -> StepOutcome:
    return StepOutcome("succeeded", "\n".join(log_lines), {"executor": EXECUTOR_LIVE, "simulated": False, **output})


def blocked_output(log_lines: List[str], output: Dict[str, Any], *, detail: str, status: int = 400) -> StepOutcome:
    """A real check ran and refused the release: the step fails with the caller-facing reason."""
    return StepOutcome(
        "failed",
        "\n".join(log_lines),
        {"executor": EXECUTOR_LIVE, "simulated": False, **output},
        failure_status=status,
        failure_detail=detail,
    )


def simulation_output(log_lines: List[str], output: Dict[str, Any]) -> StepOutcome:
    return StepOutcome(
        "succeeded", "\n".join(log_lines), {"executor": EXECUTOR_SIMULATION, "simulated": True, **output}
    )


def manual_output(output: Dict[str, Any]) -> Dict[str, Any]:
    """Stamp the output of a gate that a person acted on."""
    return {"executor": EXECUTOR_MANUAL, "simulated": False, **output}


def not_configured_outcome(step_type: str, mode: str) -> StepOutcome:
    """Honest result for a step that cannot really run: the step fails, nothing is faked."""
    hint = NOT_CONFIGURED_HINTS.get(step_type, "平台尚未接入该步骤的真实执行器")
    label = "真实执行" if mode == "live" else "演练"
    return StepOutcome(
        "failed",
        "\n".join(
            [
                f"[NOT-CONFIGURED] 步骤在{label}模式下没有可用的执行器，未执行任何操作。",
                f"[NOT-CONFIGURED] {hint}。",
                "[NOT-CONFIGURED] 该步骤已按失败处理；流水线不会把未执行的工作标记为成功。",
            ]
        ),
        {
            "executor": EXECUTOR_NOT_CONFIGURED,
            "executor_status": EXECUTOR_NOT_CONFIGURED,
            "simulated": False,
            "step_type": step_type,
        },
        failure_status=501,
        failure_detail=f"步骤在{label}模式下没有可用的执行器，未执行任何操作",
    )

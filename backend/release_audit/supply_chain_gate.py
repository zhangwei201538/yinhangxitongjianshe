"""Reserved release-gate checkpoint for SBOM attestation and image-signature verification.

No verifier is bundled or faked in this phase. Calling the gate without a registered
provider returns ``status='not_configured'`` and ``passed=False`` (未配置/待接入).
Integrators may inject a provider implementing :class:`SupplyChainVerifier`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol

from backend.core.config import settings
from backend.core.redaction import redact_sensitive_text

STATUS_DISABLED = "disabled"
STATUS_NOT_CONFIGURED = "not_configured"
STATUS_PASSED = "passed"
STATUS_FAILED = "failed"


@dataclass(frozen=True)
class SupplyChainEvidence:
    """Provider evidence. A pass requires SBOM presence AND a valid image signature."""

    passed: bool
    sbom_present: bool = False
    signature_valid: bool = False
    reason: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)


class SupplyChainVerifier(Protocol):
    def verify(
        self, *, artifact: str, digest: str, sbom: Optional[Mapping[str, Any] | str] = None
    ) -> SupplyChainEvidence: ...


@dataclass(frozen=True)
class SupplyChainGateResult:
    status: str
    passed: Optional[bool]
    configured: bool
    enabled: bool
    message: str
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == STATUS_PASSED and self.passed is True

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "passed": self.passed,
            "configured": self.configured,
            "enabled": self.enabled,
            "message": self.message,
            "evidence": self.evidence,
        }


class SupplyChainGateError(RuntimeError):
    """Raised by :func:`enforce_supply_chain_gate` when a required checkpoint is not green."""

    def __init__(self, result: SupplyChainGateResult) -> None:
        super().__init__(result.message)
        self.result = result


def _clean_evidence(evidence: SupplyChainEvidence) -> dict[str, Any]:
    details: dict[str, Any] = {}
    for key, value in (evidence.details or {}).items():
        if isinstance(value, str):
            details[str(key)] = redact_sensitive_text(value)[:1000]
        elif isinstance(value, (int, float, bool)) or value is None:
            details[str(key)] = value
    return {
        "passed": bool(evidence.passed),
        "sbom_present": bool(evidence.sbom_present),
        "signature_valid": bool(evidence.signature_valid),
        "reason": redact_sensitive_text(evidence.reason or "")[:1000],
        "details": details,
    }


def evaluate_supply_chain_gate(
    *,
    artifact: str,
    digest: str,
    sbom: Optional[Mapping[str, Any] | str] = None,
    verifier: Optional[SupplyChainVerifier] = None,
    enabled: Optional[bool] = None,
) -> SupplyChainGateResult:
    """Evaluate the reserved gate without fabricating a pass for missing providers."""
    active = bool(settings.SUPPLY_CHAIN_GATE_ENABLED) if enabled is None else bool(enabled)
    configured = verifier is not None
    if not active:
        return SupplyChainGateResult(
            status=STATUS_DISABLED,
            passed=None,
            configured=configured,
            enabled=False,
            message="门禁未评估：OPS_SUPPLY_CHAIN_GATE_ENABLED=false",
        )
    if not artifact.strip() or not digest.strip():
        return SupplyChainGateResult(
            status=STATUS_FAILED,
            passed=False,
            configured=configured,
            enabled=True,
            message="SBOM/验签门禁拒绝：必须提供镜像 artifact 与不可变 digest",
        )
    if verifier is None:
        return SupplyChainGateResult(
            status=STATUS_NOT_CONFIGURED,
            passed=False,
            configured=False,
            enabled=True,
            message="未配置/待接入：尚未接入 SBOM 生成与镜像签名验签器，不能判定通过",
        )
    try:
        evidence = verifier.verify(artifact=artifact.strip(), digest=digest.strip(), sbom=sbom)
    except Exception as exc:  # noqa: BLE001 - provider failure becomes an explicit failed verdict
        return SupplyChainGateResult(
            status=STATUS_FAILED,
            passed=False,
            configured=True,
            enabled=True,
            message=f"SBOM/镜像验签调用失败: {type(exc).__name__}",
        )
    if not isinstance(evidence, SupplyChainEvidence):
        return SupplyChainGateResult(
            status=STATUS_FAILED,
            passed=False,
            configured=True,
            enabled=True,
            message="SBOM/镜像验签返回了无效证据对象",
        )
    cleaned = _clean_evidence(evidence)
    verified = bool(evidence.passed and evidence.sbom_present and evidence.signature_valid)
    status = STATUS_PASSED if verified else STATUS_FAILED
    message = (
        "SBOM 已存在且镜像签名验签通过"
        if verified
        else f"SBOM/镜像验签未通过：{redact_sensitive_text(evidence.reason or '证据不完整')[:500]}"
    )
    return SupplyChainGateResult(
        status=status,
        passed=verified,
        configured=True,
        enabled=True,
        message=message,
        evidence=cleaned,
    )


def check_supply_chain_gate(**kwargs: Any) -> SupplyChainGateResult:
    """Alias kept for integration call sites that name the checkpoint a 'check'."""
    return evaluate_supply_chain_gate(**kwargs)


def enforce_supply_chain_gate(
    *,
    artifact: str,
    digest: str,
    sbom: Optional[Mapping[str, Any] | str] = None,
    verifier: Optional[SupplyChainVerifier] = None,
    required: Optional[bool] = None,
) -> SupplyChainGateResult:
    """Evaluate and optionally fail closed for callers that enable enforcement."""
    result = evaluate_supply_chain_gate(artifact=artifact, digest=digest, sbom=sbom, verifier=verifier)
    must_block = bool(settings.SUPPLY_CHAIN_GATE_REQUIRED) if required is None else bool(required)
    if must_block and not result.ok:
        raise SupplyChainGateError(result)
    return result

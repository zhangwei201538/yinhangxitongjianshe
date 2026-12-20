"""Optional two-person control verification hooks (local injectable or AAM HTTP contract)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional, Protocol

import httpx

from backend.core.config import settings
from backend.core.correlation import correlation_headers
from backend.core.resilience import CircuitBreaker, get_circuit_breaker

logger = logging.getLogger("uvicorn.error")


class DualControlError(RuntimeError):
    http_status = 400
    code = "DUAL_CONTROL_ERROR"


class InvalidDualControlToken(DualControlError):
    http_status = 403
    code = "INVALID_DUAL_CONTROL_TOKEN"


class DualControlRequired(DualControlError):
    http_status = 409
    code = "DUAL_CONTROL_REQUIRED"


class DualControlUnavailable(DualControlError):
    http_status = 503
    code = "DUAL_CONTROL_UNAVAILABLE"


@dataclass(frozen=True)
class DualControlDecision:
    valid: bool
    ticket_id: str = ""
    approvers: tuple[str, ...] = ()
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "ticket_id": self.ticket_id,
            "approvers": list(self.approvers),
            "reason": self.reason,
        }


class DualControlVerifier(Protocol):
    name: str

    def verify(self, token: str, *, username: str, operation: str, target: str) -> dict[str, Any] | bool:
        ...


class AamDualControlVerifier:
    """Calls AAM's ``/api/v1/aam/dual-control/verify`` contract.

    No local shortcut is fabricated: missing configuration is explicitly reported
    as unavailable. The URL can be overridden explicitly, or derived from issuer.
    """

    name = "aam-http"

    def __init__(
        self,
        url: Optional[str] = None,
        *,
        timeout: Optional[float] = None,
        transport=None,
        breaker: Optional[CircuitBreaker] = None,
    ) -> None:
        configured = (url or "").strip()
        if not configured and settings.AAM_ISSUER:
            configured = settings.AAM_ISSUER.rstrip("/") + "/api/v1/aam/dual-control/verify"
        self.url = configured
        self.timeout = float(timeout if timeout is not None else settings.DUAL_CONTROL_TIMEOUT_SECONDS)
        self.transport = transport
        self.breaker = breaker or get_circuit_breaker(
            "aam-dual-control",
            failure_threshold=settings.DUAL_CONTROL_CIRCUIT_FAILURE_THRESHOLD,
            recovery_timeout=float(settings.DUAL_CONTROL_CIRCUIT_RECOVERY_SECONDS),
        )

    def verify(self, token: str, *, username: str, operation: str, target: str) -> dict[str, Any]:
        if not self.url:
            raise DualControlUnavailable("AAM 双人复核验证地址未配置（OPS_AAM_DUAL_CONTROL_VERIFY_URL）")
        if not self.breaker.allow_request():
            raise DualControlUnavailable("AAM 双人复核服务熔断中，已立即降级为失败关闭")
        headers = correlation_headers({
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "X-Operation": operation,
        })
        try:
            with httpx.Client(
                timeout=self.timeout,
                verify=settings.AAM_VERIFY_TLS,
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
            ) as client:
                response = client.post(
                    self.url,
                    json={
                        "token": token,
                        "approval_token": token,
                        "username": username,
                        "operation": operation,
                        "target": target,
                    },
                    headers=headers,
                )
        except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as exc:
            self.breaker.record_failure()
            raise DualControlUnavailable("AAM 双人复核服务暂不可达，已按失败关闭处理") from exc
        except httpx.HTTPError as exc:
            self.breaker.record_failure()
            raise DualControlUnavailable("AAM 双人复核验证调用失败") from exc
        if response.status_code in {401, 403, 404, 409, 422}:
            self.breaker.record_success()
            return {"valid": False, "reason": "AAM 双人复核令牌无效、已过期或未通过"}
        if response.status_code < 200 or response.status_code >= 300:
            if response.status_code >= 500:
                self.breaker.record_failure()
            raise DualControlUnavailable(f"AAM 双人复核验证服务返回 HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            self.breaker.record_failure()
            raise DualControlUnavailable("AAM 双人复核验证响应不是合法 JSON") from exc
        self.breaker.record_success()
        if isinstance(body, bool):
            return {"valid": body}
        if not isinstance(body, dict):
            raise DualControlUnavailable("AAM 双人复核验证响应格式无效")
        valid = bool(body.get("valid") or body.get("ok") or body.get("verified") or body.get("approved"))
        return {
            "valid": valid,
            "ticket_id": str(body.get("ticket_id") or body.get("id") or body.get("challenge_id") or ""),
            "approvers": body.get("approvers") if isinstance(body.get("approvers"), list) else [],
            "reason": str(body.get("reason") or body.get("detail") or ""),
        }


_verifier_override: Optional[DualControlVerifier] = None


def set_dual_control_verifier(verifier: Optional[DualControlVerifier]) -> None:
    """Install a local/test verifier; pass ``None`` to restore the configured AAM client."""
    global _verifier_override
    _verifier_override = verifier


def get_dual_control_verifier() -> DualControlVerifier:
    return _verifier_override if _verifier_override is not None else AamDualControlVerifier()


def verify_dual_control(
    token: Optional[str],
    *,
    username: str,
    operation: str,
    target: str,
    required: Optional[bool] = None,
    verifier: Optional[DualControlVerifier] = None,
) -> dict[str, Any]:
    must_verify = bool(settings.DUAL_CONTROL_REQUIRED) if required is None else bool(required)
    raw = (token or "").strip()
    if not raw:
        if must_verify:
            raise DualControlRequired(f"高危操作 {operation} 需要双人复核令牌")
        return {"valid": True, "required": False, "skipped": True, "verifier": None}
    verifier_obj = verifier or get_dual_control_verifier()
    try:
        raw_result = verifier_obj.verify(raw, username=username, operation=operation, target=target)
    except DualControlError:
        raise
    except Exception as exc:  # A verifier failure is fail-closed and never converted to success.
        logger.error("双人复核验证器异常 verifier=%s: %s", getattr(verifier_obj, "name", "?"), type(exc).__name__)
        raise DualControlUnavailable("双人复核验证器异常，已按失败关闭处理") from exc
    if isinstance(raw_result, bool):
        result = {"valid": raw_result}
    elif isinstance(raw_result, dict):
        result = dict(raw_result)
    else:
        raise DualControlUnavailable("双人复核验证器返回了无效结果")
    if not bool(result.get("valid")):
        raise InvalidDualControlToken(str(result.get("reason") or "双人复核令牌校验未通过"))
    result.update({"required": True, "skipped": False, "verifier": getattr(verifier_obj, "name", "custom")})
    return result

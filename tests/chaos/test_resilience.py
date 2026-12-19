"""D-26 chaos tests: Redis outage, AAM outage/circuit recovery and webhook timeout degradation."""
from __future__ import annotations

import uuid

import httpx
import pytest

from backend.core.config import settings
from backend.core.leases import LeaseManager
from backend.core.resilience import CircuitBreaker, CircuitOpenError, get_circuit_breaker
from backend.core.state_store import MemoryStateStore, RedisStateStore


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_redis_outage_degrades_state_and_lease_to_local_then_recovers():
    import redis

    class FlakyRedis:
        def __init__(self) -> None:
            self.fail = True
            self.data: dict[str, str] = {}
            self.calls = 0

        def _maybe_fail(self) -> None:
            self.calls += 1
            if self.fail:
                raise redis.ConnectionError("injected redis outage")

        def set(self, key, value, nx=False, ex=None, px=None):
            self._maybe_fail()
            if nx and key in self.data:
                return None
            self.data[key] = value
            return True

        def setex(self, key, ttl, value):
            self._maybe_fail()
            self.data[key] = value

        def get(self, key):
            self._maybe_fail()
            return self.data.get(key)

        def delete(self, key):
            self._maybe_fail()
            return 1 if self.data.pop(key, None) is not None else 0

        def eval(self, *args, **kwargs):
            self._maybe_fail()
            raise AssertionError("not expected in this outage test")

    flaky = FlakyRedis()
    store = RedisStateStore.__new__(RedisStateStore)
    store._client = flaky  # type: ignore[assignment]
    store._fallback = MemoryStateStore()
    store._redis_errors = (redis.RedisError,)

    # Redis unavailable: shared-state calls degrade to process-local memory, not exceptions.
    store.set("ticket:1", "one", ttl_seconds=10)
    assert store.get("ticket:1") == "one"
    assert flaky.calls >= 2 and flaky.data == {}

    # Lease manager also degrades to its local lock during the outage.
    manager = LeaseManager(store=store, namespace=f"chaos:{uuid.uuid4().hex[:6]}")
    lease = manager.acquire("run:1", owner="degraded-worker", ttl_seconds=10)
    assert lease is not None and lease.backend == "memory"
    assert manager.renew("run:1", owner="degraded-worker", fencing_token=lease.fencing_token, ttl_seconds=10)
    assert manager.release("run:1", owner="degraded-worker", fencing_token=lease.fencing_token)

    # Redis recovers: new shared state goes back to the primary and is visible across store clients.
    flaky.fail = False
    store.set("ticket:2", "two", ttl_seconds=10)
    assert flaky.data["ticket:2"] == "two"
    assert store.get("ticket:2") == "two"
    recovered = manager.acquire("run:2", owner="healthy-worker", ttl_seconds=10)
    assert recovered is not None and recovered.backend == "redis"


def test_circuit_breaker_opens_short_circuits_then_half_open_recovers():
    clock = _Clock()
    breaker = CircuitBreaker("chaos-unit", failure_threshold=2, recovery_timeout=10, clock=clock)
    calls = {"count": 0}

    def _fail():
        calls["count"] += 1
        raise TimeoutError("injected downstream timeout")

    for _ in range(2):
        with pytest.raises(TimeoutError):
            breaker.call(_fail)
    assert breaker.state == "open"
    with pytest.raises(CircuitOpenError):
        breaker.call(_fail)
    assert calls["count"] == 2  # open circuit did not call downstream

    clock.now += 10
    assert breaker.state == "half_open"
    assert breaker.call(lambda: "recovered") == "recovered"
    assert breaker.state == "closed" and breaker.snapshot().failures == 0


def test_aam_dual_control_short_outage_fails_closed_and_recovers_after_cooldown():
    from backend.services.dual_control import AamDualControlVerifier, DualControlUnavailable

    clock = _Clock()
    breaker = CircuitBreaker("aam-chaos", failure_threshold=2, recovery_timeout=5, clock=clock)
    calls = {"count": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] <= 2:
            raise httpx.ReadTimeout("AAM temporarily unreachable", request=request)
        return httpx.Response(200, json={"valid": True, "ticket_id": "dc-recovered"})

    verifier = AamDualControlVerifier(
        "https://aam.sandbox.local/api/v1/aam/dual-control/verify",
        timeout=0.1,
        transport=httpx.MockTransport(_handler),
        breaker=breaker,
    )
    for _ in range(2):
        with pytest.raises(DualControlUnavailable):
            verifier.verify("token", username="operator", operation="batch.execute.high_risk", target="web-01")
    assert breaker.state == "open" and calls["count"] == 2
    with pytest.raises(DualControlUnavailable, match="熔断"):
        verifier.verify("token", username="operator", operation="batch.execute.high_risk", target="web-01")
    assert calls["count"] == 2
    clock.now += 5
    result = verifier.verify("token", username="operator", operation="batch.execute.high_risk", target="web-01")
    assert result["valid"] is True and result["ticket_id"] == "dc-recovered"
    assert breaker.state == "closed"


def test_webhook_timeout_opens_breaker_and_skips_until_recovery(monkeypatch):
    from backend.services.alert_service import _notify_with_retry

    monkeypatch.setattr(settings, "WEBHOOK_CIRCUIT_FAILURE_THRESHOLD", 2, raising=False)
    name = f"webhook:chaos-{uuid.uuid4().hex[:6]}"
    attempts = {"count": 0}

    def _timeout():
        attempts["count"] += 1
        raise httpx.ReadTimeout("downstream timeout")

    assert _notify_with_retry(_timeout, max_attempts=1, breaker_name=name)[0] is False
    assert _notify_with_retry(_timeout, max_attempts=1, breaker_name=name)[0] is False
    ok, info = _notify_with_retry(_timeout, max_attempts=1, breaker_name=name)
    assert ok is False and "熔断" in info
    assert attempts["count"] == 2

    breaker = get_circuit_breaker(name)
    assert breaker.state == "open"
    breaker.reset()  # represents recovery timeout elapsing
    ok, info = _notify_with_retry(lambda: (True, "HTTP 200"), max_attempts=1, breaker_name=name)
    assert ok is True and info == "HTTP 200" and breaker.state == "closed"

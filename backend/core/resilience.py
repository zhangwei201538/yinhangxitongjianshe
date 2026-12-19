"""Small circuit breaker used to contain failing downstream integrations."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

logger = logging.getLogger("aether.resilience")


class CircuitOpenError(RuntimeError):
    """The downstream is in open-circuit state; callers should degrade immediately."""


@dataclass
class CircuitSnapshot:
    name: str
    state: str
    failures: int
    opened_at: Optional[float]
    failure_threshold: int
    recovery_timeout: float


class CircuitBreaker:
    """Thread-safe closed -> open -> half-open -> closed breaker with injected clock."""

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 3,
        recovery_timeout: float = 30.0,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self.name = name
        self.failure_threshold = max(1, int(failure_threshold))
        self.recovery_timeout = max(0.0, float(recovery_timeout))
        self.clock = clock or time.monotonic
        self._lock = threading.RLock()
        self._state = "closed"
        self._failures = 0
        self._opened_at: Optional[float] = None
        self._half_open_trial = False

    @property
    def state(self) -> str:
        with self._lock:
            if self._state == "open" and self._opened_at is not None:
                if self.clock() - self._opened_at >= self.recovery_timeout:
                    self._state = "half_open"
                    self._half_open_trial = False
            return self._state

    def allow_request(self) -> bool:
        with self._lock:
            state = self.state
            if state == "closed":
                return True
            if state == "open":
                return False
            # half-open: let exactly one probe through at a time.
            if self._half_open_trial:
                return False
            self._half_open_trial = True
            return True

    def record_success(self) -> None:
        with self._lock:
            self._state = "closed"
            self._failures = 0
            self._opened_at = None
            self._half_open_trial = False

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._state in {"half_open", "open"} or self._failures >= self.failure_threshold:
                self._state = "open"
                self._opened_at = self.clock()
                self._half_open_trial = False
            logger.warning(
                "[CIRCUIT] downstream failure name=%s failures=%s state=%s", self.name, self._failures, self._state
            )

    def reset(self) -> None:
        with self._lock:
            self._state = "closed"
            self._failures = 0
            self._opened_at = None
            self._half_open_trial = False

    def snapshot(self) -> CircuitSnapshot:
        state = self.state
        with self._lock:
            return CircuitSnapshot(
                name=self.name,
                state=state,
                failures=self._failures,
                opened_at=self._opened_at,
                failure_threshold=self.failure_threshold,
                recovery_timeout=self.recovery_timeout,
            )

    def call(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if not self.allow_request():
            raise CircuitOpenError(f"下游熔断中: {self.name}")
        try:
            result = function(*args, **kwargs)
        except Exception:
            self.record_failure()
            raise
        self.record_success()
        return result


_BREAKERS_LOCK = threading.Lock()
_BREAKERS: dict[str, CircuitBreaker] = {}


def get_circuit_breaker(name: str, *, failure_threshold: int = 5, recovery_timeout: float = 30.0) -> CircuitBreaker:
    with _BREAKERS_LOCK:
        breaker = _BREAKERS.get(name)
        if breaker is None:
            breaker = CircuitBreaker(name, failure_threshold=failure_threshold, recovery_timeout=recovery_timeout)
            _BREAKERS[name] = breaker
        return breaker


def reset_all_circuit_breakers() -> None:
    with _BREAKERS_LOCK:
        for breaker in _BREAKERS.values():
            breaker.reset()


def circuit_snapshots() -> list[dict[str, Any]]:
    with _BREAKERS_LOCK:
        return [
            {
                "name": snap.name,
                "state": snap.state,
                "failures": snap.failures,
                "failure_threshold": snap.failure_threshold,
                "recovery_timeout": snap.recovery_timeout,
            }
            for snap in (breaker.snapshot() for breaker in _BREAKERS.values())
        ]

"""Async Circuit Breaker state machine (CLOSED -> OPEN -> HALF_OPEN) with fallback & metrics."""

from __future__ import annotations

import asyncio
import enum
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.domain.exceptions import ExternalServiceError
from app.infrastructure.observability.metrics import MetricsRegistry, default_metrics

T = TypeVar("T")


class CircuitBreakerState(enum.StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreakerOpenError(ExternalServiceError):
    """Raised when a circuit breaker is OPEN and no fallback handler is supplied."""

    def __init__(self, breaker_name: str, retry_after_seconds: float) -> None:
        super().__init__(
            f"Circuit breaker '{breaker_name}' is OPEN; retry after {retry_after_seconds:.2f}s",
            service_name=breaker_name,
        )
        self.breaker_name = breaker_name
        self.retry_after_seconds = retry_after_seconds


class CircuitBreaker:
    """Async circuit breaker protecting remote calls with configurable failure thresholds."""

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        half_open_max_calls: int = 1,
        failure_exceptions: tuple[type[BaseException], ...] = (Exception,),
        metrics: MetricsRegistry | None = None,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if recovery_timeout <= 0:
            raise ValueError("recovery_timeout must be > 0")
        if half_open_max_calls < 1:
            raise ValueError("half_open_max_calls must be >= 1")

        self.name = name
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._half_open_max_calls = half_open_max_calls
        self._failure_exceptions = failure_exceptions
        self._metrics = metrics or default_metrics
        self._time = time_fn or time.monotonic

        self._state: CircuitBreakerState = CircuitBreakerState.CLOSED
        self._failure_count: int = 0
        self._opened_at: float | None = None
        self._half_open_in_flight: int = 0
        self._half_open_successes: int = 0
        self._lock = asyncio.Lock()
        self._metrics.set_circuit_breaker_state(name=self.name, state=self._state.value)

    @property
    def state(self) -> CircuitBreakerState:
        if (
            self._state == CircuitBreakerState.OPEN
            and self._opened_at is not None
            and (self._time() - self._opened_at) >= self._recovery_timeout
        ):
            return CircuitBreakerState.HALF_OPEN
        return self._state

    @property
    def failure_count(self) -> int:
        return self._failure_count

    def _transition(self, new_state: CircuitBreakerState) -> None:
        self._state = new_state
        self._metrics.set_circuit_breaker_state(name=self.name, state=new_state.value)

    def reset(self) -> None:
        """Reset breaker back to CLOSED state."""
        self._failure_count = 0
        self._opened_at = None
        self._half_open_in_flight = 0
        self._half_open_successes = 0
        self._transition(CircuitBreakerState.CLOSED)

    async def call(
        self,
        operation: Callable[[], Awaitable[T]],
        *,
        fallback: Callable[[BaseException], Awaitable[T]] | None = None,
    ) -> T:
        """Execute ``operation`` through the breaker; invoke ``fallback`` on open or failure."""
        async with self._lock:
            now = self._time()
            if self._state == CircuitBreakerState.OPEN:
                assert self._opened_at is not None
                elapsed = now - self._opened_at
                if elapsed >= self._recovery_timeout:
                    self._transition(CircuitBreakerState.HALF_OPEN)
                    self._half_open_in_flight = 0
                    self._half_open_successes = 0
                else:
                    open_err = CircuitBreakerOpenError(
                        self.name, max(0.0, self._recovery_timeout - elapsed)
                    )
                    if fallback is not None:
                        return await fallback(open_err)
                    raise open_err

            if self._state == CircuitBreakerState.HALF_OPEN:
                if self._half_open_in_flight >= self._half_open_max_calls:
                    open_err = CircuitBreakerOpenError(self.name, self._recovery_timeout)
                    if fallback is not None:
                        return await fallback(open_err)
                    raise open_err
                self._half_open_in_flight += 1

        try:
            result = await operation()
        except self._failure_exceptions as exc:
            async with self._lock:
                if self._state == CircuitBreakerState.HALF_OPEN:
                    self._half_open_in_flight = max(0, self._half_open_in_flight - 1)
                    self._opened_at = self._time()
                    self._transition(CircuitBreakerState.OPEN)
                else:
                    self._failure_count += 1
                    if self._failure_count >= self._failure_threshold:
                        self._opened_at = self._time()
                        self._transition(CircuitBreakerState.OPEN)
            if fallback is not None:
                return await fallback(exc)
            raise
        else:
            async with self._lock:
                if self._state == CircuitBreakerState.HALF_OPEN:
                    self._half_open_in_flight = max(0, self._half_open_in_flight - 1)
                    self._half_open_successes += 1
                    if self._half_open_successes >= self._half_open_max_calls:
                        self._failure_count = 0
                        self._opened_at = None
                        self._transition(CircuitBreakerState.CLOSED)
                else:
                    self._failure_count = 0
            return result

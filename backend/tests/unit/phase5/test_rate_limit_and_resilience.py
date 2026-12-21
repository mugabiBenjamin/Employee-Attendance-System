"""Unit tests for LayeredTokenBucketLimiter, retry_with_backoff, and CircuitBreaker."""

from __future__ import annotations

import asyncio

import pytest
from app.infrastructure.observability.metrics import MetricsRegistry
from app.infrastructure.rate_limit import (
    InMemoryTokenBucketStore,
    LayeredTokenBucketLimiter,
    TokenBucketRule,
)
from app.infrastructure.resilience import (
    CircuitBreaker,
    CircuitBreakerOpenError,
    CircuitBreakerState,
    compute_backoff_delay,
    retry_with_backoff,
)


class _ManualClock:
    def __init__(self, start: float = 100.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


async def test_token_bucket_burst_refill_and_three_layers() -> None:
    clock = _ManualClock()
    store = InMemoryTokenBucketStore(time_fn=clock)
    limiter = LayeredTokenBucketLimiter(
        store=store,
        endpoint_rule=TokenBucketRule(capacity=5, refill_rate=1.0),
        user_rule=TokenBucketRule(capacity=3, refill_rate=1.0),
        tenant_rule=TokenBucketRule(capacity=4, refill_rate=0.5),
        endpoint_overrides={"/api/v1/auth/login": TokenBucketRule(capacity=2, refill_rate=0.5)},
        metrics=MetricsRegistry(),
    )

    # Endpoint override capacity=2 rejects 3rd request on /login
    d1 = await limiter.check(endpoint="/api/v1/auth/login", user_key="u1", tenant_key="t1")
    d2 = await limiter.check(endpoint="/api/v1/auth/login", user_key="u1", tenant_key="t1")
    d3 = await limiter.check(endpoint="/api/v1/auth/login", user_key="u1", tenant_key="t1")
    assert d1.allowed is True
    assert d2.allowed is True
    assert d3.allowed is False
    assert d3.layer == "endpoint"
    headers = d3.to_headers()
    assert headers["X-RateLimit-Limit"] == "2"
    assert headers["X-RateLimit-Remaining"] == "0"
    assert int(headers["Retry-After"]) >= 1

    # Refill 2s at 0.5 tokens/s -> 1 token available again
    clock.advance(2.0)
    d4 = await limiter.check(endpoint="/api/v1/auth/login", user_key="u1", tenant_key="t1")
    assert d4.allowed is True

    # User layer capacity=3 triggers across distinct endpoints for same user
    store.clear()
    for ep in ("/a", "/b", "/c"):
        assert (await limiter.check(endpoint=ep, user_key="u2", tenant_key="t2")).allowed is True
    u_blocked = await limiter.check(endpoint="/d", user_key="u2", tenant_key="t2")
    assert u_blocked.allowed is False
    assert u_blocked.layer == "user"

    # Tenant layer capacity=4 triggers across distinct users in same tenant
    store.clear()
    for idx in range(4):
        assert (
            await limiter.check(endpoint="/work", user_key=f"u-{idx}", tenant_key="t-shared")
        ).allowed is True
    t_blocked = await limiter.check(endpoint="/work", user_key="u-99", tenant_key="t-shared")
    assert t_blocked.allowed is False
    assert t_blocked.layer == "tenant"


async def test_retry_with_backoff_jitter_cap_timeout_and_non_retryable() -> None:
    # Deterministic backoff math: base=0.5, max=1.5
    assert compute_backoff_delay(1, base_delay=0.5, max_delay=1.5, jitter=False) == 0.5
    assert compute_backoff_delay(2, base_delay=0.5, max_delay=1.5, jitter=False) == 1.0
    assert compute_backoff_delay(3, base_delay=0.5, max_delay=1.5, jitter=False) == 1.5
    assert (
        compute_backoff_delay(3, base_delay=0.5, max_delay=1.5, jitter=True, random_fn=lambda: 0.5)
        == 0.75
    )

    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    attempts = 0

    async def transient_op() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("reset by peer")
        return "ok"

    result = await retry_with_backoff(
        transient_op,
        max_attempts=3,
        base_delay=0.2,
        max_delay=1.0,
        sleep_fn=fake_sleep,
        random_fn=lambda: 0.5,
    )
    assert result == "ok"
    assert attempts == 3
    assert sleeps == [0.1, 0.2]

    # Non-retryable exception fails immediately on attempt 1
    non_retry_calls = 0

    async def bad_value() -> None:
        nonlocal non_retry_calls
        non_retry_calls += 1
        raise ValueError("bad input")

    with pytest.raises(ValueError, match="bad input"):
        await retry_with_backoff(bad_value, max_attempts=3, sleep_fn=fake_sleep)
    assert non_retry_calls == 1

    # Timeout triggers retry and raises TimeoutError once exhausted
    async def hanging() -> None:
        await asyncio.sleep(0.5)

    with pytest.raises(TimeoutError):
        await retry_with_backoff(
            hanging,
            max_attempts=2,
            timeout_seconds=0.01,
            sleep_fn=fake_sleep,
        )


async def test_circuit_breaker_state_transitions_and_fallback() -> None:
    clock = _ManualClock()
    breaker = CircuitBreaker(
        "smtp",
        failure_threshold=2,
        recovery_timeout=10.0,
        half_open_max_calls=1,
        metrics=MetricsRegistry(),
        time_fn=clock,
    )
    assert breaker.state == CircuitBreakerState.CLOSED

    async def failing() -> str:
        raise ConnectionError("down")

    async def succeeding() -> str:
        return "delivered"

    # 2 failures trip CLOSED -> OPEN
    with pytest.raises(ConnectionError):
        await breaker.call(failing)
    assert breaker.state == CircuitBreakerState.CLOSED

    with pytest.raises(ConnectionError):
        await breaker.call(failing)
    assert breaker.state == CircuitBreakerState.OPEN

    # While OPEN, fails fast without calling operation, or invokes fallback
    op_called = False

    async def should_not_run() -> str:
        nonlocal op_called
        op_called = True
        return "never"

    with pytest.raises(CircuitBreakerOpenError):
        await breaker.call(should_not_run)
    assert op_called is False

    fallback_res = await breaker.call(
        should_not_run,
        fallback=lambda exc: asyncio.sleep(0, result=f"fallback:{type(exc).__name__}"),
    )
    assert fallback_res == "fallback:CircuitBreakerOpenError"

    # After recovery_timeout, transitions to HALF_OPEN; failed probe re-opens
    clock.advance(10.0)
    assert breaker.state == CircuitBreakerState.HALF_OPEN
    with pytest.raises(ConnectionError):
        await breaker.call(failing)
    assert breaker.state == CircuitBreakerState.OPEN

    # Wait recovery_timeout again; successful probe closes breaker back to CLOSED
    clock.advance(10.0)
    assert breaker.state == CircuitBreakerState.HALF_OPEN
    assert await breaker.call(succeeding) == "delivered"
    assert breaker.state == CircuitBreakerState.CLOSED
    assert breaker.failure_count == 0

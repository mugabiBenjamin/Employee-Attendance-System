"""Failure & chaos tests: stampede coalescing, Redis outage failover, SMTP retry/circuit-breaker."""

from __future__ import annotations

import asyncio
from email.message import EmailMessage as MimeEmailMessage

import pytest
from app.domain.ports.mailer import EmailMessage
from app.infrastructure.cache import (
    CacheService,
    InMemoryLRUCacheBackend,
    RedisCacheBackend,
)
from app.infrastructure.mail import LogMailer, SmtpMailer
from app.infrastructure.observability import MetricsRegistry
from app.infrastructure.rate_limit import (
    LayeredTokenBucketLimiter,
    RedisTokenBucketStore,
    TokenBucketRule,
)
from app.infrastructure.resilience import CircuitBreaker, CircuitBreakerState


@pytest.mark.asyncio
async def test_stampede_single_flight_negative_cache_and_bloom_screening() -> None:
    """25 concurrent cache misses execute 1 loader; negative cache & Bloom block repeat misses."""
    metrics = MetricsRegistry()
    cache = CacheService(InMemoryLRUCacheBackend(), metrics=metrics)
    cache.register_bloom_filter("users", capacity=1000, error_rate=0.01)

    db_calls = 0

    async def slow_loader() -> dict[str, str]:
        nonlocal db_calls
        db_calls += 1
        await asyncio.sleep(0.03)
        return {"name": "Grace Hopper"}

    # Fire 25 concurrent requests for the same uncached hot key
    results = await asyncio.gather(
        *[cache.get_or_set("hot:profile:42", slow_loader, ttl=60.0) for _ in range(25)]
    )
    assert db_calls == 1
    assert all(r == {"name": "Grace Hopper"} for r in results)

    # Negative "not found" sentinel caches misses so DB is queried only once
    missing_calls = 0

    async def missing_loader() -> None:
        nonlocal missing_calls
        missing_calls += 1
        return None

    for _ in range(5):
        res = await cache.get_or_set(
            "missing:user:999", missing_loader, ttl=60.0, negative_ttl=30.0
        )
        assert res is None
    assert missing_calls == 1

    # Bloom filter screens impossible key with 0 loader calls
    bloom_calls = 0

    async def bloom_loader() -> dict[str, int]:
        nonlocal bloom_calls
        bloom_calls += 1
        return {"id": 1}

    cache.bloom_add("users", "users:known")
    assert (
        await cache.get_or_set(
            "users:definitely-impossible", bloom_loader, bloom_namespace="users"
        )
        is None
    )
    assert bloom_calls == 0

    assert (
        await cache.get_or_set("users:known", bloom_loader, bloom_namespace="users")
        == {"id": 1}
    )
    assert bloom_calls == 1


@pytest.mark.asyncio
async def test_redis_outage_falls_back_gracefully_to_in_memory_cache_and_rate_limiter() -> None:
    """Unreachable Redis automatically degrades to InMemoryLRU cache & in-memory token buckets."""
    # Port 1 on loopback refuses connections immediately
    unreachable_url = "redis://127.0.0.1:1/0"

    cache_backend = RedisCacheBackend(
        unreachable_url,
        socket_timeout=0.05,
        socket_connect_timeout=0.05,
        retry_cooldown_seconds=60.0,
    )
    cache = CacheService(cache_backend)
    try:
        # First call detects Redis down and transparently falls back to LRU
        await cache.set("tenant:1:key", b"fallback-ok", ttl_seconds=60)
        assert cache_backend.is_using_fallback is True
        assert await cache.get("tenant:1:key") == b"fallback-ok"
        assert await cache.delete_prefix("tenant:1:") == 1
        assert await cache.get("tenant:1:key") is None
    finally:
        await cache.close()

    rl_store = RedisTokenBucketStore(
        unreachable_url,
        socket_timeout=0.05,
        retry_cooldown_seconds=60.0,
    )
    limiter = LayeredTokenBucketLimiter(
        store=rl_store,
        endpoint_rule=TokenBucketRule(capacity=2, refill_rate=0.1),
    )
    try:
        d1 = await limiter.check(endpoint="POST:/api/v1/auth/login", user_key="ip:1.2.3.4")
        d2 = await limiter.check(endpoint="POST:/api/v1/auth/login", user_key="ip:1.2.3.4")
        d3 = await limiter.check(endpoint="POST:/api/v1/auth/login", user_key="ip:1.2.3.4")
        assert rl_store.is_using_fallback is True
        assert d1.allowed is True
        assert d2.allowed is True
        assert d3.allowed is False
    finally:
        await limiter.close()


@pytest.mark.asyncio
async def test_smtp_timeout_bounded_retries_circuit_breaker_open_and_recovery() -> None:
    """Hanging SMTP times out, retries boundedly, trips breaker OPEN, fails fast, then recovers."""
    metrics = MetricsRegistry()
    now_holder = [500.0]
    breaker = CircuitBreaker(
        name="smtp-chaos",
        failure_threshold=2,
        recovery_timeout=30.0,
        half_open_max_calls=1,
        metrics=metrics,
        time_fn=lambda: now_holder[0],
    )
    fallback = LogMailer(record_sent=True)

    transport_attempts = 0
    smtp_is_healthy = False
    sleep_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    async def flaky_smtp_transport(_mime: MimeEmailMessage) -> None:
        nonlocal transport_attempts
        transport_attempts += 1
        if not smtp_is_healthy:
            # Simulate hung TCP socket that exceeds per-call timeout
            await asyncio.sleep(5.0)

    mailer = SmtpMailer(
        host="smtp.blackhole.invalid",
        timeout_seconds=0.03,
        max_attempts=3,
        retry_base_delay=0.05,
        retry_max_delay=0.2,
        circuit_breaker=breaker,
        fallback_mailer=fallback,
        transport_send=flaky_smtp_transport,
        sleep_fn=fake_sleep,
    )
    msg = EmailMessage(
        to=("employee@example.com",),
        subject="Welcome",
        text_body="Hello from EAS",
    )

    # Call 1: 3 bounded timed-out attempts -> fallback logs email, breaker still CLOSED (1/2)
    await mailer.send(msg)
    assert transport_attempts == 3
    assert len(sleep_delays) == 2
    assert len(fallback.sent_messages) == 1
    assert breaker.state == CircuitBreakerState.CLOSED

    # Call 2: 3 more timed-out attempts -> breaker trips OPEN (2/2), fallback logs email
    await mailer.send(msg)
    assert transport_attempts == 6
    assert len(fallback.sent_messages) == 2
    assert breaker.state == CircuitBreakerState.OPEN

    # Prometheus gauge reflects OPEN (2.0)
    prom_text, _ = metrics.render_prometheus()
    assert b'circuit_breaker_state{name="smtp-chaos"} 2.0' in prom_text

    # Call 3 while OPEN: FAILS FAST with 0 downstream transport calls -> immediate fallback!
    await mailer.send(msg)
    assert transport_attempts == 6
    assert len(fallback.sent_messages) == 3

    # Advance past recovery_timeout & restore SMTP -> HALF_OPEN probe succeeds -> CLOSED!
    now_holder[0] += 35.0
    assert breaker.state == CircuitBreakerState.HALF_OPEN
    smtp_is_healthy = True

    await mailer.send(msg)
    assert transport_attempts == 7
    assert len(fallback.sent_messages) == 3  # delivered via SMTP, not fallback
    assert breaker.state == CircuitBreakerState.CLOSED
    prom_after, _ = metrics.render_prometheus()
    assert b'circuit_breaker_state{name="smtp-chaos"} 0.0' in prom_after

"""Layered Token-Bucket rate limiter (per-user, per-tenant, per-endpoint) with Redis/memory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.infrastructure.observability.metrics import MetricsRegistry, default_metrics

logger = logging.getLogger(__name__)

# Atomic Redis Lua script implementing token bucket refill & consumption
_REDIS_TOKEN_BUCKET_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_rate = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local ttl_ms = tonumber(ARGV[5])

local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local last_ts = tonumber(data[2])

if tokens == nil or last_ts == nil then
    tokens = capacity
    last_ts = now
else
    local elapsed = math.max(0, now - last_ts)
    tokens = math.min(capacity, tokens + elapsed * refill_rate)
    last_ts = now
end

local allowed = 0
local retry_after = 0
if tokens >= cost then
    tokens = tokens - cost
    allowed = 1
else
    if refill_rate > 0 then
        retry_after = (cost - tokens) / refill_rate
    else
        retry_after = 60
    end
end

redis.call('HSET', key, 'tokens', tokens, 'ts', last_ts)
redis.call('PEXPIRE', key, ttl_ms)
return {allowed, tostring(tokens), tostring(retry_after)}
"""


@dataclass(frozen=True, slots=True)
class TokenBucketRule:
    """Burst capacity and steady-state refill rate (tokens per second)."""

    capacity: int
    refill_rate: float

    def __post_init__(self) -> None:
        if self.capacity < 1:
            raise ValueError("capacity must be >= 1")
        if self.refill_rate <= 0:
            raise ValueError("refill_rate must be > 0")


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Outcome of evaluating one or more token-bucket rate limit layers."""

    allowed: bool
    layer: str
    limit: int
    remaining: int
    reset_after_seconds: float
    retry_after_seconds: float = 0.0

    def to_headers(self) -> dict[str, str]:
        headers = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset": str(max(0, math.ceil(self.reset_after_seconds))),
        }
        if not self.allowed:
            headers["Retry-After"] = str(max(1, math.ceil(self.retry_after_seconds)))
        return headers


class InMemoryTokenBucketStore:
    """Async in-memory token bucket store for single-instance Render deployments and tests."""

    def __init__(self, *, time_fn: Callable[[], float] | None = None) -> None:
        self._time = time_fn or time.monotonic
        # key -> (tokens, last_ts)
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = asyncio.Lock()

    async def consume(
        self,
        key: str,
        rule: TokenBucketRule,
        *,
        cost: float = 1.0,
    ) -> tuple[bool, float, float]:
        """Attempt to consume ``cost`` tokens. Returns ``(allowed, remaining, retry_after_s)``."""
        async with self._lock:
            now = self._time()
            state = self._buckets.get(key)
            if state is None:
                tokens = float(rule.capacity)
            else:
                prev_tokens, prev_ts = state
                elapsed = max(0.0, now - prev_ts)
                tokens = min(float(rule.capacity), prev_tokens + elapsed * rule.refill_rate)

            if tokens >= cost:
                tokens -= cost
                self._buckets[key] = (tokens, now)
                return True, tokens, 0.0

            retry_after = (cost - tokens) / rule.refill_rate
            self._buckets[key] = (tokens, now)
            return False, tokens, retry_after

    def clear(self) -> None:
        self._buckets.clear()


class RedisTokenBucketStore:
    """Atomic Redis Lua token bucket store with automatic fallback to InMemoryTokenBucketStore."""

    def __init__(
        self,
        redis_url: str,
        *,
        fallback: InMemoryTokenBucketStore | None = None,
        socket_timeout: float = 0.5,
        retry_cooldown_seconds: float = 15.0,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        import redis.asyncio as aioredis

        self._fallback = fallback or InMemoryTokenBucketStore(time_fn=time_fn)
        self._time = time_fn or time.monotonic
        self._retry_cooldown = retry_cooldown_seconds
        self._unhealthy_until: float = 0.0
        self._client: aioredis.Redis = aioredis.from_url(
            redis_url,
            socket_timeout=socket_timeout,
            socket_connect_timeout=socket_timeout,
            decode_responses=True,
        )
        self._script = self._client.register_script(_REDIS_TOKEN_BUCKET_LUA)

    @property
    def is_using_fallback(self) -> bool:
        return self._time() < self._unhealthy_until

    async def consume(
        self,
        key: str,
        rule: TokenBucketRule,
        *,
        cost: float = 1.0,
    ) -> tuple[bool, float, float]:
        if self.is_using_fallback:
            return await self._fallback.consume(key, rule, cost=cost)
        try:
            now = time.time()
            ttl_ms = max(2000, int((rule.capacity / rule.refill_rate) * 2000))
            res = await self._script(
                keys=[f"rl:{key}"],
                args=[rule.capacity, rule.refill_rate, now, cost, ttl_ms],
            )
            allowed = bool(int(res[0]))
            remaining = float(res[1])
            retry_after = float(res[2])
            return allowed, remaining, retry_after
        except Exception as exc:
            self._unhealthy_until = self._time() + self._retry_cooldown
            logger.warning(
                "Redis token-bucket unavailable; falling back to in-memory limiter: %s", exc
            )
            return await self._fallback.consume(key, rule, cost=cost)

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await self._client.aclose()


class LayeredTokenBucketLimiter:
    """Enforces three token-bucket layers: per-endpoint, per-user, and per-tenant."""

    def __init__(
        self,
        *,
        store: InMemoryTokenBucketStore | RedisTokenBucketStore | None = None,
        user_rule: TokenBucketRule | None = None,
        tenant_rule: TokenBucketRule | None = None,
        endpoint_rule: TokenBucketRule | None = None,
        endpoint_overrides: dict[str, TokenBucketRule] | None = None,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        self._store: InMemoryTokenBucketStore | RedisTokenBucketStore = (
            store or InMemoryTokenBucketStore()
        )
        self._user_rule = user_rule or TokenBucketRule(capacity=60, refill_rate=2.0)
        self._tenant_rule = tenant_rule or TokenBucketRule(capacity=300, refill_rate=10.0)
        self._endpoint_rule = endpoint_rule or TokenBucketRule(capacity=120, refill_rate=4.0)
        self._endpoint_overrides: dict[str, TokenBucketRule] = dict(endpoint_overrides or {})
        self._metrics = metrics or default_metrics

    @classmethod
    def from_rpm(
        cls,
        *,
        default_rpm: int = 120,
        redis_url: str | None = None,
        metrics: MetricsRegistry | None = None,
    ) -> LayeredTokenBucketLimiter:
        per_sec = max(0.5, default_rpm / 60.0)
        store: InMemoryTokenBucketStore | RedisTokenBucketStore = (
            RedisTokenBucketStore(redis_url) if redis_url else InMemoryTokenBucketStore()
        )
        return cls(
            store=store,
            user_rule=TokenBucketRule(capacity=default_rpm, refill_rate=per_sec),
            tenant_rule=TokenBucketRule(capacity=default_rpm * 5, refill_rate=per_sec * 5),
            endpoint_rule=TokenBucketRule(capacity=default_rpm * 2, refill_rate=per_sec * 2),
            metrics=metrics,
        )

    def _rule_for_endpoint(self, endpoint: str) -> TokenBucketRule:
        return self._endpoint_overrides.get(endpoint, self._endpoint_rule)

    async def check(
        self,
        *,
        endpoint: str,
        user_key: str | None = None,
        tenant_key: str | None = None,
        cost: float = 1.0,
    ) -> RateLimitDecision:
        """Evaluate endpoint, user, and tenant buckets; reject on the first exhausted layer."""
        ep_subject = user_key or tenant_key or "anon"
        checks: list[tuple[str, str, TokenBucketRule]] = [
            ("endpoint", f"ep:{endpoint}:{ep_subject}", self._rule_for_endpoint(endpoint)),
        ]
        if user_key:
            checks.append(("user", f"usr:{user_key}", self._user_rule))
        if tenant_key:
            checks.append(("tenant", f"ten:{tenant_key}", self._tenant_rule))

        strictest: RateLimitDecision | None = None
        for layer, bucket_key, rule in checks:
            allowed, remaining, retry_after = await self._store.consume(
                bucket_key, rule, cost=cost
            )
            missing = max(0.0, float(rule.capacity) - remaining)
            reset_after = missing / rule.refill_rate if rule.refill_rate > 0 else 0.0
            decision = RateLimitDecision(
                allowed=allowed,
                layer=layer,
                limit=rule.capacity,
                remaining=math.floor(remaining),
                reset_after_seconds=reset_after,
                retry_after_seconds=retry_after,
            )
            if not allowed:
                self._metrics.record_rate_limit_rejection(layer=layer, route=endpoint)
                return decision
            if strictest is None or decision.remaining < strictest.remaining:
                strictest = decision

        assert strictest is not None
        return strictest

    async def close(self) -> None:
        if isinstance(self._store, RedisTokenBucketStore):
            await self._store.close()

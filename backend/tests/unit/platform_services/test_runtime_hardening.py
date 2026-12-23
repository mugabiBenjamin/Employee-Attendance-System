"""Unit tests for runtime hardening: settings, client IP, challenges, idempotency, and limits."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from app.domain.ports.runtime import IdempotencyRecord
from app.infrastructure.config.settings import Settings
from app.infrastructure.rate_limit import (
    InMemoryTokenBucketStore,
    LayeredTokenBucketLimiter,
    TokenBucketRule,
)
from app.infrastructure.security import (
    InMemoryChallengeStore,
    RedisChallengeStore,
    create_challenge_store,
)
from app.presentation.client_ip import resolve_client_ip
from app.presentation.dependencies.auth import extract_audit_context
from app.presentation.errors.problem_details import PROBLEM_TYPE_BASE_URI
from app.presentation.middleware.idempotency import IdempotencyMiddleware
from app.presentation.middleware.rate_limit import RateLimitMiddleware
from pydantic import ValidationError
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send


def _production_settings(**overrides: Any) -> Settings:
    payload: dict[str, Any] = {
        "_env_file": None,
        "environment": "production",
        "secret_key": "a" * 40,
        "jwt_secret_key": "b" * 40,
    }
    payload.update(overrides)
    return Settings(**payload)


def test_production_settings_reject_default_weak_or_shared_secrets() -> None:
    """Production startup rejects placeholder, short, or duplicated signing secrets."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production")
    with pytest.raises(ValidationError):
        _production_settings(secret_key="dev-insecure-secret-key-change-in-production-min-32-chars")
    with pytest.raises(ValidationError):
        _production_settings(jwt_secret_key="change-me-to-a-secure-random-jwt-secret-key")
    with pytest.raises(ValidationError):
        _production_settings(secret_key="too-short")
    with pytest.raises(ValidationError):
        _production_settings(secret_key="c" * 40, jwt_secret_key="c" * 40)

    accepted = _production_settings()
    assert accepted.environment == "production"

    # Non-production environments keep permissive local defaults.
    assert Settings(_env_file=None, environment="test").secret_key.startswith("dev-insecure")


def test_resolve_client_ip_ignores_untrusted_xff_and_uses_trusted_hops() -> None:
    """XFF is spoofable unless explicitly trusted, and trusted chains are read from the right."""
    assert (
        resolve_client_ip(
            client_host="198.51.100.10",
            x_forwarded_for="203.0.113.99",
            trusted_proxy_hops=0,
        )
        == "198.51.100.10"
    )
    assert (
        resolve_client_ip(
            client_host="198.51.100.10",
            x_forwarded_for="203.0.113.99",
            trusted_proxy_hops=1,
        )
        == "203.0.113.99"
    )
    assert (
        resolve_client_ip(
            client_host="198.51.100.10",
            x_forwarded_for="1.1.1.1, 203.0.113.7",
            trusted_proxy_hops=1,
        )
        == "203.0.113.7"
    )
    assert (
        resolve_client_ip(
            client_host="10.0.0.1",
            x_forwarded_for="spoofed, 203.0.113.7, 10.0.0.2",
            trusted_proxy_hops=2,
        )
        == "203.0.113.7"
    )
    assert (
        resolve_client_ip(
            client_host="198.51.100.10",
            x_forwarded_for="not-an-ip",
            trusted_proxy_hops=1,
        )
        == "198.51.100.10"
    )
    assert (
        resolve_client_ip(
            client_host="2001:0db8:0000:0000:0000:0000:0000:0001",
            x_forwarded_for=None,
            trusted_proxy_hops=0,
        )
        == "2001:db8::1"
    )


def test_extract_audit_context_respects_trusted_proxy_hops() -> None:
    """Audit context uses the same proxy-aware IP resolution as rate limiting."""

    def _context(*, trusted_proxy_hops: int) -> Any:
        settings = Settings(
            _env_file=None,
            environment="test",
            trusted_proxy_hops=trusted_proxy_hops,
        )
        app = SimpleNamespace(state=SimpleNamespace(settings=settings))
        scope: Scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/auth/login",
            "headers": [
                (b"x-forwarded-for", b"1.1.1.1, 203.0.113.9"),
                (b"user-agent", b"pytest-agent"),
            ],
            "client": ("198.51.100.10", 51000),
            "app": app,
            "state": {"request_id": "req-audit-ip"},
        }
        request = Request(scope)
        return extract_audit_context(request, user_id=7)

    untrusted = _context(trusted_proxy_hops=0)
    assert untrusted.ip_address == "198.51.100.10"
    assert untrusted.request_id == "req-audit-ip"
    assert untrusted.user_agent == "pytest-agent"

    trusted = _context(trusted_proxy_hops=1)
    assert trusted.ip_address == "203.0.113.9"


async def test_in_memory_challenge_store_is_single_use_and_closable() -> None:
    store = InMemoryChallengeStore()
    await store.store("k1", b"challenge-1", ttl_seconds=30)
    assert await store.pop("k1") == b"challenge-1"
    assert await store.pop("k1") is None
    await store.store("k2", b"challenge-2", ttl_seconds=30)
    await store.close()
    assert await store.pop("k2") is None


class _FakeRedisClient:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}
        self.closed = False
        self.fail = False

    async def set(self, key: str, value: bytes, *, ex: int) -> None:
        if self.fail:
            raise ConnectionError("redis down")
        self.data[key] = value
        self.ttls[key] = ex

    async def getdel(self, key: str) -> bytes | None:
        if self.fail:
            raise ConnectionError("redis down")
        return self.data.pop(key, None)

    async def aclose(self) -> None:
        self.closed = True


async def test_redis_challenge_store_uses_atomic_getdel_ttl_and_fallback() -> None:
    """Redis challenges are stored with TTL and popped atomically; outages use fallback."""
    store = RedisChallengeStore("redis://127.0.0.1:6379/0")
    fake = _FakeRedisClient()
    store._client = fake  # type: ignore[assignment]

    await store.store("tenant:1:user:2", b"redis-challenge", ttl_seconds=45)
    assert fake.ttls["webauthn:challenge:tenant:1:user:2"] == 45
    assert await store.pop("tenant:1:user:2") == b"redis-challenge"
    assert await store.pop("tenant:1:user:2") is None
    await store.close()
    assert fake.closed is True

    failing = RedisChallengeStore("redis://127.0.0.1:6379/0")
    failing_client = _FakeRedisClient()
    failing_client.fail = True
    failing._client = failing_client  # type: ignore[assignment]

    await failing.store("fallback-key", b"fallback-challenge", ttl_seconds=30)
    assert failing.is_using_fallback is True
    assert await failing.pop("fallback-key") == b"fallback-challenge"
    assert await failing.pop("fallback-key") is None
    await failing.close()

    assert isinstance(create_challenge_store(None), InMemoryChallengeStore)
    with_redis = create_challenge_store("redis://127.0.0.1:6379/0")
    assert isinstance(with_redis, RedisChallengeStore)
    await with_redis.close()


class _MemoryIdempotencyStore:
    """Minimal in-memory IdempotencyStorePort double for middleware tests."""

    def __init__(self) -> None:
        self.records: dict[tuple[UUID, str], IdempotencyRecord] = {}

    async def get(self, tenant_id: UUID, key: str) -> IdempotencyRecord | None:
        return self.records.get((tenant_id, key))

    async def reserve(
        self,
        *,
        tenant_id: UUID,
        key: str,
        request_hash: str,
        ttl_seconds: int = 86_400,
    ) -> bool:
        if (tenant_id, key) in self.records:
            return False
        self.records[(tenant_id, key)] = IdempotencyRecord(
            tenant_id=tenant_id,
            key=key,
            request_hash=request_hash,
        )
        return True

    async def complete(
        self,
        *,
        tenant_id: UUID,
        key: str,
        status_code: int,
        response_body: bytes,
        content_type: str = "application/json",
        response_headers: dict[str, str] | None = None,
    ) -> None:
        record = self.records[(tenant_id, key)]
        self.records[(tenant_id, key)] = replace(
            record,
            status_code=status_code,
            response_body=response_body,
            content_type=content_type,
            is_completed=True,
            response_headers=dict(response_headers or {}),
        )

    async def release(self, tenant_id: UUID, key: str) -> None:
        self.records.pop((tenant_id, key), None)


def _scope(
    *,
    app: Any,
    method: str = "POST",
    path: str = "/api/v1/departments",
    headers: dict[str, str] | None = None,
    state: dict[str, Any] | None = None,
) -> Scope:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (name.lower().encode("latin-1"), value.encode("latin-1"))
            for name, value in (headers or {}).items()
        ],
        "client": ("198.51.100.10", 51000),
        "server": ("testserver", 80),
        "state": state or {},
        "app": app,
    }


def _parse_response(messages: list[Message]) -> tuple[int, dict[str, str], bytes]:
    status = 0
    headers: dict[str, str] = {}
    chunks: list[bytes] = []
    for message in messages:
        if message["type"] == "http.response.start":
            status = int(message["status"])
            headers = {
                bytes(k).decode("latin-1").lower(): bytes(v).decode("latin-1")
                for k, v in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            chunks.append(bytes(message.get("body", b"")))
    return status, headers, b"".join(chunks)


async def _invoke(
    middleware: ASGIApp,
    scope: Scope,
    *,
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    sent: list[Message] = []
    delivered = False

    async def receive() -> Message:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    await middleware(scope, receive, send)
    return _parse_response(sent)


async def test_rate_limit_middleware_blocks_spoofed_xff_bypass() -> None:
    """Rotating spoofed X-Forwarded-For values cannot mint fresh rate-limit buckets."""
    for hops in (0, 1):
        settings = Settings(
            _env_file=None,
            environment="test",
            rate_limit_enabled=True,
            trusted_proxy_hops=hops,
        )
        limiter = LayeredTokenBucketLimiter(
            store=InMemoryTokenBucketStore(time_fn=lambda: 100.0),
            endpoint_rule=TokenBucketRule(capacity=2, refill_rate=0.01),
            user_rule=TokenBucketRule(capacity=10, refill_rate=0.01),
            tenant_rule=TokenBucketRule(capacity=10, refill_rate=0.01),
        )
        app = SimpleNamespace(
            state=SimpleNamespace(settings=settings, rate_limiter=limiter)
        )
        inner_calls = 0

        async def inner(scope: Scope, receive: Receive, send: Send) -> None:
            nonlocal inner_calls
            inner_calls += 1
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"text/plain")],
                }
            )
            await send({"type": "http.response.body", "body": b"ok", "more_body": False})

        middleware = RateLimitMiddleware(inner)
        results = []
        for idx in range(3):
            xff = (
                f"203.0.113.{idx}, 198.51.100.10"
                if hops == 1
                else f"203.0.113.{idx}"
            )
            results.append(
                await _invoke(
                    middleware,
                    _scope(
                        app=app,
                        method="GET",
                        path="/api/v1/roles",
                        headers={"x-forwarded-for": xff},
                    ),
                )
            )

        assert [r[0] for r in results] == [200, 200, 429]
        assert inner_calls == 2
        blocked_headers = results[2][1]
        assert blocked_headers["content-type"].startswith("application/problem+json")
        assert blocked_headers["retry-after"]
        problem = json.loads(results[2][2])
        assert problem["code"] == "rate_limit_exceeded"
        assert problem["type"] == f"{PROBLEM_TYPE_BASE_URI}/rate_limit_exceeded"


async def test_idempotency_middleware_rejects_invalid_keys_and_replays_safe_headers() -> None:
    """Invalid/overlong keys return 400 Problem JSON; completed replays preserve safe headers."""
    store = _MemoryIdempotencyStore()
    settings = Settings(_env_file=None, environment="test")
    app = SimpleNamespace(
        state=SimpleNamespace(idempotency_store=store, settings=settings)
    )
    tenant_id = str(uuid4())
    inner_calls = 0

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal inner_calls
        inner_calls += 1
        await send(
            {
                "type": "http.response.start",
                "status": 201,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"location", b"/api/v1/departments/42"),
                    (b"etag", b'"v1"'),
                    (b"x-secret", b"must-not-replay"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b'{"id":42}', "more_body": False})

    middleware = IdempotencyMiddleware(inner)

    for bad_key in ("", "bad key!", "k" * 129):
        status, headers, body = await _invoke(
            middleware,
            _scope(
                app=app,
                headers={"idempotency-key": bad_key},
                state={"request_id": "req-bad-idem", "tenant_id": tenant_id},
            ),
            body=b"{}",
        )
        assert status == 400
        assert headers["content-type"].startswith("application/problem+json")
        problem = json.loads(body)
        assert problem["code"] == "invalid_idempotency_key"
        assert problem["type"] == f"{PROBLEM_TYPE_BASE_URI}/invalid_idempotency_key"
        assert problem["request_id"] == "req-bad-idem"
    assert inner_calls == 0

    scope_state = {"request_id": "req-idem-1", "tenant_id": tenant_id}
    first_status, _, first_body = await _invoke(
        middleware,
        _scope(
            app=app,
            headers={"idempotency-key": "create-dept-001"},
            state=dict(scope_state),
        ),
        body=b'{"name":"Platform"}',
    )
    assert first_status == 201
    assert first_body == b'{"id":42}'
    assert inner_calls == 1

    replay_status, replay_headers, replay_body = await _invoke(
        middleware,
        _scope(
            app=app,
            headers={"idempotency-key": "create-dept-001"},
            state=dict(scope_state),
        ),
        body=b'{"name":"Platform"}',
    )
    assert replay_status == 201
    assert replay_body == b'{"id":42}'
    assert replay_headers["x-idempotency-replayed"] == "true"
    assert replay_headers["location"] == "/api/v1/departments/42"
    assert replay_headers["etag"] == '"v1"'
    assert "x-secret" not in replay_headers
    assert inner_calls == 1

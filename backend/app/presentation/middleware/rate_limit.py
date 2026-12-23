"""Pure ASGI Layered Token-Bucket rate-limiting middleware (user, tenant, endpoint)."""

from __future__ import annotations

import json
import math
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.infrastructure.rate_limit.token_bucket import LayeredTokenBucketLimiter
from app.presentation.client_ip import resolve_client_ip
from app.presentation.middleware.request_id import current_request_id
from app.presentation.problem_constants import (
    PROBLEM_JSON_MEDIA_TYPE,
    PROBLEM_TYPE_BASE_URI,
)

_BYPASS_PATHS = frozenset({"/health/live", "/health/ready", "/metrics"})


def _forwarded_for_header(scope: Scope) -> str | None:
    values = [
        bytes(raw_value).decode("latin-1")
        for raw_name, raw_value in scope.get("headers", [])
        if bytes(raw_name).lower() == b"x-forwarded-for"
    ]
    if not values:
        return None
    return ", ".join(values)


def _client_ip(scope: Scope, *, trusted_proxy_hops: int = 0) -> str:
    client = scope.get("client")
    client_host = str(client[0]) if isinstance(client, tuple) and client else None
    return (
        resolve_client_ip(
            client_host=client_host,
            x_forwarded_for=_forwarded_for_header(scope),
            trusted_proxy_hops=trusted_proxy_hops,
        )
        or "unknown"
    )


class RateLimitMiddleware:
    """Enforces layered per-user, per-tenant, and per-endpoint token-bucket limits."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", "/"))
        if path in _BYPASS_PATHS:
            await self.app(scope, receive, send)
            return

        app_state = getattr(scope.get("app"), "state", None)
        settings = getattr(app_state, "settings", None)
        limiter: LayeredTokenBucketLimiter | None = getattr(app_state, "rate_limiter", None)
        if limiter is None or (settings is not None and not settings.rate_limit_enabled):
            await self.app(scope, receive, send)
            return

        state: dict[str, Any] = scope.get("state", {})
        tenant_id = state.get("tenant_id")
        user_id = state.get("user_id")
        method = str(scope.get("method", "GET")).upper()

        trusted_proxy_hops = (
            int(getattr(settings, "trusted_proxy_hops", 0)) if settings is not None else 0
        )
        user_key = (
            f"u:{user_id}"
            if user_id is not None
            else f"ip:{_client_ip(scope, trusted_proxy_hops=trusted_proxy_hops)}"
        )
        tenant_key = str(tenant_id) if tenant_id else None
        endpoint = f"{method}:{path}"

        decision = await limiter.check(
            endpoint=endpoint,
            user_key=user_key,
            tenant_key=tenant_key,
        )
        rl_headers = decision.to_headers()

        if not decision.allowed:
            request_id = str(state.get("request_id") or current_request_id.get() or "")
            retry_after = max(1, math.ceil(decision.retry_after_seconds))
            problem = {
                "type": f"{PROBLEM_TYPE_BASE_URI}/rate_limit_exceeded",
                "title": "Too Many Requests",
                "status": 429,
                "detail": (
                    f"Rate limit exceeded on '{decision.layer}' bucket. "
                    f"Retry after {retry_after} seconds."
                ),
                "instance": path,
                "code": "rate_limit_exceeded",
                "layer": decision.layer,
                "retry_after": retry_after,
            }
            if request_id:
                problem["request_id"] = request_id
            body = json.dumps(problem, separators=(",", ":")).encode("utf-8")
            raw_headers: list[tuple[bytes, bytes]] = [
                (b"content-type", PROBLEM_JSON_MEDIA_TYPE.encode("ascii")),
                (b"content-length", str(len(body)).encode("ascii")),
            ]
            for h_name, h_val in rl_headers.items():
                raw_headers.append((h_name.lower().encode("ascii"), h_val.encode("ascii")))
            await send(
                {
                    "type": "http.response.start",
                    "status": 429,
                    "headers": raw_headers,
                }
            )
            await send({"type": "http.response.body", "body": body, "more_body": False})
            return

        async def send_with_rate_limit_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for h_name, h_val in rl_headers.items():
                    headers.setdefault(h_name, h_val)
            await send(message)

        await self.app(scope, receive, send_with_rate_limit_headers)

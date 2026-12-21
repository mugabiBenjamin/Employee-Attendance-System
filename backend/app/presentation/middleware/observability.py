"""Pure ASGI Observability middleware: structlog context, Prometheus RED, and OTel spans."""

from __future__ import annotations

import contextlib
import time
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.infrastructure.observability.logging import (
    bind_log_context,
    clear_log_context,
    get_logger,
)
from app.infrastructure.observability.metrics import MetricsRegistry, default_metrics
from app.presentation.middleware.request_id import current_request_id

logger = get_logger("app.http")


def _extract_bearer_identity(scope: Scope) -> tuple[str | None, int | None]:
    """Best-effort extract ``(tenant_id, user_id)`` from Authorization Bearer token."""
    app = scope.get("app")
    token_provider = getattr(getattr(app, "state", None), "token_provider", None)
    if token_provider is None:
        return None, None

    auth_header = None
    for raw_name, raw_value in scope.get("headers", []):
        if bytes(raw_name).lower() == b"authorization":
            auth_header = bytes(raw_value).decode("latin-1").strip()
            break
    if not auth_header or not auth_header.lower().startswith("bearer "):
        return None, None

    raw_token = auth_header[7:].strip()
    if not raw_token:
        return None, None
    try:
        payload = token_provider.decode_access_token(raw_token)
        return str(payload.tenant_id), int(payload.user_id)
    except Exception:
        return None, None


def _resolve_route_label(scope: Scope) -> str:
    route = scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str) and template:
        return template
    return str(scope.get("path", "/"))


class ObservabilityMiddleware:
    """Binds request/tenant/user structlog context, records RED metrics, and emits OTel spans."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "/"))
        state: dict[str, Any] = scope.setdefault("state", {})
        request_id = str(state.get("request_id") or current_request_id.get() or "")
        tenant_id, user_id = _extract_bearer_identity(scope)
        if tenant_id is not None:
            state["tenant_id"] = tenant_id
        if user_id is not None:
            state["user_id"] = user_id

        app_obj = scope.get("app")
        app_state = getattr(app_obj, "state", None)
        metrics: MetricsRegistry = getattr(app_state, "metrics", None) or default_metrics
        tracer_provider = getattr(app_state, "tracer_provider", None)

        clear_log_context()
        bind_log_context(
            request_id=request_id or None,
            tenant_id=tenant_id,
            user_id=user_id,
            method=method,
            path=path,
        )

        status_code = 500
        start = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        span_cm: Any = contextlib.nullcontext()
        if tracer_provider is not None:
            tracer = tracer_provider.get_tracer("eas.http")
            span_cm = tracer.start_as_current_span(f"{method} {path}")

        with span_cm as span:
            if span is not None:
                span.set_attribute("http.method", method)
                span.set_attribute("http.target", path)
                if request_id:
                    span.set_attribute("request.id", request_id)
                if tenant_id:
                    span.set_attribute("tenant.id", tenant_id)
                if user_id is not None:
                    span.set_attribute("user.id", user_id)
            else:
                active = trace.get_current_span()
                if active and active.is_recording() and request_id:
                    active.set_attribute("request.id", request_id)

            try:
                await self.app(scope, receive, send_wrapper)
            except Exception as exc:
                if span is not None:
                    span.record_exception(exc)
                    span.set_status(Status(StatusCode.ERROR, str(exc)))
                raise
            finally:
                duration = time.perf_counter() - start
                route_label = _resolve_route_label(scope)
                metrics.record_http_request(
                    method=method,
                    route=route_label,
                    status_code=status_code,
                    duration_seconds=duration,
                )
                if span is not None:
                    span.set_attribute("http.route", route_label)
                    span.set_attribute("http.status_code", status_code)
                    if status_code >= 500:
                        span.set_status(Status(StatusCode.ERROR))

                logger.info(
                    "http_request_completed",
                    route=route_label,
                    status_code=status_code,
                    duration_ms=round(duration * 1000, 2),
                )
                clear_log_context()

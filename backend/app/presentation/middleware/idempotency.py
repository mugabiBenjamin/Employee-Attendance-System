"""Pure ASGI Idempotency-Key middleware for mutating /api/v1/* endpoints."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid5

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.domain.exceptions import ValidationError
from app.domain.ports.runtime import IdempotencyStorePort
from app.domain.value_objects import IdempotencyKey
from app.infrastructure.resilience.idempotency import (
    SqlAlchemyIdempotencyStore,
    compute_request_hash,
)
from app.presentation.middleware.request_id import current_request_id
from app.presentation.problem_constants import (
    PROBLEM_JSON_MEDIA_TYPE,
    PROBLEM_TYPE_BASE_URI,
)

IDEMPOTENCY_HEADER = b"idempotency-key"
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH"})
_PUBLIC_IDEM_NAMESPACE = UUID("3b4f1b68-9f12-4c2b-9d1a-5d6f7e8a9b0c")
# Conservative allow-list of response headers safe and useful to replay.
_REPLAYABLE_RESPONSE_HEADERS = frozenset(
    {
        "cache-control",
        "content-disposition",
        "content-language",
        "etag",
        "location",
        "vary",
    }
)


def _extract_idempotency_key(scope: Scope) -> str | None:
    for raw_name, raw_value in scope.get("headers", []):
        if bytes(raw_name).lower() == IDEMPOTENCY_HEADER:
            return bytes(raw_value).decode("latin-1").strip()
    return None


def _resolve_tenant_uuid(scope: Scope) -> UUID | None:
    state: dict[str, Any] = scope.get("state", {})
    raw_tid = state.get("tenant_id")
    if raw_tid:
        try:
            return UUID(str(raw_tid))
        except ValueError:
            return None
    return None


async def _send_problem(
    send: Send,
    *,
    status_code: int,
    title: str,
    detail: str,
    code: str,
    instance: str,
    request_id: str,
) -> None:
    payload: dict[str, Any] = {
        "type": f"{PROBLEM_TYPE_BASE_URI}/{code}",
        "title": title,
        "status": status_code,
        "detail": detail,
        "instance": instance,
        "code": code,
    }
    if request_id:
        payload["request_id"] = request_id
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", PROBLEM_JSON_MEDIA_TYPE.encode("ascii")),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


class IdempotencyMiddleware:
    """Handles ``Idempotency-Key`` safe replay and payload-mismatch 409 on mutating routes."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "/"))
        if method not in _MUTATING_METHODS or not path.startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return

        idem_key = _extract_idempotency_key(scope)
        if idem_key is None:
            await self.app(scope, receive, send)
            return

        request_id = str(
            scope.get("state", {}).get("request_id") or current_request_id.get() or ""
        )
        try:
            validated_idem_key = IdempotencyKey(idem_key).value
        except ValidationError as exc:
            await _send_problem(
                send,
                status_code=400,
                title="Bad Request",
                detail=exc.message,
                code="invalid_idempotency_key",
                instance=path,
                request_id=request_id,
            )
            return

        app_state = getattr(scope.get("app"), "state", None)
        store: IdempotencyStorePort | None = getattr(app_state, "idempotency_store", None)
        if store is None:
            await self.app(scope, receive, send)
            return

        tenant_id = _resolve_tenant_uuid(scope)
        if tenant_id is None:
            # Unauthenticated routes (e.g., tenant signup): only enforce when FK isn't required,
            # otherwise skip DB-persisted tenant-FK idempotency store cleanly.
            if isinstance(store, SqlAlchemyIdempotencyStore):
                await self.app(scope, receive, send)
                return
            tenant_id = uuid5(_PUBLIC_IDEM_NAMESPACE, f"{method}:{path}")

        settings = getattr(app_state, "settings", None)
        ttl_seconds = getattr(settings, "idempotency_ttl_seconds", 86_400)

        # Read and buffer request body so we can hash it and still replay to downstream handler
        chunks: list[bytes] = []
        while True:
            event = await receive()
            if event["type"] == "http.request":
                chunk = event.get("body", b"")
                if chunk:
                    chunks.append(chunk)
                if not event.get("more_body", False):
                    break
            elif event["type"] == "http.disconnect":
                break
        body_bytes = b"".join(chunks)

        request_hash = compute_request_hash(method=method, path=path, body=body_bytes)
        scoped_key = SqlAlchemyIdempotencyStore.make_scoped_key(
            method=method, path=path, key=validated_idem_key
        )

        reserved = await store.reserve(
            tenant_id=tenant_id,
            key=scoped_key,
            request_hash=request_hash,
            ttl_seconds=ttl_seconds,
        )

        if not reserved:
            existing = await store.get(tenant_id, scoped_key)
            if existing is None:
                # Race window where expired/released row vanished; retry reserve once
                reserved = await store.reserve(
                    tenant_id=tenant_id,
                    key=scoped_key,
                    request_hash=request_hash,
                    ttl_seconds=ttl_seconds,
                )
            else:
                if existing.request_hash != request_hash:
                    await _send_problem(
                        send,
                        status_code=409,
                        title="Conflict",
                        detail=(
                            "Idempotency-Key was already used with a different request payload."
                        ),
                        code="idempotency_conflict",
                        instance=path,
                        request_id=request_id,
                    )
                    return

                if existing.is_completed and existing.status_code is not None:
                    replay_body = existing.response_body or b""
                    replay_headers: list[tuple[bytes, bytes]] = [
                        (b"content-type", existing.content_type.encode("ascii")),
                        (b"content-length", str(len(replay_body)).encode("ascii")),
                    ]
                    for h_name, h_val in existing.response_headers.items():
                        lower_name = h_name.lower()
                        if (
                            lower_name in _REPLAYABLE_RESPONSE_HEADERS
                            and "\r" not in h_val
                            and "\n" not in h_val
                        ):
                            replay_headers.append(
                                (lower_name.encode("ascii"), h_val.encode("latin-1"))
                            )
                    replay_headers.append((b"x-idempotency-replayed", b"true"))
                    await send(
                        {
                            "type": "http.response.start",
                            "status": existing.status_code,
                            "headers": replay_headers,
                        }
                    )
                    await send(
                        {
                            "type": "http.response.body",
                            "body": replay_body,
                            "more_body": False,
                        }
                    )
                    return

                await _send_problem(
                    send,
                    status_code=409,
                    title="Conflict",
                    detail="A request with this Idempotency-Key is currently in progress.",
                    code="idempotency_in_progress",
                    instance=path,
                    request_id=request_id,
                )
                return

        body_sent = False

        async def replay_receive() -> Message:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            return {"type": "http.disconnect"}

        response_status: int | None = None
        response_content_type = "application/json"
        response_headers: dict[str, str] = {}
        response_chunks: list[bytes] = []

        async def capture_send(message: Message) -> None:
            nonlocal response_status, response_content_type
            if message["type"] == "http.response.start":
                response_status = int(message["status"])
                for h_name, h_val in message.get("headers", []):
                    name = bytes(h_name).decode("latin-1").lower()
                    value = bytes(h_val).decode("latin-1")
                    if name == "content-type":
                        response_content_type = value
                    elif name in _REPLAYABLE_RESPONSE_HEADERS:
                        response_headers[name] = value
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                if chunk:
                    response_chunks.append(chunk)
            await send(message)

        try:
            await self.app(scope, replay_receive, capture_send)
        except Exception:
            await store.release(tenant_id, scoped_key)
            raise

        if response_status is not None and response_status < 500:
            await store.complete(
                tenant_id=tenant_id,
                key=scoped_key,
                status_code=response_status,
                response_body=b"".join(response_chunks),
                content_type=response_content_type,
                response_headers=response_headers,
            )
        else:
            await store.release(tenant_id, scoped_key)

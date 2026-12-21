"""RFC 7807 Problem Details (application/problem+json) exception handling."""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    BusinessRuleViolationError,
    ConflictError,
    DomainError,
    ExternalServiceError,
    IdempotencyConflictError,
    NotFoundError,
    OptimisticLockError,
    RateLimitExceededError,
    ValidationError,
)
from app.presentation.middleware.request_id import REQUEST_ID_HEADER, get_request_id

logger = logging.getLogger(__name__)

PROBLEM_JSON_MEDIA_TYPE = "application/problem+json"
PROBLEM_TYPE_BASE_URI = "https://api.employee-attendance.local/problems"

# Ordered most-specific subclass first for isinstance resolution.
_DOMAIN_STATUS_MAP: tuple[tuple[type[DomainError], int, str], ...] = (
    (NotFoundError, status.HTTP_404_NOT_FOUND, "Not Found"),
    (ValidationError, status.HTTP_422_UNPROCESSABLE_CONTENT, "Validation Error"),
    (BusinessRuleViolationError, status.HTTP_422_UNPROCESSABLE_CONTENT, "Business Rule Violation"),
    (AuthenticationError, status.HTTP_401_UNAUTHORIZED, "Authentication Required"),
    (AuthorizationError, status.HTTP_403_FORBIDDEN, "Forbidden"),
    (OptimisticLockError, status.HTTP_409_CONFLICT, "Optimistic Lock Conflict"),
    (IdempotencyConflictError, status.HTTP_409_CONFLICT, "Idempotency Conflict"),
    (ConflictError, status.HTTP_409_CONFLICT, "Conflict"),
    (RateLimitExceededError, status.HTTP_429_TOO_MANY_REQUESTS, "Too Many Requests"),
    (ExternalServiceError, status.HTTP_503_SERVICE_UNAVAILABLE, "Service Unavailable"),
    (DomainError, status.HTTP_400_BAD_REQUEST, "Bad Request"),
)


def _resolve_domain_error_http(exc: DomainError) -> tuple[int, str]:
    for error_cls, status_code, title in _DOMAIN_STATUS_MAP:
        if isinstance(exc, error_cls):
            return status_code, title
    return status.HTTP_400_BAD_REQUEST, "Bad Request"


def _http_status_title(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "Error"


def build_problem_response(
    *,
    request: Request,
    status_code: int,
    title: str,
    detail: str,
    code: str,
    extensions: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Build an RFC 7807 ``application/problem+json`` response."""
    request_id = get_request_id(request)
    body: dict[str, Any] = {
        "type": f"{PROBLEM_TYPE_BASE_URI}/{code}",
        "title": title,
        "status": status_code,
        "detail": detail,
        "instance": str(request.url.path),
        "code": code,
    }
    if request_id is not None:
        body["request_id"] = request_id
    if extensions:
        body.update(extensions)

    response_headers = dict(headers) if headers else {}
    if request_id is not None:
        response_headers.setdefault(REQUEST_ID_HEADER, request_id)

    return JSONResponse(
        status_code=status_code,
        content=body,
        media_type=PROBLEM_JSON_MEDIA_TYPE,
        headers=response_headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach RFC 7807 Problem Details exception handlers to ``app``."""

    @app.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
        status_code, title = _resolve_domain_error_http(exc)
        headers: dict[str, str] = {}
        if isinstance(exc, AuthenticationError):
            headers["WWW-Authenticate"] = "Bearer"
        elif isinstance(exc, RateLimitExceededError):
            headers["Retry-After"] = str(exc.retry_after_seconds)
            if exc.limit is not None:
                headers["X-RateLimit-Limit"] = str(exc.limit)
            headers["X-RateLimit-Remaining"] = str(exc.remaining)

        extensions: dict[str, Any] = {}
        if exc.details:
            extensions["details"] = exc.details

        return build_problem_response(
            request=request,
            status_code=status_code,
            title=title,
            detail=exc.message,
            code=exc.code,
            extensions=extensions,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        formatted_errors = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return build_problem_response(
            request=request,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Validation Error",
            detail="Request validation failed",
            code="request_validation_error",
            extensions={"errors": formatted_errors},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        title = _http_status_title(exc.status_code)
        detail = exc.detail if isinstance(exc.detail, str) else title
        headers = {k: str(v) for k, v in exc.headers.items()} if exc.headers else None
        return build_problem_response(
            request=request,
            status_code=exc.status_code,
            title=title,
            detail=detail,
            code=f"http_{exc.status_code}",
            headers=headers,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled server exception",
            extra={"request_id": get_request_id(request), "path": str(request.url.path)},
        )
        return build_problem_response(
            request=request,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            title="Internal Server Error",
            detail="An unexpected internal error occurred.",
            code="internal_server_error",
        )

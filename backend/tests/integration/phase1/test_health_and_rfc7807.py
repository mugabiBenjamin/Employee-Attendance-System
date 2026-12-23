"""End-to-end tests for /health/live, /health/ready, X-Request-ID, and RFC 7807 errors."""

from __future__ import annotations

import pytest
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
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager
from app.presentation.errors.problem_details import PROBLEM_JSON_MEDIA_TYPE
from app.presentation.main import create_app
from app.presentation.middleware.request_id import REQUEST_ID_HEADER
from fastapi import FastAPI, Query
from httpx import ASGITransport, AsyncClient


def _build_test_app(db_manager: DatabaseManager) -> FastAPI:
    settings = Settings(
        app_name="EAS Test API",
        app_version="0.2.0-test",
        environment="test",
    )
    app = create_app(settings=settings, database_manager=db_manager)

    @app.get("/_test/errors/{kind}")
    async def trigger_error(kind: str) -> dict[str, str]:
        mapping: dict[str, Exception] = {
            "not_found": NotFoundError(resource="User", identifier=42),
            "validation": ValidationError("Invalid email format", field="email"),
            "business_rule": BusinessRuleViolationError("Leave exceeds max consecutive days"),
            "auth": AuthenticationError("Invalid credentials"),
            "forbidden": AuthorizationError(required_permission="manage_users"),
            "conflict": ConflictError("Email already registered"),
            "optimistic_lock": OptimisticLockError(expected_version=2, actual_version=3),
            "idempotency": IdempotencyConflictError(idempotency_key="idem-123"),
            "rate_limit": RateLimitExceededError(retry_after_seconds=45, limit=100, remaining=0),
            "external": ExternalServiceError("SMTP relay timeout", service_name="smtp"),
            "domain_base": DomainError("Generic domain failure"),
            "unhandled": RuntimeError("super secret internal db trace"),
        }
        raise mapping[kind]

    @app.get("/_test/validate")
    async def trigger_request_validation(limit: int = Query(..., ge=1, le=100)) -> dict[str, int]:
        return {"limit": limit}

    return app


@pytest.mark.asyncio
async def test_health_live_and_ready_with_real_postgres(
    app_db_manager: DatabaseManager,
) -> None:
    """Verify /health/live, /health/ready, and X-Request-ID generation/propagation."""
    app = _build_test_app(app_db_manager)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. /health/live auto-generates X-Request-ID
        live_resp = await client.get("/health/live")
        assert live_resp.status_code == 200
        assert live_resp.json() == {
            "status": "alive",
            "service": "EAS Test API",
            "version": "0.2.0-test",
        }
        assert REQUEST_ID_HEADER in live_resp.headers
        assert len(live_resp.headers[REQUEST_ID_HEADER]) >= 16

        # 2. /health/ready executes SELECT 1 against real Postgres and echoes X-Request-ID
        custom_id = "req-phase1-ready-001"
        ready_resp = await client.get("/health/ready", headers={REQUEST_ID_HEADER: custom_id})
        assert ready_resp.status_code == 200
        assert ready_resp.headers[REQUEST_ID_HEADER] == custom_id
        assert ready_resp.json() == {
            "status": "ready",
            "service": "EAS Test API",
            "version": "0.2.0-test",
            "environment": "test",
            "checks": {"database": "ok"},
        }


@pytest.mark.asyncio
async def test_health_ready_returns_503_problem_json_when_db_down() -> None:
    """Verify /health/ready fails with RFC 7807 503 when PostgreSQL is unreachable."""
    broken_settings = Settings(
        database_url="postgresql+asyncpg://bad:bad@127.0.0.1:1/nonexistent",
        database_app_url=None,
        database_migration_url=None,
        database_ssl_mode="disable",
    )
    broken_mgr = DatabaseManager(broken_settings)
    broken_mgr.init(use_null_pool=True)
    try:
        app = _build_test_app(broken_mgr)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/health/ready", headers={REQUEST_ID_HEADER: "req-db-down"})
            assert resp.status_code == 503
            assert resp.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
            assert resp.headers[REQUEST_ID_HEADER] == "req-db-down"
            body = resp.json()
            assert body["status"] == 503
            assert body["code"] == "readiness_check_failed"
            assert body["request_id"] == "req-db-down"
            assert body["checks"] == {"database": "error"}
    finally:
        await broken_mgr.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "expected_status", "expected_code"),
    [
        ("not_found", 404, "not_found"),
        ("validation", 422, "validation_error"),
        ("business_rule", 422, "business_rule_violation"),
        ("auth", 401, "authentication_error"),
        ("forbidden", 403, "authorization_error"),
        ("conflict", 409, "conflict"),
        ("optimistic_lock", 409, "optimistic_lock_conflict"),
        ("idempotency", 409, "idempotency_conflict"),
        ("rate_limit", 429, "rate_limit_exceeded"),
        ("external", 503, "external_service_error"),
        ("domain_base", 400, "domain_error"),
    ],
)
async def test_rfc7807_domain_error_mapping(
    app_db_manager: DatabaseManager,
    kind: str,
    expected_status: int,
    expected_code: str,
) -> None:
    """Every DomainError subclass maps cleanly to RFC 7807 application/problem+json."""
    app = _build_test_app(app_db_manager)
    transport = ASGITransport(app=app)
    req_id = f"req-err-{kind}"

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(f"/_test/errors/{kind}", headers={REQUEST_ID_HEADER: req_id})
        assert resp.status_code == expected_status
        assert resp.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
        assert resp.headers[REQUEST_ID_HEADER] == req_id

        body = resp.json()
        assert body["status"] == expected_status
        assert body["code"] == expected_code
        assert body["request_id"] == req_id
        assert body["instance"] == f"/_test/errors/{kind}"
        assert body["type"].endswith(f"/{expected_code}")
        assert isinstance(body["title"], str) and body["title"]
        assert isinstance(body["detail"], str) and body["detail"]

        if kind == "auth":
            assert resp.headers.get("www-authenticate") == "Bearer"
        if kind == "rate_limit":
            assert resp.headers.get("retry-after") == "45"
            assert resp.headers.get("x-ratelimit-limit") == "100"
            assert resp.headers.get("x-ratelimit-remaining") == "0"


@pytest.mark.asyncio
async def test_rfc7807_request_validation_and_unhandled_500(
    app_db_manager: DatabaseManager,
) -> None:
    """RequestValidationError returns 422 Problem JSON; unhandled errors mask internals."""
    app = _build_test_app(app_db_manager)
    transport = ASGITransport(app=app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 422 RequestValidationError
        val_resp = await client.get(
            "/_test/validate?limit=0",
            headers={REQUEST_ID_HEADER: "req-val-422"},
        )
        assert val_resp.status_code == 422
        assert val_resp.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
        assert val_resp.headers[REQUEST_ID_HEADER] == "req-val-422"
        val_body = val_resp.json()
        assert val_body["code"] == "request_validation_error"
        assert val_body["request_id"] == "req-val-422"
        assert len(val_body["errors"]) == 1

        # 500 Unhandled exception must never leak internal exception text
        err_resp = await client.get(
            "/_test/errors/unhandled",
            headers={REQUEST_ID_HEADER: "req-500"},
        )
        assert err_resp.status_code == 500
        assert err_resp.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
        assert err_resp.headers[REQUEST_ID_HEADER] == "req-500"
        err_body = err_resp.json()
        assert err_body["code"] == "internal_server_error"
        assert "super secret" not in err_body["detail"]

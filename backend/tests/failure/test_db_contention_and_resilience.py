"""Failure & chaos tests: optimistic-lock contention, DB outage/timeout, and Idempotency race."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from app.infrastructure.cache import CacheService, InMemoryLRUCacheBackend
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager
from app.infrastructure.mail import LogMailer
from app.infrastructure.observability import MetricsRegistry
from app.infrastructure.security import (
    Argon2PasswordHasher,
    InMemoryChallengeStore,
    JwtTokenProvider,
    WebAuthnPasskeyProvider,
)
from app.presentation.main import create_app
from httpx import ASGITransport, AsyncClient
from tests.integration.workforce.conftest import MutableClock, seed_workforce_tenant


def _make_chaos_settings() -> Settings:
    return Settings(
        app_name="EAS Resilience Chaos API",
        app_version="0.6.0-test",
        environment="test",
        jwt_secret_key="test-resilience-jwt-secret-key-at-least-32-chars",
        access_token_expire_minutes=30,
        refresh_token_expire_days=7,
        cookie_secure=False,
        cookie_samesite="lax",
        webauthn_rp_id="localhost",
        webauthn_rp_name="EAS Test",
        webauthn_origin="https://localhost",
        rate_limit_enabled=False,
        metrics_enabled=True,
    )


def _build_chaos_app(app_db_manager: DatabaseManager) -> tuple[Settings, object]:
    settings = _make_chaos_settings()
    metrics = MetricsRegistry()
    app = create_app(
        settings=settings,
        database_manager=app_db_manager,
        password_hasher=Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1),
        token_provider=JwtTokenProvider.from_settings(settings),
        mailer=LogMailer(record_sent=True),
        passkey_provider=WebAuthnPasskeyProvider.from_settings(settings),
        challenge_store=InMemoryChallengeStore(),
        clock=MutableClock(datetime(2026, 6, 15, 9, 0, 0, tzinfo=UTC)),
        cache_service=CacheService(InMemoryLRUCacheBackend(), metrics=metrics),
        metrics_registry=metrics,
    )
    return settings, app


@pytest.mark.asyncio
async def test_concurrent_leave_balance_optimistic_lock_contention(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Two concurrent LeaveBalance updates on same version: exactly 1 succeeds (200), 1 gets 409."""
    _, app = _build_chaos_app(app_db_manager)
    transport = ASGITransport(app=app)  # type: ignore[arg-type]

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        wf = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="lock")

        # Seed Annual leave policy -> auto-provisions LeaveBalance at version=1
        pol = await client.post(
            "/api/v1/leave-policies",
            headers=wf.admin_headers,
            json={
                "employee_type": "full_time",
                "leave_type": "annual",
                "annual_allocation": 20,
                "effective_from": "2026-01-01",
            },
        )
        assert pol.status_code == 201, pol.text

        bal = (
            await client.get(
                f"/api/v1/leave-balances/{wf.employee_id}?year=2026",
                headers=wf.admin_headers,
            )
        ).json()[0]
        assert bal["version"] == 1

        # Fire two concurrent PUT requests targeting version=1 simultaneously
        r1, r2 = await asyncio.gather(
            client.put(
                f"/api/v1/leave-balances/{wf.employee_id}/annual",
                headers=wf.admin_headers,
                json={"version": 1, "year": 2026, "carried_forward": "3.00"},
            ),
            client.put(
                f"/api/v1/leave-balances/{wf.employee_id}/annual",
                headers=wf.admin_headers,
                json={"version": 1, "year": 2026, "carried_forward": "5.00"},
            ),
        )
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [200, 409], f"Expected [200, 409], got {statuses}: {r1.text} | {r2.text}"

        loser = r1 if r1.status_code == 409 else r2
        winner = r1 if r1.status_code == 200 else r2
        assert loser.headers["content-type"].startswith("application/problem+json")
        assert loser.json()["code"] == "optimistic_lock_conflict"
        assert winner.json()["version"] == 2


@pytest.mark.asyncio
async def test_concurrent_idempotency_key_race_prevents_duplicate_insert(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Simultaneous POSTs with identical Idempotency-Key create at most 1 DB record."""
    _, app = _build_chaos_app(app_db_manager)
    transport = ASGITransport(app=app)  # type: ignore[arg-type]

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        wf = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="idemrace")

        payload = {"department_name": "Chaos Engineering", "location": "Remote"}
        headers = {**wf.admin_headers, "Idempotency-Key": "concurrent-dept-race-001"}

        responses = await asyncio.gather(
            *[client.post("/api/v1/departments", headers=headers, json=payload) for _ in range(5)]
        )
        status_codes = [r.status_code for r in responses]
        # Every concurrent caller gets either 201 (creator or replay) or 409 (in-progress)
        assert all(code in {201, 409} for code in status_codes), status_codes
        assert 201 in status_codes

        # Database MUST contain exactly ONE "Chaos Engineering" department
        depts = (await client.get("/api/v1/departments", headers=wf.admin_headers)).json()
        matching = [d for d in depts if d["department_name"] == "Chaos Engineering"]
        assert len(matching) == 1

        # Subsequent retry after completion replays the exact 201 response
        replay = await client.post("/api/v1/departments", headers=headers, json=payload)
        assert replay.status_code == 201
        assert replay.headers.get("X-Idempotency-Replayed") == "true"
        assert replay.json()["department_id"] == matching[0]["department_id"]


@pytest.mark.asyncio
async def test_db_timeout_and_outage_return_sanitized_rfc7807_without_stack_trace(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Simulated DB outage / query timeout returns clean RFC 7807 503/500 with zero trace leaks."""
    _, app = _build_chaos_app(app_db_manager)
    transport = ASGITransport(app=app)  # type: ignore[arg-type]

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        wf = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="dbdown")

    # Point app's db_manager to an unreachable PostgreSQL port (port 1 refuses immediately)
    broken_mgr = DatabaseManager()
    broken_settings = Settings(
        database_url="postgresql+asyncpg://bad:bad@127.0.0.1:1/nonexistent?connect_timeout=1",
        database_app_url=None,
        database_migration_url=None,
        database_ssl_mode="disable",
        db_pool_size=1,
        db_max_overflow=0,
        db_pool_timeout=1,
    )
    broken_mgr.init(settings=broken_settings)
    try:
        settings = _make_chaos_settings()
        broken_app = create_app(
            settings=settings,
            database_manager=broken_mgr,
            password_hasher=Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1),
            token_provider=JwtTokenProvider.from_settings(settings),
            mailer=LogMailer(record_sent=True),
            passkey_provider=WebAuthnPasskeyProvider.from_settings(settings),
            challenge_store=InMemoryChallengeStore(),
        )
        broken_transport = ASGITransport(app=broken_app, raise_app_exceptions=False)
        async with AsyncClient(
            transport=broken_transport, base_url="http://testserver"
        ) as broken_client:
            # 1. /health/ready returns RFC 7807 503 Service Unavailable
            ready = await broken_client.get("/health/ready")
            assert ready.status_code == 503
            assert ready.headers["content-type"].startswith("application/problem+json")
            assert ready.json()["code"] == "readiness_check_failed"

            # 2. Authenticated DB-backed route fails cleanly with RFC 7807 500 & no stack trace
            resp = await broken_client.get("/api/v1/departments", headers=wf.admin_headers)
            assert resp.status_code in {500, 503}
            assert resp.headers["content-type"].startswith("application/problem+json")
            raw_text = resp.text
            assert "Traceback" not in raw_text
            assert "asyncpg" not in raw_text
            assert "postgresql" not in raw_text
            body = resp.json()
            assert body["status"] == resp.status_code
            assert "request_id" in body
    finally:
        await broken_mgr.dispose()

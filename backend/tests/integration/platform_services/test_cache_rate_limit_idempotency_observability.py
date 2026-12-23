"""Real-Postgres integration tests: cache, rate limiting, idempotency, jobs, and observability."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime

import pytest
from app.application.jobs import (
    JOB_EXPORT_ATTENDANCE_CSV,
    JOB_EXPORT_ATTENDANCE_PDF,
    JobStatus,
)
from app.infrastructure.cache import CacheService, InMemoryLRUCacheBackend
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager
from app.infrastructure.mail import LogMailer
from app.infrastructure.observability import (
    MetricsRegistry,
    configure_logging,
    configure_tracing,
)
from app.infrastructure.rate_limit import (
    InMemoryTokenBucketStore,
    LayeredTokenBucketLimiter,
    TokenBucketRule,
)
from app.infrastructure.security import (
    Argon2PasswordHasher,
    InMemoryChallengeStore,
    JwtTokenProvider,
    WebAuthnPasskeyProvider,
)
from app.presentation.main import create_app
from httpx import ASGITransport, AsyncClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from tests.integration.workforce.conftest import MutableClock, seed_workforce_tenant


def _make_platform_settings(*, rate_limit_enabled: bool = True) -> Settings:
    return Settings(
        app_name="EAS Platform Test API",
        app_version="0.5.0-test",
        environment="test",
        jwt_secret_key="test-platform-jwt-secret-key-at-least-32-chars",
        access_token_expire_minutes=30,
        refresh_token_expire_days=7,
        cookie_secure=False,
        cookie_samesite="lax",
        webauthn_rp_id="localhost",
        webauthn_rp_name="EAS Test",
        webauthn_origin="https://localhost",
        rate_limit_enabled=rate_limit_enabled,
        metrics_enabled=True,
    )


@pytest.mark.asyncio
async def test_idempotency_key_replay_and_payload_mismatch_against_postgres(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Idempotency-Key replays stored response without duplicate insert; mismatch returns 409."""
    settings = _make_platform_settings(rate_limit_enabled=False)
    metrics = MetricsRegistry()
    cache = CacheService(InMemoryLRUCacheBackend(), metrics=metrics)
    app = create_app(
        settings=settings,
        database_manager=app_db_manager,
        password_hasher=Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1),
        token_provider=JwtTokenProvider.from_settings(settings),
        mailer=LogMailer(record_sent=True),
        passkey_provider=WebAuthnPasskeyProvider.from_settings(settings),
        challenge_store=InMemoryChallengeStore(),
        clock=MutableClock(datetime(2026, 6, 15, 9, 0, 0, tzinfo=UTC)),
        cache_service=cache,
        metrics_registry=metrics,
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        wf = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="idem")

        payload = {"department_name": "Platform Reliability", "location": "Seattle"}
        headers = {**wf.admin_headers, "Idempotency-Key": "create-dept-001"}

        first = await client.post("/api/v1/departments", headers=headers, json=payload)
        assert first.status_code == 201, first.text
        first_body = first.json()
        assert first.headers.get("X-Idempotency-Replayed") is None

        # Exact same key + payload -> replayed without creating a duplicate department
        replay = await client.post("/api/v1/departments", headers=headers, json=payload)
        assert replay.status_code == 201, replay.text
        assert replay.headers.get("X-Idempotency-Replayed") == "true"
        assert replay.json()["department_id"] == first_body["department_id"]

        depts = (await client.get("/api/v1/departments", headers=wf.admin_headers)).json()
        matching = [d for d in depts if d["department_name"] == "Platform Reliability"]
        assert len(matching) == 1

        # Same Idempotency-Key with a DIFFERENT payload -> RFC 7807 409 Conflict
        mismatch = await client.post(
            "/api/v1/departments",
            headers=headers,
            json={"department_name": "Different Dept", "location": "NYC"},
        )
        assert mismatch.status_code == 409, mismatch.text
        assert mismatch.headers["content-type"].startswith("application/problem+json")
        assert mismatch.json()["code"] == "idempotency_conflict"


@pytest.mark.asyncio
async def test_layered_rate_limiter_returns_429_and_headers_and_metrics(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Burst exhaustion returns 429 + Retry-After + X-RateLimit-* headers and increments metric."""
    settings = _make_platform_settings(rate_limit_enabled=True)
    metrics = MetricsRegistry()
    now_holder = [1000.0]
    store = InMemoryTokenBucketStore(time_fn=lambda: now_holder[0])
    limiter = LayeredTokenBucketLimiter(
        store=store,
        endpoint_rule=TokenBucketRule(capacity=20, refill_rate=2.0),
        endpoint_overrides={"GET:/api/v1/roles": TokenBucketRule(capacity=3, refill_rate=0.5)},
        user_rule=TokenBucketRule(capacity=20, refill_rate=2.0),
        tenant_rule=TokenBucketRule(capacity=100, refill_rate=10.0),
        metrics=metrics,
    )
    app = create_app(
        settings=settings,
        database_manager=app_db_manager,
        password_hasher=Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1),
        token_provider=JwtTokenProvider.from_settings(settings),
        mailer=LogMailer(record_sent=True),
        passkey_provider=WebAuthnPasskeyProvider.from_settings(settings),
        challenge_store=InMemoryChallengeStore(),
        rate_limiter=limiter,
        metrics_registry=metrics,
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        wf = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="rl")

        # 3 burst requests allowed on GET /api/v1/roles
        for expected_rem in (2, 1, 0):
            resp = await client.get("/api/v1/roles", headers=wf.admin_headers)
            assert resp.status_code == 200, resp.text
            assert resp.headers["X-RateLimit-Limit"] == "3"
            assert resp.headers["X-RateLimit-Remaining"] == str(expected_rem)
            assert "X-RateLimit-Reset" in resp.headers

        # 4th request rejected with 429 + Retry-After + RFC 7807 problem+json
        blocked = await client.get("/api/v1/roles", headers=wf.admin_headers)
        assert blocked.status_code == 429, blocked.text
        assert blocked.headers["content-type"].startswith("application/problem+json")
        assert int(blocked.headers["Retry-After"]) >= 1
        assert blocked.headers["X-RateLimit-Remaining"] == "0"
        assert blocked.json()["code"] == "rate_limit_exceeded"

        # /health/live and /metrics bypass rate limiting
        assert (await client.get("/health/live")).status_code == 200
        metrics_resp = await client.get("/metrics")
        assert metrics_resp.status_code == 200
        assert "rate_limit_rejections_total" in metrics_resp.text

        # Advancing clock refills tokens so requests succeed again
        now_holder[0] += 4.0
        recovered = await client.get("/api/v1/roles", headers=wf.admin_headers)
        assert recovered.status_code == 200


@pytest.mark.asyncio
async def test_service_caching_report_jobs_and_observability_end_to_end(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Verify read-through cache hit/invalidation, ReportLab PDF/CSV jobs, logs, metrics, OTel."""
    log_stream = io.StringIO()
    configure_logging(log_level="INFO", json_output=True, stream=log_stream, force=True)

    span_exporter = InMemorySpanExporter()
    tracer_provider = configure_tracing(
        service_name="eas-platform-test",
        enabled=True,
        span_exporter=span_exporter,
    )
    settings = _make_platform_settings(rate_limit_enabled=False)
    metrics = MetricsRegistry()
    cache = CacheService(InMemoryLRUCacheBackend(), metrics=metrics)
    clock = MutableClock(datetime(2026, 6, 15, 9, 0, 0, tzinfo=UTC))

    app = create_app(
        settings=settings,
        database_manager=app_db_manager,
        password_hasher=Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1),
        token_provider=JwtTokenProvider.from_settings(settings),
        mailer=LogMailer(record_sent=True),
        passkey_provider=WebAuthnPasskeyProvider.from_settings(settings),
        challenge_store=InMemoryChallengeStore(),
        clock=clock,
        cache_service=cache,
        metrics_registry=metrics,
        tracer_provider=tracer_provider,
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        wf = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="obs")

        # 1. Read-through cache miss -> hit -> write invalidation on /api/v1/holidays
        r1 = await client.get(
            "/api/v1/holidays?year=2026",
            headers={**wf.admin_headers, "X-Request-ID": "req-obs-trace-1"},
        )
        assert r1.status_code == 200 and r1.json() == []
        assert r1.headers["X-Request-ID"] == "req-obs-trace-1"
        assert r1.headers["X-Content-Type-Options"] == "nosniff"
        assert r1.headers["X-Frame-Options"] == "DENY"
        assert r1.headers["Cache-Control"] == "no-store"

        r2 = await client.get("/api/v1/holidays?year=2026", headers=wf.admin_headers)
        assert r2.status_code == 200 and r2.json() == []

        # Create holiday -> invalidates tenant holiday cache prefix
        create_hol = await client.post(
            "/api/v1/holidays",
            headers=wf.admin_headers,
            json={
                "holiday_name": "Cache Invalidation Day",
                "holiday_date": "2026-09-01",
                "applies_to_all": True,
            },
        )
        assert create_hol.status_code == 201
        r3 = await client.get("/api/v1/holidays?year=2026", headers=wf.admin_headers)
        assert r3.status_code == 200
        assert len(r3.json()) == 1
        assert r3.json()[0]["holiday_name"] == "Cache Invalidation Day"

        # 2. Clock in/out, refresh MV, and run async CSV + ReportLab PDF jobs via InProcessJobRunner
        assert (
            await client.post(
                "/api/v1/attendance-records/clock",
                headers=wf.employee_headers,
                json={"action": "clock_in"},
            )
        ).status_code == 200
        clock.set(datetime(2026, 6, 15, 18, 0, 0, tzinfo=UTC))
        assert (
            await client.post(
                "/api/v1/attendance-records/clock",
                headers=wf.employee_headers,
                json={"action": "clock_out"},
            )
        ).status_code == 200
        assert (
            await client.post("/api/v1/attendance-summary/refresh", headers=wf.admin_headers)
        ).status_code == 200

        runner = app.state.job_runner
        csv_job_id = await runner.enqueue(
            JOB_EXPORT_ATTENDANCE_CSV, {"tenant_id": str(wf.tenant_id)}
        )
        pdf_job_id = await runner.enqueue(
            JOB_EXPORT_ATTENDANCE_PDF,
            {"tenant_id": str(wf.tenant_id), "title": "June Attendance Report"},
        )
        await runner.drain(timeout_seconds=10.0)

        csv_rec = runner.get_job(csv_job_id)
        pdf_rec = runner.get_job(pdf_job_id)
        assert csv_rec is not None and csv_rec.status == JobStatus.SUCCEEDED
        assert isinstance(csv_rec.result, bytes)
        assert b"Evan Employee" in csv_rec.result

        assert pdf_rec is not None and pdf_rec.status == JobStatus.SUCCEEDED
        assert isinstance(pdf_rec.result, bytes)
        assert pdf_rec.result.startswith(b"%PDF-")

        # 3. Prometheus /metrics exposes RED + cache metrics
        metrics_resp = await client.get("/metrics")
        assert metrics_resp.status_code == 200
        body = metrics_resp.text
        assert "http_requests_total" in body
        assert "http_request_duration_seconds" in body
        assert "cache_operations_total" in body
        assert 'outcome="hit"' in body
        assert 'outcome="invalidate"' in body

        # 4. Structured JSON logs contain request_id, tenant_id, user_id
        log_lines = [line for line in log_stream.getvalue().splitlines() if line.strip()]
        parsed_logs = []
        for line in log_lines:
            try:
                parsed_logs.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        matching_logs = [
            entry
            for entry in parsed_logs
            if entry.get("request_id") == "req-obs-trace-1"
            and entry.get("event") == "http_request_completed"
        ]
        assert len(matching_logs) >= 1
        assert matching_logs[0]["tenant_id"] == str(wf.tenant_id)
        assert matching_logs[0]["user_id"] == str(wf.admin_id)

        # 5. OpenTelemetry spans captured with request_id, tenant_id, http.status_code
        finished_spans = span_exporter.get_finished_spans()
        traced = [
            s
            for s in finished_spans
            if s.attributes and s.attributes.get("request.id") == "req-obs-trace-1"
        ]
        assert len(traced) >= 1
        attrs = traced[0].attributes or {}
        assert attrs.get("tenant.id") == str(wf.tenant_id)
        assert attrs.get("http.status_code") == 200

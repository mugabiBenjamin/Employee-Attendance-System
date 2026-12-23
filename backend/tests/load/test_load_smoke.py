"""Headless Locust load smoke test against a live local Uvicorn + real PostgreSQL backend."""

from __future__ import annotations

import asyncio
import csv
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from app.infrastructure.cache import CacheService, InMemoryLRUCacheBackend
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager
from app.infrastructure.mail import LogMailer
from app.infrastructure.observability import MetricsRegistry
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
from tests.integration.conftest import PostgresTestServer
from tests.integration.phase2.conftest import seed_tenant_with_roles, seed_user_with_role


def _summarize_stats(stats_entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract aggregate request count, failure count, error rate, and max p95 latency."""
    total_reqs = sum(int(e.get("Request Count", 0)) for e in stats_entries)
    total_fails = sum(int(e.get("Failure Count", 0)) for e in stats_entries)
    max_p95 = max((float(e.get("95%", 0.0)) for e in stats_entries), default=0.0)
    return {
        "total_requests": total_reqs,
        "total_failures": total_fails,
        "error_rate": (total_fails / total_reqs) if total_reqs else 0.0,
        "max_p95_ms": max_p95,
    }


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


_DEFAULT_MAX_P95_BUDGET_MS = 1000.0


def _wait_for_server(base_url: str, *, timeout_seconds: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/health/live", timeout=1.0) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError(f"Uvicorn server at {base_url} failed to start within {timeout_seconds}s")


def _warm_up_server(
    base_url: str,
    *,
    tenant_slug: str,
    email: str,
    password: str,
) -> None:
    """Open the DB pool and auth paths before measuring latency percentiles."""
    with urllib.request.urlopen(f"{base_url}/health/ready", timeout=5.0) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Server readiness warm-up failed with status {resp.status}")

    payload = json.dumps(
        {"tenant_slug": tenant_slug, "email": email, "password": password}
    ).encode()
    request = urllib.request.Request(
        f"{base_url}/api/v1/auth/login",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5.0) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Login warm-up failed with status {resp.status}")


def _run_headless_locust(
    *,
    locustfile: Path,
    base_url: str,
    csv_prefix: Path,
    env: dict[str, str],
) -> tuple[subprocess.CompletedProcess[str], list[dict[str, Any]]]:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "locust",
            "-f",
            str(locustfile),
            "--headless",
            "--host",
            base_url,
            "-u",
            "5",
            "-r",
            "5",
            "-t",
            "4s",
            "--csv",
            str(csv_prefix),
            "--only-summary",
            "EmployeeTrafficUser",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    rows: list[dict[str, Any]] = []
    stats_csv = Path(f"{csv_prefix}_stats.csv")
    if stats_csv.exists():
        with stats_csv.open(newline="", encoding="utf-8") as fh:
            rows = [r for r in csv.DictReader(fh) if r.get("Name") != "Aggregated"]
    return proc, rows


@pytest.mark.asyncio
async def test_headless_locust_load_smoke_against_real_postgres(
    owner_db_manager: DatabaseManager,
    migrated_pg_server: PostgresTestServer,
    tmp_path: Path,
) -> None:
    """Run real `locust --headless` for 4s against Uvicorn + Postgres; assert 0% errors & p95."""
    # Seed a tenant + employee user in the live test Postgres instance
    seeded = await seed_tenant_with_roles(owner_db_manager, slug_prefix="load")
    hasher = Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1)
    pw = "LoadTestPass!2026"
    user = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email="load.user@eas.example",
        password_hash=hasher.hash(pw),
        first_name="Load",
        last_name="Tester",
    )

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"

    # Build an app with its own DatabaseManager bound to the Uvicorn thread's event loop
    server_db_mgr = DatabaseManager()
    settings = Settings(
        app_name="EAS Load Smoke API",
        app_version="0.6.0-load",
        environment="test",
        database_url=migrated_pg_server.app_url,
        database_app_url=migrated_pg_server.app_url,
        database_ssl_mode="disable",
        jwt_secret_key="test-phase6-load-jwt-secret-key-at-least-32-chars",
        rate_limit_enabled=True,
        metrics_enabled=True,
    )
    metrics = MetricsRegistry()
    # High budget for EmployeeTrafficUser so budgeted traffic has 0% errors
    limiter = LayeredTokenBucketLimiter(
        store=InMemoryTokenBucketStore(),
        user_rule=TokenBucketRule(capacity=5000, refill_rate=500.0),
        tenant_rule=TokenBucketRule(capacity=10000, refill_rate=1000.0),
        endpoint_rule=TokenBucketRule(capacity=5000, refill_rate=500.0),
        metrics=metrics,
    )

    def _build_server_app() -> object:
        server_db_mgr.init(settings=settings)
        return create_app(
            settings=settings,
            database_manager=server_db_mgr,
            password_hasher=hasher,
            token_provider=JwtTokenProvider.from_settings(settings),
            mailer=LogMailer(record_sent=False),
            passkey_provider=WebAuthnPasskeyProvider.from_settings(settings),
            challenge_store=InMemoryChallengeStore(),
            cache_service=CacheService(InMemoryLRUCacheBackend(), metrics=metrics),
            rate_limiter=limiter,
            metrics_registry=metrics,
            enable_periodic_refresh=False,
        )

    app_instance = _build_server_app()
    config = uvicorn.Config(
        app=app_instance,  # type: ignore[arg-type]
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        _wait_for_server(base_url, timeout_seconds=10.0)
        _warm_up_server(
            base_url,
            tenant_slug=seeded.tenant_slug,
            email=user.email,
            password=pw,
        )

        csv_prefix = tmp_path / "locust_smoke"
        locustfile = Path(__file__).with_name("locustfile.py")
        env = os.environ.copy()
        env["LOAD_TENANT_SLUG"] = seeded.tenant_slug
        env["LOAD_USER_EMAIL"] = user.email
        env["LOAD_USER_PASSWORD"] = pw

        proc, rows = await asyncio.to_thread(
            _run_headless_locust,
            locustfile=locustfile,
            base_url=base_url,
            csv_prefix=csv_prefix,
            env=env,
        )
        assert proc.returncode == 0, (
            f"Locust failed ({proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
        )
        assert rows, "Locust did not produce stats CSV rows"

        summary = _summarize_stats(rows)
        assert summary["total_requests"] >= 20, f"Too few requests executed: {summary}"
        assert summary["total_failures"] == 0, f"Unexpected load failures: {summary}\n{rows}"
        assert summary["error_rate"] == 0.0
        # CI-safe p95 budget for shared runners + local Postgres + Argon2 login.
        max_p95_budget_ms = float(
            os.environ.get("LOAD_MAX_P95_MS", str(_DEFAULT_MAX_P95_BUDGET_MS))
        )
        assert summary["max_p95_ms"] < max_p95_budget_ms, (
            f"p95 latency exceeded {max_p95_budget_ms}ms budget: {summary}"
        )
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)

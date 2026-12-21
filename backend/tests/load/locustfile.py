"""Locust load profile for Employee Attendance System backend.

Usage (headless against local or staging server):
    uv run locust -f tests/load/locustfile.py --headless -u 10 -r 5 -t 10s \
        --host http://127.0.0.1:8000 \
        EmployeeTrafficUser

Environment variables for authenticated traffic:
    LOAD_TENANT_SLUG   - tenant slug (optional; when omitted, runs public health/meta probes)
    LOAD_USER_EMAIL    - employee/admin email
    LOAD_USER_PASSWORD - employee/admin password
"""

from __future__ import annotations

import os
from typing import Any

from locust import HttpUser, between, task


class EmployeeTrafficUser(HttpUser):
    """Realistic budgeted SaaS traffic exercising health, enums, cached reads, and history."""

    wait_time = between(0.05, 0.2)

    def on_start(self) -> None:
        self._headers: dict[str, str] = {}
        self._clocked_in = False
        slug = os.environ.get("LOAD_TENANT_SLUG")
        email = os.environ.get("LOAD_USER_EMAIL")
        password = os.environ.get("LOAD_USER_PASSWORD")
        if slug and email and password:
            resp = self.client.post(
                "/api/v1/auth/login",
                json={"tenant_slug": slug, "email": email, "password": password},
                name="POST /api/v1/auth/login",
            )
            if resp.status_code == 200:
                token = resp.json().get("access_token")
                if token:
                    self._headers = {"Authorization": f"Bearer {token}"}

    @task(4)
    def health_ready(self) -> None:
        self.client.get("/health/ready", name="GET /health/ready")

    @task(3)
    def read_enums(self) -> None:
        self.client.get("/api/v1/enums", headers=self._headers, name="GET /api/v1/enums")

    @task(5)
    def read_cached_holidays(self) -> None:
        if not self._headers:
            self.client.get("/health/live", name="GET /health/live")
            return
        self.client.get(
            "/api/v1/holidays?year=2026",
            headers=self._headers,
            name="GET /api/v1/holidays",
        )

    @task(4)
    def read_cached_departments(self) -> None:
        if not self._headers:
            return
        self.client.get(
            "/api/v1/departments",
            headers=self._headers,
            name="GET /api/v1/departments",
        )

    @task(3)
    def read_cached_leave_policies(self) -> None:
        if not self._headers:
            return
        self.client.get(
            "/api/v1/leave-policies",
            headers=self._headers,
            name="GET /api/v1/leave-policies",
        )

    @task(2)
    def read_attendance_history(self) -> None:
        if not self._headers:
            return
        self.client.get(
            "/api/v1/attendance-records/history?limit=10",
            headers=self._headers,
            name="GET /api/v1/attendance-records/history",
        )


class RateLimitBurstUser(HttpUser):
    """Aggressive burst client verifying 429 Too Many Requests + Retry-After under load."""

    wait_time = between(0.01, 0.02)

    @task
    def burst_root(self) -> None:
        with self.client.get("/", name="GET / [burst]", catch_response=True) as resp:
            status = int(resp.status_code)
            if status == 200:
                resp.success()
            elif status == 429:
                # 429 with Retry-After is the expected protective response under burst load
                if "retry-after" in {k.lower(): v for k, v in resp.headers.items()}:
                    resp.success()
                else:
                    resp.failure("429 response missing Retry-After header")
            else:
                resp.failure(f"Unexpected status {status}")


def summarize_stats(stats_entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Utility helper to extract aggregate request count, error rate, and p95 latency."""
    total_reqs = sum(int(e.get("Request Count", 0)) for e in stats_entries)
    total_fails = sum(int(e.get("Failure Count", 0)) for e in stats_entries)
    max_p95 = max((float(e.get("95%", 0.0)) for e in stats_entries), default=0.0)
    return {
        "total_requests": total_reqs,
        "total_failures": total_fails,
        "error_rate": (total_fails / total_reqs) if total_reqs else 0.0,
        "max_p95_ms": max_p95,
    }

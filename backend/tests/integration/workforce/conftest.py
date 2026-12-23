"""Workforce integration test helpers: deterministic clock, app builder, and tenant/org seeding."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import UUID

from app.domain.enums import RoleName
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager
from app.infrastructure.mail import LogMailer
from app.infrastructure.security import (
    Argon2PasswordHasher,
    InMemoryChallengeStore,
    JwtTokenProvider,
    WebAuthnPasskeyProvider,
)
from app.presentation.main import create_app
from fastapi import FastAPI
from httpx import AsyncClient
from tests.integration.identity.conftest import seed_tenant_with_roles, seed_user_with_role


class MutableClock:
    """Deterministic controllable ClockPort for workforce integration and E2E tests."""

    def __init__(self, initial: datetime | None = None) -> None:
        self._now = initial or datetime(2026, 6, 15, 9, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def today(self) -> date:
        return self._now.date()

    def set(self, dt: datetime) -> None:
        self._now = dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def build_workforce_test_app(
    app_db_manager: DatabaseManager,
    *,
    clock: MutableClock | None = None,
    mailer: LogMailer | None = None,
) -> FastAPI:
    """Build FastAPI app wired to least-privilege non-BYPASSRLS eas_app role with mutable clock."""
    settings = Settings(
        app_name="EAS Workforce Test API",
        app_version="0.4.0-test",
        environment="test",
        jwt_secret_key="test-workforce-jwt-secret-key-at-least-32-chars",
        access_token_expire_minutes=30,
        refresh_token_expire_days=7,
        cookie_secure=False,
        cookie_samesite="lax",
        webauthn_rp_id="localhost",
        webauthn_rp_name="EAS Test",
        webauthn_origin="https://localhost",
    )
    return create_app(
        settings=settings,
        database_manager=app_db_manager,
        password_hasher=Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1),
        token_provider=JwtTokenProvider.from_settings(settings),
        mailer=mailer or LogMailer(record_sent=True),
        passkey_provider=WebAuthnPasskeyProvider.from_settings(settings),
        challenge_store=InMemoryChallengeStore(),
        clock=clock or MutableClock(),
    )


@dataclass(frozen=True)
class WorkforceTestTenant:
    tenant_id: UUID
    tenant_slug: str
    admin_id: int
    manager_id: int
    employee_id: int
    other_employee_id: int
    admin_headers: dict[str, str]
    manager_headers: dict[str, str]
    employee_headers: dict[str, str]
    other_employee_headers: dict[str, str]


async def login_headers(
    client: AsyncClient,
    *,
    tenant_slug: str,
    email: str,
    password: str,
) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"tenant_slug": tenant_slug, "email": email, "password": password},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def seed_workforce_tenant(
    owner_db_manager: DatabaseManager,
    client: AsyncClient,
    *,
    slug_prefix: str = "wf",
) -> WorkforceTestTenant:
    """Seed tenant with admin, manager, direct report employee, and unrelated peer employee."""
    seeded = await seed_tenant_with_roles(
        owner_db_manager,
        slug_prefix=slug_prefix,
        name=f"Workforce {slug_prefix.upper()} Corp",
    )
    hasher = Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1)
    pw = "WorkforcePass!2026"
    pw_hash = hasher.hash(pw)
    suffix = uuid.uuid4().hex[:6]

    admin = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email=f"admin-{suffix}@wf.example",
        password_hash=pw_hash,
        first_name="Ada",
        last_name="Admin",
        role_name=RoleName.ADMIN,
    )
    assert admin.user_id is not None

    manager = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email=f"mgr-{suffix}@wf.example",
        password_hash=pw_hash,
        first_name="Maya",
        last_name="Manager",
        role_name=RoleName.MANAGER,
        supervisor_id=admin.user_id,
    )
    assert manager.user_id is not None

    employee = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email=f"emp-{suffix}@wf.example",
        password_hash=pw_hash,
        first_name="Evan",
        last_name="Employee",
        role_name=RoleName.EMPLOYEE,
        supervisor_id=manager.user_id,
    )
    assert employee.user_id is not None

    other_employee = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email=f"peer-{suffix}@wf.example",
        password_hash=pw_hash,
        first_name="Pat",
        last_name="Peer",
        role_name=RoleName.EMPLOYEE,
        supervisor_id=admin.user_id,
    )
    assert other_employee.user_id is not None

    return WorkforceTestTenant(
        tenant_id=seeded.tenant_id,
        tenant_slug=seeded.tenant_slug,
        admin_id=admin.user_id,
        manager_id=manager.user_id,
        employee_id=employee.user_id,
        other_employee_id=other_employee.user_id,
        admin_headers=await login_headers(
            client, tenant_slug=seeded.tenant_slug, email=admin.email, password=pw
        ),
        manager_headers=await login_headers(
            client, tenant_slug=seeded.tenant_slug, email=manager.email, password=pw
        ),
        employee_headers=await login_headers(
            client, tenant_slug=seeded.tenant_slug, email=employee.email, password=pw
        ),
        other_employee_headers=await login_headers(
            client, tenant_slug=seeded.tenant_slug, email=other_employee.email, password=pw
        ),
    )

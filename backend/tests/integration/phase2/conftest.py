"""Phase 2 integration test helpers for seeding tenants, roles, users, and FastAPI test app."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from app.domain.entities import EmployeeHierarchy, Role, Tenant, User, UserRole
from app.domain.enums import EmployeeType, RoleName, TenantPlan, get_default_role_permissions_map
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.infrastructure.mail import LogMailer
from app.infrastructure.security import (
    Argon2PasswordHasher,
    InMemoryChallengeStore,
    JwtTokenProvider,
    WebAuthnPasskeyProvider,
)
from app.presentation.main import create_app
from fastapi import FastAPI


@dataclass(frozen=True)
class SeededAuthTenant:
    tenant_id: UUID
    tenant_slug: str
    roles: dict[RoleName, Role]


async def seed_tenant_with_roles(
    owner_db_manager: DatabaseManager,
    *,
    slug_prefix: str = "acme",
    name: str = "Acme Corp",
) -> SeededAuthTenant:
    """Create a fresh tenant and seed all 5 standard RBAC roles."""
    tenant_id = uuid.uuid4()
    slug = f"{slug_prefix}-{tenant_id.hex[:8]}"
    roles: dict[RoleName, Role] = {}

    async with SqlAlchemyUnitOfWork(owner_db_manager.session_factory) as uow:
        await uow.tenants.create(
            Tenant(
                tenant_id=tenant_id,
                slug=slug,
                name=name,
                plan=TenantPlan.PRO,
            )
        )
        await uow.set_tenant_context(tenant_id)
        for role_name in RoleName:
            created = await uow.roles.create(
                Role(
                    tenant_id=tenant_id,
                    role_name=role_name,
                    description=f"Default {role_name.value} role",
                    permissions=get_default_role_permissions_map(role_name),
                )
            )
            roles[role_name] = created
        await uow.commit()

    return SeededAuthTenant(tenant_id=tenant_id, tenant_slug=slug, roles=roles)


async def seed_user_with_role(
    owner_db_manager: DatabaseManager,
    seeded: SeededAuthTenant,
    *,
    email: str,
    password_hash: str,
    first_name: str,
    last_name: str,
    role_name: RoleName = RoleName.EMPLOYEE,
    supervisor_id: int | None = None,
) -> User:
    """Create a tenant-scoped user, assign role, and optionally record hierarchy link."""
    async with SqlAlchemyUnitOfWork(
        owner_db_manager.session_factory,
        tenant_id=seeded.tenant_id,
    ) as uow:
        user = await uow.users.create(
            User(
                tenant_id=seeded.tenant_id,
                email=email,
                password_hash=password_hash,
                first_name=first_name,
                last_name=last_name,
                hire_date=date(2025, 1, 10),
                employee_type=EmployeeType.FULL_TIME,
                supervisor_id=supervisor_id,
            )
        )
        assert user.user_id is not None
        role = seeded.roles[role_name]
        assert role.role_id is not None
        await uow.user_roles.create(
            UserRole(
                tenant_id=seeded.tenant_id,
                user_id=user.user_id,
                role_id=role.role_id,
            )
        )
        if supervisor_id is not None:
            await uow.employee_hierarchy.create(
                EmployeeHierarchy(
                    tenant_id=seeded.tenant_id,
                    employee_id=user.user_id,
                    supervisor_id=supervisor_id,
                    effective_from=date(2025, 1, 10),
                    level=1,
                )
            )
        await uow.commit()
        return user


def build_phase2_test_app(
    app_db_manager: DatabaseManager,
    *,
    mailer: LogMailer | None = None,
    challenge_store: InMemoryChallengeStore | None = None,
    passkey_provider: WebAuthnPasskeyProvider | None = None,
) -> FastAPI:
    """Build the FastAPI app wired to the least-privilege non-BYPASSRLS ``eas_app`` DB role."""
    settings = Settings(
        app_name="EAS Phase 2 Test API",
        app_version="0.2.0-test",
        environment="test",
        jwt_secret_key="test-phase2-jwt-secret-key-at-least-32-chars",
        access_token_expire_minutes=15,
        refresh_token_expire_days=7,
        cookie_secure=False,
        cookie_samesite="lax",
        webauthn_rp_id="localhost",
        webauthn_rp_name="EAS Test",
        webauthn_origin="https://localhost",
    )
    active_mailer = mailer or LogMailer(record_sent=True)
    active_challenges = challenge_store or InMemoryChallengeStore()
    active_passkeys = passkey_provider or WebAuthnPasskeyProvider.from_settings(settings)

    return create_app(
        settings=settings,
        database_manager=app_db_manager,
        password_hasher=Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1),
        token_provider=JwtTokenProvider.from_settings(settings),
        mailer=active_mailer,
        passkey_provider=active_passkeys,
        challenge_store=active_challenges,
    )

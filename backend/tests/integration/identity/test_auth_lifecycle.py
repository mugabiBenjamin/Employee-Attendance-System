"""Real-Postgres integration tests for Argon2id/bcrypt rehash, login, refresh rotation & logout."""

from __future__ import annotations

import bcrypt
import pytest
from app.domain.enums import RoleName, SystemAction
from app.infrastructure.db.models import RefreshTokenModel
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.infrastructure.security import Argon2PasswordHasher
from app.presentation.api.v1.auth import REFRESH_COOKIE_NAME
from app.presentation.errors.problem_details import PROBLEM_JSON_MEDIA_TYPE
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from tests.integration.identity.conftest import (
    build_identity_test_app,
    seed_tenant_with_roles,
    seed_user_with_role,
)


@pytest.mark.asyncio
async def test_legacy_bcrypt_login_transparent_rehash_and_audit_log(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Logging in with a legacy bcrypt hash succeeds and transparently upgrades to Argon2id."""
    seeded = await seed_tenant_with_roles(owner_db_manager, slug_prefix="bcrypt")
    plain_password = "LegacyPassword!2026"
    legacy_bcrypt_hash = bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt(4)).decode(
        "utf-8"
    )
    assert legacy_bcrypt_hash.startswith("$2b$")

    user = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email=f"legacy-{seeded.tenant_id.hex[:6]}@acme.example",
        password_hash=legacy_bcrypt_hash,
        first_name="Legacy",
        last_name="User",
        role_name=RoleName.EMPLOYEE,
    )
    assert user.user_id is not None

    app = build_identity_test_app(app_db_manager)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": user.email,
                "password": plain_password,
                "tenant_slug": seeded.tenant_slug,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["token_type"] == "bearer"
        assert body["expires_in"] <= 900
        assert body["user"]["email"] == user.email
        assert body["user"]["roles"] == ["employee"]
        assert "clock_in" in body["user"]["permissions"]

        # Verify HttpOnly + SameSite=Lax cookie set
        set_cookie = resp.headers.get("set-cookie", "")
        assert f"{REFRESH_COOKIE_NAME}=" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "samesite=lax" in set_cookie.lower()

        # Verify GET /api/v1/auth/me works with the issued Bearer token
        me_resp = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {body['access_token']}"},
        )
        assert me_resp.status_code == 200
        assert me_resp.json()["user_id"] == user.user_id

    # Verify DB password_hash was upgraded from $2b$ to $argon2id$ and LOGIN audit logged
    async with SqlAlchemyUnitOfWork(
        app_db_manager.session_factory,
        tenant_id=seeded.tenant_id,
    ) as uow:
        refreshed_user = await uow.users.get_by_id(seeded.tenant_id, user.user_id)
        assert refreshed_user is not None
        assert refreshed_user.password_hash.startswith("$argon2id$")
        assert Argon2PasswordHasher().verify(plain_password, refreshed_user.password_hash)

        logs = await uow.system_logs.list_logs(
            seeded.tenant_id,
            user_id=user.user_id,
            action=SystemAction.LOGIN,
        )
        assert len(logs) == 1
        assert logs[0].new_values == {"method": "password", "password_rehashed": True}


@pytest.mark.asyncio
async def test_refresh_rotation_reuse_family_revocation_and_logout(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Prove refresh rotation, reuse detection revoking whole family, and clean logout."""
    seeded = await seed_tenant_with_roles(owner_db_manager, slug_prefix="rotate")
    hasher = Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1)
    password = "StrongPassword!2026"
    user = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email=f"rot-{seeded.tenant_id.hex[:6]}@acme.example",
        password_hash=hasher.hash(password),
        first_name="Rot",
        last_name="Tester",
        role_name=RoleName.MANAGER,
    )
    assert user.user_id is not None

    app = build_identity_test_app(app_db_manager)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Login -> refresh token T1
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": user.email,
                "password": password,
                "tenant_slug": seeded.tenant_slug,
            },
        )
        assert login_resp.status_code == 200
        token_1 = login_resp.cookies.get(REFRESH_COOKIE_NAME)
        assert token_1 is not None

        # 2. Rotate T1 -> T2
        refresh_resp = await client.post(
            "/api/v1/auth/refresh",
            headers={"Cookie": f"{REFRESH_COOKIE_NAME}={token_1}"},
        )
        assert refresh_resp.status_code == 200
        token_2 = refresh_resp.cookies.get(REFRESH_COOKIE_NAME)
        assert token_2 is not None
        assert token_2 != token_1

        # 3. Replay already-rotated T1 -> 401 refresh_token_reuse + entire family revoked!
        replay_resp = await client.post(
            "/api/v1/auth/refresh",
            headers={"Cookie": f"{REFRESH_COOKIE_NAME}={token_1}"},
        )
        assert replay_resp.status_code == 401
        assert replay_resp.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
        assert replay_resp.json()["code"] == "refresh_token_reuse"

        # 4. Now even the legitimate successor T2 MUST be rejected (family revoked!)
        t2_resp = await client.post(
            "/api/v1/auth/refresh",
            headers={"Cookie": f"{REFRESH_COOKIE_NAME}={token_2}"},
        )
        assert t2_resp.status_code == 401

        # 5. Fresh login -> logout revokes active token and writes LOGOUT audit
        login2 = await client.post(
            "/api/v1/auth/login",
            json={
                "email": user.email,
                "password": password,
                "tenant_slug": seeded.tenant_slug,
            },
        )
        assert login2.status_code == 200
        access_2 = login2.json()["access_token"]
        token_3 = login2.cookies.get(REFRESH_COOKIE_NAME)
        assert token_3 is not None

        logout_resp = await client.post(
            "/api/v1/auth/logout",
            headers={
                "Authorization": f"Bearer {access_2}",
                "Cookie": f"{REFRESH_COOKIE_NAME}={token_3}",
            },
        )
        assert logout_resp.status_code == 204

        # Refresh with logged-out token T3 must fail
        after_logout = await client.post(
            "/api/v1/auth/refresh",
            headers={"Cookie": f"{REFRESH_COOKIE_NAME}={token_3}"},
        )
        assert after_logout.status_code == 401

    # Verify all refresh tokens in DB for this user are revoked and audit trail is complete
    async with SqlAlchemyUnitOfWork(
        app_db_manager.session_factory,
        tenant_id=seeded.tenant_id,
    ) as uow:
        active_tokens = (
            await uow.session.execute(
                select(RefreshTokenModel).where(
                    RefreshTokenModel.tenant_id == seeded.tenant_id,
                    RefreshTokenModel.user_id == user.user_id,
                    RefreshTokenModel.revoked_at.is_(None),
                )
            )
        ).scalars().all()
        assert active_tokens == []

        actions = {
            log.action
            for log in await uow.system_logs.list_logs(seeded.tenant_id, user_id=user.user_id)
        }
        assert {
            SystemAction.LOGIN,
            SystemAction.TOKEN_REFRESH,
            SystemAction.TOKEN_REVOKE,
            SystemAction.LOGOUT,
        }.issubset(actions)


@pytest.mark.asyncio
async def test_strict_dto_rejects_mass_assignment_fields(
    app_db_manager: DatabaseManager,
) -> None:
    """Allow-listed login schema rejects unexpected privileged fields with RFC 7807 422."""
    app = build_identity_test_app(app_db_manager)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": "attacker@acme.example",
                "password": "Password123!",
                "tenant_slug": "acme",
                "role_id": 1,
                "is_active": True,
            },
        )
        assert resp.status_code == 422
        assert resp.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
        assert resp.json()["code"] == "request_validation_error"

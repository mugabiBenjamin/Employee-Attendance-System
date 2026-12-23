"""Real-Postgres integration tests for single-use password reset & session revocation."""

from __future__ import annotations

import re

import pytest
from app.domain.enums import RoleName, SystemAction
from app.infrastructure.db.models import PasswordResetTokenModel
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.infrastructure.mail import LogMailer
from app.infrastructure.security import Argon2PasswordHasher
from app.presentation.api.v1.auth import REFRESH_COOKIE_NAME
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from tests.integration.identity.conftest import (
    build_identity_test_app,
    seed_tenant_with_roles,
    seed_user_with_role,
)


@pytest.mark.asyncio
async def test_password_reset_end_to_end_and_session_invalidation(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Verify request -> SHA-256 storage -> confirm -> session revocation -> single-use replay."""
    seeded = await seed_tenant_with_roles(owner_db_manager, slug_prefix="pwreset")
    hasher = Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1)
    old_password = "OldPassword!2026"
    new_password = "NewSuperSecretPassword!2026"

    user = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email=f"reset-{seeded.tenant_id.hex[:6]}@acme.example",
        password_hash=hasher.hash(old_password),
        first_name="Reset",
        last_name="Target",
        role_name=RoleName.EMPLOYEE,
    )
    assert user.user_id is not None

    mailer = LogMailer(record_sent=True)
    app = build_identity_test_app(app_db_manager, mailer=mailer)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Login first to create an active refresh session
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": user.email,
                "password": old_password,
                "tenant_slug": seeded.tenant_slug,
            },
        )
        assert login_resp.status_code == 200
        active_refresh_cookie = login_resp.cookies.get(REFRESH_COOKIE_NAME)
        assert active_refresh_cookie is not None

        # 2. Request password reset for unknown email -> same 202 anti-enumeration response
        unknown_resp = await client.post(
            "/api/v1/auth/password-reset/request",
            json={"email": "nobody@acme.example", "tenant_slug": seeded.tenant_slug},
        )
        assert unknown_resp.status_code == 202
        assert len(mailer.sent_messages) == 0

        # 3. Request password reset for real user -> dispatches email containing raw token
        req_resp = await client.post(
            "/api/v1/auth/password-reset/request",
            json={"email": user.email, "tenant_slug": seeded.tenant_slug},
        )
        assert req_resp.status_code == 202
        assert req_resp.json()["accepted"] is True
        assert len(mailer.sent_messages) == 1
        sent = mailer.sent_messages[0]
        assert sent.to == (user.email,)
        match = re.search(r"token=([A-Za-z0-9._-]+)", sent.text_body)
        assert match is not None
        raw_reset_token = match.group(1)

        # Verify raw token is NOT stored in plaintext in Postgres (stored as SHA-256 hex)
        async with SqlAlchemyUnitOfWork(
            app_db_manager.session_factory,
            tenant_id=seeded.tenant_id,
        ) as uow:
            rows = (
                await uow.session.execute(
                    select(PasswordResetTokenModel).where(
                        PasswordResetTokenModel.tenant_id == seeded.tenant_id,
                        PasswordResetTokenModel.user_id == user.user_id,
                    )
                )
            ).scalars().all()
            assert len(rows) == 1
            assert rows[0].token_hash != raw_reset_token
            assert len(rows[0].token_hash) == 64
            assert rows[0].used_at is None

        # 4. Confirm password reset -> updates hash & revokes active refresh sessions
        confirm_resp = await client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": raw_reset_token, "new_password": new_password},
        )
        assert confirm_resp.status_code == 200

        # 5. Replaying the same reset token must be rejected (single-use)
        replay_resp = await client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": raw_reset_token, "new_password": "AnotherPassword!2026"},
        )
        assert replay_resp.status_code == 401

        # 6. Prior active refresh token was invalidated on password reset
        stale_refresh = await client.post(
            "/api/v1/auth/refresh",
            headers={"Cookie": f"{REFRESH_COOKIE_NAME}={active_refresh_cookie}"},
        )
        assert stale_refresh.status_code == 401

        # 7. Old password fails; new password succeeds
        old_login = await client.post(
            "/api/v1/auth/login",
            json={
                "email": user.email,
                "password": old_password,
                "tenant_slug": seeded.tenant_slug,
            },
        )
        assert old_login.status_code == 401

        new_login = await client.post(
            "/api/v1/auth/login",
            json={
                "email": user.email,
                "password": new_password,
                "tenant_slug": seeded.tenant_slug,
            },
        )
        assert new_login.status_code == 200

    # Verify audit trail recorded PASSWORD_RESET_REQUEST and PASSWORD_RESET_COMPLETE
    async with SqlAlchemyUnitOfWork(
        app_db_manager.session_factory,
        tenant_id=seeded.tenant_id,
    ) as uow:
        actions = {
            log.action
            for log in await uow.system_logs.list_logs(seeded.tenant_id, user_id=user.user_id)
        }
        assert SystemAction.PASSWORD_RESET_REQUEST in actions
        assert SystemAction.PASSWORD_RESET_COMPLETE in actions

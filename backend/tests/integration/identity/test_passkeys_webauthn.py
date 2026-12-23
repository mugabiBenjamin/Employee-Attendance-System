"""Real-Postgres & cryptographic py_webauthn integration tests for Passkey registration/login."""

from __future__ import annotations

import pytest
from app.domain.enums import RoleName, SystemAction
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.infrastructure.security import Argon2PasswordHasher
from app.presentation.api.v1.auth import REFRESH_COOKIE_NAME
from httpx import ASGITransport, AsyncClient
from tests.integration.identity.conftest import (
    build_identity_test_app,
    seed_tenant_with_roles,
    seed_user_with_role,
)
from tests.integration.identity.webauthn import VirtualAuthenticator


@pytest.mark.asyncio
async def test_webauthn_passkey_registration_login_and_clone_detection(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Full real py_webauthn registration -> passwordless login -> sign_count clone detection."""
    seeded = await seed_tenant_with_roles(owner_db_manager, slug_prefix="passkey")
    hasher = Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1)
    password = "PasskeyUser!2026"
    user = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email=f"fido-{seeded.tenant_id.hex[:6]}@acme.example",
        password_hash=hasher.hash(password),
        first_name="Fido",
        last_name="Tester",
        role_name=RoleName.EMPLOYEE,
    )
    assert user.user_id is not None

    authenticator = VirtualAuthenticator(rp_id="localhost", origin="https://localhost")
    app = build_identity_test_app(app_db_manager)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Authenticate via password to obtain Bearer token for passkey enrollment
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": user.email,
                "password": password,
                "tenant_slug": seeded.tenant_slug,
            },
        )
        assert login_resp.status_code == 200
        access_token = login_resp.json()["access_token"]
        auth_headers = {"Authorization": f"Bearer {access_token}"}

        # 2. Begin passkey registration
        reg_opts_resp = await client.post(
            "/api/v1/auth/passkeys/register/options",
            headers=auth_headers,
        )
        assert reg_opts_resp.status_code == 200
        reg_options = reg_opts_resp.json()["options"]
        assert reg_options["rp"]["id"] == "localhost"
        assert "challenge" in reg_options

        # 3. Verify cryptographic registration attestation & persist in Postgres
        reg_credential = authenticator.make_registration_credential(reg_options)
        reg_verify_resp = await client.post(
            "/api/v1/auth/passkeys/register/verify",
            headers=auth_headers,
            json={"credential": reg_credential, "nickname": "MacBook Touch ID"},
        )
        assert reg_verify_resp.status_code == 201
        reg_body = reg_verify_resp.json()
        assert reg_body["nickname"] == "MacBook Touch ID"
        assert reg_body["transports"] == ["internal"]

        # 4. Begin passwordless passkey login
        login_opts_resp = await client.post(
            "/api/v1/auth/passkeys/login/options",
            json={"email": user.email, "tenant_slug": seeded.tenant_slug},
        )
        assert login_opts_resp.status_code == 200
        login_options = login_opts_resp.json()["options"]
        assert login_options["rpId"] == "localhost"
        assert len(login_options["allowCredentials"]) == 1

        # 5. Verify cryptographic assertion with advancing sign_count=1 -> issues session + cookie
        assertion_1 = authenticator.make_assertion_credential(login_options, sign_count=1)
        login_verify_resp = await client.post(
            "/api/v1/auth/passkeys/login/verify",
            json={
                "email": user.email,
                "tenant_slug": seeded.tenant_slug,
                "credential": assertion_1,
            },
        )
        assert login_verify_resp.status_code == 200
        assert login_verify_resp.json()["user"]["user_id"] == user.user_id
        assert login_verify_resp.cookies.get(REFRESH_COOKIE_NAME) is not None

        # 6. Verify sign_count advanced to 1 in Postgres
        async with SqlAlchemyUnitOfWork(
            app_db_manager.session_factory,
            tenant_id=seeded.tenant_id,
        ) as uow:
            creds = await uow.webauthn_credentials.list_active_for_user(
                seeded.tenant_id, user.user_id
            )
            assert len(creds) == 1
            assert creds[0].sign_count == 1
            assert creds[0].last_used_at is not None

        # 7. Attempt cloned authenticator assertion with non-advancing sign_count=1 -> 401
        login_opts_2 = await client.post(
            "/api/v1/auth/passkeys/login/options",
            json={"email": user.email, "tenant_slug": seeded.tenant_slug},
        )
        assert login_opts_2.status_code == 200
        cloned_assertion = authenticator.make_assertion_credential(
            login_opts_2.json()["options"],
            sign_count=1,
        )
        clone_resp = await client.post(
            "/api/v1/auth/passkeys/login/verify",
            json={
                "email": user.email,
                "tenant_slug": seeded.tenant_slug,
                "credential": cloned_assertion,
            },
        )
        assert clone_resp.status_code == 401

    # Verify PASSKEY_REGISTER and PASSKEY_LOGIN audit logs recorded in Postgres
    async with SqlAlchemyUnitOfWork(
        app_db_manager.session_factory,
        tenant_id=seeded.tenant_id,
    ) as uow:
        actions = {
            log.action
            for log in await uow.system_logs.list_logs(seeded.tenant_id, user_id=user.user_id)
        }
        assert SystemAction.PASSKEY_REGISTER in actions
        assert SystemAction.PASSKEY_LOGIN in actions

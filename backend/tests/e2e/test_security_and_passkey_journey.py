"""E2E: Tenant Signup -> Invite -> Passkey Enroll -> Passkey Login -> Password Reset -> Audit."""

from __future__ import annotations

import re
import uuid

import pytest
from app.infrastructure.db.session import DatabaseManager
from app.infrastructure.mail import LogMailer
from app.presentation.api.v1.auth import REFRESH_COOKIE_NAME
from httpx import ASGITransport, AsyncClient
from tests.integration.phase2.conftest import build_phase2_test_app
from tests.integration.phase2.test_passkeys_webauthn import _VirtualAuthenticator


def _extract_token_from_email(mailer: LogMailer, index: int) -> str:
    body = mailer.sent_messages[index].text_body
    match = re.search(r"token=([A-Za-z0-9._-]+)", body)
    assert match is not None, f"Token not found in email #{index}: {body}"
    return match.group(1)


@pytest.mark.asyncio
async def test_security_passkey_and_password_reset_full_journey(
    app_db_manager: DatabaseManager,
) -> None:
    """Full security E2E: signup -> invite -> passkey enroll/login -> reset -> session revoke."""
    mailer = LogMailer(record_sent=True)
    app = build_phase2_test_app(app_db_manager, mailer=mailer)
    slug = f"sec-e2e-{uuid.uuid4().hex[:8]}"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Tenant registration
        reg = await client.post(
            "/api/v1/onboarding/tenants/register",
            json={
                "tenant_slug": slug,
                "tenant_name": "Aegis Security Corp",
                "admin_email": "ciso@aegis.example",
                "admin_password": "CisoPassword!2026",
                "admin_first_name": "Elena",
                "admin_last_name": "Vance",
                "timezone": "UTC",
                "plan": "enterprise",
            },
        )
        assert reg.status_code == 201, reg.text
        admin_headers = {"Authorization": f"Bearer {reg.json()['session']['access_token']}"}

        # 2. Invite an employee and accept the invitation
        roles = (await client.get("/api/v1/roles", headers=admin_headers)).json()
        emp_role_id = next(r["role_id"] for r in roles if r["role_name"] == "employee")
        depts = (await client.get("/api/v1/departments", headers=admin_headers)).json()
        general_dept_id = depts[0]["department_id"]

        inv = await client.post(
            "/api/v1/onboarding/invitations",
            headers=admin_headers,
            json={
                "email": "analyst@aegis.example",
                "role_id": emp_role_id,
                "department_id": general_dept_id,
                "employee_type": "full_time",
                "job_title": "Security Analyst",
            },
        )
        assert inv.status_code == 201, inv.text
        invite_token = _extract_token_from_email(mailer, 1)

        accept = await client.post(
            "/api/v1/onboarding/invitations/accept",
            json={
                "token": invite_token,
                "password": "InitialPassword!2026",
                "first_name": "Sam",
                "last_name": "Analyst",
            },
        )
        assert accept.status_code == 201, accept.text
        emp_headers = {"Authorization": f"Bearer {accept.json()['access_token']}"}
        initial_refresh_cookie = accept.cookies.get(REFRESH_COOKIE_NAME)
        assert initial_refresh_cookie is not None

        # 3. Employee enrolls a hardware WebAuthn passkey
        authenticator = _VirtualAuthenticator(rp_id="localhost", origin="https://localhost")
        reg_opts_resp = await client.post(
            "/api/v1/auth/passkeys/register/options", headers=emp_headers
        )
        assert reg_opts_resp.status_code == 200, reg_opts_resp.text
        reg_cred = authenticator.make_registration_credential(reg_opts_resp.json()["options"])

        reg_verify = await client.post(
            "/api/v1/auth/passkeys/register/verify",
            headers=emp_headers,
            json={"credential": reg_cred, "nickname": "Titan Security Key"},
        )
        assert reg_verify.status_code == 201, reg_verify.text
        assert reg_verify.json()["nickname"] == "Titan Security Key"

        # 4. Passwordless WebAuthn passkey login -> issues fresh access + refresh session
        login_opts = await client.post(
            "/api/v1/auth/passkeys/login/options",
            json={"tenant_slug": slug, "email": "analyst@aegis.example"},
        )
        assert login_opts.status_code == 200, login_opts.text
        auth_assertion = authenticator.make_assertion_credential(
            login_opts.json()["options"], sign_count=1
        )

        passkey_login = await client.post(
            "/api/v1/auth/passkeys/login/verify",
            json={
                "tenant_slug": slug,
                "email": "analyst@aegis.example",
                "credential": auth_assertion,
            },
        )
        assert passkey_login.status_code == 200, passkey_login.text
        passkey_refresh_cookie = passkey_login.cookies.get(REFRESH_COOKIE_NAME)
        assert passkey_refresh_cookie is not None

        # 5. Request password reset & confirm new password -> revokes ALL active refresh sessions
        reset_req = await client.post(
            "/api/v1/auth/password-reset/request",
            json={"tenant_slug": slug, "email": "analyst@aegis.example"},
        )
        assert reset_req.status_code == 202, reset_req.text
        reset_token = _extract_token_from_email(mailer, 2)

        reset_confirm = await client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": reset_token, "new_password": "RotatedStrongPassword!2026"},
        )
        assert reset_confirm.status_code == 200, reset_confirm.text

        # Both pre-reset refresh tokens MUST now be rejected (401)
        for old_cookie in (initial_refresh_cookie, passkey_refresh_cookie):
            revoked = await client.post(
                "/api/v1/auth/refresh",
                headers={"Cookie": f"{REFRESH_COOKIE_NAME}={old_cookie}"},
            )
            assert revoked.status_code == 401

        # Old password rejected, new password succeeds
        old_pw_login = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant_slug": slug,
                "email": "analyst@aegis.example",
                "password": "InitialPassword!2026",
            },
        )
        assert old_pw_login.status_code == 401

        new_pw_login = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant_slug": slug,
                "email": "analyst@aegis.example",
                "password": "RotatedStrongPassword!2026",
            },
        )
        assert new_pw_login.status_code == 200

        # 6. Audit logs captured the full security trail
        logs = (
            await client.get("/api/v1/system-logs?limit=100", headers=admin_headers)
        ).json()
        actions = {entry["action"] for entry in logs}
        assert {
            "PASSKEY_REGISTER",
            "PASSKEY_LOGIN",
            "PASSWORD_RESET_REQUEST",
            "PASSWORD_RESET_COMPLETE",
            "LOGIN",
        }.issubset(actions)

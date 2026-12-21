"""E2E test: Tenant Signup -> Invite -> Accept -> Provisioning -> Checklist -> Passkey -> 100%."""

from __future__ import annotations

import re
import uuid
from datetime import time

import pytest
from app.domain.entities import ShiftPattern
from app.domain.enums import LeaveType, RoleName, ShiftType
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.infrastructure.mail import LogMailer
from app.presentation.api.v1.auth import REFRESH_COOKIE_NAME
from httpx import ASGITransport, AsyncClient
from tests.integration.phase2.conftest import build_phase2_test_app
from tests.integration.phase2.test_passkeys_webauthn import _VirtualAuthenticator


@pytest.mark.asyncio
async def test_full_multi_tenant_onboarding_journey(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Complete SaaS onboarding journey from tenant registration to 100% employee checklist."""
    mailer = LogMailer(record_sent=True)
    app = build_phase2_test_app(app_db_manager, mailer=mailer)
    transport = ASGITransport(app=app)
    slug = f"journey-{uuid.uuid4().hex[:8]}"

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Tenant Registration (atomic: tenant + 5 roles + starter leave policies + General dept
        #    + founding super_admin + initial balances + HttpOnly refresh cookie + welcome email)
        reg_resp = await client.post(
            "/api/v1/onboarding/tenants/register",
            json={
                "tenant_slug": slug,
                "tenant_name": "Journey Labs",
                "admin_email": "founder@journeylabs.example",
                "admin_password": "FounderPassword!2026",
                "admin_first_name": "Grace",
                "admin_last_name": "Hopper",
                "timezone": "America/New_York",
                "plan": "pro",
            },
        )
        assert reg_resp.status_code == 201, reg_resp.text
        reg_data = reg_resp.json()
        tenant_id = uuid.UUID(reg_data["tenant"]["tenant_id"])
        admin_id = reg_data["session"]["user"]["user_id"]
        admin_headers = {"Authorization": f"Bearer {reg_data['session']['access_token']}"}
        assert reg_resp.cookies.get(REFRESH_COOKIE_NAME) is not None
        assert set(reg_data["seeded_roles"]) == {r.value for r in RoleName}
        assert len(mailer.sent_messages) == 1
        assert "Welcome to Journey Labs" in mailer.sent_messages[0].subject

        # 2. Admin creates an Engineering department & seeds a morning shift pattern
        dept_resp = await client.post(
            "/api/v1/departments",
            headers=admin_headers,
            json={"department_name": "Engineering", "location": "NYC HQ"},
        )
        assert dept_resp.status_code == 201
        eng_dept_id = dept_resp.json()["department_id"]

        async with SqlAlchemyUnitOfWork(
            owner_db_manager.session_factory,
            tenant_id=tenant_id,
        ) as uow:
            pattern = await uow.shift_patterns.create(
                ShiftPattern(
                    tenant_id=tenant_id,
                    pattern_name="Standard Day",
                    shift_type=ShiftType.MORNING,
                    start_time=time(9, 0),
                    end_time=time(17, 0),
                    break_duration=60,
                )
            )
            await uow.commit()
            assert pattern.pattern_id is not None
            shift_pattern_id = pattern.pattern_id

        # 3. Admin looks up "employee" role and invites a new engineer
        roles = (await client.get("/api/v1/roles", headers=admin_headers)).json()
        emp_role_id = next(r["role_id"] for r in roles if r["role_name"] == "employee")

        invite_resp = await client.post(
            "/api/v1/onboarding/invitations",
            headers=admin_headers,
            json={
                "email": "linus@journeylabs.example",
                "role_id": emp_role_id,
                "department_id": eng_dept_id,
                "supervisor_id": admin_id,
                "shift_pattern_id": shift_pattern_id,
                "employee_type": "full_time",
                "job_title": "Staff Engineer",
            },
        )
        assert invite_resp.status_code == 201, invite_resp.text
        invite_data = invite_resp.json()
        assert invite_data["status"] == "pending"
        assert "token" not in invite_data and "token_hash" not in invite_data

        # Verify invite email delivered raw token
        assert len(mailer.sent_messages) == 2
        match = re.search(r"token=([A-Za-z0-9._-]+)", mailer.sent_messages[1].text_body)
        assert match is not None
        raw_invite_token = match.group(1)

        # Listing pending invitations shows the invite
        inv_list = await client.get(
            "/api/v1/onboarding/invitations?status=pending", headers=admin_headers
        )
        assert inv_list.status_code == 200
        assert len(inv_list.json()) == 1

        # 4. New hire accepts invitation -> user, role, primary dept, hierarchy, balances, shift
        accept_resp = await client.post(
            "/api/v1/onboarding/invitations/accept",
            json={
                "token": raw_invite_token,
                "password": "LinusPassword!2026",
                "first_name": "Linus",
                "last_name": "Torvalds",
                "phone": "+1 212 555 0142",
            },
        )
        assert accept_resp.status_code == 201, accept_resp.text
        emp_session = accept_resp.json()
        emp_id = emp_session["user"]["user_id"]
        emp_headers = {"Authorization": f"Bearer {emp_session['access_token']}"}
        assert emp_session["user"]["department_id"] == eng_dept_id
        assert emp_session["user"]["roles"] == ["employee"]
        assert accept_resp.cookies.get(REFRESH_COOKIE_NAME) is not None

        # Single-use token replay MUST fail
        replay_resp = await client.post(
            "/api/v1/onboarding/invitations/accept",
            json={
                "token": raw_invite_token,
                "password": "OtherPassword!2026",
                "first_name": "Replay",
                "last_name": "Attack",
            },
        )
        assert replay_resp.status_code == 422

        # 5. Verify leave balances (Annual=20, Sick=10) and shift were provisioned in Postgres
        async with SqlAlchemyUnitOfWork(
            app_db_manager.session_factory,
            tenant_id=tenant_id,
            user_id=emp_id,
        ) as uow:
            balances = await uow.leave_balances.list_for_user(tenant_id, emp_id)
            by_type = {b.leave_type: int(b.allocated_days) for b in balances}
            assert by_type == {LeaveType.ANNUAL: 20, LeaveType.SICK: 10}
            shifts = await uow.shift_assignments.list_for_user(tenant_id, emp_id)
            assert len(shifts) == 1
            assert shifts[0].pattern_id == shift_pattern_id

        # 6. Check onboarding checklist -> 60% (profile + primary dept + shift done)
        status_1 = (await client.get("/api/v1/onboarding/status", headers=emp_headers)).json()
        assert status_1["profile_completed"] is True
        assert status_1["has_primary_department"] is True
        assert status_1["has_active_shift"] is True
        assert status_1["has_emergency_contact"] is False
        assert status_1["has_passkey"] is False
        assert status_1["completion_percentage"] == 60

        # 7. Employee adds emergency contact -> 80%
        ec_resp = await client.post(
            "/api/v1/emergency-contacts",
            headers=emp_headers,
            json={
                "contact_name": "Tove Torvalds",
                "relationship": "Spouse",
                "phone": "+1 212 555 0199",
                "is_primary": True,
            },
        )
        assert ec_resp.status_code == 201, ec_resp.text
        status_2 = (await client.get("/api/v1/onboarding/status", headers=emp_headers)).json()
        assert status_2["has_emergency_contact"] is True
        assert status_2["completion_percentage"] == 80

        # 8. Employee enrolls a real WebAuthn passkey -> 100% complete!
        authenticator = _VirtualAuthenticator(rp_id="localhost", origin="https://localhost")
        reg_opts = (
            await client.post("/api/v1/auth/passkeys/register/options", headers=emp_headers)
        ).json()["options"]
        reg_cred = authenticator.make_registration_credential(reg_opts)
        verify_resp = await client.post(
            "/api/v1/auth/passkeys/register/verify",
            headers=emp_headers,
            json={"credential": reg_cred, "nickname": "YubiKey 5"},
        )
        assert verify_resp.status_code == 201

        status_3 = (await client.get("/api/v1/onboarding/status", headers=emp_headers)).json()
        assert status_3["has_passkey"] is True
        assert status_3["completion_percentage"] == 100

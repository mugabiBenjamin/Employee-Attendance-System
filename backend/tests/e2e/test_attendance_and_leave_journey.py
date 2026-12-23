"""E2E: Tenant Signup -> Invite -> Shift -> Clock -> MV Summary -> Correction -> OT -> Leave."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from app.infrastructure.db.session import DatabaseManager
from app.infrastructure.mail import LogMailer
from httpx import ASGITransport, AsyncClient
from tests.integration.workforce.conftest import MutableClock, build_workforce_test_app


def _extract_invite_token(mailer: LogMailer, index: int) -> str:
    match = re.search(r"token=([A-Za-z0-9._-]+)", mailer.sent_messages[index].text_body)
    assert match is not None, f"Invite token not found in email #{index}"
    return match.group(1)


@pytest.mark.asyncio
async def test_full_attendance_overtime_and_multi_level_leave_journey(
    app_db_manager: DatabaseManager,
) -> None:
    """Full SaaS workforce lifecycle executed strictly via HTTP against real Postgres."""
    clock = MutableClock(datetime(2026, 6, 15, 8, 30, 0, tzinfo=UTC))
    mailer = LogMailer(record_sent=True)
    app = build_workforce_test_app(app_db_manager, clock=clock, mailer=mailer)
    slug = f"wf-e2e-{uuid.uuid4().hex[:8]}"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Tenant Registration (provisions default roles, General dept, Annual=20 & Sick=10)
        reg = await client.post(
            "/api/v1/onboarding/tenants/register",
            json={
                "tenant_slug": slug,
                "tenant_name": "Meridian Robotics",
                "admin_email": "ceo@meridian.example",
                "admin_password": "MeridianAdmin!2026",
                "admin_first_name": "Claire",
                "admin_last_name": "Founder",
                "timezone": "UTC",
                "plan": "enterprise",
            },
        )
        assert reg.status_code == 201, reg.text
        reg_data = reg.json()
        admin_id = reg_data["session"]["user"]["user_id"]
        admin_headers = {"Authorization": f"Bearer {reg_data['session']['access_token']}"}

        # 2. Create Engineering dept & Day Shift pattern (09:00-17:30, 30m break = 8h)
        dept = (
            await client.post(
                "/api/v1/departments",
                headers=admin_headers,
                json={"department_name": "Robotics Eng", "location": "Boston"},
            )
        ).json()
        dept_id = dept["department_id"]

        pattern = (
            await client.post(
                "/api/v1/shift-patterns",
                headers=admin_headers,
                json={
                    "pattern_name": "Day Shift 9-5:30",
                    "shift_type": "morning",
                    "start_time": "09:00:00",
                    "end_time": "17:30:00",
                    "break_duration": 30,
                },
            )
        ).json()
        pattern_id = pattern["pattern_id"]

        # 3. Invite & onboard Engineering Manager + Engineer reporting to Manager
        roles = (await client.get("/api/v1/roles", headers=admin_headers)).json()
        mgr_role_id = next(r["role_id"] for r in roles if r["role_name"] == "manager")
        emp_role_id = next(r["role_id"] for r in roles if r["role_name"] == "employee")

        assert (
            await client.post(
                "/api/v1/onboarding/invitations",
                headers=admin_headers,
                json={
                    "email": "mgr@meridian.example",
                    "role_id": mgr_role_id,
                    "department_id": dept_id,
                    "supervisor_id": admin_id,
                    "shift_pattern_id": pattern_id,
                    "employee_type": "full_time",
                    "job_title": "Engineering Manager",
                },
            )
        ).status_code == 201
        mgr_token = _extract_invite_token(mailer, 1)
        mgr_accept = (
            await client.post(
                "/api/v1/onboarding/invitations/accept",
                json={
                    "token": mgr_token,
                    "password": "ManagerPass!2026",
                    "first_name": "Morgan",
                    "last_name": "Lead",
                },
            )
        ).json()
        mgr_id = mgr_accept["user"]["user_id"]
        mgr_headers = {"Authorization": f"Bearer {mgr_accept['access_token']}"}

        assert (
            await client.post(
                "/api/v1/onboarding/invitations",
                headers=admin_headers,
                json={
                    "email": "eng@meridian.example",
                    "role_id": emp_role_id,
                    "department_id": dept_id,
                    "supervisor_id": mgr_id,
                    "shift_pattern_id": pattern_id,
                    "employee_type": "full_time",
                    "job_title": "Controls Engineer",
                },
            )
        ).status_code == 201
        emp_token = _extract_invite_token(mailer, 2)
        emp_accept = (
            await client.post(
                "/api/v1/onboarding/invitations/accept",
                json={
                    "token": emp_token,
                    "password": "EngineerPass!2026",
                    "first_name": "Riley",
                    "last_name": "Controls",
                },
            )
        ).json()
        emp_id = emp_accept["user"]["user_id"]
        emp_headers = {"Authorization": f"Bearer {emp_accept['access_token']}"}

        # Verify employee's provisioned shift via /shift-assignments/my/shifts
        my_shifts = (
            await client.get("/api/v1/shift-assignments/my/shifts", headers=emp_headers)
        ).json()
        assert len(my_shifts) == 1 and my_shifts[0]["pattern_id"] == pattern_id

        # 4. Engineer clocks in at 09:00 and clocks out at 19:30 (10h total, 2h overtime)
        clock.set(datetime(2026, 6, 15, 9, 0, 0, tzinfo=UTC))
        cin = (
            await client.post(
                "/api/v1/attendance-records/clock",
                headers=emp_headers,
                json={"action": "clock_in", "location": "Lab 4"},
            )
        ).json()
        att_id = cin["attendance_id"]

        clock.set(datetime(2026, 6, 15, 19, 30, 0, tzinfo=UTC))
        cout = (
            await client.post(
                "/api/v1/attendance-records/clock",
                headers=emp_headers,
                json={"action": "clock_out", "break_duration": 30},
            )
        ).json()
        assert Decimal(cout["total_hours"]) == Decimal("10.00")
        assert Decimal(cout["overtime_hours"]) == Decimal("2.00")

        # 5. Refresh attendance_summary materialized view & query summary
        assert (
            await client.post("/api/v1/attendance-summary/refresh", headers=admin_headers)
        ).status_code == 200
        summary = (
            await client.get(f"/api/v1/attendance-summary/{emp_id}", headers=mgr_headers)
        ).json()
        assert len(summary) == 1
        assert summary[0]["department_name"] == "Robotics Eng"
        assert summary[0]["supervisor_id"] == mgr_id
        assert Decimal(summary[0]["total_hours"]) == Decimal("10.00")

        # 6. Engineer submits time correction (worked until 20:00 -> 10.50h / 2.50h OT) & Manager OK
        corr = (
            await client.post(
                "/api/v1/time-corrections",
                headers=emp_headers,
                json={
                    "attendance_id": att_id,
                    "corrected_clock_out": "2026-06-15T20:00:00Z",
                    "reason": "Calibrated actuator before leaving",
                },
            )
        ).json()
        corr_ok = await client.put(
            f"/api/v1/time-corrections/{corr['correction_id']}/approve",
            headers=mgr_headers,
            json={"approved": True},
        )
        assert corr_ok.status_code == 200 and corr_ok.json()["status"] == "approved"

        # 7. Manager submits 2.50h overtime claim @ 1.50x for direct report -> /team & approves
        ot = (
            await client.post(
                "/api/v1/overtime-records",
                headers=mgr_headers,
                json={
                    "attendance_id": att_id,
                    "overtime_hours": "2.50",
                    "overtime_rate": "1.50",
                    "description": "Actuator calibration run",
                },
            )
        ).json()
        assert Decimal(ot["overtime_amount"]) == Decimal("3.75")
        team_ot = (await client.get("/api/v1/overtime-records/team", headers=mgr_headers)).json()
        assert len(team_ot) == 1
        ot_ok = await client.put(
            f"/api/v1/overtime-records/{ot['overtime_id']}/approve",
            headers=mgr_headers,
            json={"approved": True, "comments": "Approved for payroll"},
        )
        assert ot_ok.status_code == 200 and ot_ok.json()["status"] == "approved"

        # 8. Engineer requests 4 days Annual Leave -> 2-level workflow (Manager L1 -> Admin L2)
        leave = (
            await client.post(
                "/api/v1/leave-requests",
                headers=emp_headers,
                json={
                    "leave_type": "annual",
                    "start_date": "2026-07-13",
                    "end_date": "2026-07-16",
                    "reason": "Summer hiking trip",
                },
            )
        ).json()
        leave_id = leave["leave_id"]
        assert leave["days_requested"] == 4

        assert (
            await client.post(
                "/api/v1/leave-approval-workflow/steps",
                headers=admin_headers,
                json={
                    "leave_id": leave_id,
                    "steps": [
                        {"approver_id": mgr_id, "level": 1},
                        {"approver_id": admin_id, "level": 2},
                    ],
                },
            )
        ).status_code == 201

        assert (
            await client.post(
                "/api/v1/leave-approval-workflow/approve",
                headers=mgr_headers,
                json={"leave_id": leave_id, "approved": True, "comments": "L1 approved"},
            )
        ).status_code == 200
        assert (
            await client.post(
                "/api/v1/leave-approval-workflow/approve",
                headers=admin_headers,
                json={"leave_id": leave_id, "approved": True, "comments": "L2 approved"},
            )
        ).status_code == 200

        # Verify leave approved, Annual balance deducted 20 -> 16 available, and audit logs recorded
        final_leave = (
            await client.get(f"/api/v1/leave-requests/{leave_id}", headers=emp_headers)
        ).json()
        assert final_leave["status"] == "approved"

        balances = (
            await client.get(f"/api/v1/leave-balances/{emp_id}?year=2026", headers=emp_headers)
        ).json()
        annual_bal = next(b for b in balances if b["leave_type"] == "annual")
        assert Decimal(annual_bal["allocated_days"]) == Decimal("20")
        assert Decimal(annual_bal["used_days"]) == Decimal("4")
        assert Decimal(annual_bal["available_days"]) == Decimal("16")

        logs = (
            await client.get("/api/v1/system-logs?limit=100", headers=admin_headers)
        ).json()
        actions = {entry["action"] for entry in logs}
        assert {
            "CLOCK_IN",
            "CLOCK_OUT",
            "CREATE_TIME_CORRECTION",
            "APPROVE_TIME_CORRECTION",
            "CREATE_OVERTIME_RECORD",
            "APPROVE_OVERTIME_RECORD",
            "CREATE_LEAVE_REQUEST",
            "APPROVE_LEAVE",
        }.issubset(actions)

"""Real-PostgreSQL integration tests for shifts, holidays, attendance, corrections, and overtime."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from app.infrastructure.db.session import DatabaseManager
from httpx import ASGITransport, AsyncClient
from tests.integration.workforce.conftest import (
    MutableClock,
    build_workforce_test_app,
    seed_workforce_tenant,
)


@pytest.mark.asyncio
async def test_shift_patterns_assignments_and_holidays_crud_against_postgres(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Shift patterns (day & overnight), assignments overlap & /my/shifts, and holidays CRUD."""
    clock = MutableClock(datetime(2026, 6, 15, 9, 0, 0, tzinfo=UTC))
    app = build_workforce_test_app(app_db_manager, clock=clock)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        wf = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="shifts")

        # 1. Admin creates regular day shift (09:00-17:30, 30m break -> 8.00h)
        day_resp = await client.post(
            "/api/v1/shift-patterns",
            headers=wf.admin_headers,
            json={
                "pattern_name": "Standard Day",
                "shift_type": "morning",
                "start_time": "09:00:00",
                "end_time": "17:30:00",
                "break_duration": 30,
                "is_overnight": False,
            },
        )
        assert day_resp.status_code == 201, day_resp.text
        day_pattern = day_resp.json()
        assert Decimal(day_pattern["expected_hours"]) == Decimal("8.00")

        # Overnight shift (22:00-06:00, 30m break -> 7.50h)
        night_resp = await client.post(
            "/api/v1/shift-patterns",
            headers=wf.admin_headers,
            json={
                "pattern_name": "Night Ops",
                "shift_type": "night",
                "start_time": "22:00:00",
                "end_time": "06:00:00",
                "break_duration": 30,
                "is_overnight": True,
            },
        )
        assert night_resp.status_code == 201, night_resp.text
        night_pattern = night_resp.json()
        assert Decimal(night_pattern["expected_hours"]) == Decimal("7.50")

        # Employee cannot create a shift pattern
        forbidden_pat = await client.post(
            "/api/v1/shift-patterns",
            headers=wf.employee_headers,
            json={
                "pattern_name": "Rogue",
                "shift_type": "morning",
                "start_time": "08:00:00",
                "end_time": "16:00:00",
            },
        )
        assert forbidden_pat.status_code == 403

        # Extra unknown field rejected by strict schema
        extra_resp = await client.post(
            "/api/v1/shift-patterns",
            headers=wf.admin_headers,
            json={
                "pattern_name": "Extra",
                "shift_type": "morning",
                "start_time": "08:00:00",
                "end_time": "16:00:00",
                "tenant_id": str(wf.tenant_id),
            },
        )
        assert extra_resp.status_code == 422

        # 2. Assign Standard Day to employee
        assign_resp = await client.post(
            "/api/v1/shift-assignments",
            headers=wf.admin_headers,
            json={
                "user_id": wf.employee_id,
                "pattern_id": day_pattern["pattern_id"],
                "effective_from": "2026-06-01",
                "effective_to": "2026-06-30",
            },
        )
        assert assign_resp.status_code == 201, assign_resp.text
        assignment = assign_resp.json()

        # Overlapping assignment rejected (409)
        overlap_resp = await client.post(
            "/api/v1/shift-assignments",
            headers=wf.admin_headers,
            json={
                "user_id": wf.employee_id,
                "pattern_id": night_pattern["pattern_id"],
                "effective_from": "2026-06-20",
                "effective_to": "2026-07-10",
            },
        )
        assert overlap_resp.status_code == 409, overlap_resp.text

        # Static route /my/shifts MUST NOT be shadowed by /{assignment_id}
        my_shifts_resp = await client.get(
            "/api/v1/shift-assignments/my/shifts", headers=wf.employee_headers
        )
        assert my_shifts_resp.status_code == 200, my_shifts_resp.text
        my_shifts = my_shifts_resp.json()
        assert len(my_shifts) == 1
        assert my_shifts[0]["assignment_id"] == assignment["assignment_id"]

        # Deleting a pattern referenced by an active assignment is blocked (422)
        del_pat_blocked = await client.delete(
            f"/api/v1/shift-patterns/{day_pattern['pattern_id']}",
            headers=wf.admin_headers,
        )
        assert del_pat_blocked.status_code == 422

        # Deleting unused night pattern succeeds (204)
        del_night = await client.delete(
            f"/api/v1/shift-patterns/{night_pattern['pattern_id']}",
            headers=wf.admin_headers,
        )
        assert del_night.status_code == 204

        # 3. Holidays CRUD (global + department-scoped + duplicate date rejected)
        dept_resp = await client.post(
            "/api/v1/departments",
            headers=wf.admin_headers,
            json={"department_name": "Operations", "location": "Austin"},
        )
        assert dept_resp.status_code == 201
        dept_id = dept_resp.json()["department_id"]

        hol_resp = await client.post(
            "/api/v1/holidays",
            headers=wf.admin_headers,
            json={
                "holiday_name": "Founder Day",
                "holiday_date": "2026-06-19",
                "is_recurring": True,
                "applies_to_all": True,
            },
        )
        assert hol_resp.status_code == 201, hol_resp.text
        holiday_id = hol_resp.json()["holiday_id"]
        assert hol_resp.json()["year"] == 2026

        # Duplicate holiday on same date & scope -> 409
        dup_hol = await client.post(
            "/api/v1/holidays",
            headers=wf.admin_headers,
            json={
                "holiday_name": "Founder Day Dup",
                "holiday_date": "2026-06-19",
                "applies_to_all": True,
            },
        )
        assert dup_hol.status_code == 409

        # Department-scoped holiday on another date
        dept_hol = await client.post(
            "/api/v1/holidays",
            headers=wf.admin_headers,
            json={
                "holiday_name": "Ops Offsite",
                "holiday_date": "2026-06-22",
                "applies_to_all": False,
                "department_id": dept_id,
            },
        )
        assert dept_hol.status_code == 201, dept_hol.text

        list_hols = await client.get(
            "/api/v1/holidays?year=2026", headers=wf.employee_headers
        )
        assert list_hols.status_code == 200
        assert len(list_hols.json()) == 2

        patch_hol = await client.patch(
            f"/api/v1/holidays/{holiday_id}",
            headers=wf.admin_headers,
            json={"holiday_name": "Founders Day Updated"},
        )
        assert patch_hol.status_code == 200
        assert patch_hol.json()["holiday_name"] == "Founders Day Updated"


@pytest.mark.asyncio
async def test_attendance_clock_materialized_view_corrections_and_overtime(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """End-to-end Postgres test for clock-in/out, MV CONCURRENTLY refresh, corrections, overtime."""
    clock = MutableClock(datetime(2026, 6, 15, 9, 0, 0, tzinfo=UTC))
    app = build_workforce_test_app(app_db_manager, clock=clock)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        wf = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="att")

        # Create & assign 09:00-17:30 (30m break = 8h expected) shift to employee
        pat = (
            await client.post(
                "/api/v1/shift-patterns",
                headers=wf.admin_headers,
                json={
                    "pattern_name": "Core 9-5:30",
                    "shift_type": "morning",
                    "start_time": "09:00:00",
                    "end_time": "17:30:00",
                    "break_duration": 30,
                },
            )
        ).json()
        assert (
            await client.post(
                "/api/v1/shift-assignments",
                headers=wf.admin_headers,
                json={
                    "user_id": wf.employee_id,
                    "pattern_id": pat["pattern_id"],
                    "effective_from": "2026-06-01",
                },
            )
        ).status_code == 201

        # 1. Employee clocks in at 09:00
        cin = await client.post(
            "/api/v1/attendance-records/clock",
            headers=wf.employee_headers,
            json={"action": "clock_in", "location": "HQ Gate A"},
        )
        assert cin.status_code == 200, cin.text
        att_id = cin.json()["attendance_id"]
        assert cin.json()["clock_out_time"] is None

        # Immediate clock-out after 5 minutes rejected by min shift duration
        clock.set(datetime(2026, 6, 15, 9, 5, 0, tzinfo=UTC))
        too_short = await client.post(
            "/api/v1/attendance-records/clock",
            headers=wf.employee_headers,
            json={"action": "clock_out"},
        )
        assert too_short.status_code == 422, too_short.text

        # Clock out at 19:30 -> 10.5h gross - 0.5h break = 10.00h total -> 2.00h overtime
        clock.set(datetime(2026, 6, 15, 19, 30, 0, tzinfo=UTC))
        cout = await client.post(
            "/api/v1/attendance-records/clock",
            headers=wf.employee_headers,
            json={"action": "clock_out", "break_duration": 30},
        )
        assert cout.status_code == 200, cout.text
        assert Decimal(cout.json()["total_hours"]) == Decimal("10.00")
        assert Decimal(cout.json()["overtime_hours"]) == Decimal("2.00")

        # 2. Refresh materialized view via eas_app (SECURITY DEFINER CONCURRENTLY) & query summary
        refresh_resp = await client.post(
            "/api/v1/attendance-summary/refresh", headers=wf.admin_headers
        )
        assert refresh_resp.status_code == 200, refresh_resp.text
        assert refresh_resp.json() == {"status": "refreshed"}

        emp_summary = await client.get(
            f"/api/v1/attendance-summary/{wf.employee_id}", headers=wf.employee_headers
        )
        assert emp_summary.status_code == 200, emp_summary.text
        rows = emp_summary.json()
        assert len(rows) == 1
        assert Decimal(rows[0]["total_hours"]) == Decimal("10.00")
        assert Decimal(rows[0]["overtime_hours"]) == Decimal("2.00")
        assert rows[0]["supervisor_id"] == wf.manager_id

        # Peer employee cannot read employee's summary (403)
        peer_summary = await client.get(
            f"/api/v1/attendance-summary/{wf.employee_id}",
            headers=wf.other_employee_headers,
        )
        assert peer_summary.status_code == 403

        # 3. Time Correction: employee submits correction adjusting clock_out to 20:00 (10.50h)
        corr_resp = await client.post(
            "/api/v1/time-corrections",
            headers=wf.employee_headers,
            json={
                "attendance_id": att_id,
                "corrected_clock_out": "2026-06-15T20:00:00Z",
                "reason": "Forgot to clock out after deployment handoff",
                "submit": True,
            },
        )
        assert corr_resp.status_code == 201, corr_resp.text
        corr_id = corr_resp.json()["correction_id"]
        assert corr_resp.json()["status"] == "under_review"

        # Self-approval MUST be rejected (403)
        self_corr_approve = await client.put(
            f"/api/v1/time-corrections/{corr_id}/approve",
            headers=wf.employee_headers,
            json={"approved": True},
        )
        assert self_corr_approve.status_code == 403

        # Manager approves correction -> attendance_records recalculated to 10.50h / 2.50h OT
        mgr_corr_approve = await client.put(
            f"/api/v1/time-corrections/{corr_id}/approve",
            headers=wf.manager_headers,
            json={"approved": True},
        )
        assert mgr_corr_approve.status_code == 200, mgr_corr_approve.text
        assert mgr_corr_approve.json()["status"] == "approved"

        hist_resp = await client.get(
            "/api/v1/attendance-records/history", headers=wf.employee_headers
        )
        assert hist_resp.status_code == 200
        assert Decimal(hist_resp.json()[0]["total_hours"]) == Decimal("10.50")
        assert Decimal(hist_resp.json()[0]["overtime_hours"]) == Decimal("2.50")

        # 4. Overtime claim (manager creates for direct report; employee self-create is 403)
        emp_ot_forbidden = await client.post(
            "/api/v1/overtime-records",
            headers=wf.employee_headers,
            json={
                "attendance_id": att_id,
                "overtime_hours": "1.00",
                "overtime_rate": "1.50",
            },
        )
        assert emp_ot_forbidden.status_code == 403

        # Overtime exceeding 2.50h attendance cap -> rejected (422)
        over_cap = await client.post(
            "/api/v1/overtime-records",
            headers=wf.manager_headers,
            json={
                "attendance_id": att_id,
                "overtime_hours": "4.00",
                "overtime_rate": "1.50",
                "description": "Release support",
            },
        )
        assert over_cap.status_code == 422

        # Valid 2.00h claim @ 1.50 -> amount = 3.00
        ot_resp = await client.post(
            "/api/v1/overtime-records",
            headers=wf.manager_headers,
            json={
                "attendance_id": att_id,
                "overtime_hours": "2.00",
                "overtime_rate": "1.50",
                "description": "Release support",
            },
        )
        assert ot_resp.status_code == 201, ot_resp.text
        ot_id = ot_resp.json()["overtime_id"]
        assert Decimal(ot_resp.json()["overtime_amount"]) == Decimal("3.00")

        # Static route /overtime-records/team MUST NOT be shadowed by /{overtime_id}
        team_ot = await client.get(
            "/api/v1/overtime-records/team", headers=wf.manager_headers
        )
        assert team_ot.status_code == 200, team_ot.text
        assert len(team_ot.json()) == 1
        assert team_ot.json()[0]["overtime_id"] == ot_id

        # Self-approval blocked (403)
        assert (
            await client.put(
                f"/api/v1/overtime-records/{ot_id}/approve",
                headers=wf.employee_headers,
                json={"approved": True},
            )
        ).status_code == 403

        # Manager approves overtime -> deleting approved overtime blocked (422)
        ot_approve = await client.put(
            f"/api/v1/overtime-records/{ot_id}/approve",
            headers=wf.manager_headers,
            json={"approved": True, "comments": "Verified release logs"},
        )
        assert ot_approve.status_code == 200, ot_approve.text
        assert ot_approve.json()["status"] == "approved"

        del_approved_ot = await client.delete(
            f"/api/v1/overtime-records/{ot_id}", headers=wf.admin_headers
        )
        assert del_approved_ot.status_code == 422

        # Holiday overtime rejection: create a holiday on 2026-06-16, clock in/out, claim -> 422
        assert (
            await client.post(
                "/api/v1/holidays",
                headers=wf.admin_headers,
                json={
                    "holiday_name": "Mid-June Holiday",
                    "holiday_date": "2026-06-16",
                    "applies_to_all": True,
                },
            )
        ).status_code == 201
        clock.set(datetime(2026, 6, 16, 9, 0, 0, tzinfo=UTC))
        hol_cin = await client.post(
            "/api/v1/attendance-records/clock",
            headers=wf.employee_headers,
            json={"action": "clock_in"},
        )
        assert hol_cin.status_code == 200
        hol_att_id = hol_cin.json()["attendance_id"]
        clock.set(datetime(2026, 6, 16, 19, 30, 0, tzinfo=UTC))
        assert (
            await client.post(
                "/api/v1/attendance-records/clock",
                headers=wf.employee_headers,
                json={"action": "clock_out", "break_duration": 30},
            )
        ).status_code == 200
        hol_ot = await client.post(
            "/api/v1/overtime-records",
            headers=wf.manager_headers,
            json={
                "attendance_id": hol_att_id,
                "overtime_hours": "1.00",
                "overtime_rate": "2.00",
            },
        )
        assert hol_ot.status_code == 422, hol_ot.text

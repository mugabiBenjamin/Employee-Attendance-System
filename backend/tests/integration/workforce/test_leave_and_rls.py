"""Real-PostgreSQL integration tests for leave policies, optimistic locks, workflows, and RLS."""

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
async def test_leave_policies_balances_optimistic_lock_and_multi_level_workflow(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Verify leave policy auto-sync, optimistic lock 409s, /team route, and sequential workflow."""
    clock = MutableClock(datetime(2026, 6, 15, 9, 0, 0, tzinfo=UTC))
    app = build_workforce_test_app(app_db_manager, clock=clock)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        wf = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="leave")

        # 1. Admin creates Annual Leave policy (20 days, max 5 consecutive, 2 approval levels)
        pol_resp = await client.post(
            "/api/v1/leave-policies",
            headers=wf.admin_headers,
            json={
                "employee_type": "full_time",
                "leave_type": "annual",
                "annual_allocation": 20,
                "carry_forward_limit": 5,
                "max_consecutive_days": 5,
                "requires_approval": True,
                "approval_levels": 2,
                "effective_from": "2026-01-01",
            },
        )
        assert pol_resp.status_code == 201, pol_resp.text
        policy = pol_resp.json()
        policy_id = policy["policy_id"]
        assert policy["version"] == 1

        # Verify employee's balance was auto-provisioned for 2026
        bal_resp = await client.get(
            f"/api/v1/leave-balances/{wf.employee_id}?year=2026",
            headers=wf.employee_headers,
        )
        assert bal_resp.status_code == 200, bal_resp.text
        balances = bal_resp.json()
        assert len(balances) == 1
        assert Decimal(balances[0]["allocated_days"]) == Decimal("20")
        assert Decimal(balances[0]["available_days"]) == Decimal("20")
        assert balances[0]["version"] == 1

        # Policy update with optimistic lock: valid version 1 -> 2, stale version 1 -> 409
        upd_pol = await client.patch(
            f"/api/v1/leave-policies/{policy_id}",
            headers=wf.admin_headers,
            json={"version": 1, "annual_allocation": 22},
        )
        assert upd_pol.status_code == 200, upd_pol.text
        assert upd_pol.json()["version"] == 2

        stale_pol = await client.patch(
            f"/api/v1/leave-policies/{policy_id}",
            headers=wf.admin_headers,
            json={"version": 1, "annual_allocation": 25},
        )
        assert stale_pol.status_code == 409, stale_pol.text

        # Balance update optimistic lock: valid version -> increments, stale -> 409
        refreshed_bal = (
            await client.get(
                f"/api/v1/leave-balances/{wf.employee_id}?year=2026",
                headers=wf.admin_headers,
            )
        ).json()[0]
        cur_ver = refreshed_bal["version"]
        assert Decimal(refreshed_bal["allocated_days"]) == Decimal("22")

        upd_bal = await client.put(
            f"/api/v1/leave-balances/{wf.employee_id}/annual",
            headers=wf.admin_headers,
            json={"version": cur_ver, "year": 2026, "carried_forward": "2.00"},
        )
        assert upd_bal.status_code == 200, upd_bal.text
        assert upd_bal.json()["version"] == cur_ver + 1
        assert Decimal(upd_bal.json()["available_days"]) == Decimal("24.00")

        stale_bal = await client.put(
            f"/api/v1/leave-balances/{wf.employee_id}/annual",
            headers=wf.admin_headers,
            json={"version": cur_ver, "year": 2026, "carried_forward": "3.00"},
        )
        assert stale_bal.status_code == 409

        # 2. Holiday check & max_consecutive_days check on leave requests
        assert (
            await client.post(
                "/api/v1/holidays",
                headers=wf.admin_headers,
                json={
                    "holiday_name": "Summer Solstice",
                    "holiday_date": "2026-06-21",
                    "applies_to_all": True,
                },
            )
        ).status_code == 201

        # Exceeds max_consecutive_days (7 > 5) -> 422
        too_long = await client.post(
            "/api/v1/leave-requests",
            headers=wf.employee_headers,
            json={
                "leave_type": "annual",
                "start_date": "2026-07-01",
                "end_date": "2026-07-07",
                "reason": "Long trip",
            },
        )
        assert too_long.status_code == 422

        # Overlaps holiday 2026-06-21 -> 422
        on_holiday = await client.post(
            "/api/v1/leave-requests",
            headers=wf.employee_headers,
            json={
                "leave_type": "annual",
                "start_date": "2026-06-20",
                "end_date": "2026-06-22",
                "reason": "Solstice break",
            },
        )
        assert on_holiday.status_code == 422

        # 3. Valid 3-day leave request (2026-07-06..2026-07-08)
        req_resp = await client.post(
            "/api/v1/leave-requests",
            headers=wf.employee_headers,
            json={
                "leave_type": "annual",
                "start_date": "2026-07-06",
                "end_date": "2026-07-08",
                "reason": "Family vacation",
            },
        )
        assert req_resp.status_code == 201, req_resp.text
        leave_id = req_resp.json()["leave_id"]
        assert req_resp.json()["days_requested"] == 3
        assert req_resp.json()["status"] == "under_review"

        # Pending days reflected live in balance
        bal_pending = (
            await client.get(
                f"/api/v1/leave-balances/{wf.employee_id}?year=2026",
                headers=wf.employee_headers,
            )
        ).json()[0]
        assert Decimal(bal_pending["pending_days"]) == Decimal("3")
        assert Decimal(bal_pending["available_days"]) == Decimal("24.00")

        # Overlapping leave request rejected (409)
        overlap_req = await client.post(
            "/api/v1/leave-requests",
            headers=wf.employee_headers,
            json={
                "leave_type": "annual",
                "start_date": "2026-07-07",
                "end_date": "2026-07-09",
                "reason": "Overlap",
            },
        )
        assert overlap_req.status_code == 409

        # Static route /leave-requests/team MUST NOT be shadowed by /{leave_id}
        team_leaves = await client.get(
            "/api/v1/leave-requests/team", headers=wf.manager_headers
        )
        assert team_leaves.status_code == 200, team_leaves.text
        assert len(team_leaves.json()) == 1
        assert team_leaves.json()[0]["leave_id"] == leave_id

        # 4. Define 2-level sequential approval workflow (L1: manager, L2: admin)
        steps_resp = await client.post(
            "/api/v1/leave-approval-workflow/steps",
            headers=wf.admin_headers,
            json={
                "leave_id": leave_id,
                "steps": [
                    {"approver_id": wf.manager_id, "level": 1},
                    {"approver_id": wf.admin_id, "level": 2},
                ],
            },
        )
        assert steps_resp.status_code == 201, steps_resp.text
        assert len(steps_resp.json()) == 2

        # Out-of-order Level 2 approval by admin BEFORE Level 1 -> rejected (422)
        out_of_order = await client.post(
            "/api/v1/leave-approval-workflow/approve",
            headers=wf.admin_headers,
            json={"leave_id": leave_id, "approved": True, "comments": "Early"},
        )
        assert out_of_order.status_code == 422, out_of_order.text

        # Level 1 approval by manager -> step 1 approved, leave request still pending
        l1_resp = await client.post(
            "/api/v1/leave-approval-workflow/approve",
            headers=wf.manager_headers,
            json={"leave_id": leave_id, "approved": True, "comments": "Manager OK"},
        )
        assert l1_resp.status_code == 200, l1_resp.text
        assert l1_resp.json()["level"] == 1
        assert l1_resp.json()["status"] == "approved"

        mid_req = (
            await client.get(f"/api/v1/leave-requests/{leave_id}", headers=wf.employee_headers)
        ).json()
        assert mid_req["status"] == "under_review"

        # Level 2 approval by admin -> final approval -> leave request approved & balance deducted
        l2_resp = await client.post(
            "/api/v1/leave-approval-workflow/approve",
            headers=wf.admin_headers,
            json={"leave_id": leave_id, "approved": True, "comments": "Admin final OK"},
        )
        assert l2_resp.status_code == 200, l2_resp.text
        assert l2_resp.json()["level"] == 2
        assert l2_resp.json()["status"] == "approved"

        final_req = (
            await client.get(f"/api/v1/leave-requests/{leave_id}", headers=wf.employee_headers)
        ).json()
        assert final_req["status"] == "approved"
        assert final_req["approved_by"] == wf.admin_id

        final_bal = (
            await client.get(
                f"/api/v1/leave-balances/{wf.employee_id}?year=2026",
                headers=wf.employee_headers,
            )
        ).json()[0]
        assert Decimal(final_bal["used_days"]) == Decimal("3.00")
        assert Decimal(final_bal["pending_days"]) == Decimal("0")
        assert Decimal(final_bal["available_days"]) == Decimal("21.00")


@pytest.mark.asyncio
async def test_workforce_cross_tenant_rls_isolation_under_eas_app(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Tenant B must have zero visibility into Tenant A's workforce records under RLS."""
    clock = MutableClock(datetime(2026, 6, 15, 9, 0, 0, tzinfo=UTC))
    app = build_workforce_test_app(app_db_manager, clock=clock)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        ta = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="rlsa")
        tb = await seed_workforce_tenant(owner_db_manager, client, slug_prefix="rlsb")

        # Tenant A creates pattern, assignment, holiday, attendance, correction, OT, policy, leave
        pat_a = (
            await client.post(
                "/api/v1/shift-patterns",
                headers=ta.admin_headers,
                json={
                    "pattern_name": "Tenant A Shift",
                    "shift_type": "morning",
                    "start_time": "09:00:00",
                    "end_time": "17:00:00",
                    "break_duration": 0,
                },
            )
        ).json()
        assign_a = (
            await client.post(
                "/api/v1/shift-assignments",
                headers=ta.admin_headers,
                json={
                    "user_id": ta.employee_id,
                    "pattern_id": pat_a["pattern_id"],
                    "effective_from": "2026-06-01",
                },
            )
        ).json()
        hol_a = (
            await client.post(
                "/api/v1/holidays",
                headers=ta.admin_headers,
                json={
                    "holiday_name": "Tenant A Holiday",
                    "holiday_date": "2026-08-01",
                    "applies_to_all": True,
                },
            )
        ).json()

        cin_a = (
            await client.post(
                "/api/v1/attendance-records/clock",
                headers=ta.employee_headers,
                json={"action": "clock_in"},
            )
        ).json()
        clock.set(datetime(2026, 6, 15, 19, 0, 0, tzinfo=UTC))
        await client.post(
            "/api/v1/attendance-records/clock",
            headers=ta.employee_headers,
            json={"action": "clock_out"},
        )
        await client.post("/api/v1/attendance-summary/refresh", headers=ta.admin_headers)

        corr_a = (
            await client.post(
                "/api/v1/time-corrections",
                headers=ta.employee_headers,
                json={
                    "attendance_id": cin_a["attendance_id"],
                    "corrected_clock_out": "2026-06-15T19:15:00Z",
                    "reason": "Tenant A adjustment",
                },
            )
        ).json()
        ot_a = (
            await client.post(
                "/api/v1/overtime-records",
                headers=ta.manager_headers,
                json={
                    "attendance_id": cin_a["attendance_id"],
                    "overtime_hours": "1.50",
                    "overtime_rate": "1.50",
                },
            )
        ).json()
        pol_a = (
            await client.post(
                "/api/v1/leave-policies",
                headers=ta.admin_headers,
                json={
                    "employee_type": "full_time",
                    "leave_type": "annual",
                    "annual_allocation": 15,
                    "effective_from": "2026-01-01",
                },
            )
        ).json()
        leave_a = (
            await client.post(
                "/api/v1/leave-requests",
                headers=ta.employee_headers,
                json={
                    "leave_type": "annual",
                    "start_date": "2026-07-10",
                    "end_date": "2026-07-11",
                    "reason": "Tenant A leave",
                },
            )
        ).json()
        wf_steps_a = (
            await client.post(
                "/api/v1/leave-approval-workflow/steps",
                headers=ta.admin_headers,
                json={
                    "leave_id": leave_a["leave_id"],
                    "steps": [{"approver_id": ta.manager_id, "level": 1}],
                },
            )
        ).json()

        # Tenant B admin queries all list endpoints -> must see ZERO Tenant A records
        assert (await client.get("/api/v1/shift-patterns", headers=tb.admin_headers)).json() == []
        assert (
            await client.get("/api/v1/shift-assignments", headers=tb.admin_headers)
        ).json() == []
        assert (await client.get("/api/v1/holidays", headers=tb.admin_headers)).json() == []
        assert (
            await client.get("/api/v1/attendance-records/history", headers=tb.admin_headers)
        ).json() == []
        assert (
            await client.get("/api/v1/attendance-summary", headers=tb.admin_headers)
        ).json() == []
        assert (
            await client.get("/api/v1/time-corrections", headers=tb.admin_headers)
        ).json() == []
        assert (
            await client.get("/api/v1/overtime-records", headers=tb.admin_headers)
        ).json() == []
        assert (await client.get("/api/v1/leave-policies", headers=tb.admin_headers)).json() == []
        assert (await client.get("/api/v1/leave-requests", headers=tb.admin_headers)).json() == []

        # Direct ID lookups by Tenant B admin MUST return 404 (RLS hides Tenant A rows)
        for url in [
            f"/api/v1/shift-patterns/{pat_a['pattern_id']}",
            f"/api/v1/shift-assignments/{assign_a['assignment_id']}",
            f"/api/v1/holidays/{hol_a['holiday_id']}",
            f"/api/v1/time-corrections/{corr_a['correction_id']}",
            f"/api/v1/overtime-records/{ot_a['overtime_id']}",
            f"/api/v1/leave-policies/{pol_a['policy_id']}",
            f"/api/v1/leave-requests/{leave_a['leave_id']}",
            f"/api/v1/leave-approval-workflow/{wf_steps_a[0]['workflow_id']}",
            f"/api/v1/leave-approval-workflow/request/{leave_a['leave_id']}",
        ]:
            resp = await client.get(url, headers=tb.admin_headers)
            assert resp.status_code == 404, f"Expected 404 for {url}, got {resp.status_code}"

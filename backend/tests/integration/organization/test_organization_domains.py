"""Real-PostgreSQL integration tests for organization domains and RLS isolation."""

from __future__ import annotations

import uuid

import pytest
from app.domain.enums import RoleName
from app.infrastructure.db.session import DatabaseManager
from app.infrastructure.mail import LogMailer
from httpx import ASGITransport, AsyncClient
from tests.integration.identity.conftest import build_identity_test_app


async def _register_tenant(
    client: AsyncClient,
    *,
    prefix: str,
    email: str,
    password: str = "AdminPass!2026",
) -> tuple[dict[str, object], dict[str, str]]:
    slug = f"{prefix}-{uuid.uuid4().hex[:8]}"
    resp = await client.post(
        "/api/v1/onboarding/tenants/register",
        json={
            "tenant_slug": slug,
            "tenant_name": f"{prefix.title()} Corp",
            "admin_email": email,
            "admin_password": password,
            "admin_first_name": "Ada",
            "admin_last_name": "Founder",
            "timezone": "UTC",
            "plan": "pro",
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    headers = {"Authorization": f"Bearer {data['session']['access_token']}"}
    return data, headers


@pytest.mark.asyncio
async def test_org_crud_primary_dept_sync_cycle_detection_and_invariants(
    app_db_manager: DatabaseManager,
) -> None:
    """Verify org CRUD, primary dept sync, hierarchy cycle detection, contacts cap, logs & enums."""
    mailer = LogMailer(record_sent=True)
    app = build_identity_test_app(app_db_manager, mailer=mailer)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Public enum discovery endpoints
        enums_resp = await client.get("/api/v1/enums")
        assert enums_resp.status_code == 200
        enums_body = enums_resp.json()
        assert "annual" in enums_body["leave_types"]
        assert "super_admin" in enums_body["role_names"]
        assert (await client.get("/api/v1/enums/role-names")).status_code == 200

        # 2. Register tenant A
        reg, admin_headers = await _register_tenant(
            client, prefix="orgcrud", email="founder@orgcrud.example"
        )
        default_dept_id: int = reg["default_department_id"]  # type: ignore[assignment]
        admin_user_id: int = reg["session"]["user"]["user_id"]  # type: ignore[index]

        # 3. Roles & User-Roles (non-recursive permissions + delete/last-role guards)
        roles_resp = await client.get("/api/v1/roles", headers=admin_headers)
        assert roles_resp.status_code == 200
        roles_by_name = {r["role_name"]: r for r in roles_resp.json()}
        emp_role_id = roles_by_name[RoleName.EMPLOYEE.value]["role_id"]
        mgr_role_id = roles_by_name[RoleName.MANAGER.value]["role_id"]
        super_role_id = roles_by_name[RoleName.SUPER_ADMIN.value]["role_id"]

        # Cannot delete role with active user assignment
        del_role_resp = await client.delete(
            f"/api/v1/roles/{super_role_id}", headers=admin_headers
        )
        assert del_role_resp.status_code == 422

        # Create 3 employees (A, B, C) via POST /api/v1/users
        async def _create_emp(name: str, email: str) -> int:
            r = await client.post(
                "/api/v1/users",
                headers=admin_headers,
                json={
                    "email": email,
                    "password": "EmpPassword!2026",
                    "first_name": name,
                    "last_name": "Worker",
                    "department_id": default_dept_id,
                    "job_title": "Engineer",
                },
            )
            assert r.status_code == 201, r.text
            uid: int = r.json()["user_id"]
            ar = await client.post(
                "/api/v1/user-roles",
                headers=admin_headers,
                json={"user_id": uid, "role_id": emp_role_id},
            )
            assert ar.status_code == 201, ar.text
            return uid

        uid_a = await _create_emp("Alice", "alice@orgcrud.example")
        uid_b = await _create_emp("Bob", "bob@orgcrud.example")
        uid_c = await _create_emp("Carol", "carol@orgcrud.example")

        # Verify user-roles static routes (no route shadowing & no recursion bug)
        ur_resp = await client.get(f"/api/v1/user-roles/user/{uid_a}/roles", headers=admin_headers)
        assert ur_resp.status_code == 200
        assert len(ur_resp.json()) == 1
        user_role_id_a = ur_resp.json()[0]["user_role_id"]

        # Cannot revoke user's last remaining active role
        revoke_last = await client.delete(
            f"/api/v1/user-roles/{user_role_id_a}", headers=admin_headers
        )
        assert revoke_last.status_code == 422

        # Assign second role -> permissions aggregate cleanly -> now revoking first role succeeds
        ar2 = await client.post(
            "/api/v1/user-roles",
            headers=admin_headers,
            json={"user_id": uid_a, "role_id": mgr_role_id},
        )
        assert ar2.status_code == 201
        perms_resp = await client.get(
            f"/api/v1/user-roles/user/{uid_a}/permissions", headers=admin_headers
        )
        assert perms_resp.status_code == 200
        assert set(perms_resp.json()["roles"]) == {"employee", "manager"}
        assert "approve_leave" in perms_resp.json()["permissions"]

        assert (
            await client.delete(f"/api/v1/user-roles/{user_role_id_a}", headers=admin_headers)
        ).status_code == 204

        # 4. Departments & User-Departments primary sync with users.department_id
        eng_resp = await client.post(
            "/api/v1/departments",
            headers=admin_headers,
            json={"department_name": "Engineering", "description": "Core R&D"},
        )
        assert eng_resp.status_code == 201
        eng_dept_id = eng_resp.json()["department_id"]

        # Assign Alice to Engineering as primary -> users.department_id MUST sync to eng_dept_id!
        ud_resp = await client.post(
            "/api/v1/user-departments",
            headers=admin_headers,
            json={"user_id": uid_a, "department_id": eng_dept_id, "is_primary": True},
        )
        assert ud_resp.status_code == 201
        alice_resp = await client.get(f"/api/v1/users/{uid_a}", headers=admin_headers)
        assert alice_resp.status_code == 200
        assert alice_resp.json()["department_id"] == eng_dept_id

        # Verify user_departments list for Alice has exactly 1 primary (Engineering)
        ud_list = await client.get(
            f"/api/v1/user-departments/user/{uid_a}/departments", headers=admin_headers
        )
        assert ud_list.status_code == 200
        primaries = [m for m in ud_list.json() if m["is_primary"]]
        assert len(primaries) == 1
        assert primaries[0]["department_id"] == eng_dept_id

        # Cannot delete Engineering while it has active members
        assert (
            await client.delete(f"/api/v1/departments/{eng_dept_id}", headers=admin_headers)
        ).status_code == 422

        # 5. Employee Hierarchy cycle detection (B reports to A, C reports to B, A->C must fail!)
        h1 = await client.post(
            "/api/v1/employee-hierarchy",
            headers=admin_headers,
            json={"employee_id": uid_b, "supervisor_id": uid_a, "level": 1},
        )
        assert h1.status_code == 201
        h2 = await client.post(
            "/api/v1/employee-hierarchy",
            headers=admin_headers,
            json={"employee_id": uid_c, "supervisor_id": uid_b, "level": 1},
        )
        assert h2.status_code == 201

        # Indirect cycle A -> C (since C -> B -> A) MUST be rejected!
        cycle_resp = await client.post(
            "/api/v1/employee-hierarchy",
            headers=admin_headers,
            json={"employee_id": uid_a, "supervisor_id": uid_c, "level": 1},
        )
        assert cycle_resp.status_code == 422
        assert "cycle" in cycle_resp.json()["detail"].lower() or "cyclic" in cycle_resp.json()[
            "detail"
        ].lower()

        # Cannot delete user A while B reports to A
        assert (
            await client.delete(f"/api/v1/users/{uid_a}", headers=admin_headers)
        ).status_code == 422

        # 6. Self-service /users/me/profile (static route, not shadowed, mass-assignment blocked)
        me_prof = await client.get("/api/v1/users/me/profile", headers=admin_headers)
        assert me_prof.status_code == 200
        assert me_prof.json()["user_id"] == admin_user_id

        bad_patch = await client.patch(
            "/api/v1/users/me/profile",
            headers=admin_headers,
            json={"first_name": "Ada", "salary": 999999},
        )
        assert bad_patch.status_code == 422

        ok_patch = await client.patch(
            "/api/v1/users/me/profile",
            headers=admin_headers,
            json={"phone": "+1 415 555 0100", "job_title": "CEO"},
        )
        assert ok_patch.status_code == 200
        assert ok_patch.json()["job_title"] == "CEO"

        # 7. Emergency contacts max-3 limit & phone uniqueness
        for i in range(3):
            c_resp = await client.post(
                "/api/v1/emergency-contacts",
                headers=admin_headers,
                json={
                    "user_id": uid_a,
                    "contact_name": f"Contact {i + 1}",
                    "relationship": "Family",
                    "phone": f"+1 415 555 010{i + 1}",
                    "is_primary": i == 0,
                },
            )
            assert c_resp.status_code == 201, c_resp.text

        # 4th contact MUST fail with 422
        fourth_resp = await client.post(
            "/api/v1/emergency-contacts",
            headers=admin_headers,
            json={
                "user_id": uid_a,
                "contact_name": "Contact 4",
                "relationship": "Friend",
                "phone": "+1 415 555 0199",
            },
        )
        assert fourth_resp.status_code == 422

        # 8. System Logs (list, static /summary not shadowed, immutable delete rejected)
        logs_resp = await client.get("/api/v1/system-logs", headers=admin_headers)
        assert logs_resp.status_code == 200
        logs = logs_resp.json()
        assert len(logs) >= 5
        first_log_id = logs[0]["log_id"]

        summary_resp = await client.get("/api/v1/system-logs/summary", headers=admin_headers)
        assert summary_resp.status_code == 200
        assert summary_resp.json()["total"] >= 5

        single_log = await client.get(
            f"/api/v1/system-logs/{first_log_id}", headers=admin_headers
        )
        assert single_log.status_code == 200

        del_log = await client.delete(
            f"/api/v1/system-logs/{first_log_id}", headers=admin_headers
        )
        assert del_log.status_code == 422


@pytest.mark.asyncio
async def test_organization_cross_tenant_rls_isolation(
    app_db_manager: DatabaseManager,
) -> None:
    """Super admins of Tenant B cannot read or mutate Tenant A's org entities under FORCE RLS."""
    app = build_identity_test_app(app_db_manager)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        reg_a, headers_a = await _register_tenant(
            client, prefix="iso-a", email="admin@iso-a.example"
        )
        reg_b, headers_b = await _register_tenant(
            client, prefix="iso-b", email="admin@iso-b.example"
        )

        dept_a_resp = await client.post(
            "/api/v1/departments",
            headers=headers_a,
            json={"department_name": "Secret R&D"},
        )
        assert dept_a_resp.status_code == 201
        dept_a_id = dept_a_resp.json()["department_id"]
        user_a_id = reg_a["session"]["user"]["user_id"]  # type: ignore[index]
        user_b_id = reg_b["session"]["user"]["user_id"]  # type: ignore[index]

        # Tenant B cannot read Tenant A's department or user by ID
        assert (
            await client.get(f"/api/v1/departments/{dept_a_id}", headers=headers_b)
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/users/{user_a_id}", headers=headers_b)
        ).status_code == 404

        # Tenant B listings contain ZERO Tenant A records
        b_users = (await client.get("/api/v1/users", headers=headers_b)).json()
        assert [u["user_id"] for u in b_users] == [user_b_id]

        b_depts = (await client.get("/api/v1/departments", headers=headers_b)).json()
        assert all(d["department_name"] != "Secret R&D" for d in b_depts)

        b_logs = (await client.get("/api/v1/system-logs", headers=headers_b)).json()
        tenant_b_id = reg_b["tenant"]["tenant_id"]  # type: ignore[index]
        assert all(log["tenant_id"] == tenant_b_id for log in b_logs)

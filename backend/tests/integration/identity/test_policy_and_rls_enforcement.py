"""Real-Postgres integration tests for CentralAuthorizationPolicy + RLS + dependencies."""

from __future__ import annotations

import pytest
from app.domain.enums import Permission, RoleName
from app.domain.policies import (
    ActorContext,
    CentralAuthorizationPolicy,
    PolicyAction,
    PolicyResource,
)
from app.infrastructure.db.models import SystemLogModel, UserModel
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.infrastructure.security import Argon2PasswordHasher
from app.presentation.dependencies.auth import (
    get_current_actor,
    get_policy,
    get_rls_uow,
    require_permissions,
    require_policy,
)
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from tests.integration.identity.conftest import (
    build_identity_test_app,
    seed_tenant_with_roles,
    seed_user_with_role,
)


@pytest.mark.asyncio
async def test_policy_engine_rebac_hierarchy_and_rls_tenant_isolation(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Verify live DB ActorContext, manager ReBAC hierarchy, admin RBAC, and RLS isolation."""
    tenant_a = await seed_tenant_with_roles(owner_db_manager, slug_prefix="pol-a", name="Alpha")
    tenant_b = await seed_tenant_with_roles(owner_db_manager, slug_prefix="pol-b", name="Beta")

    hasher = Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1)
    pw_hash = hasher.hash("PolicyPass!2026")

    manager_a = await seed_user_with_role(
        owner_db_manager,
        tenant_a,
        email=f"mgr-{tenant_a.tenant_id.hex[:6]}@alpha.example",
        password_hash=pw_hash,
        first_name="Maya",
        last_name="Manager",
        role_name=RoleName.MANAGER,
    )
    assert manager_a.user_id is not None

    subordinate_a = await seed_user_with_role(
        owner_db_manager,
        tenant_a,
        email=f"sub-{tenant_a.tenant_id.hex[:6]}@alpha.example",
        password_hash=pw_hash,
        first_name="Sam",
        last_name="Subordinate",
        role_name=RoleName.EMPLOYEE,
        supervisor_id=manager_a.user_id,
    )
    assert subordinate_a.user_id is not None

    peer_a = await seed_user_with_role(
        owner_db_manager,
        tenant_a,
        email=f"peer-{tenant_a.tenant_id.hex[:6]}@alpha.example",
        password_hash=pw_hash,
        first_name="Pat",
        last_name="Peer",
        role_name=RoleName.EMPLOYEE,
    )
    assert peer_a.user_id is not None

    admin_b = await seed_user_with_role(
        owner_db_manager,
        tenant_b,
        email=f"admin-{tenant_b.tenant_id.hex[:6]}@beta.example",
        password_hash=pw_hash,
        first_name="Beth",
        last_name="SuperAdmin",
        role_name=RoleName.SUPER_ADMIN,
    )
    assert admin_b.user_id is not None

    app = build_identity_test_app(app_db_manager)

    @app.get("/_test/policy/approve-leave/{target_user_id}")
    async def approve_leave_probe(
        target_user_id: int,
        actor: ActorContext = Depends(get_current_actor),
        policy: CentralAuthorizationPolicy = Depends(get_policy),
    ) -> dict[str, int]:
        policy.authorize(
            actor,
            PolicyAction.APPROVE,
            PolicyResource.LEAVE_REQUEST,
            target_user_id=target_user_id,
            target_tenant_id=actor.tenant_id,
        )
        return {"approved_for": target_user_id}

    @app.get("/_test/policy/admin-logs")
    async def admin_logs_probe(
        actor: ActorContext = Depends(require_policy(PolicyAction.LIST, PolicyResource.SYSTEM_LOG)),
        uow: SqlAlchemyUnitOfWork = Depends(get_rls_uow),
    ) -> dict[str, object]:
        logs = (await uow.session.execute(select(SystemLogModel))).scalars().all()
        users = (await uow.session.execute(select(UserModel))).scalars().all()
        return {
            "actor_tenant_id": str(actor.tenant_id),
            "visible_user_ids": [u.user_id for u in users],
            "visible_log_tenants": sorted({str(log.tenant_id) for log in logs}),
        }

    @app.get("/_test/policy/manage-roles")
    async def manage_roles_probe(
        actor: ActorContext = Depends(require_permissions(Permission.MANAGE_ROLES)),
    ) -> dict[str, int]:
        return {"user_id": actor.user_id}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Login Manager A, Subordinate A, and Super Admin B
        mgr_login = await client.post(
            "/api/v1/auth/login",
            json={
                "email": manager_a.email,
                "password": "PolicyPass!2026",
                "tenant_slug": tenant_a.tenant_slug,
            },
        )
        assert mgr_login.status_code == 200
        mgr_headers = {"Authorization": f"Bearer {mgr_login.json()['access_token']}"}

        sub_login = await client.post(
            "/api/v1/auth/login",
            json={
                "email": subordinate_a.email,
                "password": "PolicyPass!2026",
                "tenant_slug": tenant_a.tenant_slug,
            },
        )
        assert sub_login.status_code == 200
        sub_headers = {"Authorization": f"Bearer {sub_login.json()['access_token']}"}

        admin_b_login = await client.post(
            "/api/v1/auth/login",
            json={
                "email": admin_b.email,
                "password": "PolicyPass!2026",
                "tenant_slug": tenant_b.tenant_slug,
            },
        )
        assert admin_b_login.status_code == 200
        admin_b_headers = {"Authorization": f"Bearer {admin_b_login.json()['access_token']}"}

        # 1. Manager A CAN approve direct subordinate's leave (ReBAC allow)
        ok_resp = await client.get(
            f"/_test/policy/approve-leave/{subordinate_a.user_id}",
            headers=mgr_headers,
        )
        assert ok_resp.status_code == 200

        # 2. Manager A CANNOT approve non-subordinate peer's leave (ReBAC deny -> 403)
        peer_resp = await client.get(
            f"/_test/policy/approve-leave/{peer_a.user_id}",
            headers=mgr_headers,
        )
        assert peer_resp.status_code == 403
        assert peer_resp.json()["code"] == "authorization_error"

        # 3. Manager A CANNOT self-approve their own leave (segregation of duties -> 403)
        self_resp = await client.get(
            f"/_test/policy/approve-leave/{manager_a.user_id}",
            headers=mgr_headers,
        )
        assert self_resp.status_code == 403

        # 4. Subordinate employee CANNOT access admin system logs or manage_roles (403)
        assert (
            await client.get("/_test/policy/admin-logs", headers=sub_headers)
        ).status_code == 403
        assert (
            await client.get("/_test/policy/manage-roles", headers=sub_headers)
        ).status_code == 403

        # 5. Super Admin B CAN access admin-logs, AND RLS strictly restricts DB visibility
        #    to ONLY Tenant B rows (zero Tenant A users or audit logs leak!)
        admin_b_logs = await client.get("/_test/policy/admin-logs", headers=admin_b_headers)
        assert admin_b_logs.status_code == 200
        payload = admin_b_logs.json()
        assert payload["actor_tenant_id"] == str(tenant_b.tenant_id)
        assert payload["visible_user_ids"] == [admin_b.user_id]
        assert payload["visible_log_tenants"] == [str(tenant_b.tenant_id)]
        assert manager_a.user_id not in payload["visible_user_ids"]
        assert str(tenant_a.tenant_id) not in payload["visible_log_tenants"]

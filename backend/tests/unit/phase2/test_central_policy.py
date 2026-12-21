"""Comprehensive unit tests for CentralAuthorizationPolicy (RBAC + ReBAC + tenant isolation)."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from app.domain.enums import Permission, PermissionGroup, RoleName, get_permissions_for_group
from app.domain.exceptions import AuthorizationError
from app.domain.policies import (
    AccessScope,
    ActorContext,
    CentralAuthorizationPolicy,
    PolicyAction,
    PolicyResource,
)


def _actor_for_role(
    role: RoleName,
    *,
    user_id: int,
    tenant_id: UUID,
    subordinate_ids: frozenset[int] = frozenset(),
) -> ActorContext:
    group = PermissionGroup(role.value)
    return ActorContext(
        user_id=user_id,
        tenant_id=tenant_id,
        roles=frozenset({role}),
        permissions=get_permissions_for_group(group),
        subordinate_ids=subordinate_ids,
    )


def test_role_matrix_employee_manager_hr_admin_super_admin() -> None:
    policy = CentralAuthorizationPolicy()
    tid = uuid4()

    employee = _actor_for_role(RoleName.EMPLOYEE, user_id=10, tenant_id=tid)
    manager = _actor_for_role(
        RoleName.MANAGER,
        user_id=20,
        tenant_id=tid,
        subordinate_ids=frozenset({10}),
    )
    hr = _actor_for_role(RoleName.HR, user_id=30, tenant_id=tid)
    admin = _actor_for_role(RoleName.ADMIN, user_id=40, tenant_id=tid)
    super_admin = _actor_for_role(RoleName.SUPER_ADMIN, user_id=50, tenant_id=tid)

    # Employee: own attendance allowed, peer attendance denied, leave approval denied, logs denied
    assert policy.authorize(
        employee,
        PolicyAction.READ,
        PolicyResource.ATTENDANCE,
        target_user_id=10,
        target_tenant_id=tid,
    ).allowed
    with pytest.raises(AuthorizationError):
        policy.authorize(
            employee,
            PolicyAction.READ,
            PolicyResource.ATTENDANCE,
            target_user_id=99,
            target_tenant_id=tid,
        )
    with pytest.raises(AuthorizationError):
        policy.authorize(
            employee,
            PolicyAction.APPROVE,
            PolicyResource.LEAVE_REQUEST,
            target_user_id=20,
            target_tenant_id=tid,
        )
    with pytest.raises(AuthorizationError):
        policy.authorize(employee, PolicyAction.READ, PolicyResource.SYSTEM_LOG)

    # Manager: direct subordinate allowed, non-subordinate denied, self-approval denied
    assert policy.authorize(
        manager,
        PolicyAction.READ,
        PolicyResource.ATTENDANCE,
        target_user_id=10,
        target_tenant_id=tid,
    ).allowed
    assert policy.authorize(
        manager,
        PolicyAction.APPROVE,
        PolicyResource.LEAVE_REQUEST,
        target_user_id=10,
        target_tenant_id=tid,
    ).allowed
    with pytest.raises(AuthorizationError):
        policy.authorize(
            manager,
            PolicyAction.APPROVE,
            PolicyResource.LEAVE_REQUEST,
            target_user_id=99,
            target_tenant_id=tid,
        )
    with pytest.raises(AuthorizationError) as self_err:
        policy.authorize(
            manager,
            PolicyAction.APPROVE,
            PolicyResource.LEAVE_REQUEST,
            target_user_id=20,
            target_tenant_id=tid,
        )
    assert "Self-approve" in self_err.value.message
    with pytest.raises(AuthorizationError):
        policy.authorize(manager, PolicyAction.CREATE, PolicyResource.USER)

    # HR: org-wide attendance/users/invitations allowed, role/system_log management denied
    assert policy.authorize(
        hr,
        PolicyAction.READ,
        PolicyResource.ATTENDANCE,
        target_user_id=99,
        target_tenant_id=tid,
    ).allowed
    assert policy.authorize(hr, PolicyAction.INVITE, PolicyResource.INVITATION).allowed
    assert policy.authorize(hr, PolicyAction.CREATE, PolicyResource.USER).allowed
    with pytest.raises(AuthorizationError):
        policy.authorize(hr, PolicyAction.CREATE, PolicyResource.ROLE)
    with pytest.raises(AuthorizationError):
        policy.authorize(hr, PolicyAction.READ, PolicyResource.SYSTEM_LOG)

    # Admin: roles, departments, system logs allowed
    assert policy.authorize(admin, PolicyAction.CREATE, PolicyResource.ROLE).allowed
    assert policy.authorize(admin, PolicyAction.READ, PolicyResource.SYSTEM_LOG).allowed
    assert policy.authorize(admin, PolicyAction.UPDATE, PolicyResource.TENANT).allowed

    # Super Admin: wildcard within tenant, still blocked on self-approval
    assert policy.authorize(
        super_admin,
        PolicyAction.DELETE,
        PolicyResource.SYSTEM_LOG,
        target_tenant_id=tid,
    ).allowed
    with pytest.raises(AuthorizationError):
        policy.authorize(
            super_admin,
            PolicyAction.APPROVE,
            PolicyResource.OVERTIME,
            target_user_id=50,
            target_tenant_id=tid,
        )


def test_cross_tenant_always_denied_even_for_super_admin() -> None:
    policy = CentralAuthorizationPolicy()
    tenant_a = uuid4()
    tenant_b = uuid4()

    super_admin = _actor_for_role(RoleName.SUPER_ADMIN, user_id=1, tenant_id=tenant_a)
    with pytest.raises(AuthorizationError) as exc_info:
        policy.authorize(
            super_admin,
            PolicyAction.READ,
            PolicyResource.USER,
            target_user_id=1,
            target_tenant_id=tenant_b,
        )
    assert exc_info.value.message == "Cross-tenant access denied"

    with pytest.raises(AuthorizationError):
        policy.require_permissions(
            super_admin,
            [Permission.VIEW_USER],
            target_tenant_id=tenant_b,
        )


def test_resolve_scope_and_string_coercion() -> None:
    policy = CentralAuthorizationPolicy()
    tid = uuid4()

    employee = _actor_for_role(RoleName.EMPLOYEE, user_id=10, tenant_id=tid)
    manager = _actor_for_role(RoleName.MANAGER, user_id=20, tenant_id=tid)
    hr = _actor_for_role(RoleName.HR, user_id=30, tenant_id=tid)
    super_admin = _actor_for_role(RoleName.SUPER_ADMIN, user_id=50, tenant_id=tid)

    assert policy.resolve_scope(employee, "read", "attendance") == AccessScope.OWN
    assert policy.resolve_scope(manager, "read", "attendance") == AccessScope.TEAM
    assert policy.resolve_scope(hr, "read", "attendance") == AccessScope.ALL
    assert policy.resolve_scope(super_admin, "read", "attendance") == AccessScope.ALL
    assert policy.resolve_scope(employee, "read", "system_log") == AccessScope.NONE
    assert policy.resolve_scope(employee, "unknown", "attendance") == AccessScope.NONE


def test_unknown_action_or_resource_denied_by_default() -> None:
    policy = CentralAuthorizationPolicy()
    tid = uuid4()
    super_admin = _actor_for_role(RoleName.SUPER_ADMIN, user_id=1, tenant_id=tid)

    with pytest.raises(AuthorizationError):
        policy.authorize(super_admin, "fly", "attendance")
    with pytest.raises(AuthorizationError):
        policy.authorize(super_admin, PolicyAction.CLOCK_IN, PolicyResource.SYSTEM_LOG)

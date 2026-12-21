"""Unit tests for domain enums and RBAC permission hierarchy."""

from __future__ import annotations

from app.domain.enums import (
    PERMISSION_GROUPS,
    AttendanceStatus,
    CorrectionStatus,
    EmployeeType,
    InvitationStatus,
    LeaveRequestStatus,
    LeaveType,
    OvertimeStatus,
    Permission,
    PermissionGroup,
    RoleName,
    ShiftType,
    SystemAction,
    TenantPlan,
    get_all_permission_values,
    get_default_role_permissions_map,
    get_permissions_for_group,
    validate_permission_exists,
    validate_permissions_list,
)


def test_all_enums_are_str_enums() -> None:
    assert str(AttendanceStatus.PRESENT) == "present"
    assert str(LeaveRequestStatus.UNDER_REVIEW) == "under_review"
    assert str(LeaveType.ANNUAL) == "annual"
    assert str(CorrectionStatus.APPROVED) == "approved"
    assert str(OvertimeStatus.PENDING) == "pending"
    assert str(EmployeeType.FULL_TIME) == "full_time"
    assert str(ShiftType.NIGHT) == "night"
    assert str(InvitationStatus.PENDING) == "pending"
    assert str(TenantPlan.PRO) == "pro"
    assert str(RoleName.SUPER_ADMIN) == "super_admin"
    assert str(SystemAction.TENANT_REGISTER) == "TENANT_REGISTER"
    assert str(Permission.CLOCK_IN) == "clock_in"


def test_permission_group_hierarchy_inheritance() -> None:
    employee = get_permissions_for_group(PermissionGroup.EMPLOYEE)
    manager = get_permissions_for_group(PermissionGroup.MANAGER)
    hr = get_permissions_for_group(PermissionGroup.HR)
    admin = get_permissions_for_group(PermissionGroup.ADMIN)
    super_admin = get_permissions_for_group(PermissionGroup.SUPER_ADMIN)

    assert employee < manager
    assert manager < hr
    assert hr < admin
    assert Permission.ALL_PERMISSIONS not in admin
    assert super_admin == frozenset({Permission.ALL_PERMISSIONS})


def test_no_duplicate_permissions_in_any_group() -> None:
    for group, perms in PERMISSION_GROUPS.items():
        assert len(perms) == len(set(perms)), f"Duplicate permission in group {group}"


def test_every_permission_assigned_to_at_least_one_group() -> None:
    assigned = set().union(*PERMISSION_GROUPS.values())
    all_perms = set(Permission)
    assert assigned == all_perms, f"Unassigned permissions: {all_perms - assigned}"


def test_permission_validation_helpers() -> None:
    all_values = get_all_permission_values()
    assert len(all_values) == len(Permission)
    assert validate_permission_exists("clock_in") is True
    assert validate_permission_exists("non_existent_permission") is False

    ok, invalid = validate_permissions_list(["clock_in", "approve_leave"])
    assert ok is True
    assert invalid == []

    ok, invalid = validate_permissions_list(["clock_in", "bogus_1", "bogus_2"])
    assert ok is False
    assert invalid == ["bogus_1", "bogus_2"]


def test_default_role_permissions_map_for_all_roles() -> None:
    for role in RoleName:
        perm_map = get_default_role_permissions_map(role)
        assert perm_map
        assert all(v is True for v in perm_map.values())
        assert all(validate_permission_exists(k) for k in perm_map)
    assert get_default_role_permissions_map(RoleName.SUPER_ADMIN) == {
        Permission.ALL_PERMISSIONS.value: True
    }

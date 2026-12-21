"""Public enum discovery endpoints."""

from __future__ import annotations

from fastapi import APIRouter, status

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
)

router = APIRouter(prefix="/enums", tags=["enums"])


@router.get("", status_code=status.HTTP_200_OK)
async def list_all_enums() -> dict[str, object]:
    """Return all domain enumeration values and role permission group mappings."""
    return {
        "attendance_statuses": [e.value for e in AttendanceStatus],
        "leave_request_statuses": [e.value for e in LeaveRequestStatus],
        "leave_types": [e.value for e in LeaveType],
        "correction_statuses": [e.value for e in CorrectionStatus],
        "overtime_statuses": [e.value for e in OvertimeStatus],
        "employee_types": [e.value for e in EmployeeType],
        "shift_types": [e.value for e in ShiftType],
        "system_actions": [e.value for e in SystemAction],
        "role_names": [e.value for e in RoleName],
        "permission_groups": [e.value for e in PermissionGroup],
        "permissions": [e.value for e in Permission],
        "invitation_statuses": [e.value for e in InvitationStatus],
        "tenant_plans": [e.value for e in TenantPlan],
        "role_permission_groups": {
            group.value: [p.value for p in perms] for group, perms in PERMISSION_GROUPS.items()
        },
    }


@router.get("/attendance-statuses", status_code=status.HTTP_200_OK)
async def get_attendance_statuses() -> list[str]:
    return [e.value for e in AttendanceStatus]


@router.get("/leave-request-statuses", status_code=status.HTTP_200_OK)
async def get_leave_request_statuses() -> list[str]:
    return [e.value for e in LeaveRequestStatus]


@router.get("/leave-types", status_code=status.HTTP_200_OK)
async def get_leave_types() -> list[str]:
    return [e.value for e in LeaveType]


@router.get("/correction-statuses", status_code=status.HTTP_200_OK)
async def get_correction_statuses() -> list[str]:
    return [e.value for e in CorrectionStatus]


@router.get("/overtime-statuses", status_code=status.HTTP_200_OK)
async def get_overtime_statuses() -> list[str]:
    return [e.value for e in OvertimeStatus]


@router.get("/employee-types", status_code=status.HTTP_200_OK)
async def get_employee_types() -> list[str]:
    return [e.value for e in EmployeeType]


@router.get("/shift-types", status_code=status.HTTP_200_OK)
async def get_shift_types() -> list[str]:
    return [e.value for e in ShiftType]


@router.get("/system-actions", status_code=status.HTTP_200_OK)
async def get_system_actions() -> list[str]:
    return [e.value for e in SystemAction]


@router.get("/role-names", status_code=status.HTTP_200_OK)
async def get_role_names() -> list[str]:
    return [e.value for e in RoleName]


@router.get("/permissions", status_code=status.HTTP_200_OK)
async def get_permissions() -> list[str]:
    return [e.value for e in Permission]


@router.get("/permission-groups", status_code=status.HTTP_200_OK)
async def get_permission_groups() -> dict[str, list[str]]:
    return {
        group.value: [p.value for p in perms] for group, perms in PERMISSION_GROUPS.items()
    }


@router.get("/invitation-statuses", status_code=status.HTTP_200_OK)
async def get_invitation_statuses() -> list[str]:
    return [e.value for e in InvitationStatus]


@router.get("/tenant-plans", status_code=status.HTTP_200_OK)
async def get_tenant_plans() -> list[str]:
    return [e.value for e in TenantPlan]

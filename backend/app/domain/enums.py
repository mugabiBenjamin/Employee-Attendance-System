"""Domain enumerations and RBAC permission hierarchy.

Pure Python standard-library module with zero external framework imports.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum


class SystemAction(StrEnum):
    """Auditable actions recorded in system_logs."""

    # Generic CRUD
    INSERT = "INSERT"
    UPDATE = "UPDATE"
    DELETE = "DELETE"

    # Authentication & security
    LOGIN = "LOGIN"
    LOGOUT = "LOGOUT"
    TOKEN_REFRESH = "TOKEN_REFRESH"
    TOKEN_REVOKE = "TOKEN_REVOKE"
    PASSWORD_CHANGE = "PASSWORD_CHANGE"
    PASSWORD_RESET_REQUEST = "PASSWORD_RESET_REQUEST"
    PASSWORD_RESET_COMPLETE = "PASSWORD_RESET_COMPLETE"
    PASSKEY_REGISTER = "PASSKEY_REGISTER"
    PASSKEY_LOGIN = "PASSKEY_LOGIN"
    PASSKEY_REVOKE = "PASSKEY_REVOKE"
    PROFILE_UPDATE = "PROFILE_UPDATE"

    # Multi-tenant onboarding
    TENANT_REGISTER = "TENANT_REGISTER"
    TENANT_UPDATE = "TENANT_UPDATE"
    INVITATION_CREATE = "INVITATION_CREATE"
    INVITATION_ACCEPT = "INVITATION_ACCEPT"
    INVITATION_REVOKE = "INVITATION_REVOKE"

    # Data & reporting
    DATA_EXPORT = "DATA_EXPORT"
    DATA_IMPORT = "DATA_IMPORT"
    VIEW_REPORT = "VIEW_REPORT"
    GENERATE_REPORT = "GENERATE_REPORT"
    REFRESH_ATTENDANCE_SUMMARY = "REFRESH_ATTENDANCE_SUMMARY"

    # Users, roles & departments
    CREATE_USER = "CREATE_USER"
    UPDATE_USER = "UPDATE_USER"
    DELETE_USER = "DELETE_USER"
    ASSIGN_ROLE = "ASSIGN_ROLE"
    REVOKE_ROLE = "REVOKE_ROLE"
    CREATE_ROLE = "CREATE_ROLE"
    UPDATE_ROLE = "UPDATE_ROLE"
    DELETE_ROLE = "DELETE_ROLE"
    CREATE_DEPARTMENT = "CREATE_DEPARTMENT"
    UPDATE_DEPARTMENT = "UPDATE_DEPARTMENT"
    DELETE_DEPARTMENT = "DELETE_DEPARTMENT"
    CREATE_USER_DEPARTMENT = "CREATE_USER_DEPARTMENT"
    UPDATE_USER_DEPARTMENT = "UPDATE_USER_DEPARTMENT"
    DELETE_USER_DEPARTMENT = "DELETE_USER_DEPARTMENT"
    CREATE_HIERARCHY = "CREATE_HIERARCHY"
    UPDATE_HIERARCHY = "UPDATE_HIERARCHY"
    DELETE_HIERARCHY = "DELETE_HIERARCHY"
    CREATE_EMERGENCY_CONTACT = "CREATE_EMERGENCY_CONTACT"
    UPDATE_EMERGENCY_CONTACT = "UPDATE_EMERGENCY_CONTACT"
    DELETE_EMERGENCY_CONTACT = "DELETE_EMERGENCY_CONTACT"

    # Attendance, shifts, time corrections & overtime
    CLOCK_IN = "CLOCK_IN"
    CLOCK_OUT = "CLOCK_OUT"
    CREATE_SHIFT_PATTERN = "CREATE_SHIFT_PATTERN"
    UPDATE_SHIFT_PATTERN = "UPDATE_SHIFT_PATTERN"
    DELETE_SHIFT_PATTERN = "DELETE_SHIFT_PATTERN"
    CREATE_SHIFT_ASSIGNMENT = "CREATE_SHIFT_ASSIGNMENT"
    UPDATE_SHIFT_ASSIGNMENT = "UPDATE_SHIFT_ASSIGNMENT"
    DELETE_SHIFT_ASSIGNMENT = "DELETE_SHIFT_ASSIGNMENT"
    CREATE_TIME_CORRECTION = "CREATE_TIME_CORRECTION"
    UPDATE_TIME_CORRECTION = "UPDATE_TIME_CORRECTION"
    APPROVE_TIME_CORRECTION = "APPROVE_TIME_CORRECTION"
    REJECT_TIME_CORRECTION = "REJECT_TIME_CORRECTION"
    DELETE_TIME_CORRECTION = "DELETE_TIME_CORRECTION"
    CREATE_OVERTIME_RECORD = "CREATE_OVERTIME_RECORD"
    UPDATE_OVERTIME_RECORD = "UPDATE_OVERTIME_RECORD"
    APPROVE_OVERTIME_RECORD = "APPROVE_OVERTIME_RECORD"
    REJECT_OVERTIME_RECORD = "REJECT_OVERTIME_RECORD"
    DELETE_OVERTIME_RECORD = "DELETE_OVERTIME_RECORD"

    # Leave & holidays
    CREATE_HOLIDAY = "CREATE_HOLIDAY"
    UPDATE_HOLIDAY = "UPDATE_HOLIDAY"
    DELETE_HOLIDAY = "DELETE_HOLIDAY"
    CREATE_LEAVE_POLICY = "CREATE_LEAVE_POLICY"
    UPDATE_LEAVE_POLICY = "UPDATE_LEAVE_POLICY"
    DELETE_LEAVE_POLICY = "DELETE_LEAVE_POLICY"
    UPDATE_LEAVE_BALANCE = "UPDATE_LEAVE_BALANCE"
    CREATE_LEAVE_REQUEST = "CREATE_LEAVE_REQUEST"
    UPDATE_LEAVE_REQUEST = "UPDATE_LEAVE_REQUEST"
    CANCEL_LEAVE_REQUEST = "CANCEL_LEAVE_REQUEST"
    DELETE_LEAVE_REQUEST = "DELETE_LEAVE_REQUEST"
    APPROVE_LEAVE = "APPROVE_LEAVE"
    REJECT_LEAVE = "REJECT_LEAVE"
    APPROVE_LEAVE_REQUEST = "APPROVE_LEAVE_REQUEST"
    DEFINE_WORKFLOW = "DEFINE_WORKFLOW"
    UPDATE_LEAVE_APPROVAL = "UPDATE_LEAVE_APPROVAL"
    DELETE_LEAVE_APPROVAL = "DELETE_LEAVE_APPROVAL"

    # Audit log maintenance
    DELETE_SYSTEM_LOG = "DELETE_SYSTEM_LOG"


class AttendanceStatus(StrEnum):
    """Daily attendance classification."""

    PRESENT = "present"
    ABSENT = "absent"
    LATE = "late"
    EARLY_DEPARTURE = "early_departure"
    ON_LEAVE = "on_leave"
    HALF_DAY = "half_day"
    SICK = "sick"


class LeaveRequestStatus(StrEnum):
    """Lifecycle status of a leave request or approval workflow step."""

    DRAFT = "draft"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class LeaveType(StrEnum):
    """Supported employee leave categories."""

    ANNUAL = "annual"
    SICK = "sick"
    MATERNITY = "maternity"
    PATERNITY = "paternity"
    EMERGENCY = "emergency"
    UNPAID = "unpaid"
    CASUAL = "casual"
    COMPENSATORY = "compensatory"
    BEREAVEMENT = "bereavement"
    LEAVE_OF_ABSENCE = "leave_of_absence"
    PUBLIC_HOLIDAY = "public_holiday"


class CorrectionStatus(StrEnum):
    """Lifecycle status of an attendance time correction."""

    DRAFT = "draft"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class OvertimeStatus(StrEnum):
    """Lifecycle status of an overtime claim."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class EmployeeType(StrEnum):
    """Employment classification (ALL is used for universal leave policies)."""

    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    INTERN = "intern"
    TEMPORARY = "temporary"
    ALL = "all"


class ShiftType(StrEnum):
    """Shift schedule category."""

    MORNING = "morning"
    AFTERNOON = "afternoon"
    NIGHT = "night"
    FLEXIBLE = "flexible"
    SPLIT = "split"


class InvitationStatus(StrEnum):
    """Lifecycle status of a tenant employee invitation."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    EXPIRED = "expired"
    REVOKED = "revoked"


class TenantPlan(StrEnum):
    """SaaS subscription tier controlling quotas and rate-limit budgets."""

    FREE = "free"
    STARTER = "starter"
    PRO = "pro"
    ENTERPRISE = "enterprise"


class RoleName(StrEnum):
    """Standard tenant role identifiers."""

    EMPLOYEE = "employee"
    MANAGER = "manager"
    HR = "hr"
    ADMIN = "admin"
    SUPER_ADMIN = "super_admin"


class PermissionGroup(StrEnum):
    """Hierarchical RBAC permission group names."""

    EMPLOYEE = "employee"
    MANAGER = "manager"
    HR = "hr"
    ADMIN = "admin"
    SUPER_ADMIN = "super_admin"


class Permission(StrEnum):
    """Fine-grained RBAC permission keys."""

    # Employee permissions (self-service)
    CLOCK_IN = "clock_in"
    CLOCK_OUT = "clock_out"
    REQUEST_LEAVE = "request_leave"
    VIEW_LEAVE_BALANCE = "view_leave_balance"
    VIEW_OWN_ATTENDANCE = "view_own_attendance"
    CREATE_LEAVE_REQUEST = "create_leave_request"
    VIEW_LEAVE_REQUEST = "view_leave_request"
    UPDATE_LEAVE_REQUEST = "update_leave_request"
    DELETE_LEAVE_REQUEST = "delete_leave_request"
    CREATE_TIME_CORRECTION = "create_time_correction"
    VIEW_TIME_CORRECTION = "view_time_correction"
    UPDATE_TIME_CORRECTION = "update_time_correction"
    DELETE_TIME_CORRECTION = "delete_time_correction"
    REFRESH_TOKEN = "refresh_token"
    VIEW_HOLIDAY = "view_holiday"
    VIEW_OWN_PROFILE = "view_own_profile"
    UPDATE_OWN_PROFILE = "update_own_profile"
    VIEW_OWN_LEAVE_BALANCE = "view_own_leave_balance"
    VIEW_OWN_LEAVE_POLICY = "view_own_leave_policy"
    VIEW_OWN_LEAVE_REQUEST = "view_own_leave_request"
    VIEW_OWN_OVERTIME_RECORD = "view_own_overtime_record"
    VIEW_OWN_EMERGENCY_CONTACT = "view_own_emergency_contact"
    VIEW_OWN_HIERARCHY = "view_own_hierarchy"
    VIEW_OWN_SHIFT_ASSIGNMENT = "view_own_shift_assignment"
    VIEW_OWN_DEPARTMENT = "view_own_department"
    MANAGE_OWN_PASSKEYS = "manage_own_passkeys"
    VIEW_ONBOARDING_STATUS = "view_onboarding_status"

    # Manager permissions (team scope)
    APPROVE_LEAVE = "approve_leave"
    REJECT_LEAVE = "reject_leave"
    MANAGE_OVERTIME = "manage_overtime"
    GENERATE_REPORTS = "generate_reports"
    VIEW_TEAM_ATTENDANCE = "view_team_attendance"
    VIEW_LEAVE_APPROVAL = "view_leave_approval"
    VIEW_TEAM_LEAVE_REQUESTS = "view_team_leave_requests"
    CREATE_OVERTIME_RECORD = "create_overtime_record"
    VIEW_OVERTIME_RECORD = "view_overtime_record"
    VIEW_TEAM_OVERTIME_RECORDS = "view_team_overtime_records"
    UPDATE_OVERTIME_RECORD = "update_overtime_record"
    DELETE_OVERTIME_RECORD = "delete_overtime_record"
    UPDATE_OVERTIME = "update_overtime"
    DELETE_OVERTIME = "delete_overtime"
    VIEW_TEAM_PROFILES = "view_team_profiles"
    APPROVE_OVERTIME = "approve_overtime"
    DEFINE_WORKFLOW = "define_workflow"
    APPROVE_LEAVE_REQUEST = "approve_leave_request"
    APPROVE_OVERTIME_RECORD = "approve_overtime_record"
    APPROVE_TIME_CORRECTION = "approve_time_correction"

    # HR permissions (organization-wide people ops)
    MANAGE_EMPLOYEES = "manage_employees"
    CREATE_USER = "create_user"
    VIEW_USER = "view_user"
    UPDATE_USER = "update_user"
    DELETE_USER = "delete_user"
    VIEW_ALL_ATTENDANCE = "view_all_attendance"
    VIEW_ALL_LEAVE_REQUESTS = "view_all_leave_requests"
    MANAGE_LEAVE_POLICIES = "manage_leave_policies"
    GENERATE_COMPLIANCE_REPORTS = "generate_compliance_reports"
    UPDATE_LEAVE_BALANCE = "update_leave_balance"
    CREATE_LEAVE_POLICY = "create_leave_policy"
    VIEW_LEAVE_POLICY = "view_leave_policy"
    UPDATE_LEAVE_POLICY = "update_leave_policy"
    DELETE_LEAVE_POLICY = "delete_leave_policy"
    CREATE_HOLIDAY = "create_holiday"
    UPDATE_HOLIDAY = "update_holiday"
    DELETE_HOLIDAY = "delete_holiday"
    CREATE_SHIFT_PATTERN = "create_shift_pattern"
    VIEW_SHIFT_PATTERN = "view_shift_pattern"
    UPDATE_SHIFT_PATTERN = "update_shift_pattern"
    DELETE_SHIFT_PATTERN = "delete_shift_pattern"
    MANAGE_SHIFT_PATTERNS = "manage_shift_patterns"
    VIEW_ALL_OVERTIME_RECORDS = "view_all_overtime_records"
    MANAGE_HOLIDAYS = "manage_holidays"
    MANAGE_LEAVE = "manage_leave"
    CREATE_ALL_OVERTIME = "create_all_overtime"
    CREATE_EMERGENCY_CONTACT = "create_emergency_contact"
    VIEW_EMERGENCY_CONTACT = "view_emergency_contact"
    UPDATE_EMERGENCY_CONTACT = "update_emergency_contact"
    DELETE_EMERGENCY_CONTACT = "delete_emergency_contact"
    CREATE_HIERARCHY = "create_hierarchy"
    VIEW_HIERARCHY = "view_hierarchy"
    UPDATE_HIERARCHY = "update_hierarchy"
    DELETE_HIERARCHY = "delete_hierarchy"
    CREATE_SHIFT_ASSIGNMENT = "create_shift_assignment"
    VIEW_SHIFT_ASSIGNMENT = "view_shift_assignment"
    UPDATE_SHIFT_ASSIGNMENT = "update_shift_assignment"
    DELETE_SHIFT_ASSIGNMENT = "delete_shift_assignment"
    MANAGE_SHIFT_ASSIGNMENTS = "manage_shift_assignments"
    MANAGE_ATTENDANCE = "manage_attendance"
    VIEW_ATTENDANCE = "view_attendance"
    CREATE_ALL_LEAVE_REQUESTS = "create_all_leave_requests"
    MANAGE_TIME_CORRECTION = "manage_time_correction"
    INVITE_EMPLOYEE = "invite_employee"
    VIEW_INVITATIONS = "view_invitations"
    REVOKE_INVITATION = "revoke_invitation"

    # Admin permissions (tenant & system administration)
    VIEW_LOGS = "view_logs"
    MANAGE_ROLES = "manage_roles"
    CREATE_USER_ROLE = "create_user_role"
    VIEW_USER_ROLE = "view_user_role"
    UPDATE_USER_ROLE = "update_user_role"
    DELETE_USER_ROLE = "delete_user_role"
    MANAGE_USERS = "manage_users"
    MANAGE_DEPARTMENTS = "manage_departments"
    CREATE_DEPARTMENT = "create_department"
    VIEW_DEPARTMENT = "view_department"
    UPDATE_DEPARTMENT = "update_department"
    DELETE_DEPARTMENT = "delete_department"
    CREATE_USER_DEPARTMENT = "create_user_department"
    VIEW_USER_DEPARTMENT = "view_user_department"
    UPDATE_USER_DEPARTMENT = "update_user_department"
    DELETE_USER_DEPARTMENT = "delete_user_department"
    SYSTEM_CONFIGURATION = "system_configuration"
    CREATE_ROLE = "create_role"
    VIEW_ROLE = "view_role"
    UPDATE_ROLE = "update_role"
    DELETE_ROLE = "delete_role"
    CREATE_LOGS = "create_logs"
    VIEW_WORKFLOWS = "view_workflows"
    MANAGE_WORKFLOWS = "manage_workflows"
    DELETE_LOGS = "delete_logs"
    MANAGE_TENANT = "manage_tenant"
    MANAGE_INVITATIONS = "manage_invitations"
    REFRESH_ATTENDANCE_SUMMARY = "refresh_attendance_summary"

    # Super Admin wildcard permission
    ALL_PERMISSIONS = "all_permissions"


_EMPLOYEE_PERMISSIONS: tuple[Permission, ...] = (
    Permission.CLOCK_IN,
    Permission.CLOCK_OUT,
    Permission.REQUEST_LEAVE,
    Permission.VIEW_LEAVE_BALANCE,
    Permission.VIEW_OWN_ATTENDANCE,
    Permission.CREATE_LEAVE_REQUEST,
    Permission.VIEW_LEAVE_REQUEST,
    Permission.UPDATE_LEAVE_REQUEST,
    Permission.DELETE_LEAVE_REQUEST,
    Permission.CREATE_TIME_CORRECTION,
    Permission.VIEW_TIME_CORRECTION,
    Permission.UPDATE_TIME_CORRECTION,
    Permission.REFRESH_TOKEN,
    Permission.VIEW_HOLIDAY,
    Permission.VIEW_OWN_PROFILE,
    Permission.UPDATE_OWN_PROFILE,
    Permission.VIEW_OWN_LEAVE_BALANCE,
    Permission.VIEW_OWN_LEAVE_POLICY,
    Permission.VIEW_OWN_LEAVE_REQUEST,
    Permission.VIEW_OWN_OVERTIME_RECORD,
    Permission.VIEW_OWN_EMERGENCY_CONTACT,
    Permission.VIEW_OWN_HIERARCHY,
    Permission.VIEW_OWN_SHIFT_ASSIGNMENT,
    Permission.VIEW_OWN_DEPARTMENT,
    Permission.MANAGE_OWN_PASSKEYS,
    Permission.VIEW_ONBOARDING_STATUS,
)

_MANAGER_PERMISSIONS: tuple[Permission, ...] = (
    Permission.APPROVE_LEAVE,
    Permission.REJECT_LEAVE,
    Permission.MANAGE_OVERTIME,
    Permission.GENERATE_REPORTS,
    Permission.VIEW_TEAM_ATTENDANCE,
    Permission.VIEW_LEAVE_APPROVAL,
    Permission.VIEW_TEAM_LEAVE_REQUESTS,
    Permission.CREATE_OVERTIME_RECORD,
    Permission.VIEW_OVERTIME_RECORD,
    Permission.VIEW_TEAM_OVERTIME_RECORDS,
    Permission.UPDATE_OVERTIME_RECORD,
    Permission.DELETE_OVERTIME_RECORD,
    Permission.UPDATE_OVERTIME,
    Permission.DELETE_OVERTIME,
    Permission.VIEW_TEAM_PROFILES,
    Permission.APPROVE_OVERTIME,
    Permission.DEFINE_WORKFLOW,
    Permission.APPROVE_LEAVE_REQUEST,
    Permission.APPROVE_OVERTIME_RECORD,
    Permission.APPROVE_TIME_CORRECTION,
)

_HR_PERMISSIONS: tuple[Permission, ...] = (
    Permission.MANAGE_EMPLOYEES,
    Permission.CREATE_USER,
    Permission.VIEW_USER,
    Permission.UPDATE_USER,
    Permission.DELETE_USER,
    Permission.VIEW_ALL_ATTENDANCE,
    Permission.VIEW_ALL_LEAVE_REQUESTS,
    Permission.MANAGE_LEAVE_POLICIES,
    Permission.GENERATE_COMPLIANCE_REPORTS,
    Permission.UPDATE_LEAVE_BALANCE,
    Permission.CREATE_LEAVE_POLICY,
    Permission.VIEW_LEAVE_POLICY,
    Permission.UPDATE_LEAVE_POLICY,
    Permission.DELETE_LEAVE_POLICY,
    Permission.CREATE_HOLIDAY,
    Permission.UPDATE_HOLIDAY,
    Permission.DELETE_HOLIDAY,
    Permission.CREATE_SHIFT_PATTERN,
    Permission.VIEW_SHIFT_PATTERN,
    Permission.UPDATE_SHIFT_PATTERN,
    Permission.DELETE_SHIFT_PATTERN,
    Permission.MANAGE_SHIFT_PATTERNS,
    Permission.VIEW_ALL_OVERTIME_RECORDS,
    Permission.MANAGE_HOLIDAYS,
    Permission.MANAGE_LEAVE,
    Permission.CREATE_ALL_OVERTIME,
    Permission.CREATE_EMERGENCY_CONTACT,
    Permission.VIEW_EMERGENCY_CONTACT,
    Permission.UPDATE_EMERGENCY_CONTACT,
    Permission.DELETE_EMERGENCY_CONTACT,
    Permission.CREATE_HIERARCHY,
    Permission.VIEW_HIERARCHY,
    Permission.UPDATE_HIERARCHY,
    Permission.DELETE_HIERARCHY,
    Permission.CREATE_SHIFT_ASSIGNMENT,
    Permission.VIEW_SHIFT_ASSIGNMENT,
    Permission.UPDATE_SHIFT_ASSIGNMENT,
    Permission.DELETE_SHIFT_ASSIGNMENT,
    Permission.MANAGE_SHIFT_ASSIGNMENTS,
    Permission.MANAGE_ATTENDANCE,
    Permission.VIEW_ATTENDANCE,
    Permission.CREATE_ALL_LEAVE_REQUESTS,
    Permission.MANAGE_TIME_CORRECTION,
    Permission.INVITE_EMPLOYEE,
    Permission.VIEW_INVITATIONS,
    Permission.REVOKE_INVITATION,
)

_ADMIN_PERMISSIONS: tuple[Permission, ...] = (
    Permission.VIEW_LOGS,
    Permission.MANAGE_ROLES,
    Permission.CREATE_USER_ROLE,
    Permission.VIEW_USER_ROLE,
    Permission.UPDATE_USER_ROLE,
    Permission.DELETE_USER_ROLE,
    Permission.MANAGE_USERS,
    Permission.MANAGE_DEPARTMENTS,
    Permission.CREATE_DEPARTMENT,
    Permission.VIEW_DEPARTMENT,
    Permission.UPDATE_DEPARTMENT,
    Permission.DELETE_DEPARTMENT,
    Permission.CREATE_USER_DEPARTMENT,
    Permission.VIEW_USER_DEPARTMENT,
    Permission.UPDATE_USER_DEPARTMENT,
    Permission.DELETE_USER_DEPARTMENT,
    Permission.SYSTEM_CONFIGURATION,
    Permission.CREATE_ROLE,
    Permission.VIEW_ROLE,
    Permission.UPDATE_ROLE,
    Permission.DELETE_ROLE,
    Permission.CREATE_LOGS,
    Permission.DELETE_TIME_CORRECTION,
    Permission.VIEW_WORKFLOWS,
    Permission.MANAGE_WORKFLOWS,
    Permission.DELETE_LOGS,
    Permission.MANAGE_TENANT,
    Permission.MANAGE_INVITATIONS,
    Permission.REFRESH_ATTENDANCE_SUMMARY,
)

PERMISSION_GROUPS: dict[PermissionGroup, tuple[Permission, ...]] = {
    PermissionGroup.EMPLOYEE: _EMPLOYEE_PERMISSIONS,
    PermissionGroup.MANAGER: (*_EMPLOYEE_PERMISSIONS, *_MANAGER_PERMISSIONS),
    PermissionGroup.HR: (*_EMPLOYEE_PERMISSIONS, *_MANAGER_PERMISSIONS, *_HR_PERMISSIONS),
    PermissionGroup.ADMIN: (
        *_EMPLOYEE_PERMISSIONS,
        *_MANAGER_PERMISSIONS,
        *_HR_PERMISSIONS,
        *_ADMIN_PERMISSIONS,
    ),
    PermissionGroup.SUPER_ADMIN: (Permission.ALL_PERMISSIONS,),
}

_ALL_PERMISSION_VALUES: frozenset[str] = frozenset(p.value for p in Permission)


def validate_permission_exists(permission: str) -> bool:
    """Return True if ``permission`` is a valid :class:`Permission` value."""
    return permission in _ALL_PERMISSION_VALUES


def get_all_permission_values() -> list[str]:
    """Return all defined permission strings in declaration order."""
    return [p.value for p in Permission]


def validate_permissions_list(permissions: Sequence[str]) -> tuple[bool, list[str]]:
    """Validate a sequence of permission strings, returning ``(is_valid, invalid_items)``."""
    invalid = [p for p in permissions if p not in _ALL_PERMISSION_VALUES]
    return len(invalid) == 0, invalid


def get_permissions_for_group(group: PermissionGroup) -> frozenset[Permission]:
    """Return the immutable permission set granted to a permission group."""
    return frozenset(PERMISSION_GROUPS[group])


def get_default_role_permissions_map(role: RoleName) -> dict[str, bool]:
    """Return the default JSON-compatible permission dict for seeding a tenant role."""
    group = PermissionGroup(role.value)
    return {perm.value: True for perm in PERMISSION_GROUPS[group]}

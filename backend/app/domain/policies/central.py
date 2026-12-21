"""Central RBAC + ReBAC authorization policy engine.

Pure Python domain policy combining:
1. Strict multi-tenant boundary enforcement (always checked first, even for super_admin).
2. Segregation-of-duties checks (e.g., preventing self-approval of leave/overtime/corrections).
3. Role-Based Access Control (fine-grained Permission keys + ALL_PERMISSIONS wildcard).
4. Relationship-Based Access Control (self-ownership and EmployeeHierarchy supervision).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from app.domain.enums import Permission
from app.domain.exceptions import AuthorizationError
from app.domain.policies.authorization import ActorContext, PolicyDecision


class PolicyAction(StrEnum):
    """Canonical authorization verbs evaluated by :class:`CentralAuthorizationPolicy`."""

    CREATE = "create"
    READ = "read"
    LIST = "list"
    UPDATE = "update"
    DELETE = "delete"
    APPROVE = "approve"
    REJECT = "reject"
    MANAGE = "manage"
    CLOCK_IN = "clock_in"
    CLOCK_OUT = "clock_out"
    ASSIGN = "assign"
    REVOKE = "revoke"
    INVITE = "invite"
    EXPORT = "export"
    REFRESH = "refresh"


class PolicyResource(StrEnum):
    """Canonical authorization resource targets across all backend domains."""

    TENANT = "tenant"
    USER = "user"
    PROFILE = "profile"
    ROLE = "role"
    USER_ROLE = "user_role"
    DEPARTMENT = "department"
    USER_DEPARTMENT = "user_department"
    HIERARCHY = "hierarchy"
    EMERGENCY_CONTACT = "emergency_contact"
    INVITATION = "invitation"
    ONBOARDING = "onboarding"
    SHIFT_PATTERN = "shift_pattern"
    SHIFT_ASSIGNMENT = "shift_assignment"
    HOLIDAY = "holiday"
    ATTENDANCE = "attendance"
    ATTENDANCE_SUMMARY = "attendance_summary"
    TIME_CORRECTION = "time_correction"
    OVERTIME = "overtime"
    LEAVE_POLICY = "leave_policy"
    LEAVE_BALANCE = "leave_balance"
    LEAVE_REQUEST = "leave_request"
    LEAVE_WORKFLOW = "leave_workflow"
    SYSTEM_LOG = "system_log"
    PASSKEY = "passkey"
    REPORT = "report"


class AccessScope(StrEnum):
    """Effective data visibility scope for collection queries."""

    ALL = "all"
    TEAM = "team"
    OWN = "own"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class PolicyRule:
    """Declarative RBAC + ReBAC rule for a ``(resource, action)`` pair."""

    broad_permissions: frozenset[Permission] = frozenset()
    team_permissions: frozenset[Permission] = frozenset()
    own_permissions: frozenset[Permission] = frozenset()
    forbid_self_action: bool = False

    @property
    def primary_permission(self) -> Permission | None:
        """Return a representative required permission for error reporting."""
        for group in (self.own_permissions, self.team_permissions, self.broad_permissions):
            if group:
                return sorted(group, key=lambda p: p.value)[0]
        return None


def _rule(
    *,
    broad: Iterable[Permission] = (),
    team: Iterable[Permission] = (),
    own: Iterable[Permission] = (),
    forbid_self: bool = False,
) -> PolicyRule:
    return PolicyRule(
        broad_permissions=frozenset(broad),
        team_permissions=frozenset(team),
        own_permissions=frozenset(own),
        forbid_self_action=forbid_self,
    )


DEFAULT_POLICY_RULES: dict[tuple[PolicyResource, PolicyAction], PolicyRule] = {
    # Tenant & Onboarding
    (PolicyResource.TENANT, PolicyAction.READ): _rule(
        broad=(Permission.MANAGE_TENANT, Permission.SYSTEM_CONFIGURATION),
    ),
    (PolicyResource.TENANT, PolicyAction.UPDATE): _rule(
        broad=(Permission.MANAGE_TENANT, Permission.SYSTEM_CONFIGURATION),
    ),
    (PolicyResource.TENANT, PolicyAction.MANAGE): _rule(
        broad=(Permission.MANAGE_TENANT, Permission.SYSTEM_CONFIGURATION),
    ),
    (PolicyResource.INVITATION, PolicyAction.INVITE): _rule(
        broad=(Permission.INVITE_EMPLOYEE, Permission.MANAGE_INVITATIONS),
    ),
    (PolicyResource.INVITATION, PolicyAction.CREATE): _rule(
        broad=(Permission.INVITE_EMPLOYEE, Permission.MANAGE_INVITATIONS),
    ),
    (PolicyResource.INVITATION, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_INVITATIONS, Permission.MANAGE_INVITATIONS),
    ),
    (PolicyResource.INVITATION, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_INVITATIONS, Permission.MANAGE_INVITATIONS),
    ),
    (PolicyResource.INVITATION, PolicyAction.REVOKE): _rule(
        broad=(Permission.REVOKE_INVITATION, Permission.MANAGE_INVITATIONS),
    ),
    (PolicyResource.ONBOARDING, PolicyAction.READ): _rule(
        broad=(Permission.MANAGE_EMPLOYEES, Permission.VIEW_USER),
        own=(Permission.VIEW_ONBOARDING_STATUS, Permission.VIEW_OWN_PROFILE),
    ),
    # Passkeys
    (PolicyResource.PASSKEY, PolicyAction.CREATE): _rule(
        own=(Permission.MANAGE_OWN_PASSKEYS,),
    ),
    (PolicyResource.PASSKEY, PolicyAction.READ): _rule(
        broad=(Permission.MANAGE_USERS,),
        own=(Permission.MANAGE_OWN_PASSKEYS,),
    ),
    (PolicyResource.PASSKEY, PolicyAction.LIST): _rule(
        broad=(Permission.MANAGE_USERS,),
        own=(Permission.MANAGE_OWN_PASSKEYS,),
    ),
    (PolicyResource.PASSKEY, PolicyAction.REVOKE): _rule(
        broad=(Permission.MANAGE_USERS,),
        own=(Permission.MANAGE_OWN_PASSKEYS,),
    ),
    (PolicyResource.PASSKEY, PolicyAction.DELETE): _rule(
        broad=(Permission.MANAGE_USERS,),
        own=(Permission.MANAGE_OWN_PASSKEYS,),
    ),
    # Profile & Users
    (PolicyResource.PROFILE, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_USER, Permission.MANAGE_EMPLOYEES, Permission.MANAGE_USERS),
        team=(Permission.VIEW_TEAM_PROFILES,),
        own=(Permission.VIEW_OWN_PROFILE,),
    ),
    (PolicyResource.PROFILE, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_USER, Permission.MANAGE_EMPLOYEES, Permission.MANAGE_USERS),
        own=(Permission.UPDATE_OWN_PROFILE,),
    ),
    (PolicyResource.USER, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_USER, Permission.MANAGE_EMPLOYEES, Permission.MANAGE_USERS),
    ),
    (PolicyResource.USER, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_USER, Permission.MANAGE_EMPLOYEES, Permission.MANAGE_USERS),
        team=(Permission.VIEW_TEAM_PROFILES,),
        own=(Permission.VIEW_OWN_PROFILE,),
    ),
    (PolicyResource.USER, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_USER, Permission.MANAGE_EMPLOYEES, Permission.MANAGE_USERS),
        team=(Permission.VIEW_TEAM_PROFILES,),
    ),
    (PolicyResource.USER, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_USER, Permission.MANAGE_EMPLOYEES, Permission.MANAGE_USERS),
        own=(Permission.UPDATE_OWN_PROFILE,),
    ),
    (PolicyResource.USER, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_USER, Permission.MANAGE_EMPLOYEES, Permission.MANAGE_USERS),
    ),
    # Roles & UserRoles
    (PolicyResource.ROLE, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.ROLE, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.ROLE, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.ROLE, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.ROLE, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.USER_ROLE, PolicyAction.ASSIGN): _rule(
        broad=(Permission.CREATE_USER_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.USER_ROLE, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_USER_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.USER_ROLE, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_USER_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.USER_ROLE, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_USER_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.USER_ROLE, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_USER_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.USER_ROLE, PolicyAction.REVOKE): _rule(
        broad=(Permission.DELETE_USER_ROLE, Permission.MANAGE_ROLES),
    ),
    (PolicyResource.USER_ROLE, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_USER_ROLE, Permission.MANAGE_ROLES),
    ),
    # Departments & UserDepartments
    (PolicyResource.DEPARTMENT, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
    ),
    (PolicyResource.DEPARTMENT, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
        own=(Permission.VIEW_OWN_DEPARTMENT,),
    ),
    (PolicyResource.DEPARTMENT, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
        own=(Permission.VIEW_OWN_DEPARTMENT,),
    ),
    (PolicyResource.DEPARTMENT, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
    ),
    (PolicyResource.DEPARTMENT, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
    ),
    (PolicyResource.USER_DEPARTMENT, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_USER_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
    ),
    (PolicyResource.USER_DEPARTMENT, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_USER_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
        own=(Permission.VIEW_OWN_DEPARTMENT,),
    ),
    (PolicyResource.USER_DEPARTMENT, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_USER_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
        own=(Permission.VIEW_OWN_DEPARTMENT,),
    ),
    (PolicyResource.USER_DEPARTMENT, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_USER_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
    ),
    (PolicyResource.USER_DEPARTMENT, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_USER_DEPARTMENT, Permission.MANAGE_DEPARTMENTS),
    ),
    # Employee Hierarchy
    (PolicyResource.HIERARCHY, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_HIERARCHY, Permission.MANAGE_EMPLOYEES),
    ),
    (PolicyResource.HIERARCHY, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_HIERARCHY, Permission.MANAGE_EMPLOYEES),
        team=(Permission.VIEW_TEAM_PROFILES,),
        own=(Permission.VIEW_OWN_HIERARCHY,),
    ),
    (PolicyResource.HIERARCHY, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_HIERARCHY, Permission.MANAGE_EMPLOYEES),
        team=(Permission.VIEW_TEAM_PROFILES,),
        own=(Permission.VIEW_OWN_HIERARCHY,),
    ),
    (PolicyResource.HIERARCHY, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_HIERARCHY, Permission.MANAGE_EMPLOYEES),
    ),
    (PolicyResource.HIERARCHY, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_HIERARCHY, Permission.MANAGE_EMPLOYEES),
    ),
    # Emergency Contacts
    (PolicyResource.EMERGENCY_CONTACT, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_EMERGENCY_CONTACT, Permission.MANAGE_EMPLOYEES),
        own=(Permission.UPDATE_OWN_PROFILE, Permission.VIEW_OWN_EMERGENCY_CONTACT),
    ),
    (PolicyResource.EMERGENCY_CONTACT, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_EMERGENCY_CONTACT, Permission.MANAGE_EMPLOYEES),
        own=(Permission.VIEW_OWN_EMERGENCY_CONTACT,),
    ),
    (PolicyResource.EMERGENCY_CONTACT, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_EMERGENCY_CONTACT, Permission.MANAGE_EMPLOYEES),
        own=(Permission.VIEW_OWN_EMERGENCY_CONTACT,),
    ),
    (PolicyResource.EMERGENCY_CONTACT, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_EMERGENCY_CONTACT, Permission.MANAGE_EMPLOYEES),
        own=(Permission.UPDATE_OWN_PROFILE,),
    ),
    (PolicyResource.EMERGENCY_CONTACT, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_EMERGENCY_CONTACT, Permission.MANAGE_EMPLOYEES),
        own=(Permission.UPDATE_OWN_PROFILE,),
    ),
    # Shifts & Holidays
    (PolicyResource.SHIFT_PATTERN, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_SHIFT_PATTERN, Permission.MANAGE_SHIFT_PATTERNS),
    ),
    (PolicyResource.SHIFT_PATTERN, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_SHIFT_PATTERN, Permission.MANAGE_SHIFT_PATTERNS),
        own=(Permission.VIEW_OWN_SHIFT_ASSIGNMENT,),
    ),
    (PolicyResource.SHIFT_PATTERN, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_SHIFT_PATTERN, Permission.MANAGE_SHIFT_PATTERNS),
    ),
    (PolicyResource.SHIFT_PATTERN, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_SHIFT_PATTERN, Permission.MANAGE_SHIFT_PATTERNS),
    ),
    (PolicyResource.SHIFT_PATTERN, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_SHIFT_PATTERN, Permission.MANAGE_SHIFT_PATTERNS),
    ),
    (PolicyResource.SHIFT_ASSIGNMENT, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_SHIFT_ASSIGNMENT, Permission.MANAGE_SHIFT_ASSIGNMENTS),
    ),
    (PolicyResource.SHIFT_ASSIGNMENT, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_SHIFT_ASSIGNMENT, Permission.MANAGE_SHIFT_ASSIGNMENTS),
        team=(Permission.VIEW_TEAM_ATTENDANCE,),
        own=(Permission.VIEW_OWN_SHIFT_ASSIGNMENT,),
    ),
    (PolicyResource.SHIFT_ASSIGNMENT, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_SHIFT_ASSIGNMENT, Permission.MANAGE_SHIFT_ASSIGNMENTS),
        team=(Permission.VIEW_TEAM_ATTENDANCE,),
        own=(Permission.VIEW_OWN_SHIFT_ASSIGNMENT,),
    ),
    (PolicyResource.SHIFT_ASSIGNMENT, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_SHIFT_ASSIGNMENT, Permission.MANAGE_SHIFT_ASSIGNMENTS),
    ),
    (PolicyResource.SHIFT_ASSIGNMENT, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_SHIFT_ASSIGNMENT, Permission.MANAGE_SHIFT_ASSIGNMENTS),
    ),
    (PolicyResource.HOLIDAY, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_HOLIDAY, Permission.MANAGE_HOLIDAYS),
    ),
    (PolicyResource.HOLIDAY, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_HOLIDAY, Permission.MANAGE_HOLIDAYS),
    ),
    (PolicyResource.HOLIDAY, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_HOLIDAY, Permission.MANAGE_HOLIDAYS),
    ),
    (PolicyResource.HOLIDAY, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_HOLIDAY, Permission.MANAGE_HOLIDAYS),
    ),
    (PolicyResource.HOLIDAY, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_HOLIDAY, Permission.MANAGE_HOLIDAYS),
    ),
    # Attendance, Summary, Time Corrections & Overtime
    (PolicyResource.ATTENDANCE, PolicyAction.CLOCK_IN): _rule(
        broad=(Permission.MANAGE_ATTENDANCE,),
        own=(Permission.CLOCK_IN,),
    ),
    (PolicyResource.ATTENDANCE, PolicyAction.CLOCK_OUT): _rule(
        broad=(Permission.MANAGE_ATTENDANCE,),
        own=(Permission.CLOCK_OUT,),
    ),
    (PolicyResource.ATTENDANCE, PolicyAction.READ): _rule(
        broad=(
            Permission.VIEW_ALL_ATTENDANCE,
            Permission.VIEW_ATTENDANCE,
            Permission.MANAGE_ATTENDANCE,
        ),
        team=(Permission.VIEW_TEAM_ATTENDANCE,),
        own=(Permission.VIEW_OWN_ATTENDANCE,),
    ),
    (PolicyResource.ATTENDANCE, PolicyAction.LIST): _rule(
        broad=(
            Permission.VIEW_ALL_ATTENDANCE,
            Permission.VIEW_ATTENDANCE,
            Permission.MANAGE_ATTENDANCE,
        ),
        team=(Permission.VIEW_TEAM_ATTENDANCE,),
        own=(Permission.VIEW_OWN_ATTENDANCE,),
    ),
    (PolicyResource.ATTENDANCE, PolicyAction.UPDATE): _rule(
        broad=(Permission.MANAGE_ATTENDANCE,),
    ),
    (PolicyResource.ATTENDANCE, PolicyAction.DELETE): _rule(
        broad=(Permission.MANAGE_ATTENDANCE,),
    ),
    (PolicyResource.ATTENDANCE_SUMMARY, PolicyAction.READ): _rule(
        broad=(
            Permission.VIEW_ALL_ATTENDANCE,
            Permission.VIEW_ATTENDANCE,
            Permission.MANAGE_ATTENDANCE,
        ),
        team=(Permission.VIEW_TEAM_ATTENDANCE,),
        own=(Permission.VIEW_OWN_ATTENDANCE,),
    ),
    (PolicyResource.ATTENDANCE_SUMMARY, PolicyAction.LIST): _rule(
        broad=(
            Permission.VIEW_ALL_ATTENDANCE,
            Permission.VIEW_ATTENDANCE,
            Permission.MANAGE_ATTENDANCE,
        ),
        team=(Permission.VIEW_TEAM_ATTENDANCE,),
        own=(Permission.VIEW_OWN_ATTENDANCE,),
    ),
    (PolicyResource.ATTENDANCE_SUMMARY, PolicyAction.REFRESH): _rule(
        broad=(Permission.REFRESH_ATTENDANCE_SUMMARY, Permission.MANAGE_ATTENDANCE),
    ),
    (PolicyResource.TIME_CORRECTION, PolicyAction.CREATE): _rule(
        broad=(Permission.MANAGE_TIME_CORRECTION,),
        own=(Permission.CREATE_TIME_CORRECTION,),
    ),
    (PolicyResource.TIME_CORRECTION, PolicyAction.READ): _rule(
        broad=(Permission.MANAGE_TIME_CORRECTION, Permission.VIEW_ALL_ATTENDANCE),
        team=(Permission.VIEW_TEAM_ATTENDANCE, Permission.APPROVE_TIME_CORRECTION),
        own=(Permission.VIEW_TIME_CORRECTION,),
    ),
    (PolicyResource.TIME_CORRECTION, PolicyAction.LIST): _rule(
        broad=(Permission.MANAGE_TIME_CORRECTION, Permission.VIEW_ALL_ATTENDANCE),
        team=(Permission.VIEW_TEAM_ATTENDANCE, Permission.APPROVE_TIME_CORRECTION),
        own=(Permission.VIEW_TIME_CORRECTION,),
    ),
    (PolicyResource.TIME_CORRECTION, PolicyAction.UPDATE): _rule(
        broad=(Permission.MANAGE_TIME_CORRECTION,),
        own=(Permission.UPDATE_TIME_CORRECTION,),
    ),
    (PolicyResource.TIME_CORRECTION, PolicyAction.APPROVE): _rule(
        broad=(Permission.MANAGE_TIME_CORRECTION,),
        team=(Permission.APPROVE_TIME_CORRECTION,),
        forbid_self=True,
    ),
    (PolicyResource.TIME_CORRECTION, PolicyAction.REJECT): _rule(
        broad=(Permission.MANAGE_TIME_CORRECTION,),
        team=(Permission.APPROVE_TIME_CORRECTION,),
        forbid_self=True,
    ),
    (PolicyResource.TIME_CORRECTION, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_TIME_CORRECTION, Permission.MANAGE_TIME_CORRECTION),
    ),
    (PolicyResource.OVERTIME, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_ALL_OVERTIME, Permission.MANAGE_OVERTIME),
        team=(Permission.CREATE_OVERTIME_RECORD,),
    ),
    (PolicyResource.OVERTIME, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_ALL_OVERTIME_RECORDS, Permission.MANAGE_OVERTIME),
        team=(Permission.VIEW_TEAM_OVERTIME_RECORDS, Permission.VIEW_OVERTIME_RECORD),
        own=(Permission.VIEW_OWN_OVERTIME_RECORD,),
    ),
    (PolicyResource.OVERTIME, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_ALL_OVERTIME_RECORDS, Permission.MANAGE_OVERTIME),
        team=(Permission.VIEW_TEAM_OVERTIME_RECORDS, Permission.VIEW_OVERTIME_RECORD),
        own=(Permission.VIEW_OWN_OVERTIME_RECORD,),
    ),
    (PolicyResource.OVERTIME, PolicyAction.UPDATE): _rule(
        broad=(Permission.MANAGE_OVERTIME,),
        team=(Permission.UPDATE_OVERTIME_RECORD, Permission.UPDATE_OVERTIME),
    ),
    (PolicyResource.OVERTIME, PolicyAction.APPROVE): _rule(
        broad=(Permission.MANAGE_OVERTIME,),
        team=(Permission.APPROVE_OVERTIME, Permission.APPROVE_OVERTIME_RECORD),
        forbid_self=True,
    ),
    (PolicyResource.OVERTIME, PolicyAction.REJECT): _rule(
        broad=(Permission.MANAGE_OVERTIME,),
        team=(Permission.APPROVE_OVERTIME, Permission.APPROVE_OVERTIME_RECORD),
        forbid_self=True,
    ),
    (PolicyResource.OVERTIME, PolicyAction.DELETE): _rule(
        broad=(Permission.MANAGE_OVERTIME,),
        team=(Permission.DELETE_OVERTIME_RECORD, Permission.DELETE_OVERTIME),
    ),
    # Leave Policies, Balances, Requests & Workflows
    (PolicyResource.LEAVE_POLICY, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_LEAVE_POLICY, Permission.MANAGE_LEAVE_POLICIES),
    ),
    (PolicyResource.LEAVE_POLICY, PolicyAction.READ): _rule(
        broad=(
            Permission.VIEW_LEAVE_POLICY,
            Permission.MANAGE_LEAVE_POLICIES,
            Permission.VIEW_OWN_LEAVE_POLICY,
        ),
    ),
    (PolicyResource.LEAVE_POLICY, PolicyAction.LIST): _rule(
        broad=(
            Permission.VIEW_LEAVE_POLICY,
            Permission.MANAGE_LEAVE_POLICIES,
            Permission.VIEW_OWN_LEAVE_POLICY,
        ),
    ),
    (PolicyResource.LEAVE_POLICY, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_LEAVE_POLICY, Permission.MANAGE_LEAVE_POLICIES),
    ),
    (PolicyResource.LEAVE_POLICY, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_LEAVE_POLICY, Permission.MANAGE_LEAVE_POLICIES),
    ),
    (PolicyResource.LEAVE_BALANCE, PolicyAction.READ): _rule(
        broad=(Permission.MANAGE_LEAVE, Permission.UPDATE_LEAVE_BALANCE),
        team=(Permission.VIEW_TEAM_LEAVE_REQUESTS,),
        own=(Permission.VIEW_LEAVE_BALANCE, Permission.VIEW_OWN_LEAVE_BALANCE),
    ),
    (PolicyResource.LEAVE_BALANCE, PolicyAction.LIST): _rule(
        broad=(Permission.MANAGE_LEAVE, Permission.UPDATE_LEAVE_BALANCE),
        team=(Permission.VIEW_TEAM_LEAVE_REQUESTS,),
        own=(Permission.VIEW_LEAVE_BALANCE, Permission.VIEW_OWN_LEAVE_BALANCE),
    ),
    (PolicyResource.LEAVE_BALANCE, PolicyAction.UPDATE): _rule(
        broad=(Permission.UPDATE_LEAVE_BALANCE, Permission.MANAGE_LEAVE),
    ),
    (PolicyResource.LEAVE_REQUEST, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_ALL_LEAVE_REQUESTS, Permission.MANAGE_LEAVE),
        own=(Permission.CREATE_LEAVE_REQUEST, Permission.REQUEST_LEAVE),
    ),
    (PolicyResource.LEAVE_REQUEST, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_ALL_LEAVE_REQUESTS, Permission.MANAGE_LEAVE),
        team=(Permission.VIEW_TEAM_LEAVE_REQUESTS,),
        own=(Permission.VIEW_LEAVE_REQUEST, Permission.VIEW_OWN_LEAVE_REQUEST),
    ),
    (PolicyResource.LEAVE_REQUEST, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_ALL_LEAVE_REQUESTS, Permission.MANAGE_LEAVE),
        team=(Permission.VIEW_TEAM_LEAVE_REQUESTS,),
        own=(Permission.VIEW_LEAVE_REQUEST, Permission.VIEW_OWN_LEAVE_REQUEST),
    ),
    (PolicyResource.LEAVE_REQUEST, PolicyAction.UPDATE): _rule(
        broad=(Permission.MANAGE_LEAVE,),
        own=(Permission.UPDATE_LEAVE_REQUEST,),
    ),
    (PolicyResource.LEAVE_REQUEST, PolicyAction.DELETE): _rule(
        broad=(Permission.MANAGE_LEAVE,),
        own=(Permission.DELETE_LEAVE_REQUEST,),
    ),
    (PolicyResource.LEAVE_REQUEST, PolicyAction.APPROVE): _rule(
        broad=(Permission.MANAGE_LEAVE,),
        team=(Permission.APPROVE_LEAVE, Permission.APPROVE_LEAVE_REQUEST),
        forbid_self=True,
    ),
    (PolicyResource.LEAVE_REQUEST, PolicyAction.REJECT): _rule(
        broad=(Permission.MANAGE_LEAVE,),
        team=(Permission.REJECT_LEAVE,),
        forbid_self=True,
    ),
    (PolicyResource.LEAVE_WORKFLOW, PolicyAction.CREATE): _rule(
        broad=(Permission.MANAGE_WORKFLOWS,),
        team=(Permission.DEFINE_WORKFLOW,),
    ),
    (PolicyResource.LEAVE_WORKFLOW, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_WORKFLOWS, Permission.MANAGE_WORKFLOWS, Permission.MANAGE_LEAVE),
        team=(Permission.VIEW_LEAVE_APPROVAL,),
    ),
    (PolicyResource.LEAVE_WORKFLOW, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_WORKFLOWS, Permission.MANAGE_WORKFLOWS, Permission.MANAGE_LEAVE),
        team=(Permission.VIEW_LEAVE_APPROVAL,),
    ),
    (PolicyResource.LEAVE_WORKFLOW, PolicyAction.APPROVE): _rule(
        broad=(Permission.MANAGE_LEAVE, Permission.MANAGE_WORKFLOWS),
        team=(Permission.APPROVE_LEAVE, Permission.APPROVE_LEAVE_REQUEST),
        forbid_self=True,
    ),
    (PolicyResource.LEAVE_WORKFLOW, PolicyAction.REJECT): _rule(
        broad=(Permission.MANAGE_LEAVE, Permission.MANAGE_WORKFLOWS),
        team=(Permission.REJECT_LEAVE,),
        forbid_self=True,
    ),
    (PolicyResource.LEAVE_WORKFLOW, PolicyAction.DELETE): _rule(
        broad=(Permission.MANAGE_WORKFLOWS,),
    ),
    # System Logs & Reports
    (PolicyResource.SYSTEM_LOG, PolicyAction.CREATE): _rule(
        broad=(Permission.CREATE_LOGS,),
    ),
    (PolicyResource.SYSTEM_LOG, PolicyAction.READ): _rule(
        broad=(Permission.VIEW_LOGS,),
    ),
    (PolicyResource.SYSTEM_LOG, PolicyAction.LIST): _rule(
        broad=(Permission.VIEW_LOGS,),
    ),
    (PolicyResource.SYSTEM_LOG, PolicyAction.DELETE): _rule(
        broad=(Permission.DELETE_LOGS,),
    ),
    (PolicyResource.REPORT, PolicyAction.READ): _rule(
        broad=(Permission.GENERATE_COMPLIANCE_REPORTS,),
        team=(Permission.GENERATE_REPORTS,),
    ),
    (PolicyResource.REPORT, PolicyAction.EXPORT): _rule(
        broad=(Permission.GENERATE_COMPLIANCE_REPORTS,),
        team=(Permission.GENERATE_REPORTS,),
    ),
}


class CentralAuthorizationPolicy:
    """Central RBAC + ReBAC authorization policy engine.

    Evaluates tenant isolation, segregation of duties, RBAC permissions, and
    self/supervisor relationship rules from a single source of truth.
    """

    def __init__(
        self,
        rules: Mapping[tuple[PolicyResource, PolicyAction], PolicyRule] | None = None,
    ) -> None:
        self._rules: Mapping[tuple[PolicyResource, PolicyAction], PolicyRule] = (
            rules if rules is not None else DEFAULT_POLICY_RULES
        )

    @staticmethod
    def _coerce_action(action: PolicyAction | str) -> PolicyAction | None:
        if isinstance(action, PolicyAction):
            return action
        try:
            return PolicyAction(action.strip().lower())
        except ValueError:
            return None

    @staticmethod
    def _coerce_resource(resource: PolicyResource | str) -> PolicyResource | None:
        if isinstance(resource, PolicyResource):
            return resource
        try:
            return PolicyResource(resource.strip().lower())
        except ValueError:
            return None

    def evaluate(
        self,
        actor: ActorContext,
        action: PolicyAction | str,
        resource: PolicyResource | str,
        *,
        target_user_id: int | None = None,
        target_tenant_id: UUID | None = None,
    ) -> PolicyDecision:
        """Evaluate access and return a :class:`PolicyDecision` without raising."""
        # 1. Strict multi-tenant boundary check (applies even to super_admin).
        if target_tenant_id is not None and not actor.same_tenant(target_tenant_id):
            return PolicyDecision.deny("Cross-tenant access denied")

        parsed_action = self._coerce_action(action)
        parsed_resource = self._coerce_resource(resource)
        if parsed_action is None or parsed_resource is None:
            return PolicyDecision.deny(
                f"No authorization policy registered for {action!r} on {resource!r}"
            )

        rule = self._rules.get((parsed_resource, parsed_action))
        if rule is None:
            return PolicyDecision.deny(
                f"Action {parsed_action.value!r} is not permitted on {parsed_resource.value!r}"
            )

        # 2. Segregation of duties (cannot approve/reject own requests).
        if (
            rule.forbid_self_action
            and target_user_id is not None
            and actor.is_owner(target_user_id)
        ):
            return PolicyDecision.deny(
                f"Self-{parsed_action.value} is not permitted on {parsed_resource.value}"
            )

        # 3. Tenant-scoped super_admin wildcard.
        if actor.is_super_admin:
            return PolicyDecision.allow()

        # 4. Broad organization-wide RBAC permission.
        if rule.broad_permissions and actor.has_any_permission(rule.broad_permissions):
            return PolicyDecision.allow()

        # 5. Relationship-based (ReBAC) checks when targeting a specific user.
        if target_user_id is not None:
            if (
                rule.team_permissions
                and actor.has_any_permission(rule.team_permissions)
                and actor.supervises(target_user_id)
            ):
                return PolicyDecision.allow()
            if (
                rule.own_permissions
                and actor.has_any_permission(rule.own_permissions)
                and actor.is_owner(target_user_id)
            ):
                return PolicyDecision.allow()
            return PolicyDecision.deny(
                f"Not authorized to {parsed_action.value} {parsed_resource.value} "
                f"for target user {target_user_id}",
                required_permission=rule.primary_permission,
            )

        # 6. Collection / non-targeted actions (service filters rows by resolve_scope).
        if rule.team_permissions and actor.has_any_permission(rule.team_permissions):
            return PolicyDecision.allow()
        if rule.own_permissions and actor.has_any_permission(rule.own_permissions):
            return PolicyDecision.allow()

        return PolicyDecision.deny(
            f"Missing permission to {parsed_action.value} {parsed_resource.value}",
            required_permission=rule.primary_permission,
        )

    def authorize(
        self,
        actor: ActorContext,
        action: PolicyAction | str,
        resource: PolicyResource | str,
        *,
        target_user_id: int | None = None,
        target_tenant_id: UUID | None = None,
    ) -> PolicyDecision:
        """Enforce policy, raising :class:`AuthorizationError` on deny."""
        decision = self.evaluate(
            actor,
            action,
            resource,
            target_user_id=target_user_id,
            target_tenant_id=target_tenant_id,
        )
        if not decision.allowed:
            raise AuthorizationError(
                decision.reason or "Insufficient permissions to perform this action",
                required_permission=(
                    decision.required_permission.value
                    if decision.required_permission is not None
                    else None
                ),
            )
        return decision

    def resolve_scope(
        self,
        actor: ActorContext,
        action: PolicyAction | str,
        resource: PolicyResource | str,
    ) -> AccessScope:
        """Return the widest visibility scope (ALL/TEAM/OWN/NONE) for collection queries."""
        parsed_action = self._coerce_action(action)
        parsed_resource = self._coerce_resource(resource)
        if parsed_action is None or parsed_resource is None:
            return AccessScope.NONE
        rule = self._rules.get((parsed_resource, parsed_action))
        if rule is None:
            return AccessScope.NONE
        if actor.is_super_admin:
            return AccessScope.ALL
        if rule.broad_permissions and actor.has_any_permission(rule.broad_permissions):
            return AccessScope.ALL
        if rule.team_permissions and actor.has_any_permission(rule.team_permissions):
            return AccessScope.TEAM
        if rule.own_permissions and actor.has_any_permission(rule.own_permissions):
            return AccessScope.OWN
        return AccessScope.NONE

    def require_permissions(
        self,
        actor: ActorContext,
        permissions: Iterable[Permission],
        *,
        require_all: bool = False,
        target_tenant_id: UUID | None = None,
    ) -> None:
        """Check explicit permission set(s) with tenant isolation enforcement."""
        if target_tenant_id is not None and not actor.same_tenant(target_tenant_id):
            raise AuthorizationError("Cross-tenant access denied")
        perm_tuple = tuple(permissions)
        if not perm_tuple:
            return
        allowed = (
            actor.has_all_permissions(perm_tuple)
            if require_all
            else actor.has_any_permission(perm_tuple)
        )
        if not allowed:
            mode = "all of" if require_all else "one of"
            names = ", ".join(p.value for p in perm_tuple)
            raise AuthorizationError(
                f"Requires {mode}: {names}",
                required_permission=perm_tuple[0].value,
            )

"""Additional deterministic unit tests covering service update/delete/list branches."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from app.application.dto.onboarding import RegisterTenantCommand
from app.application.dto.organization import (
    CreateDepartmentCommand,
    CreateEmergencyContactCommand,
    CreateHierarchyCommand,
    CreateRoleCommand,
    CreateUserCommand,
    UpdateDepartmentCommand,
    UpdateEmergencyContactCommand,
    UpdateHierarchyCommand,
    UpdateRoleCommand,
    UpdateUserCommand,
)
from app.application.dto.workforce import (
    ApproveLeaveRequestCommand,
    ApproveOvertimeCommand,
    ApproveTimeCorrectionCommand,
    ClockCommand,
    CreateHolidayCommand,
    CreateLeavePolicyCommand,
    CreateLeaveRequestCommand,
    CreateOvertimeCommand,
    CreateShiftAssignmentCommand,
    CreateShiftPatternCommand,
    CreateTimeCorrectionCommand,
    DefineWorkflowStepsCommand,
    UpdateHolidayCommand,
    UpdateLeaveRequestCommand,
    UpdateOvertimeCommand,
    UpdateShiftAssignmentCommand,
    UpdateShiftPatternCommand,
    UpdateTimeCorrectionCommand,
    UpdateWorkflowStepCommand,
    WorkflowDecisionCommand,
    WorkflowStepInput,
)
from app.application.services import (
    AttendanceService,
    AuditService,
    DepartmentService,
    EmergencyContactService,
    HierarchyService,
    HolidayService,
    LeaveService,
    OnboardingService,
    OvertimeService,
    RoleService,
    ShiftService,
    SystemLogService,
    TimeCorrectionService,
    UserService,
)
from app.domain.enums import (
    CorrectionStatus,
    EmployeeType,
    LeaveRequestStatus,
    LeaveType,
    OvertimeStatus,
    Permission,
    PermissionGroup,
    RoleName,
    ShiftType,
    get_permissions_for_group,
)
from app.domain.exceptions import (
    AuthorizationError,
    BusinessRuleViolationError,
    ConflictError,
    NotFoundError,
)
from app.domain.policies import ActorContext
from tests.unit.identity.fakes import FakeClock, FakePasswordHasher, FakeTokenProvider
from tests.unit.workforce.fakes import InMemoryWorkforceStore, InMemoryWorkforceUnitOfWork


async def _env() -> dict[str, object]:
    store = InMemoryWorkforceStore()
    clock = FakeClock(datetime(2026, 8, 1, 9, 0, tzinfo=UTC))
    hasher = FakePasswordHasher()
    audit = AuditService(clock)
    uow_factory = lambda: InMemoryWorkforceUnitOfWork(store)  # noqa: E731

    onboarding = OnboardingService(
        uow_factory=uow_factory,
        password_hasher=hasher,
        token_provider=FakeTokenProvider(clock),
        clock=clock,
        audit_service=audit,
    )
    reg = await onboarding.register_tenant(
        RegisterTenantCommand(
            tenant_slug="covco",
            tenant_name="Coverage Co",
            admin_email="admin@covco.com",
            admin_password="AdminPassword123!",
            admin_first_name="Admin",
            admin_last_name="Root",
        )
    )
    tid = reg.tenant.tenant_id
    admin = ActorContext(
        user_id=reg.session.user.user_id,
        tenant_id=tid,
        roles=frozenset({RoleName.SUPER_ADMIN}),
        permissions=frozenset({Permission.ALL_PERMISSIONS}),
    )
    users = UserService(
        uow_factory=uow_factory, password_hasher=hasher, clock=clock, audit_service=audit
    )
    mgr = await users.create_user(
        admin,
        CreateUserCommand(
            email="mgr@covco.com",
            password="MgrPassword123!",
            first_name="M",
            last_name="One",
            department_id=reg.default_department_id,
        ),
    )
    emp = await users.create_user(
        admin,
        CreateUserCommand(
            email="emp@covco.com",
            password="EmpPassword123!",
            first_name="E",
            last_name="One",
            supervisor_id=mgr.user_id,
            department_id=reg.default_department_id,
        ),
    )
    return {
        "store": store,
        "clock": clock,
        "tid": tid,
        "dept_id": reg.default_department_id,
        "admin": admin,
        "manager": ActorContext(
            user_id=mgr.user_id,
            tenant_id=tid,
            roles=frozenset({RoleName.MANAGER}),
            permissions=get_permissions_for_group(PermissionGroup.MANAGER),
            subordinate_ids=frozenset({emp.user_id}),
        ),
        "emp": ActorContext(
            user_id=emp.user_id,
            tenant_id=tid,
            roles=frozenset({RoleName.EMPLOYEE}),
            permissions=get_permissions_for_group(PermissionGroup.EMPLOYEE),
        ),
        "users": users,
        "roles": RoleService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        "depts": DepartmentService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        "hierarchy": HierarchyService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        "contacts": EmergencyContactService(
            uow_factory=uow_factory, clock=clock, audit_service=audit
        ),
        "logs": SystemLogService(uow_factory=uow_factory),
        "shifts": ShiftService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        "holidays": HolidayService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        "attendance": AttendanceService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        "corrections": TimeCorrectionService(
            uow_factory=uow_factory, clock=clock, audit_service=audit
        ),
        "overtime": OvertimeService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        "leave": LeaveService(uow_factory=uow_factory, clock=clock, audit_service=audit),
    }


@pytest.mark.unit
async def test_org_services_crud_and_scoped_reads() -> None:
    env = await _env()
    admin: ActorContext = env["admin"]  # type: ignore[assignment]
    manager: ActorContext = env["manager"]  # type: ignore[assignment]
    emp: ActorContext = env["emp"]  # type: ignore[assignment]
    users: UserService = env["users"]  # type: ignore[assignment]
    roles: RoleService = env["roles"]  # type: ignore[assignment]
    depts: DepartmentService = env["depts"]  # type: ignore[assignment]
    hierarchy: HierarchyService = env["hierarchy"]  # type: ignore[assignment]
    contacts: EmergencyContactService = env["contacts"]  # type: ignore[assignment]
    logs: SystemLogService = env["logs"]  # type: ignore[assignment]

    # Users: get, own profile, list (ALL & TEAM), update
    assert (await users.get_user(admin, emp.user_id)).email == "emp@covco.com"
    assert (await users.get_own_profile(emp)).user_id == emp.user_id
    assert len(await users.list_users(admin)) == 3
    assert len(await users.list_users(manager)) == 2
    updated_u = await users.update_user(
        admin, emp.user_id, UpdateUserCommand(job_title="Staff Engineer")
    )
    assert updated_u.job_title == "Staff Engineer"

    # Departments: get, update, delete empty dept
    ops = await depts.create_department(admin, CreateDepartmentCommand(department_name="Ops"))
    assert (await depts.get_department(admin, ops.department_id)).department_name == "Ops"
    ops_upd = await depts.update_department(
        admin, ops.department_id, UpdateDepartmentCommand(location="Remote")
    )
    assert ops_upd.location == "Remote"
    await depts.delete_department(admin, ops.department_id)
    with pytest.raises(NotFoundError):
        await depts.get_department(admin, ops.department_id)

    # Roles: get, update, duplicate conflict
    all_roles = await roles.list_roles(admin)
    emp_role = next(r for r in all_roles if r.role_name == RoleName.EMPLOYEE)
    assert (await roles.get_role(admin, emp_role.role_id)).role_name == RoleName.EMPLOYEE
    upd_role = await roles.update_role(
        admin, emp_role.role_id, UpdateRoleCommand(description="Updated desc")
    )
    assert upd_role.description == "Updated desc"
    with pytest.raises(ConflictError):
        await roles.create_role(admin, CreateRoleCommand(role_name=RoleName.EMPLOYEE))

    # Hierarchy: get, list (ALL/TEAM/OWN), update
    h = await hierarchy.create_hierarchy(
        admin, CreateHierarchyCommand(employee_id=emp.user_id, supervisor_id=manager.user_id)
    )
    assert (await hierarchy.get_hierarchy(emp, h.hierarchy_id)).hierarchy_id == h.hierarchy_id
    assert len(await hierarchy.list_hierarchy(admin)) == 1
    assert len(await hierarchy.list_hierarchy(manager)) == 1
    assert len(await hierarchy.list_hierarchy(emp)) == 1
    h_upd = await hierarchy.update_hierarchy(admin, h.hierarchy_id, UpdateHierarchyCommand(level=2))
    assert h_upd.level == 2

    # Emergency contacts: get, list, update, delete
    c = await contacts.create_contact(
        emp,
        CreateEmergencyContactCommand(
            user_id=emp.user_id,
            contact_name="Jane",
            relationship="Sister",
            phone="+1 415-555-0190",
        ),
    )
    assert (await contacts.get_contact(emp, c.contact_id)).contact_name == "Jane"
    assert len(await contacts.list_contacts(emp)) == 1
    assert len(await contacts.list_contacts(admin, user_id=emp.user_id)) == 1
    c_upd = await contacts.update_contact(
        emp, c.contact_id, UpdateEmergencyContactCommand(is_primary=True)
    )
    assert c_upd.is_primary is True
    await contacts.delete_contact(emp, c.contact_id)

    # System logs: list & get
    log_rows = await logs.list_logs(admin, limit=10)
    assert log_rows
    assert (await logs.get_log(admin, log_rows[0].log_id)).log_id == log_rows[0].log_id


@pytest.mark.unit
async def test_workforce_services_update_delete_and_rejection_paths() -> None:
    env = await _env()
    clock: FakeClock = env["clock"]  # type: ignore[assignment]
    admin: ActorContext = env["admin"]  # type: ignore[assignment]
    manager: ActorContext = env["manager"]  # type: ignore[assignment]
    emp: ActorContext = env["emp"]  # type: ignore[assignment]
    shifts: ShiftService = env["shifts"]  # type: ignore[assignment]
    holidays: HolidayService = env["holidays"]  # type: ignore[assignment]
    attendance: AttendanceService = env["attendance"]  # type: ignore[assignment]
    corrections: TimeCorrectionService = env["corrections"]  # type: ignore[assignment]
    overtime: OvertimeService = env["overtime"]  # type: ignore[assignment]
    leave: LeaveService = env["leave"]  # type: ignore[assignment]

    # Shift patterns & assignments: get, update, list_my_shifts, list_assignments, delete
    p = await shifts.create_pattern(
        admin,
        CreateShiftPatternCommand(
            pattern_name="Flex",
            shift_type=ShiftType.FLEXIBLE,
            start_time=time(8, 0),
            end_time=time(16, 30),
            break_duration=30,
        ),
    )
    assert (await shifts.get_pattern(admin, p.pattern_id)).pattern_name == "Flex"
    p_upd = await shifts.update_pattern(
        admin, p.pattern_id, UpdateShiftPatternCommand(pattern_name="Flex Core")
    )
    assert p_upd.pattern_name == "Flex Core"

    asgn = await shifts.create_assignment(
        admin,
        CreateShiftAssignmentCommand(
            user_id=emp.user_id, pattern_id=p.pattern_id, effective_from=date(2026, 8, 1)
        ),
    )
    assert (
        await shifts.get_assignment(emp, asgn.assignment_id)
    ).assignment_id == asgn.assignment_id
    assert len(await shifts.list_my_shifts(emp)) == 1
    assert len(await shifts.list_assignments(manager)) == 1
    asgn_upd = await shifts.update_assignment(
        admin, asgn.assignment_id, UpdateShiftAssignmentCommand(effective_to=date(2026, 12, 31))
    )
    assert asgn_upd.effective_to == date(2026, 12, 31)
    await shifts.delete_assignment(admin, asgn.assignment_id)
    await shifts.delete_pattern(admin, p.pattern_id)

    # Holidays: get, update, delete
    hol = await holidays.create_holiday(
        admin, CreateHolidayCommand(holiday_name="Labor Day", holiday_date=date(2026, 9, 7))
    )
    assert (await holidays.get_holiday(emp, hol.holiday_id)).holiday_name == "Labor Day"
    hol_upd = await holidays.update_holiday(
        admin, hol.holiday_id, UpdateHolidayCommand(description="Public holiday")
    )
    assert hol_upd.description == "Public holiday"
    await holidays.delete_holiday(admin, hol.holiday_id)

    # Attendance history & corrections update/reject/delete
    att_in = await attendance.clock(emp, ClockCommand(action="clock_in"))
    clock.advance(timedelta(hours=10))
    await attendance.clock(emp, ClockCommand(action="clock_out"))
    assert len(await attendance.get_history(emp)) == 1
    assert len(await attendance.get_history(manager)) == 1
    assert len(await attendance.get_history(admin)) == 1
    with pytest.raises(AuthorizationError):
        await attendance.get_history(emp, user_id=manager.user_id)

    corr = await corrections.create_correction(
        emp,
        CreateTimeCorrectionCommand(
            attendance_id=att_in.attendance_id,
            corrected_clock_out=att_in.clock_in_time + timedelta(hours=10, minutes=30),
            reason="Late badge",
        ),
    )
    assert (
        await corrections.get_correction(emp, corr.correction_id)
    ).correction_id == corr.correction_id
    assert len(await corrections.list_corrections(manager)) == 1
    corr_upd = await corrections.update_correction(
        emp, corr.correction_id, UpdateTimeCorrectionCommand(reason="Updated reason")
    )
    assert corr_upd.reason == "Updated reason"
    corr_rej = await corrections.approve_or_reject(
        manager, corr.correction_id, ApproveTimeCorrectionCommand(approved=False)
    )
    assert corr_rej.status == CorrectionStatus.REJECTED
    await corrections.delete_correction(admin, corr.correction_id)

    # Overtime: get, list, update, reject, delete
    ot = await overtime.create_overtime(
        manager,
        CreateOvertimeCommand(
            attendance_id=att_in.attendance_id,
            overtime_hours=Decimal("1.50"),
            overtime_rate=Decimal("1.50"),
        ),
    )
    assert (await overtime.get_overtime(emp, ot.overtime_id)).overtime_id == ot.overtime_id
    assert len(await overtime.list_overtime(emp)) == 1
    ot_upd = await overtime.update_overtime(
        manager, ot.overtime_id, UpdateOvertimeCommand(overtime_hours=Decimal("1.00"))
    )
    assert ot_upd.overtime_amount == Decimal("1.50")
    ot_rej = await overtime.approve_or_reject(
        manager, ot.overtime_id, ApproveOvertimeCommand(approved=False, comments="Not pre-approved")
    )
    assert ot_rej.status == OvertimeStatus.REJECTED
    await overtime.delete_overtime(manager, ot.overtime_id)

    # Leave policy get/delete, request update/approve/delete, workflow step CRUD & reject
    pol = await leave.create_policy(
        admin,
        CreateLeavePolicyCommand(
            employee_type=EmployeeType.FULL_TIME,
            leave_type=LeaveType.CASUAL,
            annual_allocation=5,
            effective_from=date(2026, 1, 1),
        ),
    )
    assert (await leave.get_policy(emp, pol.policy_id)).leave_type == LeaveType.CASUAL

    req = await leave.create_request(
        emp,
        CreateLeaveRequestCommand(
            leave_type=LeaveType.CASUAL,
            start_date=date(2026, 10, 1),
            end_date=date(2026, 10, 2),
        ),
    )
    assert len(await leave.list_requests(emp)) == 1
    assert len(await leave.list_team_requests(manager)) == 1
    req_upd = await leave.update_request(
        emp, req.leave_id, UpdateLeaveRequestCommand(reason="Personal errand")
    )
    assert req_upd.reason == "Personal errand"

    steps = await leave.define_workflow_steps(
        manager,
        DefineWorkflowStepsCommand(
            leave_id=req.leave_id,
            steps=(WorkflowStepInput(approver_id=manager.user_id, level=1),),
        ),
    )
    step = steps[0]
    assert (
        await leave.get_workflow_step(manager, step.workflow_id)
    ).workflow_id == step.workflow_id
    assert len(await leave.list_workflow_steps(emp, req.leave_id)) == 1
    await leave.update_workflow_step(
        manager, step.workflow_id, UpdateWorkflowStepCommand(comments="Reviewing")
    )
    decided = await leave.decide_workflow_step(
        manager,
        WorkflowDecisionCommand(leave_id=req.leave_id, approved=False, comments="Busy week"),
    )
    assert decided.status == LeaveRequestStatus.REJECTED
    assert (await leave.get_request(emp, req.leave_id)).status == LeaveRequestStatus.REJECTED
    await leave.delete_workflow_step(admin, step.workflow_id)

    # Direct approve & cannot delete approved
    req2 = await leave.create_request(
        emp,
        CreateLeaveRequestCommand(
            leave_type=LeaveType.CASUAL,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 1),
        ),
    )
    req2_app = await leave.approve_or_reject_request(
        manager, req2.leave_id, ApproveLeaveRequestCommand(approved=True)
    )
    assert req2_app.status == LeaveRequestStatus.APPROVED
    with pytest.raises(BusinessRuleViolationError):
        await leave.delete_request(emp, req2.leave_id)

    await leave.delete_policy(admin, pol.policy_id)

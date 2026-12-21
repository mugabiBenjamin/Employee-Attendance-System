"""Unit tests for Phase 4 workforce services (shifts, holidays, attendance, leave)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from app.application.dto.onboarding import RegisterTenantCommand
from app.application.dto.organization import CreateUserCommand
from app.application.dto.workforce import (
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
    UpdateLeaveBalanceCommand,
    UpdateLeavePolicyCommand,
    WorkflowDecisionCommand,
    WorkflowStepInput,
)
from app.application.services import (
    AttendanceService,
    AuditService,
    HolidayService,
    LeaveService,
    OnboardingService,
    OvertimeService,
    ShiftService,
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
    OptimisticLockError,
)
from app.domain.policies import ActorContext
from tests.unit.phase2.fakes import FakeClock, FakePasswordHasher, FakeTokenProvider
from tests.unit.phase4.fakes import InMemoryWorkforceStore, InMemoryWorkforceUnitOfWork


async def _bootstrap_workforce() -> tuple[
    InMemoryWorkforceStore,
    FakeClock,
    UUID,
    ActorContext,
    ActorContext,
    ActorContext,
    ShiftService,
    HolidayService,
    AttendanceService,
    TimeCorrectionService,
    OvertimeService,
    LeaveService,
]:
    store = InMemoryWorkforceStore()
    clock = FakeClock(datetime(2026, 7, 1, 9, 0, tzinfo=UTC))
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
            tenant_slug="acme",
            tenant_name="Acme Corp",
            admin_email="hr@acme.com",
            admin_password="HrPassword123!",
            admin_first_name="Hannah",
            admin_last_name="HR",
        )
    )
    tid = reg.tenant.tenant_id
    admin_actor = ActorContext(
        user_id=reg.session.user.user_id,
        tenant_id=tid,
        roles=frozenset({RoleName.SUPER_ADMIN}),
        permissions=frozenset({Permission.ALL_PERMISSIONS}),
    )

    users = UserService(
        uow_factory=uow_factory, password_hasher=hasher, clock=clock, audit_service=audit
    )
    mgr = await users.create_user(
        admin_actor,
        CreateUserCommand(
            email="mgr@acme.com",
            password="MgrPassword123!",
            first_name="Mike",
            last_name="Manager",
            department_id=reg.default_department_id,
        ),
    )
    emp = await users.create_user(
        admin_actor,
        CreateUserCommand(
            email="emp@acme.com",
            password="EmpPassword123!",
            first_name="Ella",
            last_name="Employee",
            supervisor_id=mgr.user_id,
            department_id=reg.default_department_id,
        ),
    )

    manager_actor = ActorContext(
        user_id=mgr.user_id,
        tenant_id=tid,
        roles=frozenset({RoleName.MANAGER}),
        permissions=get_permissions_for_group(PermissionGroup.MANAGER),
        subordinate_ids=frozenset({emp.user_id}),
    )
    emp_actor = ActorContext(
        user_id=emp.user_id,
        tenant_id=tid,
        roles=frozenset({RoleName.EMPLOYEE}),
        permissions=get_permissions_for_group(PermissionGroup.EMPLOYEE),
    )

    return (
        store,
        clock,
        tid,
        admin_actor,
        manager_actor,
        emp_actor,
        ShiftService(
            uow_factory=uow_factory,
            clock=clock,
            audit_service=audit,
            require_active_shift_assignment=True,
        ),
        HolidayService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        AttendanceService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        TimeCorrectionService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        OvertimeService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        LeaveService(uow_factory=uow_factory, clock=clock, audit_service=audit),
    )


async def test_shift_overnight_overlap_and_delete_guards() -> None:
    _, _, _, admin, _, emp, shifts, _, _, _, _, _ = await _bootstrap_workforce()

    night = await shifts.create_pattern(
        admin,
        CreateShiftPatternCommand(
            pattern_name="Night Watch",
            shift_type=ShiftType.NIGHT,
            start_time=time(22, 0),
            end_time=time(6, 0),
            break_duration=30,
            is_overnight=True,
        ),
    )
    assert night.expected_hours == Decimal("7.50")

    a1 = await shifts.create_assignment(
        admin,
        CreateShiftAssignmentCommand(
            user_id=emp.user_id,
            pattern_id=night.pattern_id,
            effective_from=date(2026, 7, 1),
            effective_to=date(2026, 7, 31),
        ),
    )
    # Overlapping assignment rejected
    with pytest.raises(ConflictError):
        await shifts.create_assignment(
            admin,
            CreateShiftAssignmentCommand(
                user_id=emp.user_id,
                pattern_id=night.pattern_id,
                effective_from=date(2026, 7, 15),
            ),
        )
    # Pattern with active assignment cannot be deleted
    with pytest.raises(BusinessRuleViolationError):
        await shifts.delete_pattern(admin, night.pattern_id)
    # Sole active assignment protected when require_active_shift_assignment=True
    with pytest.raises(BusinessRuleViolationError):
        await shifts.delete_assignment(admin, a1.assignment_id)


async def test_clock_in_out_summary_refresh_time_correction_and_overtime_rules() -> None:
    (
        store,
        clock,
        _,
        admin,
        manager,
        emp,
        shifts,
        holidays,
        attendance,
        corrections,
        overtime,
        _,
    ) = await _bootstrap_workforce()

    day_pattern = await shifts.create_pattern(
        admin,
        CreateShiftPatternCommand(
            pattern_name="Core Day",
            shift_type=ShiftType.MORNING,
            start_time=time(9, 0),
            end_time=time(17, 30),
            break_duration=30,
        ),
    )
    await shifts.create_assignment(
        admin,
        CreateShiftAssignmentCommand(
            user_id=emp.user_id,
            pattern_id=day_pattern.pattern_id,
            effective_from=date(2026, 7, 1),
        ),
    )

    # Clock in at 09:00, clock out 10.5h later (19:30) with 30m break => 10.00h total, 2.00h OT
    in_rec = await attendance.clock(emp, ClockCommand(action="clock_in", location="HQ"))
    clock.advance(timedelta(hours=10, minutes=30))
    out_rec = await attendance.clock(emp, ClockCommand(action="clock_out"))
    assert out_rec.total_hours == Decimal("10.00")
    assert out_rec.overtime_hours == Decimal("2.00")

    # Refresh materialized view and read summary
    await attendance.refresh_summary(admin)
    assert store.summary_refresh_count == 1
    summaries = await attendance.list_summaries(emp)
    assert len(summaries) == 1
    assert summaries[0].total_hours == Decimal("10.00")

    # Time correction: amend clock_out to 20:30 (+1h => 11.00h total, 3.00h OT)
    # Uses ShiftPattern.start_time/end_time cleanly (never `date`)
    corr = await corrections.create_correction(
        emp,
        CreateTimeCorrectionCommand(
            attendance_id=in_rec.attendance_id,
            corrected_clock_out=in_rec.clock_in_time + timedelta(hours=11, minutes=30),
            reason="Badge reader lagged at exit",
        ),
    )
    assert corr.status == CorrectionStatus.UNDER_REVIEW

    # Self-approval denied by CentralAuthorizationPolicy
    with pytest.raises(AuthorizationError):
        await corrections.approve_or_reject(
            emp, corr.correction_id, ApproveTimeCorrectionCommand(approved=True)
        )

    approved_corr = await corrections.approve_or_reject(
        manager, corr.correction_id, ApproveTimeCorrectionCommand(approved=True)
    )
    assert approved_corr.status == CorrectionStatus.APPROVED
    updated_att = store.attendance_records[in_rec.attendance_id]
    assert updated_att.total_hours == Decimal("11.00")
    assert updated_att.overtime_hours == Decimal("3.00")

    # Overtime claim exceeding attendance.overtime_hours (3.00h) fails
    with pytest.raises(BusinessRuleViolationError):
        await overtime.create_overtime(
            manager,
            CreateOvertimeCommand(
                attendance_id=in_rec.attendance_id,
                overtime_hours=Decimal("4.00"),
                overtime_rate=Decimal("1.50"),
            ),
        )

    ot = await overtime.create_overtime(
        manager,
        CreateOvertimeCommand(
            attendance_id=in_rec.attendance_id,
            overtime_hours=Decimal("2.50"),
            overtime_rate=Decimal("2.00"),
            description="Release deployment",
        ),
    )
    assert ot.overtime_amount == Decimal("5.00")
    assert len(await overtime.list_team_overtime(manager)) == 1

    # Manager approves subordinate's overtime; approved overtime cannot be deleted
    ot_approved = await overtime.approve_or_reject(
        manager, ot.overtime_id, ApproveOvertimeCommand(approved=True)
    )
    assert ot_approved.status == OvertimeStatus.APPROVED
    with pytest.raises(BusinessRuleViolationError):
        await overtime.delete_overtime(admin, ot.overtime_id)

    # Holiday blocks overtime on that date
    await holidays.create_holiday(
        admin,
        CreateHolidayCommand(holiday_name="Company Day", holiday_date=date(2026, 7, 1)),
    )
    with pytest.raises(BusinessRuleViolationError):
        await overtime.create_overtime(
            manager,
            CreateOvertimeCommand(
                attendance_id=in_rec.attendance_id,
                overtime_hours=Decimal("0.50"),
            ),
        )


async def test_leave_policy_optimistic_lock_and_multilevel_sequential_workflow() -> None:
    (
        _,
        _,
        _,
        admin,
        manager,
        emp,
        _,
        holidays,
        _,
        _,
        _,
        leave,
    ) = await _bootstrap_workforce()

    # Create a FULL_TIME annual leave policy with max_consecutive_days=5 & 2 approval levels
    pol = await leave.create_policy(
        admin,
        CreateLeavePolicyCommand(
            employee_type=EmployeeType.FULL_TIME,
            leave_type=LeaveType.ANNUAL,
            annual_allocation=15,
            max_consecutive_days=5,
            approval_levels=2,
            effective_from=date(2026, 1, 1),
        ),
    )
    assert pol.version == 1

    # Stale policy version raises OptimisticLockError
    pol_v2 = await leave.update_policy(
        admin, pol.policy_id, UpdateLeavePolicyCommand(version=1, annual_allocation=18)
    )
    assert pol_v2.version == 2
    with pytest.raises(OptimisticLockError):
        await leave.update_policy(
            admin, pol.policy_id, UpdateLeavePolicyCommand(version=1, annual_allocation=20)
        )

    # Optimistic lock on LeaveBalance
    balances = await leave.get_user_balances(emp, emp.user_id, year=2026)
    annual_bal = next(b for b in balances if b.leave_type == LeaveType.ANNUAL)
    assert annual_bal.allocated_days == Decimal("18")
    with pytest.raises(OptimisticLockError):
        await leave.update_balance(
            admin,
            emp.user_id,
            LeaveType.ANNUAL,
            UpdateLeaveBalanceCommand(
                version=annual_bal.version + 99, year=2026, carried_forward=Decimal("2.00")
            ),
        )

    # Exceeding max_consecutive_days=5 rejected
    with pytest.raises(BusinessRuleViolationError):
        await leave.create_request(
            emp,
            CreateLeaveRequestCommand(
                leave_type=LeaveType.ANNUAL,
                start_date=date(2026, 8, 1),
                end_date=date(2026, 8, 7),
            ),
        )

    # Holiday inside leave range rejected
    await holidays.create_holiday(
        admin, CreateHolidayCommand(holiday_name="Summer Break", holiday_date=date(2026, 8, 12))
    )
    with pytest.raises(BusinessRuleViolationError):
        await leave.create_request(
            emp,
            CreateLeaveRequestCommand(
                leave_type=LeaveType.ANNUAL,
                start_date=date(2026, 8, 10),
                end_date=date(2026, 8, 13),
            ),
        )

    # Valid 3-day leave request
    req = await leave.create_request(
        emp,
        CreateLeaveRequestCommand(
            leave_type=LeaveType.ANNUAL,
            start_date=date(2026, 9, 1),
            end_date=date(2026, 9, 3),
            reason="Family trip",
        ),
    )
    assert req.days_requested == 3
    assert req.status == LeaveRequestStatus.UNDER_REVIEW

    # Live pending_days reflects the 3-day UNDER_REVIEW request
    bals_pending = await leave.get_user_balances(emp, emp.user_id, year=2026)
    annual_pending = next(b for b in bals_pending if b.leave_type == LeaveType.ANNUAL)
    assert annual_pending.pending_days == Decimal("3.00")

    # Define 2-level workflow: level 1 = manager, level 2 = admin
    steps = await leave.define_workflow_steps(
        manager,
        DefineWorkflowStepsCommand(
            leave_id=req.leave_id,
            steps=(
                WorkflowStepInput(approver_id=manager.user_id, level=1),
                WorkflowStepInput(approver_id=admin.user_id, level=2),
            ),
        ),
    )
    assert len(steps) == 2

    # Level 2 cannot approve before Level 1 (sequential progression enforced)
    with pytest.raises(BusinessRuleViolationError):
        await leave.decide_workflow_step(
            admin, WorkflowDecisionCommand(leave_id=req.leave_id, approved=True)
        )

    # Level 1 approves -> request still UNDER_REVIEW
    step1 = await leave.decide_workflow_step(
        manager, WorkflowDecisionCommand(leave_id=req.leave_id, approved=True, comments="OK L1")
    )
    assert step1.status == LeaveRequestStatus.APPROVED
    assert (await leave.get_request(emp, req.leave_id)).status == LeaveRequestStatus.UNDER_REVIEW

    # Level 2 approves -> request becomes APPROVED and balance deducts 3 days
    step2 = await leave.decide_workflow_step(
        admin, WorkflowDecisionCommand(leave_id=req.leave_id, approved=True, comments="OK L2")
    )
    assert step2.status == LeaveRequestStatus.APPROVED
    assert (await leave.get_request(emp, req.leave_id)).status == LeaveRequestStatus.APPROVED

    bals_after = await leave.get_user_balances(emp, emp.user_id, year=2026)
    annual_after = next(b for b in bals_after if b.leave_type == LeaveType.ANNUAL)
    assert annual_after.used_days == Decimal("3.00")
    assert annual_after.available_days == Decimal("15.00")

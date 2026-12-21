"""Unit tests for all 24 domain entities and their business-rule helpers."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from app.domain.entities import (
    AttendanceRecord,
    AttendanceSummary,
    Department,
    EmergencyContact,
    EmployeeHierarchy,
    EmployeeInvitation,
    Holiday,
    LeaveApprovalWorkflow,
    LeaveBalance,
    LeavePolicy,
    LeaveRequest,
    OvertimeRecord,
    PasswordResetToken,
    RefreshToken,
    Role,
    ShiftAssignment,
    ShiftPattern,
    SystemLog,
    Tenant,
    TimeCorrection,
    User,
    UserDepartment,
    UserRole,
    WebAuthnCredential,
)
from app.domain.enums import (
    AttendanceStatus,
    CorrectionStatus,
    EmployeeType,
    InvitationStatus,
    LeaveRequestStatus,
    LeaveType,
    OvertimeStatus,
    Permission,
    RoleName,
    ShiftType,
    SystemAction,
    TenantPlan,
)
from app.domain.exceptions import (
    AuthenticationError,
    BusinessRuleViolationError,
    OptimisticLockError,
    ValidationError,
)

NOW = datetime(2026, 6, 15, 9, 0, tzinfo=UTC)
TOKEN_HASH = "a" * 64


def test_tenant_and_user_entities() -> None:
    tid = uuid4()
    tenant = Tenant(tenant_id=tid, slug="Acme-Corp", name="Acme Corp", timezone="America/New_York")
    assert tenant.slug == "acme-corp"
    tenant.change_plan(TenantPlan.PRO, NOW)
    assert tenant.plan == TenantPlan.PRO
    tenant.deactivate(NOW)
    assert tenant.is_active is False
    assert tenant.deleted_at == NOW

    with pytest.raises(ValidationError):
        Tenant(tenant_id=tid, slug="-bad-", name="Bad")

    user = User(
        tenant_id=tid,
        user_id=10,
        email="Jane.Doe@Acme.com",
        password_hash="argon2id$hash",
        first_name="Jane",
        last_name="Doe",
        hire_date=date(2025, 1, 15),
        salary=Decimal("95000.00"),
    )
    assert user.email == "jane.doe@acme.com"
    assert user.full_name == "Jane Doe"
    user.record_login(NOW)
    assert user.last_login == NOW
    user.soft_delete(NOW)
    assert user.is_active is False

    with pytest.raises(ValidationError):
        User(
            tenant_id=tid,
            user_id=10,
            email="self@acme.com",
            password_hash="h",
            first_name="Self",
            last_name="Sup",
            hire_date=date(2025, 1, 1),
            supervisor_id=10,
        )


def test_role_and_organization_entities() -> None:
    tid = uuid4()
    role = Role(
        tenant_id=tid,
        role_id=1,
        role_name=RoleName.MANAGER,
        permissions={Permission.APPROVE_LEAVE.value: True, Permission.CLOCK_IN.value: False},
    )
    assert role.has_permission(Permission.APPROVE_LEAVE) is True
    assert role.has_permission(Permission.CLOCK_IN) is False
    assert role.enabled_permissions() == frozenset({Permission.APPROVE_LEAVE})

    super_role = Role(
        tenant_id=tid,
        role_name=RoleName.SUPER_ADMIN,
        permissions={Permission.ALL_PERMISSIONS.value: True},
    )
    assert super_role.has_permission(Permission.DELETE_LOGS) is True

    with pytest.raises(ValidationError):
        Role(tenant_id=tid, role_name=RoleName.EMPLOYEE, permissions={"not_real": True})

    ur = UserRole(tenant_id=tid, user_id=1, role_id=1)
    assert ur.is_active is True

    dept = Department(tenant_id=tid, department_name="Engineering", budget=Decimal("500000.00"))
    assert dept.department_name == "Engineering"
    ud = UserDepartment(tenant_id=tid, user_id=1, department_id=1, is_primary=True)
    assert ud.is_primary is True

    hierarchy = EmployeeHierarchy(
        tenant_id=tid,
        employee_id=2,
        supervisor_id=1,
        level=1,
        effective_from=date(2026, 1, 1),
    )
    assert hierarchy.is_effective_on(date(2026, 6, 15)) is True
    with pytest.raises(ValidationError):
        EmployeeHierarchy(
            tenant_id=tid, employee_id=1, supervisor_id=1, effective_from=date(2026, 1, 1)
        )

    contact = EmergencyContact(
        tenant_id=tid,
        user_id=2,
        contact_name="John Doe",
        relationship="Spouse",
        phone="+1 415-555-0100",
        alternate_phone="+1 415-555-0101",
        email="JOHN@example.com",
    )
    assert contact.email == "john@example.com"
    with pytest.raises(ValidationError):
        EmergencyContact(
            tenant_id=tid,
            user_id=2,
            contact_name="Dup",
            relationship="Spouse",
            phone="+1 415-555-0100",
            alternate_phone="+14155550100",
        )


def test_invitation_lifecycle() -> None:
    tid = uuid4()
    inv = EmployeeInvitation(
        tenant_id=tid,
        invitation_id=uuid4(),
        email="NewHire@Acme.com",
        token_hash=TOKEN_HASH,
        expires_at=NOW + timedelta(hours=72),
    )
    assert inv.can_accept(NOW) is True
    inv.mark_accepted(user_id=99, now=NOW + timedelta(hours=1))
    assert inv.status == InvitationStatus.ACCEPTED
    assert inv.accepted_user_id == 99

    with pytest.raises(BusinessRuleViolationError):
        inv.revoke(NOW + timedelta(hours=2))

    expired_inv = EmployeeInvitation(
        tenant_id=tid,
        invitation_id=uuid4(),
        email="late@acme.com",
        token_hash=TOKEN_HASH,
        expires_at=NOW - timedelta(minutes=1),
    )
    assert expired_inv.can_accept(NOW) is False
    with pytest.raises(BusinessRuleViolationError):
        expired_inv.mark_accepted(user_id=100, now=NOW)
    assert expired_inv.status == InvitationStatus.EXPIRED


def test_shift_and_holiday_entities() -> None:
    tid = uuid4()
    pattern = ShiftPattern(
        tenant_id=tid,
        pattern_id=1,
        pattern_name="Night Watch",
        shift_type=ShiftType.NIGHT,
        start_time=time(22, 0),
        end_time=time(6, 0),
        break_duration=30,
        is_overnight=True,
    )
    assert pattern.expected_hours == Decimal("7.50")

    a1 = ShiftAssignment(
        tenant_id=tid,
        user_id=1,
        pattern_id=1,
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 6, 30),
    )
    a2 = ShiftAssignment(
        tenant_id=tid,
        user_id=1,
        pattern_id=2,
        effective_from=date(2026, 6, 15),
    )
    assert a1.is_effective_on(date(2026, 3, 1)) is True
    assert a1.overlaps_with(a2) is True

    hol = Holiday(
        tenant_id=tid,
        holiday_name="Founders Day",
        holiday_date=date(2026, 7, 4),
        applies_to_all=False,
        department_id=5,
    )
    assert hol.year == 2026
    assert hol.applies_to_department(5) is True
    assert hol.applies_to_department(6) is False


def test_attendance_correction_and_overtime_entities() -> None:
    tid = uuid4()
    rec = AttendanceRecord(
        tenant_id=tid,
        attendance_id=1,
        user_id=5,
        date=date(2026, 6, 15),
        clock_in_time=NOW,
    )
    assert rec.is_clocked_out is False

    # 10 hours elapsed minus 30m break = 9.50h total, 1.50h overtime above 8.00h
    rec.clock_out(
        NOW + timedelta(hours=10),
        break_minutes=30,
        standard_hours=Decimal("8.00"),
        min_shift_hours=Decimal("4.00"),
    )
    assert rec.is_clocked_out is True
    assert rec.total_hours == Decimal("9.50")
    assert rec.overtime_hours == Decimal("1.50")

    with pytest.raises(BusinessRuleViolationError):
        rec.clock_out(NOW + timedelta(hours=11))

    short_rec = AttendanceRecord(
        tenant_id=tid, user_id=5, date=date(2026, 6, 16), clock_in_time=NOW
    )
    with pytest.raises(BusinessRuleViolationError):
        short_rec.clock_out(NOW + timedelta(hours=2), min_shift_hours=Decimal("4.00"))

    summary = AttendanceSummary(
        tenant_id=tid,
        user_id=5,
        attendance_summary_date=date(2026, 6, 15),
        status=AttendanceStatus.PRESENT,
        total_hours=Decimal("9.50"),
    )
    assert summary.total_hours == Decimal("9.50")

    corr = TimeCorrection(
        tenant_id=tid,
        attendance_id=1,
        user_id=5,
        reason="Forgot to badge out",
        corrected_clock_out=NOW + timedelta(hours=9),
    )
    corr.submit(NOW)
    with pytest.raises(BusinessRuleViolationError):
        corr.approve(approver_id=5, now=NOW)
    corr.approve(approver_id=1, now=NOW)
    assert corr.status == CorrectionStatus.APPROVED

    ot = OvertimeRecord(
        tenant_id=tid,
        attendance_id=1,
        user_id=5,
        date=date(2026, 6, 15),
        overtime_hours=Decimal("1.50"),
        overtime_rate=Decimal("2.00"),
    )
    assert ot.overtime_amount == Decimal("3.00")
    ot.approve(approver_id=1, now=NOW, comments="Approved release work")
    assert ot.status == OvertimeStatus.APPROVED

    with pytest.raises(ValidationError):
        OvertimeRecord(
            tenant_id=tid,
            attendance_id=1,
            user_id=5,
            date=date(2026, 6, 15),
            overtime_hours=Decimal("2.00"),
            overtime_rate=Decimal("1.50"),
            overtime_amount=Decimal("99.99"),
        )


def test_leave_entities_and_optimistic_locking() -> None:
    tid = uuid4()
    policy = LeavePolicy(
        tenant_id=tid,
        employee_type=EmployeeType.FULL_TIME,
        leave_type=LeaveType.ANNUAL,
        effective_from=date(2026, 1, 1),
        annual_allocation=20,
        max_consecutive_days=10,
    )
    assert policy.is_effective_on(date(2026, 6, 15)) is True
    policy.validate_consecutive_days(5)
    with pytest.raises(BusinessRuleViolationError):
        policy.validate_consecutive_days(11)

    bal = LeaveBalance(
        tenant_id=tid,
        user_id=5,
        leave_type=LeaveType.ANNUAL,
        year=2026,
        allocated_days=Decimal("15.00"),
        carried_forward=Decimal("2.00"),
        version=1,
    )
    assert bal.available_days == Decimal("17.00")

    with pytest.raises(OptimisticLockError):
        bal.deduct(Decimal("3.00"), expected_version=99)

    bal.deduct(Decimal("5.00"), expected_version=1, now=NOW)
    assert bal.used_days == Decimal("5.00")
    assert bal.available_days == Decimal("12.00")
    assert bal.version == 2

    with pytest.raises(BusinessRuleViolationError):
        bal.deduct(Decimal("20.00"), expected_version=2)

    bal.restore(Decimal("2.00"), now=NOW)
    assert bal.used_days == Decimal("3.00")
    assert bal.version == 3

    req = LeaveRequest(
        tenant_id=tid,
        leave_id=10,
        user_id=5,
        leave_type=LeaveType.ANNUAL,
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 5),
        days_requested=5,
    )
    assert req.date_range.inclusive_days == 5
    req.submit(NOW)
    assert req.status == LeaveRequestStatus.UNDER_REVIEW
    with pytest.raises(BusinessRuleViolationError):
        req.approve(approver_id=5, now=NOW)
    req.approve(approver_id=1, now=NOW)
    assert req.status == LeaveRequestStatus.APPROVED
    req.cancel(NOW)
    assert req.status == LeaveRequestStatus.CANCELLED

    wf = LeaveApprovalWorkflow(tenant_id=tid, leave_id=10, approver_id=1, level=1)
    wf.approve(NOW, comments="LGTM")
    assert wf.status == LeaveRequestStatus.APPROVED
    with pytest.raises(BusinessRuleViolationError):
        wf.reject(NOW)


def test_audit_and_auth_entities() -> None:
    tid = uuid4()
    log = SystemLog(tenant_id=tid, action=SystemAction.LOGIN, user_id=5, table_affected="users")
    assert log.action == SystemAction.LOGIN

    rt = RefreshToken(
        tenant_id=tid,
        token_id=uuid4(),
        user_id=5,
        family_id=uuid4(),
        token_hash=TOKEN_HASH,
        expires_at=NOW + timedelta(days=7),
    )
    assert rt.is_active(NOW) is True
    next_id = uuid4()
    rt.revoke(NOW, replaced_by=next_id)
    assert rt.is_revoked is True
    assert rt.is_active(NOW) is False
    assert rt.replaced_by_token_id == next_id

    reset = PasswordResetToken(
        tenant_id=tid,
        reset_id=uuid4(),
        user_id=5,
        token_hash=TOKEN_HASH,
        expires_at=NOW + timedelta(minutes=30),
    )
    assert reset.is_usable(NOW) is True
    reset.mark_used(NOW + timedelta(minutes=5))
    assert reset.is_used is True
    with pytest.raises(BusinessRuleViolationError):
        reset.mark_used(NOW + timedelta(minutes=6))

    cred = WebAuthnCredential(
        tenant_id=tid,
        credential_id=uuid4(),
        user_id=5,
        webauthn_credential_id=b"\x01\x02\x03",
        public_key=b"\x04\x05\x06",
        sign_count=5,
        transports=("internal",),
    )
    cred.record_assertion(6, NOW)
    assert cred.sign_count == 6
    with pytest.raises(AuthenticationError) as exc_info:
        cred.record_assertion(6, NOW)
    assert exc_info.value.code == "webauthn_cloned_authenticator"

    cred.revoke(NOW)
    with pytest.raises(AuthenticationError):
        cred.record_assertion(7, NOW)

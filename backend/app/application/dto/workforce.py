"""Strict allow-listed DTOs for Phase 4 workforce domains (shifts, holidays, attendance, leave)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from app.domain.enums import (
    AttendanceStatus,
    CorrectionStatus,
    EmployeeType,
    LeaveRequestStatus,
    LeaveType,
    OvertimeStatus,
    ShiftType,
)
from app.domain.exceptions import ValidationError
from app.domain.sanitization import (
    sanitize_optional_http_url,
    sanitize_optional_text,
    sanitize_required_text,
)
from app.domain.value_objects import DateRange, ShiftWindow

_UNSET: Any = object()


# ======================================================================
# Shifts
# ======================================================================


@dataclass(frozen=True, slots=True)
class CreateShiftPatternCommand:
    pattern_name: str
    shift_type: ShiftType
    start_time: time
    end_time: time
    break_duration: int = 0
    is_overnight: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "pattern_name",
            sanitize_required_text(
                self.pattern_name, field="pattern_name", max_length=100
            ),
        )
        _ = ShiftWindow(
            start_time=self.start_time,
            end_time=self.end_time,
            is_overnight=self.is_overnight,
            break_duration_minutes=self.break_duration,
        )


@dataclass(frozen=True, slots=True)
class UpdateShiftPatternCommand:
    pattern_name: str | None = None
    shift_type: ShiftType | None = None
    start_time: time | None = None
    end_time: time | None = None
    break_duration: int | None = None
    is_overnight: bool | None = None

    def __post_init__(self) -> None:
        if self.pattern_name is not None:
            object.__setattr__(
                self,
                "pattern_name",
                sanitize_required_text(
                    self.pattern_name, field="pattern_name", max_length=100
                ),
            )


@dataclass(frozen=True, slots=True)
class ShiftPatternDTO:
    pattern_id: int
    tenant_id: UUID
    pattern_name: str
    shift_type: ShiftType
    start_time: time
    end_time: time
    break_duration: int
    is_overnight: bool
    expected_hours: Decimal
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class CreateShiftAssignmentCommand:
    user_id: int
    pattern_id: int
    effective_from: date
    effective_to: date | None = None

    def __post_init__(self) -> None:
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValidationError(
                "effective_to must be on or after effective_from", field="effective_to"
            )


@dataclass(frozen=True, slots=True)
class UpdateShiftAssignmentCommand:
    pattern_id: int | None = None
    effective_from: date | None = None
    effective_to: date | None = _UNSET


@dataclass(frozen=True, slots=True)
class ShiftAssignmentDTO:
    assignment_id: int
    tenant_id: UUID
    user_id: int
    pattern_id: int
    effective_from: date
    effective_to: date | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


# ======================================================================
# Holidays
# ======================================================================


@dataclass(frozen=True, slots=True)
class CreateHolidayCommand:
    holiday_name: str
    holiday_date: date
    description: str | None = None
    is_recurring: bool = False
    applies_to_all: bool = True
    department_id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "holiday_name",
            sanitize_required_text(self.holiday_name, field="holiday_name", max_length=100),
        )
        object.__setattr__(
            self,
            "description",
            sanitize_optional_text(
                self.description, field="description", max_length=255, multiline=True
            ),
        )
        if not self.applies_to_all and self.department_id is None:
            raise ValidationError(
                "department_id is required when applies_to_all is False",
                field="department_id",
            )


@dataclass(frozen=True, slots=True)
class UpdateHolidayCommand:
    holiday_name: str | None = None
    holiday_date: date | None = None
    description: str | None = _UNSET
    is_recurring: bool | None = None
    applies_to_all: bool | None = None
    department_id: int | None = _UNSET

    def __post_init__(self) -> None:
        if self.holiday_name is not None:
            object.__setattr__(
                self,
                "holiday_name",
                sanitize_required_text(
                    self.holiday_name, field="holiday_name", max_length=100
                ),
            )
        if self.description is not _UNSET:
            object.__setattr__(
                self,
                "description",
                sanitize_optional_text(
                    self.description, field="description", max_length=255, multiline=True
                ),
            )


@dataclass(frozen=True, slots=True)
class HolidayDTO:
    holiday_id: int
    tenant_id: UUID
    holiday_name: str
    holiday_date: date
    year: int
    description: str | None
    is_recurring: bool
    applies_to_all: bool
    department_id: int | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


# ======================================================================
# Attendance, Summary, Time Corrections & Overtime
# ======================================================================


@dataclass(frozen=True, slots=True)
class ClockCommand:
    action: Literal["clock_in", "clock_out"]
    location: str | None = None
    break_duration: int | None = None
    target_user_id: int | None = None

    def __post_init__(self) -> None:
        if self.action not in {"clock_in", "clock_out"}:
            raise ValidationError("action must be 'clock_in' or 'clock_out'", field="action")
        if self.break_duration is not None and self.break_duration < 0:
            raise ValidationError("break_duration cannot be negative", field="break_duration")
        object.__setattr__(
            self,
            "location",
            sanitize_optional_text(self.location, field="location", max_length=255),
        )


@dataclass(frozen=True, slots=True)
class AttendanceRecordDTO:
    attendance_id: int
    tenant_id: UUID
    user_id: int
    date: date
    clock_in_time: datetime
    clock_out_time: datetime | None
    break_duration: int
    total_hours: Decimal | None
    overtime_hours: Decimal
    status: AttendanceStatus
    ip_address: str | None
    location: str | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class AttendanceSummaryDTO:
    tenant_id: UUID
    user_id: int
    attendance_summary_date: date
    employee_id: str | None
    full_name: str | None
    department_name: str | None
    status: AttendanceStatus | None
    total_hours: Decimal | None
    overtime_hours: Decimal | None
    clock_in_time: datetime | None
    clock_out_time: datetime | None
    supervisor_id: int | None
    supervisor_name: str | None


@dataclass(frozen=True, slots=True)
class CreateTimeCorrectionCommand:
    attendance_id: int
    reason: str
    corrected_clock_in: datetime | None = None
    corrected_clock_out: datetime | None = None
    submit: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "reason",
            sanitize_required_text(
                self.reason, field="reason", max_length=2000, multiline=True
            ),
        )
        if self.corrected_clock_in is None and self.corrected_clock_out is None:
            raise ValidationError(
                "At least one of corrected_clock_in or corrected_clock_out is required",
                field="corrected_clock_in",
            )
        if (
            self.corrected_clock_in is not None
            and self.corrected_clock_out is not None
            and self.corrected_clock_out <= self.corrected_clock_in
        ):
            raise ValidationError(
                "corrected_clock_out must be after corrected_clock_in",
                field="corrected_clock_out",
            )


@dataclass(frozen=True, slots=True)
class UpdateTimeCorrectionCommand:
    reason: str | None = None
    corrected_clock_in: datetime | None = _UNSET
    corrected_clock_out: datetime | None = _UNSET

    def __post_init__(self) -> None:
        if self.reason is not None:
            object.__setattr__(
                self,
                "reason",
                sanitize_required_text(
                    self.reason, field="reason", max_length=2000, multiline=True
                ),
            )


@dataclass(frozen=True, slots=True)
class ApproveTimeCorrectionCommand:
    approved: bool = True


@dataclass(frozen=True, slots=True)
class TimeCorrectionDTO:
    correction_id: int
    tenant_id: UUID
    attendance_id: int
    user_id: int
    original_clock_in: datetime | None
    original_clock_out: datetime | None
    corrected_clock_in: datetime | None
    corrected_clock_out: datetime | None
    reason: str
    status: CorrectionStatus
    approved_by: int | None
    approved_at: datetime | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class CreateOvertimeCommand:
    attendance_id: int
    overtime_hours: Decimal
    overtime_rate: Decimal = Decimal("1.50")
    description: str | None = None
    user_id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "description",
            sanitize_optional_text(
                self.description, field="description", max_length=255, multiline=True
            ),
        )
        if self.overtime_hours <= Decimal("0"):
            raise ValidationError("overtime_hours must be > 0", field="overtime_hours")
        if self.overtime_rate <= Decimal("0"):
            raise ValidationError("overtime_rate must be > 0", field="overtime_rate")


@dataclass(frozen=True, slots=True)
class UpdateOvertimeCommand:
    overtime_hours: Decimal | None = None
    overtime_rate: Decimal | None = None
    description: str | None = _UNSET

    def __post_init__(self) -> None:
        if self.description is not _UNSET:
            object.__setattr__(
                self,
                "description",
                sanitize_optional_text(
                    self.description, field="description", max_length=255, multiline=True
                ),
            )
        if self.overtime_hours is not None and self.overtime_hours <= Decimal("0"):
            raise ValidationError("overtime_hours must be > 0", field="overtime_hours")
        if self.overtime_rate is not None and self.overtime_rate <= Decimal("0"):
            raise ValidationError("overtime_rate must be > 0", field="overtime_rate")


@dataclass(frozen=True, slots=True)
class ApproveOvertimeCommand:
    approved: bool = True
    comments: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "comments",
            sanitize_optional_text(
                self.comments, field="comments", max_length=255, multiline=True
            ),
        )


@dataclass(frozen=True, slots=True)
class OvertimeRecordDTO:
    overtime_id: int
    tenant_id: UUID
    attendance_id: int
    user_id: int
    date: date
    overtime_hours: Decimal
    overtime_rate: Decimal
    overtime_amount: Decimal | None
    description: str | None
    status: OvertimeStatus
    comments: str | None
    approved_by: int | None
    approved_at: datetime | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


# ======================================================================
# Leave Policies, Balances, Requests & Multi-Level Workflows
# ======================================================================


@dataclass(frozen=True, slots=True)
class CreateLeavePolicyCommand:
    employee_type: EmployeeType
    leave_type: LeaveType
    annual_allocation: int
    effective_from: date
    carry_forward_limit: int = 0
    max_consecutive_days: int | None = None
    requires_approval: bool = True
    approval_levels: int = 1
    accrual_rate: Decimal = Decimal("0.00")
    effective_to: date | None = None

    def __post_init__(self) -> None:
        if self.annual_allocation < 0:
            raise ValidationError("annual_allocation cannot be negative", field="annual_allocation")
        if self.carry_forward_limit < 0:
            raise ValidationError(
                "carry_forward_limit cannot be negative", field="carry_forward_limit"
            )
        if self.max_consecutive_days is not None and self.max_consecutive_days <= 0:
            raise ValidationError(
                "max_consecutive_days must be positive", field="max_consecutive_days"
            )
        if not (1 <= self.approval_levels <= 5):
            raise ValidationError("approval_levels must be 1-5", field="approval_levels")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValidationError(
                "effective_to must be on or after effective_from", field="effective_to"
            )


@dataclass(frozen=True, slots=True)
class UpdateLeavePolicyCommand:
    version: int
    annual_allocation: int | None = None
    carry_forward_limit: int | None = None
    max_consecutive_days: int | None = _UNSET
    requires_approval: bool | None = None
    approval_levels: int | None = None
    accrual_rate: Decimal | None = None
    effective_to: date | None = _UNSET

    def __post_init__(self) -> None:
        if self.version < 1:
            raise ValidationError("version must be >= 1", field="version")


@dataclass(frozen=True, slots=True)
class LeavePolicyDTO:
    policy_id: int
    tenant_id: UUID
    employee_type: EmployeeType
    leave_type: LeaveType
    annual_allocation: int
    carry_forward_limit: int
    max_consecutive_days: int | None
    requires_approval: bool
    approval_levels: int
    accrual_rate: Decimal
    effective_from: date
    effective_to: date | None
    version: int
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class UpdateLeaveBalanceCommand:
    version: int
    year: int | None = None
    allocated_days: Decimal | None = None
    used_days: Decimal | None = None
    carried_forward: Decimal | None = None

    def __post_init__(self) -> None:
        if self.version < 1:
            raise ValidationError("version must be >= 1", field="version")
        if self.allocated_days is not None and self.allocated_days < Decimal("0"):
            raise ValidationError("allocated_days cannot be negative", field="allocated_days")
        if self.used_days is not None and self.used_days < Decimal("0"):
            raise ValidationError("used_days cannot be negative", field="used_days")
        if self.carried_forward is not None and self.carried_forward < Decimal("0"):
            raise ValidationError("carried_forward cannot be negative", field="carried_forward")


@dataclass(frozen=True, slots=True)
class LeaveBalanceDTO:
    balance_id: int
    tenant_id: UUID
    user_id: int
    leave_type: LeaveType
    year: int
    allocated_days: Decimal
    used_days: Decimal
    carried_forward: Decimal
    pending_days: Decimal
    available_days: Decimal
    version: int
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class CreateLeaveRequestCommand:
    leave_type: LeaveType
    start_date: date
    end_date: date
    reason: str | None = None
    attachment_url: str | None = None
    user_id: int | None = None
    submit: bool = True

    def __post_init__(self) -> None:
        _ = DateRange(start_date=self.start_date, end_date=self.end_date)
        object.__setattr__(
            self,
            "reason",
            sanitize_optional_text(
                self.reason, field="reason", max_length=2000, multiline=True
            ),
        )
        object.__setattr__(
            self,
            "attachment_url",
            sanitize_optional_http_url(
                self.attachment_url, field="attachment_url", max_length=500
            ),
        )


@dataclass(frozen=True, slots=True)
class UpdateLeaveRequestCommand:
    start_date: date | None = None
    end_date: date | None = None
    reason: str | None = _UNSET
    attachment_url: str | None = _UNSET

    def __post_init__(self) -> None:
        if self.reason is not _UNSET:
            object.__setattr__(
                self,
                "reason",
                sanitize_optional_text(
                    self.reason, field="reason", max_length=2000, multiline=True
                ),
            )
        if self.attachment_url is not _UNSET:
            object.__setattr__(
                self,
                "attachment_url",
                sanitize_optional_http_url(
                    self.attachment_url, field="attachment_url", max_length=500
                ),
            )


@dataclass(frozen=True, slots=True)
class ApproveLeaveRequestCommand:
    approved: bool = True
    comments: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "comments",
            sanitize_optional_text(
                self.comments, field="comments", max_length=2000, multiline=True
            ),
        )


@dataclass(frozen=True, slots=True)
class LeaveRequestDTO:
    leave_id: int
    tenant_id: UUID
    user_id: int
    leave_type: LeaveType
    start_date: date
    end_date: date
    days_requested: int
    reason: str | None
    status: LeaveRequestStatus
    approved_by: int | None
    approved_at: datetime | None
    comments: str | None
    attachment_url: str | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class WorkflowStepInput:
    approver_id: int
    level: int

    def __post_init__(self) -> None:
        if not (1 <= self.level <= 5):
            raise ValidationError("Workflow level must be between 1 and 5", field="level")


@dataclass(frozen=True, slots=True)
class DefineWorkflowStepsCommand:
    leave_id: int
    steps: tuple[WorkflowStepInput, ...]

    def __post_init__(self) -> None:
        if not self.steps:
            raise ValidationError("At least one workflow step is required", field="steps")
        if len(self.steps) > 5:
            raise ValidationError("Maximum 5 approval workflow levels allowed", field="steps")


@dataclass(frozen=True, slots=True)
class WorkflowDecisionCommand:
    leave_id: int
    approved: bool = True
    comments: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "comments",
            sanitize_optional_text(
                self.comments, field="comments", max_length=2000, multiline=True
            ),
        )


@dataclass(frozen=True, slots=True)
class UpdateWorkflowStepCommand:
    approver_id: int | None = None
    comments: str | None = _UNSET

    def __post_init__(self) -> None:
        if self.comments is not _UNSET:
            object.__setattr__(
                self,
                "comments",
                sanitize_optional_text(
                    self.comments, field="comments", max_length=2000, multiline=True
                ),
            )


@dataclass(frozen=True, slots=True)
class LeaveApprovalWorkflowDTO:
    workflow_id: int
    tenant_id: UUID
    leave_id: int
    approver_id: int
    level: int
    status: LeaveRequestStatus
    comments: str | None
    action_taken_at: datetime | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None

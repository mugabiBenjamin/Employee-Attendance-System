"""Attendance, summary read model, time correction, and overtime entities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from app.domain.enums import AttendanceStatus, CorrectionStatus, OvertimeStatus
from app.domain.exceptions import BusinessRuleViolationError, ValidationError
from app.domain.sanitization import sanitize_optional_text, sanitize_required_text

_TWO_DP = Decimal("0.01")


@dataclass(slots=True)
class AttendanceRecord:
    """Daily employee clock-in / clock-out attendance record."""

    tenant_id: UUID
    user_id: int
    date: date
    clock_in_time: datetime
    attendance_id: int | None = None
    clock_out_time: datetime | None = None
    break_duration: int = 0
    total_hours: Decimal | None = None
    overtime_hours: Decimal = Decimal("0.00")
    status: AttendanceStatus = AttendanceStatus.PRESENT
    ip_address: str | None = None
    location: str | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.location = sanitize_optional_text(self.location, field="location", max_length=255)
        if self.break_duration < 0:
            raise ValidationError("break_duration cannot be negative", field="break_duration")
        if self.clock_out_time is not None and self.clock_out_time <= self.clock_in_time:
            raise ValidationError(
                "clock_out_time must be after clock_in_time", field="clock_out_time"
            )
        if self.total_hours is not None and self.total_hours < Decimal("0"):
            raise ValidationError("total_hours cannot be negative", field="total_hours")
        if self.overtime_hours < Decimal("0"):
            raise ValidationError("overtime_hours cannot be negative", field="overtime_hours")
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted attendance record cannot have is_active=True", field="is_active"
            )

    @property
    def is_clocked_out(self) -> bool:
        """Return True when the employee has already clocked out."""
        return self.clock_out_time is not None

    def clock_out(
        self,
        at: datetime,
        *,
        break_minutes: int | None = None,
        standard_hours: Decimal = Decimal("8.00"),
        min_shift_hours: Decimal = Decimal("0.00"),
    ) -> None:
        """Close an open attendance record and compute total and overtime hours."""
        if self.clock_out_time is not None:
            raise BusinessRuleViolationError("Attendance record is already clocked out")
        if at <= self.clock_in_time:
            raise ValidationError(
                "clock_out_time must be strictly after clock_in_time", field="clock_out_time"
            )

        effective_break = self.break_duration if break_minutes is None else break_minutes
        if effective_break < 0:
            raise ValidationError("break_minutes cannot be negative", field="break_duration")

        elapsed_seconds = Decimal(str((at - self.clock_in_time).total_seconds()))
        net_seconds = max(Decimal("0"), elapsed_seconds - Decimal(effective_break * 60))
        computed_hours = (net_seconds / Decimal("3600")).quantize(_TWO_DP, rounding=ROUND_HALF_UP)

        if computed_hours < min_shift_hours:
            raise BusinessRuleViolationError(
                f"Worked duration ({computed_hours}h) is below minimum shift "
                f"duration ({min_shift_hours}h)"
            )

        overtime = max(Decimal("0.00"), computed_hours - standard_hours).quantize(
            _TWO_DP,
            rounding=ROUND_HALF_UP,
        )
        self.clock_out_time = at
        self.break_duration = effective_break
        self.total_hours = computed_hours
        self.overtime_hours = overtime
        self.updated_at = at


@dataclass(frozen=True, slots=True)
class AttendanceSummary:
    """Read-only projection backed by the ``attendance_summary`` materialized view."""

    tenant_id: UUID
    user_id: int
    attendance_summary_date: date
    employee_id: str | None = None
    full_name: str | None = None
    department_name: str | None = None
    status: AttendanceStatus | None = None
    total_hours: Decimal | None = None
    overtime_hours: Decimal | None = None
    clock_in_time: datetime | None = None
    clock_out_time: datetime | None = None
    supervisor_id: int | None = None
    supervisor_name: str | None = None
    is_active: bool = True
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(slots=True)
class TimeCorrection:
    """Employee request to amend clock-in and/or clock-out timestamps."""

    tenant_id: UUID
    attendance_id: int
    user_id: int
    reason: str
    correction_id: int | None = None
    original_clock_in: datetime | None = None
    original_clock_out: datetime | None = None
    corrected_clock_in: datetime | None = None
    corrected_clock_out: datetime | None = None
    status: CorrectionStatus = CorrectionStatus.DRAFT
    approved_by: int | None = None
    approved_at: datetime | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.reason = sanitize_required_text(
            self.reason, field="reason", max_length=2000, multiline=True
        )
        if self.corrected_clock_in is None and self.corrected_clock_out is None:
            raise ValidationError(
                "At least one of corrected_clock_in or corrected_clock_out must be provided",
                field="corrected_clock_in",
            )
        if (
            self.corrected_clock_in is not None
            and self.corrected_clock_out is not None
            and self.corrected_clock_out <= self.corrected_clock_in
        ):
            raise ValidationError(
                "corrected_clock_out must be strictly after corrected_clock_in",
                field="corrected_clock_out",
            )
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted time correction cannot have is_active=True", field="is_active"
            )

    def submit(self, now: datetime) -> None:
        """Move a draft correction into review."""
        if self.status != CorrectionStatus.DRAFT:
            raise BusinessRuleViolationError(
                f"Cannot submit correction in status {self.status.value!r}"
            )
        self.status = CorrectionStatus.UNDER_REVIEW
        self.updated_at = now

    def approve(self, approver_id: int, now: datetime) -> None:
        """Approve a pending time correction."""
        if self.status != CorrectionStatus.UNDER_REVIEW:
            raise BusinessRuleViolationError(
                f"Cannot approve correction in status {self.status.value!r}"
            )
        if approver_id == self.user_id:
            raise BusinessRuleViolationError("Employees cannot approve their own time correction")
        self.status = CorrectionStatus.APPROVED
        self.approved_by = approver_id
        self.approved_at = now
        self.updated_at = now

    def reject(self, approver_id: int, now: datetime) -> None:
        """Reject a pending time correction."""
        if self.status != CorrectionStatus.UNDER_REVIEW:
            raise BusinessRuleViolationError(
                f"Cannot reject correction in status {self.status.value!r}"
            )
        if approver_id == self.user_id:
            raise BusinessRuleViolationError("Employees cannot reject their own time correction")
        self.status = CorrectionStatus.REJECTED
        self.approved_by = approver_id
        self.approved_at = now
        self.updated_at = now


@dataclass(slots=True)
class OvertimeRecord:
    """Overtime claim linked to an attendance record."""

    tenant_id: UUID
    attendance_id: int
    user_id: int
    date: date
    overtime_hours: Decimal
    overtime_id: int | None = None
    overtime_rate: Decimal = Decimal("1.50")
    overtime_amount: Decimal | None = None
    description: str | None = None
    status: OvertimeStatus = OvertimeStatus.PENDING
    comments: str | None = None
    approved_by: int | None = None
    approved_at: datetime | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.description = sanitize_optional_text(
            self.description, field="description", max_length=255, multiline=True
        )
        self.comments = sanitize_optional_text(
            self.comments, field="comments", max_length=255, multiline=True
        )
        if self.overtime_hours <= Decimal("0"):
            raise ValidationError(
                "overtime_hours must be greater than zero", field="overtime_hours"
            )
        if self.overtime_rate <= Decimal("0"):
            raise ValidationError("overtime_rate must be greater than zero", field="overtime_rate")
        expected_amount = (self.overtime_hours * self.overtime_rate).quantize(
            _TWO_DP,
            rounding=ROUND_HALF_UP,
        )
        if self.overtime_amount is None:
            self.overtime_amount = expected_amount
        else:
            provided = self.overtime_amount.quantize(_TWO_DP, rounding=ROUND_HALF_UP)
            if provided != expected_amount:
                raise ValidationError(
                    f"overtime_amount ({provided}) must equal "
                    f"overtime_hours * overtime_rate ({expected_amount})",
                    field="overtime_amount",
                )
            self.overtime_amount = provided
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted overtime record cannot have is_active=True", field="is_active"
            )

    def approve(self, approver_id: int, now: datetime, comments: str | None = None) -> None:
        """Approve a pending overtime claim."""
        if self.status != OvertimeStatus.PENDING:
            raise BusinessRuleViolationError(
                f"Cannot approve overtime record in status {self.status.value!r}"
            )
        if approver_id == self.user_id:
            raise BusinessRuleViolationError("Employees cannot approve their own overtime record")
        self.status = OvertimeStatus.APPROVED
        self.approved_by = approver_id
        self.approved_at = now
        if comments is not None:
            self.comments = sanitize_optional_text(
                comments, field="comments", max_length=255, multiline=True
            )
        self.updated_at = now

    def reject(self, approver_id: int, now: datetime, comments: str | None = None) -> None:
        """Reject a pending overtime claim."""
        if self.status != OvertimeStatus.PENDING:
            raise BusinessRuleViolationError(
                f"Cannot reject overtime record in status {self.status.value!r}"
            )
        if approver_id == self.user_id:
            raise BusinessRuleViolationError("Employees cannot reject their own overtime record")
        self.status = OvertimeStatus.REJECTED
        self.approved_by = approver_id
        self.approved_at = now
        if comments is not None:
            self.comments = sanitize_optional_text(
                comments, field="comments", max_length=255, multiline=True
            )
        self.updated_at = now

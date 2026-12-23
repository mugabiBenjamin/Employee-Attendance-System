"""Leave policies, balances, requests, and multi-level approval workflow entities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from app.domain.enums import EmployeeType, LeaveRequestStatus, LeaveType
from app.domain.exceptions import (
    BusinessRuleViolationError,
    OptimisticLockError,
    ValidationError,
)
from app.domain.sanitization import sanitize_optional_http_url, sanitize_optional_text
from app.domain.value_objects import DateRange


@dataclass(slots=True)
class LeavePolicy:
    """Versioned tenant leave policy for an employee classification and leave category."""

    tenant_id: UUID
    employee_type: EmployeeType
    leave_type: LeaveType
    effective_from: date
    policy_id: int | None = None
    annual_allocation: int = 0
    carry_forward_limit: int = 0
    max_consecutive_days: int | None = None
    requires_approval: bool = True
    approval_levels: int = 1
    accrual_rate: Decimal = Decimal("0.00")
    effective_to: date | None = None
    version: int = 1
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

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
            raise ValidationError(
                "approval_levels must be between 1 and 5", field="approval_levels"
            )
        if self.accrual_rate < Decimal("0"):
            raise ValidationError("accrual_rate cannot be negative", field="accrual_rate")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValidationError(
                "effective_to must be on or after effective_from", field="effective_to"
            )
        if self.version < 1:
            raise ValidationError("version must be >= 1", field="version")
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted leave policy cannot have is_active=True", field="is_active"
            )

    def is_effective_on(self, day: date) -> bool:
        """Return True if this active policy applies on ``day``."""
        if not self.is_active:
            return False
        if day < self.effective_from:
            return False
        return self.effective_to is None or day <= self.effective_to

    def validate_consecutive_days(self, days_requested: int) -> None:
        """Raise :class:`BusinessRuleViolationError` if requested days exceed policy max."""
        if self.max_consecutive_days is not None and days_requested > self.max_consecutive_days:
            raise BusinessRuleViolationError(
                f"Requested {days_requested} days exceeds policy limit of "
                f"{self.max_consecutive_days} consecutive days"
            )


@dataclass(slots=True)
class LeaveBalance:
    """Employee leave balance for a given leave type and calendar year with optimistic locking."""

    tenant_id: UUID
    user_id: int
    leave_type: LeaveType
    year: int
    balance_id: int | None = None
    allocated_days: Decimal = Decimal("0.00")
    used_days: Decimal = Decimal("0.00")
    carried_forward: Decimal = Decimal("0.00")
    version: int = 1
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if not (2020 <= self.year <= 2050):
            raise ValidationError("LeaveBalance year must be between 2020 and 2050", field="year")
        if self.allocated_days < Decimal("0"):
            raise ValidationError("allocated_days cannot be negative", field="allocated_days")
        if self.used_days < Decimal("0"):
            raise ValidationError("used_days cannot be negative", field="used_days")
        if self.carried_forward < Decimal("0"):
            raise ValidationError("carried_forward cannot be negative", field="carried_forward")
        if self.version < 1:
            raise ValidationError("version must be >= 1", field="version")
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted leave balance cannot have is_active=True", field="is_active"
            )

    @property
    def available_days(self) -> Decimal:
        """Remaining usable leave days."""
        return self.allocated_days + self.carried_forward - self.used_days

    def deduct(self, days: Decimal, *, expected_version: int, now: datetime | None = None) -> None:
        """Deduct leave days using optimistic concurrency control."""
        if expected_version != self.version:
            raise OptimisticLockError(
                expected_version=expected_version,
                actual_version=self.version,
            )
        if days <= Decimal("0"):
            raise ValidationError("Deduction days must be positive", field="days")
        if days > self.available_days:
            raise BusinessRuleViolationError(
                f"Insufficient {self.leave_type.value} leave balance: "
                f"requested {days}, available {self.available_days}"
            )
        self.used_days += days
        self.version += 1
        if now is not None:
            self.updated_at = now

    def restore(self, days: Decimal, *, now: datetime | None = None) -> None:
        """Restore previously deducted leave days (e.g., on cancellation)."""
        if days <= Decimal("0"):
            raise ValidationError("Restore days must be positive", field="days")
        if days > self.used_days:
            raise BusinessRuleViolationError("Cannot restore more days than currently used")
        self.used_days -= days
        self.version += 1
        if now is not None:
            self.updated_at = now


@dataclass(slots=True)
class LeaveRequest:
    """Employee leave request aggregate."""

    tenant_id: UUID
    user_id: int
    leave_type: LeaveType
    start_date: date
    end_date: date
    days_requested: int
    leave_id: int | None = None
    reason: str | None = None
    status: LeaveRequestStatus = LeaveRequestStatus.DRAFT
    approved_by: int | None = None
    approved_at: datetime | None = None
    comments: str | None = None
    attachment_url: str | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        _ = self.date_range
        self.reason = sanitize_optional_text(
            self.reason, field="reason", max_length=2000, multiline=True
        )
        self.comments = sanitize_optional_text(
            self.comments, field="comments", max_length=2000, multiline=True
        )
        self.attachment_url = sanitize_optional_http_url(
            self.attachment_url, field="attachment_url", max_length=500
        )
        if self.days_requested <= 0:
            raise ValidationError(
                "days_requested must be greater than zero", field="days_requested"
            )
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted leave request cannot have is_active=True", field="is_active"
            )

    @property
    def date_range(self) -> DateRange:
        """Return the validated :class:`DateRange` for this leave request."""
        return DateRange(start_date=self.start_date, end_date=self.end_date)

    def submit(self, now: datetime) -> None:
        """Submit a draft leave request for review."""
        if self.status != LeaveRequestStatus.DRAFT:
            raise BusinessRuleViolationError(
                f"Cannot submit leave request in status {self.status.value!r}"
            )
        self.status = LeaveRequestStatus.UNDER_REVIEW
        self.updated_at = now

    def approve(self, approver_id: int, now: datetime, comments: str | None = None) -> None:
        """Approve a leave request currently under review."""
        if self.status != LeaveRequestStatus.UNDER_REVIEW:
            raise BusinessRuleViolationError(
                f"Cannot approve leave request in status {self.status.value!r}"
            )
        if approver_id == self.user_id:
            raise BusinessRuleViolationError("Employees cannot approve their own leave request")
        self.status = LeaveRequestStatus.APPROVED
        self.approved_by = approver_id
        self.approved_at = now
        if comments is not None:
            self.comments = sanitize_optional_text(
                comments, field="comments", max_length=2000, multiline=True
            )
        self.updated_at = now

    def reject(self, approver_id: int, now: datetime, comments: str | None = None) -> None:
        """Reject a leave request currently under review."""
        if self.status != LeaveRequestStatus.UNDER_REVIEW:
            raise BusinessRuleViolationError(
                f"Cannot reject leave request in status {self.status.value!r}"
            )
        if approver_id == self.user_id:
            raise BusinessRuleViolationError("Employees cannot reject their own leave request")
        self.status = LeaveRequestStatus.REJECTED
        self.approved_by = approver_id
        self.approved_at = now
        if comments is not None:
            self.comments = sanitize_optional_text(
                comments, field="comments", max_length=2000, multiline=True
            )
        self.updated_at = now

    def cancel(self, now: datetime) -> None:
        """Cancel a leave request that has not yet been completed or rejected."""
        if self.status in {
            LeaveRequestStatus.REJECTED,
            LeaveRequestStatus.CANCELLED,
            LeaveRequestStatus.COMPLETED,
        }:
            raise BusinessRuleViolationError(
                f"Cannot cancel leave request in status {self.status.value!r}"
            )
        self.status = LeaveRequestStatus.CANCELLED
        self.updated_at = now


@dataclass(slots=True)
class LeaveApprovalWorkflow:
    """Single level step in a multi-level leave approval chain."""

    tenant_id: UUID
    leave_id: int
    approver_id: int
    level: int
    workflow_id: int | None = None
    status: LeaveRequestStatus = LeaveRequestStatus.UNDER_REVIEW
    comments: str | None = None
    action_taken_at: datetime | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.comments = sanitize_optional_text(
            self.comments, field="comments", max_length=2000, multiline=True
        )
        if not (1 <= self.level <= 5):
            raise ValidationError("Approval workflow level must be between 1 and 5", field="level")
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted workflow step cannot have is_active=True", field="is_active"
            )

    def approve(self, now: datetime, comments: str | None = None) -> None:
        """Mark this workflow step approved."""
        if self.status != LeaveRequestStatus.UNDER_REVIEW:
            raise BusinessRuleViolationError(
                f"Workflow step already decided ({self.status.value!r})"
            )
        self.status = LeaveRequestStatus.APPROVED
        self.action_taken_at = now
        if comments is not None:
            self.comments = sanitize_optional_text(
                comments, field="comments", max_length=2000, multiline=True
            )
        self.updated_at = now

    def reject(self, now: datetime, comments: str | None = None) -> None:
        """Mark this workflow step rejected."""
        if self.status != LeaveRequestStatus.UNDER_REVIEW:
            raise BusinessRuleViolationError(
                f"Workflow step already decided ({self.status.value!r})"
            )
        self.status = LeaveRequestStatus.REJECTED
        self.action_taken_at = now
        if comments is not None:
            self.comments = sanitize_optional_text(
                comments, field="comments", max_length=2000, multiline=True
            )
        self.updated_at = now

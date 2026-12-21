"""Shift pattern and employee shift assignment entities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from uuid import UUID

from app.domain.enums import ShiftType
from app.domain.exceptions import ValidationError
from app.domain.value_objects import ShiftWindow


@dataclass(slots=True)
class ShiftPattern:
    """Reusable tenant shift schedule template."""

    tenant_id: UUID
    pattern_name: str
    shift_type: ShiftType
    start_time: time
    end_time: time
    pattern_id: int | None = None
    break_duration: int = 0
    is_overnight: bool = False
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        name = self.pattern_name.strip()
        if not name or len(name) > 100:
            raise ValidationError("pattern_name must be 1-100 characters", field="pattern_name")
        self.pattern_name = name
        # Enforce window invariants via ShiftWindow value object
        _ = self.window
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted shift pattern cannot have is_active=True", field="is_active"
            )

    @property
    def window(self) -> ShiftWindow:
        """Return the validated :class:`ShiftWindow` value object."""
        return ShiftWindow(
            start_time=self.start_time,
            end_time=self.end_time,
            is_overnight=self.is_overnight,
            break_duration_minutes=self.break_duration,
        )

    @property
    def expected_hours(self) -> Decimal:
        """Return scheduled net working hours for this pattern."""
        return self.window.net_duration_hours


@dataclass(slots=True)
class ShiftAssignment:
    """Assignment of a :class:`ShiftPattern` to a user over an effective date range."""

    tenant_id: UUID
    user_id: int
    pattern_id: int
    effective_from: date
    assignment_id: int | None = None
    effective_to: date | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValidationError(
                "effective_to must be on or after effective_from", field="effective_to"
            )
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted shift assignment cannot have is_active=True", field="is_active"
            )

    def is_effective_on(self, day: date) -> bool:
        """Return True if this assignment applies on ``day``."""
        if not self.is_active:
            return False
        if day < self.effective_from:
            return False
        return self.effective_to is None or day <= self.effective_to

    def overlaps_with(self, other: ShiftAssignment) -> bool:
        """Return True if two active assignments for the same user overlap in dates."""
        if not (self.is_active and other.is_active):
            return False
        self_end = self.effective_to or date.max
        other_end = other.effective_to or date.max
        return self.effective_from <= other_end and other.effective_from <= self_end

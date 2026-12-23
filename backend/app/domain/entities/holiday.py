"""Holiday calendar entity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from app.domain.exceptions import ValidationError
from app.domain.sanitization import sanitize_optional_text, sanitize_required_text


@dataclass(slots=True)
class Holiday:
    """Tenant-wide or department-scoped holiday entry."""

    tenant_id: UUID
    holiday_name: str
    holiday_date: date
    holiday_id: int | None = None
    year: int = 0
    description: str | None = None
    is_recurring: bool = False
    applies_to_all: bool = True
    department_id: int | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.holiday_name = sanitize_required_text(
            self.holiday_name, field="holiday_name", max_length=100
        )
        self.description = sanitize_optional_text(
            self.description, field="description", max_length=255, multiline=True
        )

        if self.year == 0:
            self.year = self.holiday_date.year
        if not (2020 <= self.year <= 2050):
            raise ValidationError("Holiday year must be between 2020 and 2050", field="year")
        if self.year != self.holiday_date.year:
            raise ValidationError("Holiday year must match holiday_date.year", field="year")

        if not self.applies_to_all and self.department_id is None:
            raise ValidationError(
                "department_id is required when applies_to_all is False",
                field="department_id",
            )
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted holiday cannot have is_active=True", field="is_active"
            )

    def applies_to_department(self, department_id: int | None) -> bool:
        """Return True if this active holiday applies to ``department_id``."""
        if not self.is_active:
            return False
        if self.applies_to_all:
            return True
        return department_id is not None and self.department_id == department_id

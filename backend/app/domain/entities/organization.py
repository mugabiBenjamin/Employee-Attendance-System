"""Organization entities: departments, reporting hierarchy, emergency contacts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from app.domain.exceptions import ValidationError
from app.domain.value_objects import Email, PhoneNumber


@dataclass(slots=True)
class Department:
    """Tenant-scoped organizational department."""

    tenant_id: UUID
    department_name: str
    department_id: int | None = None
    description: str | None = None
    supervisor_id: int | None = None
    budget: Decimal | None = None
    location: str | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        name = self.department_name.strip()
        if not name or len(name) > 100:
            raise ValidationError(
                "department_name must be 1-100 non-empty characters", field="department_name"
            )
        self.department_name = name
        if self.budget is not None and self.budget < Decimal("0"):
            raise ValidationError("Department budget cannot be negative", field="budget")
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted department cannot have is_active=True", field="is_active"
            )


@dataclass(slots=True)
class UserDepartment:
    """Association assigning a user to a department (with optional primary flag)."""

    tenant_id: UUID
    user_id: int
    department_id: int
    user_department_id: int | None = None
    assigned_by: int | None = None
    assigned_at: datetime | None = None
    is_primary: bool = False
    is_active: bool = True
    deleted_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted user department cannot have is_active=True", field="is_active"
            )


@dataclass(slots=True)
class EmployeeHierarchy:
    """Reporting relationship between an employee and a supervisor."""

    tenant_id: UUID
    employee_id: int
    supervisor_id: int
    effective_from: date
    hierarchy_id: int | None = None
    level: int = 1
    effective_to: date | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.employee_id == self.supervisor_id:
            raise ValidationError("An employee cannot report to themselves", field="supervisor_id")
        if not (1 <= self.level <= 10):
            raise ValidationError("Hierarchy level must be between 1 and 10", field="level")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValidationError(
                "effective_to must be on or after effective_from", field="effective_to"
            )
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted hierarchy record cannot have is_active=True", field="is_active"
            )

    def is_effective_on(self, day: date) -> bool:
        """Return True if this reporting line is active on ``day``."""
        if not self.is_active:
            return False
        if day < self.effective_from:
            return False
        return self.effective_to is None or day <= self.effective_to


@dataclass(slots=True)
class EmergencyContact:
    """Emergency contact record belonging to an employee."""

    tenant_id: UUID
    user_id: int
    contact_name: str
    relationship: str
    phone: str
    contact_id: int | None = None
    alternate_phone: str | None = None
    email: str | None = None
    address: str | None = None
    is_primary: bool = False
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        name = self.contact_name.strip()
        rel = self.relationship.strip()
        if not name or len(name) > 255:
            raise ValidationError("contact_name must be 1-255 characters", field="contact_name")
        if not rel or len(rel) > 100:
            raise ValidationError("relationship must be 1-100 characters", field="relationship")
        self.contact_name = name
        self.relationship = rel

        primary_phone = PhoneNumber(self.phone)
        self.phone = primary_phone.value

        if self.alternate_phone is not None:
            alt_phone = PhoneNumber(self.alternate_phone)
            if alt_phone.e164 == primary_phone.e164:
                raise ValidationError(
                    "alternate_phone cannot duplicate primary phone",
                    field="alternate_phone",
                )
            self.alternate_phone = alt_phone.value

        if self.email is not None:
            self.email = Email(self.email).value

        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted emergency contact cannot have is_active=True", field="is_active"
            )

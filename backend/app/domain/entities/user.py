"""User (employee) domain entity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from app.domain.enums import EmployeeType
from app.domain.exceptions import ValidationError
from app.domain.sanitization import sanitize_optional_text, sanitize_required_text
from app.domain.value_objects import Email, PhoneNumber


@dataclass(slots=True)
class User:
    """Tenant-scoped employee/user aggregate."""

    tenant_id: UUID
    email: str
    password_hash: str
    first_name: str
    last_name: str
    hire_date: date
    user_id: int | None = None
    employee_id: str | None = None
    employee_type: EmployeeType = EmployeeType.FULL_TIME
    phone: str | None = None
    job_title: str | None = None
    salary: Decimal | None = None
    supervisor_id: int | None = None
    department_id: int | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    last_login: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.email = Email(self.email).value

        self.first_name = sanitize_required_text(
            self.first_name, field="first_name", max_length=100
        )
        self.last_name = sanitize_required_text(
            self.last_name, field="last_name", max_length=100
        )
        self.job_title = sanitize_optional_text(
            self.job_title, field="job_title", max_length=100
        )

        if not self.password_hash:
            raise ValidationError("password_hash cannot be empty", field="password_hash")

        if self.phone is not None:
            self.phone = PhoneNumber(self.phone).value

        if self.salary is not None and self.salary < Decimal("0"):
            raise ValidationError("salary cannot be negative", field="salary")

        if (
            self.supervisor_id is not None
            and self.user_id is not None
            and self.supervisor_id == self.user_id
        ):
            raise ValidationError("User cannot supervise themselves", field="supervisor_id")

        if self.deleted_at is not None and self.is_active:
            raise ValidationError("Soft-deleted user cannot have is_active=True", field="is_active")

    @property
    def full_name(self) -> str:
        """Return formatted full name."""
        return f"{self.first_name} {self.last_name}"

    def record_login(self, now: datetime) -> None:
        """Record a successful login timestamp."""
        self.last_login = now
        self.updated_at = now

    def soft_delete(self, now: datetime) -> None:
        """Mark the user inactive and record deletion timestamp."""
        self.is_active = False
        self.deleted_at = now
        self.updated_at = now

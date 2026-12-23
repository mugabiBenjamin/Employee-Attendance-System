"""Strict allow-listed DTOs for organization domains (users, roles, depts, hierarchy, logs)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.enums import (
    EmployeeType,
    Permission,
    RoleName,
    SystemAction,
    validate_permission_exists,
)
from app.domain.exceptions import ValidationError
from app.domain.sanitization import sanitize_optional_text, sanitize_required_text
from app.domain.value_objects import Email, PhoneNumber

# Sentinel for optional nullable patch fields in update commands.
_UNSET: Any = object()


# ------------------------------------------------------------------
# Users
# ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CreateUserCommand:
    """Allow-listed HR/Admin command to create an employee within the actor's tenant."""

    email: str
    password: str
    first_name: str
    last_name: str
    hire_date: date | None = None
    employee_type: EmployeeType = EmployeeType.FULL_TIME
    phone: str | None = None
    job_title: str | None = None
    salary: Decimal | None = None
    supervisor_id: int | None = None
    department_id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "email", Email(self.email).value)
        if len(self.password) < 8 or not self.password.strip():
            raise ValidationError(
                "Password must be at least 8 non-whitespace characters",
                field="password",
            )
        if self.employee_type == EmployeeType.ALL:
            raise ValidationError("User cannot have employee_type='all'", field="employee_type")
        object.__setattr__(
            self,
            "first_name",
            sanitize_required_text(self.first_name, field="first_name", max_length=100),
        )
        object.__setattr__(
            self,
            "last_name",
            sanitize_required_text(self.last_name, field="last_name", max_length=100),
        )
        if self.phone is not None:
            object.__setattr__(self, "phone", PhoneNumber(self.phone).value)
        object.__setattr__(
            self,
            "job_title",
            sanitize_optional_text(self.job_title, field="job_title", max_length=100),
        )
        if self.salary is not None and self.salary < Decimal("0"):
            raise ValidationError("salary cannot be negative", field="salary")


@dataclass(frozen=True, slots=True)
class UpdateUserCommand:
    """Allow-listed HR/Admin update command (excludes tenant_id, password_hash, is_active)."""

    first_name: str | None = None
    last_name: str | None = None
    phone: str | None = _UNSET
    job_title: str | None = _UNSET
    employee_type: EmployeeType | None = None
    salary: Decimal | None = _UNSET
    supervisor_id: int | None = _UNSET
    department_id: int | None = _UNSET

    def __post_init__(self) -> None:
        if self.employee_type == EmployeeType.ALL:
            raise ValidationError("User cannot have employee_type='all'", field="employee_type")
        if self.first_name is not None:
            object.__setattr__(
                self,
                "first_name",
                sanitize_required_text(self.first_name, field="first_name", max_length=100),
            )
        if self.last_name is not None:
            object.__setattr__(
                self,
                "last_name",
                sanitize_required_text(self.last_name, field="last_name", max_length=100),
            )
        if self.phone is not _UNSET and self.phone is not None:
            object.__setattr__(self, "phone", PhoneNumber(self.phone).value)
        if self.job_title is not _UNSET:
            object.__setattr__(
                self,
                "job_title",
                sanitize_optional_text(self.job_title, field="job_title", max_length=100),
            )
        if self.salary is not _UNSET and self.salary is not None and self.salary < Decimal("0"):
            raise ValidationError("salary cannot be negative", field="salary")


@dataclass(frozen=True, slots=True)
class UpdateOwnProfileCommand:
    """Strict self-service profile update allow-list (cannot alter salary/role/department)."""

    first_name: str | None = None
    last_name: str | None = None
    phone: str | None = _UNSET
    job_title: str | None = _UNSET

    def __post_init__(self) -> None:
        if self.first_name is not None:
            object.__setattr__(
                self,
                "first_name",
                sanitize_required_text(self.first_name, field="first_name", max_length=100),
            )
        if self.last_name is not None:
            object.__setattr__(
                self,
                "last_name",
                sanitize_required_text(self.last_name, field="last_name", max_length=100),
            )
        if self.phone is not _UNSET and self.phone is not None:
            object.__setattr__(self, "phone", PhoneNumber(self.phone).value)
        if self.job_title is not _UNSET:
            object.__setattr__(
                self,
                "job_title",
                sanitize_optional_text(self.job_title, field="job_title", max_length=100),
            )


@dataclass(frozen=True, slots=True)
class UserDTO:
    """Sanitized employee projection (never exposes password_hash)."""

    user_id: int
    tenant_id: UUID
    employee_id: str | None
    email: str
    first_name: str
    last_name: str
    full_name: str
    hire_date: date
    employee_type: EmployeeType
    phone: str | None
    job_title: str | None
    salary: Decimal | None
    supervisor_id: int | None
    department_id: int | None
    is_active: bool
    last_login: datetime | None
    created_at: datetime | None
    updated_at: datetime | None


# ------------------------------------------------------------------
# Roles & User Roles
# ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CreateRoleCommand:
    """Allow-listed command to create a tenant role."""

    role_name: RoleName
    description: str | None = None
    permissions: dict[str, bool] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "description",
            sanitize_optional_text(
                self.description, field="description", max_length=1000, multiline=True
            ),
        )
        for key, val in self.permissions.items():
            if not validate_permission_exists(key):
                raise ValidationError(f"Unknown permission: {key!r}", field="permissions")
            if not isinstance(val, bool):
                raise ValidationError(f"Permission {key!r} must be boolean", field="permissions")


@dataclass(frozen=True, slots=True)
class UpdateRoleCommand:
    """Allow-listed command to update a tenant role's description or permissions."""

    description: str | None = _UNSET
    permissions: dict[str, bool] | None = None

    def __post_init__(self) -> None:
        if self.description is not _UNSET:
            object.__setattr__(
                self,
                "description",
                sanitize_optional_text(
                    self.description, field="description", max_length=1000, multiline=True
                ),
            )
        if self.permissions is not None:
            for key, val in self.permissions.items():
                if not validate_permission_exists(key):
                    raise ValidationError(f"Unknown permission: {key!r}", field="permissions")
                if not isinstance(val, bool):
                    raise ValidationError(
                        f"Permission {key!r} must be boolean",
                        field="permissions",
                    )


@dataclass(frozen=True, slots=True)
class RoleDTO:
    role_id: int
    tenant_id: UUID
    role_name: RoleName
    description: str | None
    permissions: dict[str, bool]
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class AssignUserRoleCommand:
    user_id: int
    role_id: int


@dataclass(frozen=True, slots=True)
class UserRoleDTO:
    user_role_id: int
    tenant_id: UUID
    user_id: int
    role_id: int
    assigned_by: int | None
    assigned_at: datetime | None
    is_active: bool


@dataclass(frozen=True, slots=True)
class UserPermissionsDTO:
    user_id: int
    tenant_id: UUID
    roles: tuple[RoleName, ...]
    permissions: tuple[Permission, ...]


# ------------------------------------------------------------------
# Departments & User Departments
# ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CreateDepartmentCommand:
    department_name: str
    description: str | None = None
    supervisor_id: int | None = None
    budget: Decimal | None = None
    location: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "department_name",
            sanitize_required_text(
                self.department_name, field="department_name", max_length=100
            ),
        )
        object.__setattr__(
            self,
            "description",
            sanitize_optional_text(
                self.description, field="description", max_length=2000, multiline=True
            ),
        )
        object.__setattr__(
            self,
            "location",
            sanitize_optional_text(self.location, field="location", max_length=255),
        )
        if self.budget is not None and self.budget < Decimal("0"):
            raise ValidationError("Department budget cannot be negative", field="budget")


@dataclass(frozen=True, slots=True)
class UpdateDepartmentCommand:
    department_name: str | None = None
    description: str | None = _UNSET
    supervisor_id: int | None = _UNSET
    budget: Decimal | None = _UNSET
    location: str | None = _UNSET

    def __post_init__(self) -> None:
        if self.department_name is not None:
            object.__setattr__(
                self,
                "department_name",
                sanitize_required_text(
                    self.department_name, field="department_name", max_length=100
                ),
            )
        if self.description is not _UNSET:
            object.__setattr__(
                self,
                "description",
                sanitize_optional_text(
                    self.description, field="description", max_length=2000, multiline=True
                ),
            )
        if self.location is not _UNSET:
            object.__setattr__(
                self,
                "location",
                sanitize_optional_text(self.location, field="location", max_length=255),
            )
        if self.budget is not _UNSET and self.budget is not None and self.budget < Decimal("0"):
            raise ValidationError("Department budget cannot be negative", field="budget")


@dataclass(frozen=True, slots=True)
class DepartmentDTO:
    department_id: int
    tenant_id: UUID
    department_name: str
    description: str | None
    supervisor_id: int | None
    budget: Decimal | None
    location: str | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class AssignUserDepartmentCommand:
    user_id: int
    department_id: int
    is_primary: bool = False


@dataclass(frozen=True, slots=True)
class UpdateUserDepartmentCommand:
    is_primary: bool


@dataclass(frozen=True, slots=True)
class UserDepartmentDTO:
    user_department_id: int
    tenant_id: UUID
    user_id: int
    department_id: int
    assigned_by: int | None
    assigned_at: datetime | None
    is_primary: bool
    is_active: bool


# ------------------------------------------------------------------
# Employee Hierarchy
# ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CreateHierarchyCommand:
    employee_id: int
    supervisor_id: int
    level: int = 1
    effective_from: date | None = None
    effective_to: date | None = None

    def __post_init__(self) -> None:
        if self.employee_id == self.supervisor_id:
            raise ValidationError("An employee cannot report to themselves", field="supervisor_id")
        if not (1 <= self.level <= 10):
            raise ValidationError("Hierarchy level must be between 1 and 10", field="level")
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_to < self.effective_from
        ):
            raise ValidationError(
                "effective_to must be on or after effective_from",
                field="effective_to",
            )


@dataclass(frozen=True, slots=True)
class UpdateHierarchyCommand:
    supervisor_id: int | None = None
    level: int | None = None
    effective_to: date | None = _UNSET

    def __post_init__(self) -> None:
        if self.level is not None and not (1 <= self.level <= 10):
            raise ValidationError("Hierarchy level must be between 1 and 10", field="level")


@dataclass(frozen=True, slots=True)
class HierarchyDTO:
    hierarchy_id: int
    tenant_id: UUID
    employee_id: int
    supervisor_id: int
    level: int
    effective_from: date
    effective_to: date | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


# ------------------------------------------------------------------
# Emergency Contacts
# ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CreateEmergencyContactCommand:
    user_id: int
    contact_name: str
    relationship: str
    phone: str
    alternate_phone: str | None = None
    email: str | None = None
    address: str | None = None
    is_primary: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "contact_name",
            sanitize_required_text(self.contact_name, field="contact_name", max_length=255),
        )
        object.__setattr__(
            self,
            "relationship",
            sanitize_required_text(self.relationship, field="relationship", max_length=100),
        )
        object.__setattr__(
            self,
            "address",
            sanitize_optional_text(
                self.address, field="address", max_length=1000, multiline=True
            ),
        )
        object.__setattr__(self, "phone", PhoneNumber(self.phone).value)
        if self.alternate_phone is not None:
            object.__setattr__(self, "alternate_phone", PhoneNumber(self.alternate_phone).value)
        if self.email is not None:
            object.__setattr__(self, "email", Email(self.email).value)


@dataclass(frozen=True, slots=True)
class UpdateEmergencyContactCommand:
    contact_name: str | None = None
    relationship: str | None = None
    phone: str | None = None
    alternate_phone: str | None = _UNSET
    email: str | None = _UNSET
    address: str | None = _UNSET
    is_primary: bool | None = None

    def __post_init__(self) -> None:
        if self.contact_name is not None:
            object.__setattr__(
                self,
                "contact_name",
                sanitize_required_text(self.contact_name, field="contact_name", max_length=255),
            )
        if self.relationship is not None:
            object.__setattr__(
                self,
                "relationship",
                sanitize_required_text(self.relationship, field="relationship", max_length=100),
            )
        if self.phone is not None:
            object.__setattr__(self, "phone", PhoneNumber(self.phone).value)
        if self.alternate_phone is not _UNSET and self.alternate_phone is not None:
            object.__setattr__(self, "alternate_phone", PhoneNumber(self.alternate_phone).value)
        if self.email is not _UNSET and self.email is not None:
            object.__setattr__(self, "email", Email(self.email).value)
        if self.address is not _UNSET:
            object.__setattr__(
                self,
                "address",
                sanitize_optional_text(
                    self.address, field="address", max_length=1000, multiline=True
                ),
            )


@dataclass(frozen=True, slots=True)
class EmergencyContactDTO:
    contact_id: int
    tenant_id: UUID
    user_id: int
    contact_name: str
    relationship: str
    phone: str
    alternate_phone: str | None
    email: str | None
    address: str | None
    is_primary: bool
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


# ------------------------------------------------------------------
# System Logs
# ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SystemLogDTO:
    log_id: int
    tenant_id: UUID
    user_id: int | None
    action: SystemAction
    table_affected: str | None
    record_id: str | None
    old_values: dict[str, Any] | None
    new_values: dict[str, Any] | None
    ip_address: str | None
    user_agent: str | None
    request_id: str | None
    timestamp: datetime | None


@dataclass(frozen=True, slots=True)
class SystemLogActionSummaryDTO:
    counts: dict[str, int]
    total: int

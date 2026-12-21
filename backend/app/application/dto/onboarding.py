"""Strict allow-listed DTOs for multi-tenant onboarding use cases."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.application.dto.auth import AuthSessionDTO
from app.domain.enums import EmployeeType, InvitationStatus, RoleName, TenantPlan
from app.domain.exceptions import ValidationError
from app.domain.value_objects import Email, PhoneNumber


@dataclass(frozen=True, slots=True)
class RegisterTenantCommand:
    """Allow-listed payload to register a new SaaS tenant and founding super_admin."""

    tenant_slug: str
    tenant_name: str
    admin_email: str
    admin_password: str
    admin_first_name: str
    admin_last_name: str
    timezone: str = "UTC"
    plan: TenantPlan = TenantPlan.FREE

    def __post_init__(self) -> None:
        object.__setattr__(self, "tenant_slug", self.tenant_slug.strip().lower())
        object.__setattr__(self, "tenant_name", self.tenant_name.strip())
        object.__setattr__(self, "admin_email", Email(self.admin_email).value)
        if len(self.admin_password) < 8 or not self.admin_password.strip():
            raise ValidationError(
                "Admin password must be at least 8 non-whitespace characters",
                field="admin_password",
            )
        first = self.admin_first_name.strip()
        last = self.admin_last_name.strip()
        if not first or len(first) > 100:
            raise ValidationError(
                "admin_first_name must be 1-100 characters", field="admin_first_name"
            )
        if not last or len(last) > 100:
            raise ValidationError(
                "admin_last_name must be 1-100 characters", field="admin_last_name"
            )
        object.__setattr__(self, "admin_first_name", first)
        object.__setattr__(self, "admin_last_name", last)
        tz = self.timezone.strip()
        if not tz or len(tz) > 64:
            raise ValidationError("timezone must be 1-64 characters", field="timezone")
        object.__setattr__(self, "timezone", tz)


@dataclass(frozen=True, slots=True)
class CreateInvitationCommand:
    """Allow-listed payload for HR/Admin to invite a new employee to a tenant."""

    email: str
    role_id: int
    department_id: int | None = None
    supervisor_id: int | None = None
    shift_pattern_id: int | None = None
    employee_type: EmployeeType = EmployeeType.FULL_TIME
    job_title: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "email", Email(self.email).value)
        if self.employee_type == EmployeeType.ALL:
            raise ValidationError(
                "Invited employee cannot have employee_type='all'",
                field="employee_type",
            )
        if self.job_title is not None:
            cleaned = self.job_title.strip()
            if len(cleaned) > 100:
                raise ValidationError("job_title cannot exceed 100 characters", field="job_title")
            object.__setattr__(self, "job_title", cleaned or None)


@dataclass(frozen=True, slots=True)
class AcceptInvitationCommand:
    """Allow-listed payload for an invited employee to complete onboarding."""

    token: str
    password: str
    first_name: str
    last_name: str
    phone: str | None = None
    tenant_id: UUID | None = None
    tenant_slug: str | None = None

    def __post_init__(self) -> None:
        cleaned_token = self.token.strip()
        if not cleaned_token:
            raise ValidationError("Invitation token cannot be empty", field="token")
        object.__setattr__(self, "token", cleaned_token)
        if len(self.password) < 8 or not self.password.strip():
            raise ValidationError(
                "Password must be at least 8 non-whitespace characters",
                field="password",
            )
        first = self.first_name.strip()
        last = self.last_name.strip()
        if not first or len(first) > 100:
            raise ValidationError("first_name must be 1-100 characters", field="first_name")
        if not last or len(last) > 100:
            raise ValidationError("last_name must be 1-100 characters", field="last_name")
        object.__setattr__(self, "first_name", first)
        object.__setattr__(self, "last_name", last)
        if self.phone is not None:
            object.__setattr__(self, "phone", PhoneNumber(self.phone).value)
        if self.tenant_slug is not None:
            stripped = self.tenant_slug.strip().lower()
            object.__setattr__(self, "tenant_slug", stripped or None)


@dataclass(frozen=True, slots=True)
class TenantDTO:
    """Public tenant summary representation."""

    tenant_id: UUID
    slug: str
    name: str
    timezone: str
    plan: TenantPlan
    is_active: bool
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RegisterTenantResultDTO:
    """Result of atomic tenant registration and founding super_admin provisioning."""

    tenant: TenantDTO
    session: AuthSessionDTO
    default_department_id: int
    seeded_roles: tuple[RoleName, ...]


@dataclass(frozen=True, slots=True)
class InvitationDTO:
    """Sanitized invitation representation (never exposes raw token or hash)."""

    invitation_id: UUID
    tenant_id: UUID
    email: str
    role_id: int | None
    department_id: int | None
    supervisor_id: int | None
    shift_pattern_id: int | None
    employee_type: EmployeeType
    job_title: str | None
    status: InvitationStatus
    expires_at: datetime
    accepted_at: datetime | None = None
    accepted_user_id: int | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class CreateInvitationResultDTO:
    """Invitation creation result pairing persisted metadata with one-time raw invite token."""

    invitation: InvitationDTO
    invite_token: str


@dataclass(frozen=True, slots=True)
class OnboardingStatusDTO:
    """Per-employee onboarding checklist completion flags."""

    user_id: int
    tenant_id: UUID
    profile_completed: bool
    has_emergency_contact: bool
    has_passkey: bool
    has_primary_department: bool
    has_active_shift: bool
    completion_percentage: int

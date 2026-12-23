"""Strict allow-listed DTOs for multi-tenant onboarding use cases."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.application.dto.auth import AuthSessionDTO
from app.domain.enums import EmployeeType, InvitationStatus, RoleName, TenantPlan
from app.domain.exceptions import ValidationError
from app.domain.sanitization import (
    sanitize_optional_text,
    sanitize_required_text,
    sanitize_tenant_slug,
    sanitize_timezone,
)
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
        object.__setattr__(self, "tenant_slug", sanitize_tenant_slug(self.tenant_slug))
        object.__setattr__(
            self,
            "tenant_name",
            sanitize_required_text(self.tenant_name, field="tenant_name", max_length=150),
        )
        object.__setattr__(self, "admin_email", Email(self.admin_email).value)
        if len(self.admin_password) < 8 or not self.admin_password.strip():
            raise ValidationError(
                "Admin password must be at least 8 non-whitespace characters",
                field="admin_password",
            )
        object.__setattr__(
            self,
            "admin_first_name",
            sanitize_required_text(
                self.admin_first_name, field="admin_first_name", max_length=100
            ),
        )
        object.__setattr__(
            self,
            "admin_last_name",
            sanitize_required_text(
                self.admin_last_name, field="admin_last_name", max_length=100
            ),
        )
        object.__setattr__(self, "timezone", sanitize_timezone(self.timezone))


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
            object.__setattr__(
                self,
                "job_title",
                sanitize_optional_text(self.job_title, field="job_title", max_length=100),
            )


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
        cleaned_token = sanitize_required_text(self.token, field="token", max_length=512)
        object.__setattr__(self, "token", cleaned_token)
        if len(self.password) < 8 or not self.password.strip():
            raise ValidationError(
                "Password must be at least 8 non-whitespace characters",
                field="password",
            )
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
        cleaned_slug = sanitize_optional_text(
            self.tenant_slug, field="tenant_slug", max_length=100
        )
        object.__setattr__(self, "tenant_slug", cleaned_slug.lower() if cleaned_slug else None)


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

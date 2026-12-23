"""Multi-tenant employee onboarding invitation entity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.domain.enums import EmployeeType, InvitationStatus
from app.domain.exceptions import BusinessRuleViolationError, ValidationError
from app.domain.sanitization import sanitize_optional_text
from app.domain.value_objects import Email


@dataclass(slots=True)
class EmployeeInvitation:
    """Single-use hashed invitation token for onboarding an employee into a tenant."""

    tenant_id: UUID
    invitation_id: UUID
    email: str
    token_hash: str
    expires_at: datetime
    invited_by: int | None = None
    role_id: int | None = None
    department_id: int | None = None
    supervisor_id: int | None = None
    shift_pattern_id: int | None = None
    employee_type: EmployeeType = EmployeeType.FULL_TIME
    job_title: str | None = None
    status: InvitationStatus = InvitationStatus.PENDING
    accepted_at: datetime | None = None
    accepted_user_id: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.email = Email(self.email).value
        self.job_title = sanitize_optional_text(
            self.job_title, field="job_title", max_length=100
        )
        if not self.token_hash or len(self.token_hash) < 32:
            raise ValidationError(
                "token_hash must be a valid cryptographic digest", field="token_hash"
            )

    def is_expired(self, now: datetime) -> bool:
        """Return True if the invitation TTL has elapsed."""
        return now >= self.expires_at

    def can_accept(self, now: datetime) -> bool:
        """Return True if the invitation is still pending and unexpired."""
        return self.status == InvitationStatus.PENDING and not self.is_expired(now)

    def mark_accepted(self, user_id: int, now: datetime) -> None:
        """Transition invitation to ACCEPTED for the newly created user."""
        if self.status != InvitationStatus.PENDING:
            raise BusinessRuleViolationError(
                f"Cannot accept invitation in status {self.status.value!r}"
            )
        if self.is_expired(now):
            self.status = InvitationStatus.EXPIRED
            self.updated_at = now
            raise BusinessRuleViolationError("Invitation has expired")
        self.status = InvitationStatus.ACCEPTED
        self.accepted_at = now
        self.accepted_user_id = user_id
        self.updated_at = now

    def revoke(self, now: datetime) -> None:
        """Revoke a pending invitation so it can no longer be accepted."""
        if self.status != InvitationStatus.PENDING:
            raise BusinessRuleViolationError(
                f"Cannot revoke invitation in status {self.status.value!r}"
            )
        self.status = InvitationStatus.REVOKED
        self.updated_at = now

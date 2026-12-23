"""Strict allow-listed command and response DTOs for authentication use cases.

Explicitly excludes privileged or internal fields (``is_active``, ``role_id``,
``password_hash``, ``salary``, etc.) to eliminate mass-assignment vectors.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.enums import Permission, RoleName
from app.domain.exceptions import ValidationError
from app.domain.sanitization import sanitize_optional_text, sanitize_required_text
from app.domain.value_objects import Email


def _require_tenant_locator(tenant_id: UUID | None, tenant_slug: str | None) -> str | None:
    cleaned_slug = sanitize_optional_text(tenant_slug, field="tenant_slug", max_length=100)
    if tenant_id is None and cleaned_slug is None:
        raise ValidationError(
            "Either tenant_id or tenant_slug must be provided",
            field="tenant_slug",
        )
    return cleaned_slug.lower() if cleaned_slug is not None else None


@dataclass(frozen=True, slots=True)
class LoginCommand:
    """Allow-listed credentials payload for password authentication."""

    email: str
    password: str
    tenant_slug: str | None = None
    tenant_id: UUID | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "email", Email(self.email).value)
        if not self.password:
            raise ValidationError("Password cannot be empty", field="password")
        normalized_slug = _require_tenant_locator(self.tenant_id, self.tenant_slug)
        object.__setattr__(self, "tenant_slug", normalized_slug)


@dataclass(frozen=True, slots=True)
class RefreshTokenCommand:
    """Allow-listed payload for rotating an opaque refresh token."""

    refresh_token: str
    tenant_id: UUID | None = None
    tenant_slug: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "refresh_token",
            sanitize_required_text(
                self.refresh_token,
                field="refresh_token",
                max_length=512,
            ),
        )
        if self.tenant_slug is not None:
            object.__setattr__(
                self,
                "tenant_slug",
                sanitize_optional_text(
                    self.tenant_slug, field="tenant_slug", max_length=100
                ),
            )
            if self.tenant_slug is not None:
                object.__setattr__(self, "tenant_slug", self.tenant_slug.lower())


@dataclass(frozen=True, slots=True)
class LogoutCommand:
    """Allow-listed payload for revoking the current or all user sessions."""

    refresh_token: str | None = None
    revoke_all_sessions: bool = False

    def __post_init__(self) -> None:
        if self.refresh_token is not None:
            object.__setattr__(
                self,
                "refresh_token",
                sanitize_optional_text(
                    self.refresh_token,
                    field="refresh_token",
                    max_length=512,
                ),
            )


@dataclass(frozen=True, slots=True)
class PasswordResetRequestCommand:
    """Allow-listed payload for requesting a single-use password reset token."""

    email: str
    tenant_slug: str | None = None
    tenant_id: UUID | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "email", Email(self.email).value)
        normalized_slug = _require_tenant_locator(self.tenant_id, self.tenant_slug)
        object.__setattr__(self, "tenant_slug", normalized_slug)


@dataclass(frozen=True, slots=True)
class PasswordResetConfirmCommand:
    """Allow-listed payload for redeeming a password reset token."""

    token: str
    new_password: str
    tenant_id: UUID | None = None
    tenant_slug: str | None = None

    def __post_init__(self) -> None:
        cleaned_token = sanitize_required_text(
            self.token,
            field="token",
            max_length=512,
        )
        if len(self.new_password) < 8 or not self.new_password.strip():
            raise ValidationError(
                "New password must be at least 8 non-whitespace characters",
                field="new_password",
            )
        object.__setattr__(self, "token", cleaned_token)
        cleaned_slug = sanitize_optional_text(
            self.tenant_slug, field="tenant_slug", max_length=100
        )
        object.__setattr__(self, "tenant_slug", cleaned_slug.lower() if cleaned_slug else None)


@dataclass(frozen=True, slots=True)
class PasskeyRegistrationVerifyCommand:
    """Allow-listed WebAuthn attestation payload for registering a user passkey."""

    credential_json: str | dict[str, Any]
    nickname: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.credential_json, str) and not self.credential_json.strip():
            raise ValidationError("credential_json cannot be empty", field="credential_json")
        if isinstance(self.credential_json, dict) and not self.credential_json:
            raise ValidationError("credential_json cannot be empty", field="credential_json")
        if self.nickname is not None:
            object.__setattr__(
                self,
                "nickname",
                sanitize_optional_text(self.nickname, field="nickname", max_length=128),
            )


@dataclass(frozen=True, slots=True)
class PasskeyLoginOptionsCommand:
    """Allow-listed payload to start WebAuthn assertion for a tenant user."""

    email: str
    tenant_slug: str | None = None
    tenant_id: UUID | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "email", Email(self.email).value)
        normalized_slug = _require_tenant_locator(self.tenant_id, self.tenant_slug)
        object.__setattr__(self, "tenant_slug", normalized_slug)


@dataclass(frozen=True, slots=True)
class PasskeyLoginVerifyCommand:
    """Allow-listed payload to complete WebAuthn assertion login."""

    email: str
    credential_json: str | dict[str, Any]
    tenant_slug: str | None = None
    tenant_id: UUID | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "email", Email(self.email).value)
        if isinstance(self.credential_json, str) and not self.credential_json.strip():
            raise ValidationError("credential_json cannot be empty", field="credential_json")
        if isinstance(self.credential_json, dict) and not self.credential_json:
            raise ValidationError("credential_json cannot be empty", field="credential_json")
        normalized_slug = _require_tenant_locator(self.tenant_id, self.tenant_slug)
        object.__setattr__(self, "tenant_slug", normalized_slug)


@dataclass(frozen=True, slots=True)
class AuthenticatedUserDTO:
    """Sanitized authenticated user profile and effective RBAC grants."""

    user_id: int
    tenant_id: UUID
    employee_id: str | None
    email: str
    first_name: str
    last_name: str
    full_name: str
    job_title: str | None
    department_id: int | None
    roles: tuple[RoleName, ...]
    permissions: tuple[Permission, ...]


@dataclass(frozen=True, slots=True)
class AuthSessionDTO:
    """Issued access token, opaque refresh token (for HttpOnly cookie), and user summary."""

    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_in: int
    user: AuthenticatedUserDTO
    token_type: str = "bearer"


@dataclass(frozen=True, slots=True)
class PasswordResetRequestResultDTO:
    """Anti-enumeration acknowledgement returned after a password reset request."""

    accepted: bool = True
    message: str = "If an account exists for that email, a password reset link has been sent."


@dataclass(frozen=True, slots=True)
class PasskeyRegistrationOptionsDTO:
    """Serialized WebAuthn PublicKeyCredentialCreationOptions payload."""

    options_json: str


@dataclass(frozen=True, slots=True)
class PasskeyCredentialDTO:
    """Summary of a registered WebAuthn credential (excludes raw public key bytes)."""

    credential_id: UUID
    nickname: str | None
    transports: tuple[str, ...]
    backed_up: bool
    created_at: datetime | None = None
    last_used_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PasskeyLoginOptionsDTO:
    """Serialized WebAuthn PublicKeyCredentialRequestOptions payload."""

    options_json: str

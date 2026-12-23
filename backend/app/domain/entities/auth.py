"""Authentication credential and token entities (refresh tokens, password reset, passkeys)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.domain.exceptions import AuthenticationError, BusinessRuleViolationError, ValidationError
from app.domain.sanitization import sanitize_optional_text, scrub_header_text


@dataclass(slots=True)
class RefreshToken:
    """Rotating, revocable refresh token with family-based reuse detection."""

    tenant_id: UUID
    token_id: UUID
    user_id: int
    family_id: UUID
    token_hash: str
    expires_at: datetime
    revoked_at: datetime | None = None
    replaced_by_token_id: UUID | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.token_hash or len(self.token_hash) < 32:
            raise ValidationError(
                "token_hash must be a valid cryptographic digest", field="token_hash"
            )
        if self.user_agent is not None:
            self.user_agent = scrub_header_text(self.user_agent, max_length=255)

    @property
    def is_revoked(self) -> bool:
        """Return True if this refresh token has been revoked or rotated."""
        return self.revoked_at is not None

    def is_expired(self, now: datetime) -> bool:
        """Return True if this refresh token has passed its expiry time."""
        return now >= self.expires_at

    def is_active(self, now: datetime) -> bool:
        """Return True if this refresh token is neither revoked nor expired."""
        return not self.is_revoked and not self.is_expired(now)

    def revoke(self, now: datetime, *, replaced_by: UUID | None = None) -> None:
        """Revoke this token (optionally recording its rotated successor)."""
        if self.revoked_at is None:
            self.revoked_at = now
        if replaced_by is not None:
            self.replaced_by_token_id = replaced_by


@dataclass(slots=True)
class PasswordResetToken:
    """Single-use, time-bounded, hashed password reset token."""

    tenant_id: UUID
    reset_id: UUID
    user_id: int
    token_hash: str
    expires_at: datetime
    used_at: datetime | None = None
    ip_address: str | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.token_hash or len(self.token_hash) < 32:
            raise ValidationError(
                "token_hash must be a valid cryptographic digest", field="token_hash"
            )

    @property
    def is_used(self) -> bool:
        """Return True if this reset token has already been redeemed."""
        return self.used_at is not None

    def is_expired(self, now: datetime) -> bool:
        """Return True if this reset token has passed its expiry time."""
        return now >= self.expires_at

    def is_usable(self, now: datetime) -> bool:
        """Return True if the reset token can still be redeemed."""
        return not self.is_used and not self.is_expired(now)

    def mark_used(self, now: datetime) -> None:
        """Redeem the reset token once, rejecting replay or expired tokens."""
        if self.is_used:
            raise BusinessRuleViolationError("Password reset token has already been used")
        if self.is_expired(now):
            raise BusinessRuleViolationError("Password reset token has expired")
        self.used_at = now


@dataclass(slots=True)
class WebAuthnCredential:
    """Registered WebAuthn / FIDO2 passkey credential belonging to a user."""

    tenant_id: UUID
    credential_id: UUID
    user_id: int
    webauthn_credential_id: bytes
    public_key: bytes
    sign_count: int = 0
    transports: tuple[str, ...] = ()
    aaguid: str | None = None
    nickname: str | None = None
    backed_up: bool = False
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    is_active: bool = True
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.nickname = sanitize_optional_text(
            self.nickname, field="nickname", max_length=128
        )
        if not self.webauthn_credential_id:
            raise ValidationError(
                "webauthn_credential_id cannot be empty", field="webauthn_credential_id"
            )
        if not self.public_key:
            raise ValidationError("public_key cannot be empty", field="public_key")
        if self.sign_count < 0:
            raise ValidationError("sign_count cannot be negative", field="sign_count")
        if self.revoked_at is not None and self.is_active:
            raise ValidationError(
                "Revoked passkey credential cannot have is_active=True", field="is_active"
            )

    def record_assertion(self, new_sign_count: int, now: datetime) -> None:
        """Record a verified WebAuthn assertion and check sign_count for cloning."""
        if not self.is_active or self.revoked_at is not None:
            raise AuthenticationError("Passkey credential has been revoked")
        if new_sign_count < 0:
            raise ValidationError("new_sign_count cannot be negative", field="sign_count")
        if (self.sign_count > 0 or new_sign_count > 0) and new_sign_count <= self.sign_count:
            raise AuthenticationError(
                "Passkey sign_count did not advance; possible cloned authenticator",
                code="webauthn_cloned_authenticator",
            )
        self.sign_count = new_sign_count
        self.last_used_at = now
        self.updated_at = now

    def revoke(self, now: datetime) -> None:
        """Revoke this passkey so it can no longer authenticate."""
        self.is_active = False
        self.revoked_at = now
        self.updated_at = now

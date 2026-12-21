"""Single-use SHA-256-hashed password reset token generation and verification helpers."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.domain.entities.auth import PasswordResetToken


@dataclass(frozen=True, slots=True)
class IssuedPasswordResetToken:
    """Pair of raw one-time token (for email delivery) and persisted entity (hashed)."""

    raw_token: str
    entity: PasswordResetToken


class PasswordResetTokenManager:
    """Issues and verifies high-entropy single-use password reset tokens."""

    def __init__(self, *, ttl_minutes: int = 30, nbytes: int = 32) -> None:
        if ttl_minutes < 1:
            raise ValueError("ttl_minutes must be positive")
        if nbytes < 16:
            raise ValueError("nbytes must be at least 16")
        self._ttl = timedelta(minutes=ttl_minutes)
        self._nbytes = nbytes

    def issue(
        self,
        *,
        tenant_id: UUID,
        user_id: int,
        now: datetime | None = None,
        ip_address: str | None = None,
    ) -> IssuedPasswordResetToken:
        """Generate a raw reset token and its hashed ``PasswordResetToken`` entity."""
        current = now or datetime.now(UTC)
        raw_token = secrets.token_urlsafe(self._nbytes)
        token_hash = self.hash_token(raw_token)
        entity = PasswordResetToken(
            tenant_id=tenant_id,
            reset_id=uuid.uuid4(),
            user_id=user_id,
            token_hash=token_hash,
            expires_at=current + self._ttl,
            ip_address=ip_address,
            created_at=current,
        )
        return IssuedPasswordResetToken(raw_token=raw_token, entity=entity)

    @staticmethod
    def hash_token(raw_token: str) -> str:
        """Return SHA-256 hex digest of ``raw_token``."""
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @classmethod
    def verify_hash(cls, raw_token: str, expected_hash: str) -> bool:
        """Constant-time verification of a raw token against a stored SHA-256 digest."""
        return hmac.compare_digest(cls.hash_token(raw_token), expected_hash)

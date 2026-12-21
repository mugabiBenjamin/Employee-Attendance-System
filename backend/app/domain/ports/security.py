"""Security ports for password hashing and token issuance/verification."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID


@dataclass(frozen=True, slots=True)
class TokenPayload:
    """Verified claims extracted from an access token."""

    subject: str
    tenant_id: UUID
    user_id: int
    jti: str
    issued_at: datetime
    expires_at: datetime
    roles: tuple[str, ...] = ()


@runtime_checkable
class PasswordHasherPort(Protocol):
    """Password hashing contract (Argon2id primary + legacy bcrypt verification)."""

    def hash(self, plain_password: str) -> str: ...
    def verify(self, plain_password: str, password_hash: str) -> bool: ...
    def needs_rehash(self, password_hash: str) -> bool: ...


@runtime_checkable
class TokenProviderPort(Protocol):
    """JWT access-token and high-entropy opaque-token provider contract."""

    def create_access_token(
        self,
        *,
        tenant_id: UUID,
        user_id: int,
        roles: tuple[str, ...] = (),
    ) -> tuple[str, TokenPayload]: ...

    def decode_access_token(self, token: str) -> TokenPayload: ...

    def generate_opaque_token(self, *, nbytes: int = 32) -> str: ...

    def hash_opaque_token(self, raw_token: str) -> str: ...

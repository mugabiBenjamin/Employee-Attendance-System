"""Security ports for password hashing, JWT/opaque tokens, and WebAuthn passkeys."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable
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


@dataclass(frozen=True, slots=True)
class WebAuthnRegistrationOptions:
    """Generated WebAuthn registration challenge and client options JSON."""

    challenge: bytes
    options_json: str


@dataclass(frozen=True, slots=True)
class WebAuthnVerifiedRegistration:
    """Verified WebAuthn registration attestation output."""

    webauthn_credential_id: bytes
    public_key: bytes
    sign_count: int
    aaguid: str | None = None
    transports: tuple[str, ...] = ()
    backed_up: bool = False


@dataclass(frozen=True, slots=True)
class WebAuthnAuthenticationOptions:
    """Generated WebAuthn authentication challenge and client options JSON."""

    challenge: bytes
    options_json: str


@dataclass(frozen=True, slots=True)
class WebAuthnVerifiedAuthentication:
    """Verified WebAuthn assertion output."""

    webauthn_credential_id: bytes
    new_sign_count: int
    backed_up: bool = False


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


@runtime_checkable
class PasskeyProviderPort(Protocol):
    """WebAuthn / FIDO2 passkey options generator and cryptographic verifier."""

    def generate_registration_options(
        self,
        *,
        user_id: int,
        username: str,
        display_name: str,
        existing_credential_ids: Sequence[bytes] = (),
    ) -> WebAuthnRegistrationOptions: ...

    def verify_registration(
        self,
        *,
        credential_json: str | dict[str, Any],
        expected_challenge: bytes,
    ) -> WebAuthnVerifiedRegistration: ...

    def generate_authentication_options(
        self,
        *,
        allowed_credential_ids: Sequence[bytes] = (),
    ) -> WebAuthnAuthenticationOptions: ...

    def verify_authentication(
        self,
        *,
        credential_json: str | dict[str, Any],
        expected_challenge: bytes,
        credential_public_key: bytes,
        current_sign_count: int,
    ) -> WebAuthnVerifiedAuthentication: ...


@runtime_checkable
class ChallengeStorePort(Protocol):
    """Single-use TTL store for WebAuthn registration and authentication challenges."""

    async def store(self, key: str, challenge: bytes, *, ttl_seconds: int = 300) -> None: ...
    async def pop(self, key: str) -> bytes | None: ...
    async def close(self) -> None: ...

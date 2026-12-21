"""JWT access-token issuance/verification and cryptographic opaque-token provider."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError

from app.domain.exceptions import AuthenticationError
from app.domain.ports.security import TokenPayload
from app.infrastructure.config.settings import Settings


class JwtTokenProvider:
    """Implements ``app.domain.ports.TokenProviderPort`` using PyJWT + SHA-256 opaque tokens."""

    def __init__(
        self,
        *,
        secret_key: str,
        algorithm: str = "HS256",
        access_token_expire_minutes: int = 15,
        issuer: str = "employee-attendance-api",
    ) -> None:
        if not secret_key:
            raise ValueError("JWT secret_key cannot be empty")
        self._secret_key = secret_key
        self._algorithm = algorithm
        self._access_ttl = timedelta(minutes=access_token_expire_minutes)
        self._issuer = issuer

    @classmethod
    def from_settings(cls, settings: Settings) -> JwtTokenProvider:
        return cls(
            secret_key=settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
            access_token_expire_minutes=settings.access_token_expire_minutes,
        )

    def create_access_token(
        self,
        *,
        tenant_id: UUID,
        user_id: int,
        roles: tuple[str, ...] = (),
    ) -> tuple[str, TokenPayload]:
        """Issue a signed short-lived JWT access token (default 15 minutes)."""
        now = datetime.now(UTC).replace(microsecond=0)
        expires_at = now + self._access_ttl
        jti = str(uuid.uuid4())
        subject = str(user_id)

        claims: dict[str, Any] = {
            "sub": subject,
            "tid": str(tenant_id),
            "jti": jti,
            "type": "access",
            "roles": list(roles),
            "iss": self._issuer,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
        encoded = jwt.encode(claims, self._secret_key, algorithm=self._algorithm)
        payload = TokenPayload(
            subject=subject,
            tenant_id=tenant_id,
            user_id=user_id,
            jti=jti,
            issued_at=now,
            expires_at=expires_at,
            roles=tuple(roles),
        )
        return encoded, payload

    def decode_access_token(self, token: str) -> TokenPayload:
        """Verify JWT signature, expiry, issuer, and token type, returning ``TokenPayload``."""
        if not token:
            raise AuthenticationError("Missing access token", code="missing_token")
        try:
            claims = jwt.decode(
                token,
                self._secret_key,
                algorithms=[self._algorithm],
                issuer=self._issuer,
                options={"require": ["sub", "tid", "jti", "type", "iat", "exp"]},
            )
        except ExpiredSignatureError as exc:
            raise AuthenticationError("Access token has expired", code="token_expired") from exc
        except InvalidTokenError as exc:
            raise AuthenticationError("Invalid access token", code="invalid_token") from exc

        if claims.get("type") != "access":
            raise AuthenticationError("Invalid token type", code="invalid_token_type")

        try:
            subject = str(claims["sub"])
            user_id = int(subject)
            tenant_id = UUID(str(claims["tid"]))
            jti = str(claims["jti"])
            issued_at = datetime.fromtimestamp(int(claims["iat"]), tz=UTC)
            expires_at = datetime.fromtimestamp(int(claims["exp"]), tz=UTC)
            raw_roles = claims.get("roles") or []
            roles = tuple(str(r) for r in raw_roles)
        except (KeyError, ValueError, TypeError) as exc:
            raise AuthenticationError(
                "Malformed access token claims",
                code="invalid_token",
            ) from exc

        return TokenPayload(
            subject=subject,
            tenant_id=tenant_id,
            user_id=user_id,
            jti=jti,
            issued_at=issued_at,
            expires_at=expires_at,
            roles=roles,
        )

    def generate_opaque_token(self, *, nbytes: int = 32) -> str:
        """Generate a cryptographically secure URL-safe opaque token."""
        if nbytes < 16:
            raise ValueError("nbytes must be at least 16 for cryptographic entropy")
        return secrets.token_urlsafe(nbytes)

    def hash_opaque_token(self, raw_token: str) -> str:
        """Compute deterministic SHA-256 hex digest of an opaque token."""
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

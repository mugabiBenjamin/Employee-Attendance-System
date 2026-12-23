"""WebAuthn / FIDO2 Passkey provider and TTL challenge store using ``py_webauthn``."""

from __future__ import annotations

import contextlib
import json
import logging
import secrets
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import webauthn
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidRegistrationResponse,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.domain.exceptions import AuthenticationError
from app.domain.ports.security import (
    WebAuthnAuthenticationOptions,
    WebAuthnRegistrationOptions,
    WebAuthnVerifiedAuthentication,
    WebAuthnVerifiedRegistration,
)
from app.infrastructure.config.settings import Settings

logger = logging.getLogger(__name__)


class InMemoryChallengeStore:
    """Implements ``app.domain.ports.ChallengeStorePort`` with single-use TTL semantics."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[bytes, datetime]] = {}

    async def store(self, key: str, challenge: bytes, *, ttl_seconds: int = 300) -> None:
        now = datetime.now(UTC)
        self._purge_expired(now)
        self._store[key] = (challenge, now + timedelta(seconds=max(1, ttl_seconds)))

    async def pop(self, key: str) -> bytes | None:
        now = datetime.now(UTC)
        self._purge_expired(now)
        entry = self._store.pop(key, None)
        if entry is None:
            return None
        challenge, expires_at = entry
        if now >= expires_at:
            return None
        return challenge

    async def close(self) -> None:
        self._store.clear()

    def _purge_expired(self, now: datetime) -> None:
        expired = [k for k, (_, exp) in self._store.items() if now >= exp]
        for key in expired:
            self._store.pop(key, None)


class RedisChallengeStore:
    """Redis-backed single-use TTL challenge store with in-memory failover.

    Challenges are popped atomically with ``GETDEL`` so concurrent verification
    attempts on different workers cannot redeem the same challenge twice.
    """

    def __init__(
        self,
        redis_url: str,
        *,
        fallback: InMemoryChallengeStore | None = None,
        key_prefix: str = "webauthn:challenge:",
        socket_timeout: float = 0.5,
        socket_connect_timeout: float = 0.5,
        retry_cooldown_seconds: float = 15.0,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        import redis.asyncio as aioredis

        self._fallback = fallback or InMemoryChallengeStore()
        self._key_prefix = key_prefix
        self._time = time_fn or time.monotonic
        self._retry_cooldown = retry_cooldown_seconds
        self._unhealthy_until: float = 0.0
        self._client: aioredis.Redis = aioredis.from_url(
            redis_url,
            socket_timeout=socket_timeout,
            socket_connect_timeout=socket_connect_timeout,
            decode_responses=False,
        )

    @property
    def is_using_fallback(self) -> bool:
        return self._time() < self._unhealthy_until

    def _redis_key(self, key: str) -> str:
        return f"{self._key_prefix}{key}"

    def _mark_unhealthy(self, exc: Exception) -> None:
        self._unhealthy_until = self._time() + self._retry_cooldown
        logger.warning(
            "Redis unavailable for WebAuthn challenges; falling back to in-memory store "
            "for %.1fs: %s",
            self._retry_cooldown,
            exc,
        )

    async def store(self, key: str, challenge: bytes, *, ttl_seconds: int = 300) -> None:
        ttl = max(1, int(ttl_seconds))
        if self.is_using_fallback:
            await self._fallback.store(key, challenge, ttl_seconds=ttl)
            return
        try:
            await self._client.set(self._redis_key(key), challenge, ex=ttl)
        except Exception as exc:
            self._mark_unhealthy(exc)
            await self._fallback.store(key, challenge, ttl_seconds=ttl)

    async def pop(self, key: str) -> bytes | None:
        if self.is_using_fallback:
            return await self._fallback.pop(key)
        try:
            raw = await self._client.getdel(self._redis_key(key))
        except Exception as exc:
            self._mark_unhealthy(exc)
            return await self._fallback.pop(key)
        if raw is None:
            return None
        return raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await self._client.aclose()
        await self._fallback.close()


def create_challenge_store(redis_url: str | None) -> InMemoryChallengeStore | RedisChallengeStore:
    """Use Redis-backed distributed challenges when configured, else in-memory fallback."""
    if redis_url:
        return RedisChallengeStore(redis_url)
    return InMemoryChallengeStore()


class WebAuthnPasskeyProvider:
    """Implements ``app.domain.ports.PasskeyProviderPort`` using ``py_webauthn``."""

    def __init__(
        self,
        *,
        rp_id: str,
        rp_name: str,
        origin: str,
        require_user_verification: bool = False,
    ) -> None:
        self._rp_id = rp_id
        self._rp_name = rp_name
        self._origin = origin
        self._require_user_verification = require_user_verification

    @classmethod
    def from_settings(cls, settings: Settings) -> WebAuthnPasskeyProvider:
        return cls(
            rp_id=settings.webauthn_rp_id,
            rp_name=settings.webauthn_rp_name,
            origin=settings.webauthn_origin,
        )

    def generate_registration_options(
        self,
        *,
        user_id: int,
        username: str,
        display_name: str,
        existing_credential_ids: Sequence[bytes] = (),
    ) -> WebAuthnRegistrationOptions:
        """Generate PublicKeyCredentialCreationOptions JSON and random 32-byte challenge."""
        challenge = secrets.token_bytes(32)
        exclude = [
            PublicKeyCredentialDescriptor(id=cred_id) for cred_id in existing_credential_ids
        ]
        options = webauthn.generate_registration_options(
            rp_id=self._rp_id,
            rp_name=self._rp_name,
            user_id=str(user_id).encode("utf-8"),
            user_name=username,
            user_display_name=display_name,
            challenge=challenge,
            exclude_credentials=exclude or None,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.PREFERRED,
            ),
        )
        return WebAuthnRegistrationOptions(
            challenge=challenge,
            options_json=webauthn.options_to_json(options),
        )

    def verify_registration(
        self,
        *,
        credential_json: str | dict[str, Any],
        expected_challenge: bytes,
    ) -> WebAuthnVerifiedRegistration:
        """Cryptographically verify a WebAuthn registration attestation response."""
        try:
            verified = webauthn.verify_registration_response(
                credential=credential_json,
                expected_challenge=expected_challenge,
                expected_rp_id=self._rp_id,
                expected_origin=self._origin,
                require_user_verification=self._require_user_verification,
            )
        except (InvalidRegistrationResponse, ValueError, KeyError, TypeError) as exc:
            raise AuthenticationError(
                f"Passkey registration verification failed: {exc}",
                code="webauthn_registration_failed",
            ) from exc

        transports = _extract_transports(credential_json)
        return WebAuthnVerifiedRegistration(
            webauthn_credential_id=verified.credential_id,
            public_key=verified.credential_public_key,
            sign_count=verified.sign_count,
            aaguid=str(verified.aaguid) if verified.aaguid else None,
            transports=transports,
            backed_up=bool(verified.credential_backed_up),
        )

    def generate_authentication_options(
        self,
        *,
        allowed_credential_ids: Sequence[bytes] = (),
    ) -> WebAuthnAuthenticationOptions:
        """Generate PublicKeyCredentialRequestOptions JSON and random 32-byte challenge."""
        challenge = secrets.token_bytes(32)
        allow = [PublicKeyCredentialDescriptor(id=cred_id) for cred_id in allowed_credential_ids]
        options = webauthn.generate_authentication_options(
            rp_id=self._rp_id,
            challenge=challenge,
            allow_credentials=allow or None,
            user_verification=UserVerificationRequirement.PREFERRED,
        )
        return WebAuthnAuthenticationOptions(
            challenge=challenge,
            options_json=webauthn.options_to_json(options),
        )

    def verify_authentication(
        self,
        *,
        credential_json: str | dict[str, Any],
        expected_challenge: bytes,
        credential_public_key: bytes,
        current_sign_count: int,
    ) -> WebAuthnVerifiedAuthentication:
        """Cryptographically verify a WebAuthn assertion response and sign_count."""
        try:
            verified = webauthn.verify_authentication_response(
                credential=credential_json,
                expected_challenge=expected_challenge,
                expected_rp_id=self._rp_id,
                expected_origin=self._origin,
                credential_public_key=credential_public_key,
                credential_current_sign_count=current_sign_count,
                require_user_verification=self._require_user_verification,
            )
        except (InvalidAuthenticationResponse, ValueError, KeyError, TypeError) as exc:
            raise AuthenticationError(
                f"Passkey authentication verification failed: {exc}",
                code="webauthn_authentication_failed",
            ) from exc

        return WebAuthnVerifiedAuthentication(
            webauthn_credential_id=verified.credential_id,
            new_sign_count=verified.new_sign_count,
            backed_up=bool(verified.credential_backed_up),
        )

    @staticmethod
    def extract_raw_credential_id(credential: dict[str, Any] | str) -> bytes:
        """Extract raw bytes of ``rawId`` or ``id`` from a WebAuthn JSON credential payload."""
        payload: dict[str, Any] = (
            json.loads(credential) if isinstance(credential, str) else credential
        )
        raw_id = payload.get("rawId") or payload.get("id")
        if not isinstance(raw_id, str) or not raw_id:
            raise AuthenticationError(
                "WebAuthn credential payload missing credential id",
                code="webauthn_invalid_payload",
            )
        try:
            return bytes(base64url_to_bytes(raw_id))
        except Exception as exc:
            raise AuthenticationError(
                "Invalid base64url credential id in WebAuthn payload",
                code="webauthn_invalid_payload",
            ) from exc

    @staticmethod
    def encode_credential_id(raw_id: bytes) -> str:
        """Encode raw credential bytes to base64url."""
        return str(bytes_to_base64url(raw_id))


def _extract_transports(credential_json: str | dict[str, Any]) -> tuple[str, ...]:
    payload: dict[str, Any] = (
        json.loads(credential_json) if isinstance(credential_json, str) else credential_json
    )
    response = payload.get("response")
    if isinstance(response, dict):
        raw_transports = response.get("transports")
        if isinstance(raw_transports, list):
            return tuple(str(t) for t in raw_transports)
    return ()

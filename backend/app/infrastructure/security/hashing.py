"""Argon2id primary password hashing with transparent legacy bcrypt verification & rehash."""

from __future__ import annotations

import bcrypt
from argon2 import PasswordHasher as Argon2Hasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_BCRYPT_PREFIXES = ("$2a$", "$2b$", "$2y$")


class Argon2PasswordHasher:
    """Implements ``app.domain.ports.PasswordHasherPort``.

    - New passwords are always hashed with **Argon2id** (OWASP-recommended parameters).
    - Existing legacy ``bcrypt`` hashes (``$2a$`` / ``$2b$`` / ``$2y$``) are verified
      transparently using constant-time ``bcrypt.checkpw``.
    - ``needs_rehash()`` returns ``True`` for any legacy bcrypt hash or Argon2 hash
      with outdated cost parameters, enabling seamless transparent upgrade on login.
    """

    def __init__(
        self,
        *,
        time_cost: int = 3,
        memory_cost: int = 65536,
        parallelism: int = 2,
        hash_len: int = 32,
        salt_len: int = 16,
    ) -> None:
        self._argon2 = Argon2Hasher(
            time_cost=time_cost,
            memory_cost=memory_cost,
            parallelism=parallelism,
            hash_len=hash_len,
            salt_len=salt_len,
        )

    def hash(self, plain_password: str) -> str:
        """Hash ``plain_password`` using Argon2id."""
        if not plain_password:
            raise ValueError("Password cannot be empty")
        return self._argon2.hash(plain_password)

    def verify(self, plain_password: str, password_hash: str) -> bool:
        """Verify ``plain_password`` against an Argon2id or legacy bcrypt hash."""
        if not plain_password or not password_hash:
            return False

        if password_hash.startswith(_BCRYPT_PREFIXES):
            try:
                return bcrypt.checkpw(
                    plain_password.encode("utf-8"),
                    password_hash.encode("utf-8"),
                )
            except (ValueError, TypeError):
                return False

        try:
            return bool(self._argon2.verify(password_hash, plain_password))
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        """Return True if ``password_hash`` is legacy bcrypt or uses outdated Argon2 params."""
        if not password_hash:
            return True
        if password_hash.startswith(_BCRYPT_PREFIXES):
            return True
        try:
            return bool(self._argon2.check_needs_rehash(password_hash))
        except InvalidHashError:
            return True

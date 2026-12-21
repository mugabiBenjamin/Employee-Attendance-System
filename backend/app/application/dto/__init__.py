"""Strict allow-listed application DTOs (pure Python, zero framework imports)."""

from __future__ import annotations

from app.application.dto.auth import (
    AuthenticatedUserDTO,
    AuthSessionDTO,
    LoginCommand,
    LogoutCommand,
    PasskeyCredentialDTO,
    PasskeyLoginOptionsCommand,
    PasskeyLoginOptionsDTO,
    PasskeyLoginVerifyCommand,
    PasskeyRegistrationOptionsDTO,
    PasskeyRegistrationVerifyCommand,
    PasswordResetConfirmCommand,
    PasswordResetRequestCommand,
    PasswordResetRequestResultDTO,
    RefreshTokenCommand,
)

__all__ = [
    "AuthSessionDTO",
    "AuthenticatedUserDTO",
    "LoginCommand",
    "LogoutCommand",
    "PasskeyCredentialDTO",
    "PasskeyLoginOptionsCommand",
    "PasskeyLoginOptionsDTO",
    "PasskeyLoginVerifyCommand",
    "PasskeyRegistrationOptionsDTO",
    "PasskeyRegistrationVerifyCommand",
    "PasswordResetConfirmCommand",
    "PasswordResetRequestCommand",
    "PasswordResetRequestResultDTO",
    "RefreshTokenCommand",
]

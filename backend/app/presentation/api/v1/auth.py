"""Authentication, rotating refresh token, password reset, and WebAuthn passkey REST routes."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from app.application.dto.auth import (
    AuthenticatedUserDTO,
    AuthSessionDTO,
    LoginCommand,
    LogoutCommand,
    PasskeyCredentialDTO,
    PasskeyLoginOptionsCommand,
    PasskeyLoginVerifyCommand,
    PasskeyRegistrationVerifyCommand,
    PasswordResetConfirmCommand,
    PasswordResetRequestCommand,
    RefreshTokenCommand,
)
from app.application.services.auth_service import AuthService
from app.domain.exceptions import AuthenticationError
from app.domain.policies import ActorContext
from app.infrastructure.config.settings import Settings
from app.presentation.dependencies.auth import (
    extract_audit_context,
    get_app_settings,
    get_auth_service,
    get_current_actor,
)
from app.presentation.validation import OptionalPlainText, PlainText, StrictSchema

REFRESH_COOKIE_NAME = "refresh_token"
REFRESH_COOKIE_PATH = "/api/v1/auth"

router = APIRouter(prefix="/auth", tags=["auth"])


# ---------------------------------------------------------------------------
# Strict allow-listed Pydantic v2 request/response schemas (extra="forbid")
# ---------------------------------------------------------------------------


class LoginRequest(StrictSchema):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    tenant_slug: PlainText | None = Field(default=None, min_length=1, max_length=100)
    tenant_id: UUID | None = None


class LogoutRequest(StrictSchema):
    revoke_all_sessions: bool = False


class PasswordResetRequestBody(StrictSchema):
    email: EmailStr
    tenant_slug: PlainText | None = Field(default=None, min_length=1, max_length=100)
    tenant_id: UUID | None = None


class PasswordResetConfirmBody(StrictSchema):
    token: PlainText = Field(min_length=16, max_length=512)
    new_password: str = Field(min_length=8, max_length=256)
    tenant_slug: PlainText | None = Field(default=None, min_length=1, max_length=100)
    tenant_id: UUID | None = None


class PasskeyRegisterVerifyBody(StrictSchema):
    credential: dict[str, Any] | str
    nickname: OptionalPlainText = Field(default=None, max_length=128)


class PasskeyLoginOptionsBody(StrictSchema):
    email: EmailStr
    tenant_slug: PlainText | None = Field(default=None, min_length=1, max_length=100)
    tenant_id: UUID | None = None


class PasskeyLoginVerifyBody(StrictSchema):
    email: EmailStr
    credential: dict[str, Any] | str
    tenant_slug: PlainText | None = Field(default=None, min_length=1, max_length=100)
    tenant_id: UUID | None = None


class AuthenticatedUserResponse(BaseModel):
    user_id: int
    tenant_id: UUID
    employee_id: str | None
    email: str
    first_name: str
    last_name: str
    full_name: str
    job_title: str | None
    department_id: int | None
    roles: list[str]
    permissions: list[str]


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: AuthenticatedUserResponse


class MessageResponse(BaseModel):
    accepted: bool = True
    message: str


class PasskeyOptionsResponse(BaseModel):
    options: dict[str, Any]


class PasskeyCredentialResponse(BaseModel):
    credential_id: UUID
    nickname: str | None
    transports: list[str]
    backed_up: bool
    created_at: datetime | None
    last_used_at: datetime | None


# ---------------------------------------------------------------------------
# Cookie & DTO serialization helpers
# ---------------------------------------------------------------------------


def _set_refresh_cookie(
    response: Response,
    *,
    raw_token: str,
    max_age: int,
    settings: Settings,
) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path=REFRESH_COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response, *, settings: Settings) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path=REFRESH_COOKIE_PATH,
    )


def _to_user_response(dto: AuthenticatedUserDTO) -> AuthenticatedUserResponse:
    return AuthenticatedUserResponse(
        user_id=dto.user_id,
        tenant_id=dto.tenant_id,
        employee_id=dto.employee_id,
        email=dto.email,
        first_name=dto.first_name,
        last_name=dto.last_name,
        full_name=dto.full_name,
        job_title=dto.job_title,
        department_id=dto.department_id,
        roles=[r.value for r in dto.roles],
        permissions=[p.value for p in dto.permissions],
    )


def _to_token_response(session: AuthSessionDTO) -> TokenResponse:
    return TokenResponse(
        access_token=session.access_token,
        token_type=session.token_type,
        expires_in=session.expires_in,
        user=_to_user_response(session.user),
    )


def _to_passkey_response(dto: PasskeyCredentialDTO) -> PasskeyCredentialResponse:
    return PasskeyCredentialResponse(
        credential_id=dto.credential_id,
        nickname=dto.nickname,
        transports=list(dto.transports),
        backed_up=dto.backed_up,
        created_at=dto.created_at,
        last_used_at=dto.last_used_at,
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("/login", response_model=TokenResponse, status_code=status.HTTP_200_OK)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_service: AuthService = Depends(get_auth_service),
) -> TokenResponse:
    """Authenticate with email + password and issue access token + HttpOnly refresh cookie."""
    session = await auth_service.login(
        LoginCommand(
            email=str(body.email),
            password=body.password,
            tenant_slug=body.tenant_slug,
            tenant_id=body.tenant_id,
        ),
        audit_context=extract_audit_context(request),
    )
    _set_refresh_cookie(
        response,
        raw_token=session.refresh_token,
        max_age=session.refresh_expires_in,
        settings=settings,
    )
    return _to_token_response(session)


@router.post("/refresh", response_model=TokenResponse, status_code=status.HTTP_200_OK)
async def refresh_token(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_service: AuthService = Depends(get_auth_service),
) -> TokenResponse:
    """Rotate the HttpOnly refresh cookie and return a fresh short-lived access token."""
    raw_cookie = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_cookie:
        raise AuthenticationError("Missing refresh token cookie", code="missing_refresh_token")

    try:
        session = await auth_service.refresh(
            RefreshTokenCommand(refresh_token=raw_cookie),
            audit_context=extract_audit_context(request),
        )
    except AuthenticationError:
        _clear_refresh_cookie(response, settings=settings)
        raise

    _set_refresh_cookie(
        response,
        raw_token=session.refresh_token,
        max_age=session.refresh_expires_in,
        settings=settings,
    )
    return _to_token_response(session)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    body: LogoutRequest | None = None,
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    auth_service: AuthService = Depends(get_auth_service),
) -> Response:
    """Revoke active refresh token (or all sessions), clear cookie, and record LOGOUT audit."""
    raw_cookie = request.cookies.get(REFRESH_COOKIE_NAME)
    await auth_service.logout(
        actor,
        LogoutCommand(
            refresh_token=raw_cookie,
            revoke_all_sessions=body.revoke_all_sessions if body is not None else False,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    response.status_code = status.HTTP_204_NO_CONTENT
    _clear_refresh_cookie(response, settings=settings)
    return response


@router.get("/me", response_model=AuthenticatedUserResponse, status_code=status.HTTP_200_OK)
async def get_me(
    actor: ActorContext = Depends(get_current_actor),
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthenticatedUserResponse:
    """Return the authenticated user's profile, roles, and effective permissions."""
    profile = await auth_service.get_current_user_profile(actor)
    return _to_user_response(profile)


@router.post(
    "/password-reset/request",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_password_reset(
    body: PasswordResetRequestBody,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
) -> MessageResponse:
    """Initiate a single-use password reset token email without enumerating accounts."""
    result, _raw_token = await auth_service.request_password_reset(
        PasswordResetRequestCommand(
            email=str(body.email),
            tenant_slug=body.tenant_slug,
            tenant_id=body.tenant_id,
        ),
        audit_context=extract_audit_context(request),
    )
    return MessageResponse(accepted=result.accepted, message=result.message)


@router.post(
    "/password-reset/confirm",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
)
async def confirm_password_reset(
    body: PasswordResetConfirmBody,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_service: AuthService = Depends(get_auth_service),
) -> MessageResponse:
    """Redeem a single-use reset token, update Argon2id hash, and revoke all active sessions."""
    await auth_service.confirm_password_reset(
        PasswordResetConfirmCommand(
            token=body.token,
            new_password=body.new_password,
            tenant_slug=body.tenant_slug,
            tenant_id=body.tenant_id,
        ),
        audit_context=extract_audit_context(request),
    )
    _clear_refresh_cookie(response, settings=settings)
    return MessageResponse(accepted=True, message="Password has been reset successfully.")


@router.post(
    "/passkeys/register/options",
    response_model=PasskeyOptionsResponse,
    status_code=status.HTTP_200_OK,
)
async def passkey_register_options(
    actor: ActorContext = Depends(get_current_actor),
    auth_service: AuthService = Depends(get_auth_service),
) -> PasskeyOptionsResponse:
    """Generate WebAuthn PublicKeyCredentialCreationOptions for the authenticated user."""
    dto = await auth_service.begin_passkey_registration(actor)
    return PasskeyOptionsResponse(options=json.loads(dto.options_json))


@router.post(
    "/passkeys/register/verify",
    response_model=PasskeyCredentialResponse,
    status_code=status.HTTP_201_CREATED,
)
async def passkey_register_verify(
    body: PasskeyRegisterVerifyBody,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    auth_service: AuthService = Depends(get_auth_service),
) -> PasskeyCredentialResponse:
    """Verify WebAuthn registration attestation and persist the new passkey."""
    dto = await auth_service.verify_passkey_registration(
        actor,
        PasskeyRegistrationVerifyCommand(
            credential_json=body.credential,
            nickname=body.nickname,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_passkey_response(dto)


@router.post(
    "/passkeys/login/options",
    response_model=PasskeyOptionsResponse,
    status_code=status.HTTP_200_OK,
)
async def passkey_login_options(
    body: PasskeyLoginOptionsBody,
    auth_service: AuthService = Depends(get_auth_service),
) -> PasskeyOptionsResponse:
    """Generate WebAuthn PublicKeyCredentialRequestOptions for passwordless login."""
    dto = await auth_service.begin_passkey_login(
        PasskeyLoginOptionsCommand(
            email=str(body.email),
            tenant_slug=body.tenant_slug,
            tenant_id=body.tenant_id,
        )
    )
    return PasskeyOptionsResponse(options=json.loads(dto.options_json))


@router.post(
    "/passkeys/login/verify",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
)
async def passkey_login_verify(
    body: PasskeyLoginVerifyBody,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_service: AuthService = Depends(get_auth_service),
) -> TokenResponse:
    """Verify WebAuthn assertion, advance sign_count, and issue access token + refresh cookie."""
    session = await auth_service.verify_passkey_login(
        PasskeyLoginVerifyCommand(
            email=str(body.email),
            credential_json=body.credential,
            tenant_slug=body.tenant_slug,
            tenant_id=body.tenant_id,
        ),
        audit_context=extract_audit_context(request),
    )
    _set_refresh_cookie(
        response,
        raw_token=session.refresh_token,
        max_age=session.refresh_expires_in,
        settings=settings,
    )
    return _to_token_response(session)

"""Multi-tenant SaaS onboarding REST endpoints (tenant signup, invites, acceptance, checklist)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from app.application.dto.onboarding import (
    AcceptInvitationCommand,
    CreateInvitationCommand,
    InvitationDTO,
    OnboardingStatusDTO,
    RegisterTenantCommand,
)
from app.application.services.onboarding_service import OnboardingService
from app.domain.enums import EmployeeType, InvitationStatus, TenantPlan
from app.domain.policies import ActorContext
from app.infrastructure.config.settings import Settings
from app.presentation.api.v1.auth import TokenResponse, _set_refresh_cookie, _to_token_response
from app.presentation.dependencies.auth import (
    extract_audit_context,
    get_app_settings,
    get_current_actor,
)
from app.presentation.dependencies.organization import get_onboarding_service
from app.presentation.validation import (
    OptionalPhoneText,
    OptionalPlainText,
    PlainText,
    StrictSchema,
    TenantSlugText,
    TimezoneText,
)

router = APIRouter(prefix="/onboarding", tags=["onboarding"])


class RegisterTenantRequest(StrictSchema):
    tenant_slug: TenantSlugText = Field(min_length=1, max_length=63)
    tenant_name: PlainText = Field(min_length=1, max_length=150)
    admin_email: EmailStr
    admin_password: str = Field(min_length=8, max_length=256)
    admin_first_name: PlainText = Field(min_length=1, max_length=100)
    admin_last_name: PlainText = Field(min_length=1, max_length=100)
    timezone: TimezoneText = Field(default="UTC", min_length=1, max_length=64)
    plan: TenantPlan = TenantPlan.FREE


class CreateInvitationRequest(StrictSchema):
    email: EmailStr
    role_id: int = Field(ge=1)
    department_id: int | None = Field(default=None, ge=1)
    supervisor_id: int | None = Field(default=None, ge=1)
    shift_pattern_id: int | None = Field(default=None, ge=1)
    employee_type: EmployeeType = EmployeeType.FULL_TIME
    job_title: OptionalPlainText = Field(default=None, max_length=100)


class AcceptInvitationRequest(StrictSchema):
    token: PlainText = Field(min_length=16, max_length=512)
    password: str = Field(min_length=8, max_length=256)
    first_name: PlainText = Field(min_length=1, max_length=100)
    last_name: PlainText = Field(min_length=1, max_length=100)
    phone: OptionalPhoneText = Field(default=None, max_length=25)
    tenant_id: UUID | None = None
    tenant_slug: OptionalPlainText = Field(default=None, max_length=100)


class TenantResponse(BaseModel):
    tenant_id: UUID
    slug: str
    name: str
    timezone: str
    plan: str
    is_active: bool
    created_at: datetime | None


class RegisterTenantResponse(BaseModel):
    tenant: TenantResponse
    session: TokenResponse
    default_department_id: int
    seeded_roles: list[str]


class InvitationResponse(BaseModel):
    invitation_id: UUID
    tenant_id: UUID
    email: str
    role_id: int | None
    department_id: int | None
    supervisor_id: int | None
    shift_pattern_id: int | None
    employee_type: str
    job_title: str | None
    status: str
    expires_at: datetime
    accepted_at: datetime | None
    accepted_user_id: int | None
    created_at: datetime | None


class OnboardingStatusResponse(BaseModel):
    user_id: int
    tenant_id: UUID
    profile_completed: bool
    has_emergency_contact: bool
    has_passkey: bool
    has_primary_department: bool
    has_active_shift: bool
    completion_percentage: int


def _to_invitation_response(dto: InvitationDTO) -> InvitationResponse:
    return InvitationResponse(
        invitation_id=dto.invitation_id,
        tenant_id=dto.tenant_id,
        email=dto.email,
        role_id=dto.role_id,
        department_id=dto.department_id,
        supervisor_id=dto.supervisor_id,
        shift_pattern_id=dto.shift_pattern_id,
        employee_type=dto.employee_type.value,
        job_title=dto.job_title,
        status=dto.status.value,
        expires_at=dto.expires_at,
        accepted_at=dto.accepted_at,
        accepted_user_id=dto.accepted_user_id,
        created_at=dto.created_at,
    )


def _to_status_response(dto: OnboardingStatusDTO) -> OnboardingStatusResponse:
    return OnboardingStatusResponse(
        user_id=dto.user_id,
        tenant_id=dto.tenant_id,
        profile_completed=dto.profile_completed,
        has_emergency_contact=dto.has_emergency_contact,
        has_passkey=dto.has_passkey,
        has_primary_department=dto.has_primary_department,
        has_active_shift=dto.has_active_shift,
        completion_percentage=dto.completion_percentage,
    )


@router.post(
    "/tenants/register",
    response_model=RegisterTenantResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_tenant(
    body: RegisterTenantRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    onboarding_service: OnboardingService = Depends(get_onboarding_service),
) -> RegisterTenantResponse:
    """Atomically register a new tenant, seed defaults, create super_admin, and start session."""
    result = await onboarding_service.register_tenant(
        RegisterTenantCommand(
            tenant_slug=body.tenant_slug,
            tenant_name=body.tenant_name,
            admin_email=str(body.admin_email),
            admin_password=body.admin_password,
            admin_first_name=body.admin_first_name,
            admin_last_name=body.admin_last_name,
            timezone=body.timezone,
            plan=body.plan,
        ),
        audit_context=extract_audit_context(request),
    )
    _set_refresh_cookie(
        response,
        raw_token=result.session.refresh_token,
        max_age=result.session.refresh_expires_in,
        settings=settings,
    )
    return RegisterTenantResponse(
        tenant=TenantResponse(
            tenant_id=result.tenant.tenant_id,
            slug=result.tenant.slug,
            name=result.tenant.name,
            timezone=result.tenant.timezone,
            plan=result.tenant.plan.value,
            is_active=result.tenant.is_active,
            created_at=result.tenant.created_at,
        ),
        session=_to_token_response(result.session),
        default_department_id=result.default_department_id,
        seeded_roles=[r.value for r in result.seeded_roles],
    )


@router.post(
    "/invitations",
    response_model=InvitationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_invitation(
    body: CreateInvitationRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    onboarding_service: OnboardingService = Depends(get_onboarding_service),
) -> InvitationResponse:
    """Invite an employee into the actor's tenant and email the single-use invite link."""
    result = await onboarding_service.create_invitation(
        actor,
        CreateInvitationCommand(
            email=str(body.email),
            role_id=body.role_id,
            department_id=body.department_id,
            supervisor_id=body.supervisor_id,
            shift_pattern_id=body.shift_pattern_id,
            employee_type=body.employee_type,
            job_title=body.job_title,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_invitation_response(result.invitation)


@router.get(
    "/invitations",
    response_model=list[InvitationResponse],
    status_code=status.HTTP_200_OK,
)
async def list_invitations(
    status_filter: InvitationStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    onboarding_service: OnboardingService = Depends(get_onboarding_service),
) -> list[InvitationResponse]:
    """List tenant employee invitations."""
    rows = await onboarding_service.list_invitations(
        actor,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return [_to_invitation_response(r) for r in rows]


@router.post(
    "/invitations/accept",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
async def accept_invitation(
    body: AcceptInvitationRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    onboarding_service: OnboardingService = Depends(get_onboarding_service),
) -> TokenResponse:
    """Accept a single-use employee invitation, provision account & defaults, and set session."""
    session = await onboarding_service.accept_invitation(
        AcceptInvitationCommand(
            token=body.token,
            password=body.password,
            first_name=body.first_name,
            last_name=body.last_name,
            phone=body.phone,
            tenant_id=body.tenant_id,
            tenant_slug=body.tenant_slug,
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


@router.post(
    "/invitations/{invitation_id}/revoke",
    response_model=InvitationResponse,
    status_code=status.HTTP_200_OK,
)
async def revoke_invitation(
    invitation_id: UUID,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    onboarding_service: OnboardingService = Depends(get_onboarding_service),
) -> InvitationResponse:
    """Revoke a pending employee invitation."""
    dto = await onboarding_service.revoke_invitation(
        actor,
        invitation_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_invitation_response(dto)


@router.get(
    "/status",
    response_model=OnboardingStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def get_onboarding_status(
    user_id: int | None = Query(default=None, ge=1),
    actor: ActorContext = Depends(get_current_actor),
    onboarding_service: OnboardingService = Depends(get_onboarding_service),
) -> OnboardingStatusResponse:
    """Return onboarding completion checklist flags for the current (or HR-selected) employee."""
    dto = await onboarding_service.get_onboarding_status(actor, target_user_id=user_id)
    return _to_status_response(dto)

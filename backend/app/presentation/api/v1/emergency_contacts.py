"""Employee emergency contacts REST endpoints (max 3 per user, unique phones)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from app.application.dto.organization import (
    _UNSET,
    CreateEmergencyContactCommand,
    EmergencyContactDTO,
    UpdateEmergencyContactCommand,
)
from app.application.services.organization_service import EmergencyContactService
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import extract_audit_context, get_current_actor
from app.presentation.dependencies.organization import get_emergency_contact_service
from app.presentation.validation import (
    OptionalMultilineText,
    OptionalPhoneText,
    PhoneText,
    PlainText,
    StrictSchema,
)

router = APIRouter(prefix="/emergency-contacts", tags=["emergency-contacts"])


class CreateEmergencyContactRequest(StrictSchema):
    user_id: int | None = Field(default=None, ge=1)
    contact_name: PlainText = Field(min_length=1, max_length=255)
    relationship: PlainText = Field(min_length=1, max_length=100)
    phone: PhoneText = Field(min_length=7, max_length=20)
    alternate_phone: OptionalPhoneText = Field(default=None, min_length=7, max_length=20)
    email: EmailStr | None = None
    address: OptionalMultilineText = Field(default=None, max_length=1000)
    is_primary: bool = False


class UpdateEmergencyContactRequest(StrictSchema):
    contact_name: PlainText | None = Field(default=None, min_length=1, max_length=255)
    relationship: PlainText | None = Field(default=None, min_length=1, max_length=100)
    phone: PhoneText | None = Field(default=None, min_length=7, max_length=20)
    alternate_phone: OptionalPhoneText = Field(default=None, min_length=7, max_length=20)
    email: EmailStr | None = None
    address: OptionalMultilineText = Field(default=None, max_length=1000)
    is_primary: bool | None = None


class EmergencyContactResponse(BaseModel):
    contact_id: int
    tenant_id: UUID
    user_id: int
    contact_name: str
    relationship: str
    phone: str
    alternate_phone: str | None
    email: str | None
    address: str | None
    is_primary: bool
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


def _to_contact_response(dto: EmergencyContactDTO) -> EmergencyContactResponse:
    return EmergencyContactResponse(
        contact_id=dto.contact_id,
        tenant_id=dto.tenant_id,
        user_id=dto.user_id,
        contact_name=dto.contact_name,
        relationship=dto.relationship,
        phone=dto.phone,
        alternate_phone=dto.alternate_phone,
        email=dto.email,
        address=dto.address,
        is_primary=dto.is_primary,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


@router.post("", response_model=EmergencyContactResponse, status_code=status.HTTP_201_CREATED)
async def create_contact(
    body: CreateEmergencyContactRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    contact_service: EmergencyContactService = Depends(get_emergency_contact_service),
) -> EmergencyContactResponse:
    target_user_id = body.user_id if body.user_id is not None else actor.user_id
    dto = await contact_service.create_contact(
        actor,
        CreateEmergencyContactCommand(
            user_id=target_user_id,
            contact_name=body.contact_name,
            relationship=body.relationship,
            phone=body.phone,
            alternate_phone=body.alternate_phone,
            email=str(body.email) if body.email is not None else None,
            address=body.address,
            is_primary=body.is_primary,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_contact_response(dto)


@router.get("", response_model=list[EmergencyContactResponse], status_code=status.HTTP_200_OK)
async def list_contacts(
    user_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    contact_service: EmergencyContactService = Depends(get_emergency_contact_service),
) -> list[EmergencyContactResponse]:
    rows = await contact_service.list_contacts(
        actor, user_id=user_id, limit=limit, offset=offset
    )
    return [_to_contact_response(r) for r in rows]


@router.get(
    "/{contact_id}",
    response_model=EmergencyContactResponse,
    status_code=status.HTTP_200_OK,
)
async def get_contact(
    contact_id: int,
    actor: ActorContext = Depends(get_current_actor),
    contact_service: EmergencyContactService = Depends(get_emergency_contact_service),
) -> EmergencyContactResponse:
    dto = await contact_service.get_contact(actor, contact_id)
    return _to_contact_response(dto)


@router.patch(
    "/{contact_id}", response_model=EmergencyContactResponse, status_code=status.HTTP_200_OK
)
async def update_contact(
    contact_id: int,
    body: UpdateEmergencyContactRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    contact_service: EmergencyContactService = Depends(get_emergency_contact_service),
) -> EmergencyContactResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "contact_name": body.contact_name if "contact_name" in fields else None,
        "relationship": body.relationship if "relationship" in fields else None,
        "phone": body.phone if "phone" in fields else None,
        "alternate_phone": body.alternate_phone if "alternate_phone" in fields else _UNSET,
        "email": (
            (str(body.email) if body.email is not None else None)
            if "email" in fields
            else _UNSET
        ),
        "address": body.address if "address" in fields else _UNSET,
        "is_primary": body.is_primary if "is_primary" in fields else None,
    }
    dto = await contact_service.update_contact(
        actor,
        contact_id,
        UpdateEmergencyContactCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_contact_response(dto)


@router.delete("/{contact_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_contact(
    contact_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    contact_service: EmergencyContactService = Depends(get_emergency_contact_service),
) -> Response:
    await contact_service.delete_contact(
        actor,
        contact_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

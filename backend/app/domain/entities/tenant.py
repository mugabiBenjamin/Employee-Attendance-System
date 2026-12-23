"""Tenant aggregate entity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.domain.enums import TenantPlan
from app.domain.exceptions import ValidationError
from app.domain.sanitization import (
    sanitize_required_text,
    sanitize_tenant_slug,
    sanitize_timezone,
)


@dataclass(slots=True)
class Tenant:
    """Multi-tenant organization root aggregate."""

    tenant_id: UUID
    slug: str
    name: str
    timezone: str = "UTC"
    plan: TenantPlan = TenantPlan.FREE
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.slug = sanitize_tenant_slug(self.slug, field="slug")
        self.name = sanitize_required_text(self.name, field="name", max_length=150)
        self.timezone = sanitize_timezone(self.timezone, field="timezone")

        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted tenant cannot have is_active=True", field="is_active"
            )

    def deactivate(self, now: datetime) -> None:
        """Soft-deactivate the tenant."""
        self.is_active = False
        self.deleted_at = now
        self.updated_at = now

    def change_plan(self, new_plan: TenantPlan, now: datetime) -> None:
        """Update the tenant's subscription tier."""
        self.plan = new_plan
        self.updated_at = now

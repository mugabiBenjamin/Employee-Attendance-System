"""Tenant aggregate entity."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.domain.enums import TenantPlan
from app.domain.exceptions import ValidationError

_SLUG_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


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
        normalized_slug = self.slug.strip().lower()
        if not _SLUG_PATTERN.match(normalized_slug):
            raise ValidationError(
                f"Invalid tenant slug {self.slug!r}: must be 1-63 lowercase "
                "alphanumeric/hyphen chars",
                field="slug",
            )
        self.slug = normalized_slug

        normalized_name = self.name.strip()
        if not normalized_name or len(normalized_name) > 150:
            raise ValidationError(
                "Tenant name must be 1-150 non-whitespace characters", field="name"
            )
        self.name = normalized_name

        normalized_tz = self.timezone.strip()
        if not normalized_tz or len(normalized_tz) > 64:
            raise ValidationError(
                "Tenant timezone must be a non-empty IANA timezone name", field="timezone"
            )
        self.timezone = normalized_tz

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

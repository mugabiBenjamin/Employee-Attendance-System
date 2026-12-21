"""Tenant root ORM model."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.enums import TenantPlan
from app.infrastructure.db.base import (
    PG_ENUMS,
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    soft_delete_check_sql,
)


class TenantModel(TimestampMixin, SoftDeleteMixin, Base):
    """Multi-tenant SaaS organization root entity."""

    __tablename__ = "tenants"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    default_timezone: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="UTC",
        server_default=text("'UTC'"),
    )
    plan: Mapped[TenantPlan] = mapped_column(
        PG_ENUMS["tenant_plan"],
        nullable=False,
        default=TenantPlan.FREE,
        server_default=text("'free'::tenant_plan"),
    )
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9]+(?:-[a-z0-9]+)*$'", name="slug_format"),
        CheckConstraint("length(trim(name)) > 0", name="name_not_empty"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_tenants_slug_active",
            "slug",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

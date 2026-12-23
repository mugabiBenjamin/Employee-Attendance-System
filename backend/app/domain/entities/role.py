"""RBAC Role and UserRole domain entities."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from app.domain.enums import Permission, RoleName, validate_permission_exists
from app.domain.exceptions import ValidationError
from app.domain.sanitization import sanitize_optional_text


@dataclass(slots=True)
class Role:
    """Tenant-scoped RBAC role with a permission toggle map."""

    tenant_id: UUID
    role_name: RoleName
    role_id: int | None = None
    description: str | None = None
    permissions: dict[str, bool] = field(default_factory=dict)
    is_active: bool = True
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.description = sanitize_optional_text(
            self.description, field="description", max_length=1000, multiline=True
        )
        for perm_key, enabled in self.permissions.items():
            if not validate_permission_exists(perm_key):
                raise ValidationError(f"Unknown permission key: {perm_key!r}", field="permissions")
            if not isinstance(enabled, bool):
                raise ValidationError(
                    f"Permission value for {perm_key!r} must be boolean",
                    field="permissions",
                )
        if self.deleted_at is not None and self.is_active:
            raise ValidationError("Soft-deleted role cannot have is_active=True", field="is_active")

    def enabled_permissions(self) -> frozenset[Permission]:
        """Return all enabled :class:`Permission` members on this role."""
        return frozenset(Permission(k) for k, v in self.permissions.items() if v)

    def has_permission(self, permission: Permission | str) -> bool:
        """Return True if this role grants ``permission`` or holds the super-admin wildcard."""
        if self.permissions.get(Permission.ALL_PERMISSIONS.value, False):
            return True
        key = permission.value if isinstance(permission, Permission) else permission
        return bool(self.permissions.get(key, False))


@dataclass(slots=True)
class UserRole:
    """Association assigning a :class:`Role` to a :class:`User` within a tenant."""

    tenant_id: UUID
    user_id: int
    role_id: int
    user_role_id: int | None = None
    assigned_by: int | None = None
    assigned_at: datetime | None = None
    is_active: bool = True
    deleted_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted user role cannot have is_active=True", field="is_active"
            )

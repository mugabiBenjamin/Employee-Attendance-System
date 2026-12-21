"""Base authorization policy protocol and actor context (RBAC + ReBAC foundation).

Extended in Phase 2 with resource-specific policy rules while remaining pure Python.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from app.domain.enums import Permission, RoleName
from app.domain.exceptions import AuthorizationError


@dataclass(frozen=True, slots=True)
class ActorContext:
    """Authenticated principal's identity, tenant scope, RBAC permissions, and org relationships."""

    user_id: int
    tenant_id: UUID
    roles: frozenset[RoleName] = field(default_factory=frozenset)
    permissions: frozenset[Permission] = field(default_factory=frozenset)
    subordinate_ids: frozenset[int] = field(default_factory=frozenset)
    department_ids: frozenset[int] = field(default_factory=frozenset)

    @property
    def is_super_admin(self) -> bool:
        """Return True if the actor holds the super-admin wildcard or role."""
        return Permission.ALL_PERMISSIONS in self.permissions or RoleName.SUPER_ADMIN in self.roles

    def has_permission(self, permission: Permission) -> bool:
        """Return True if the actor holds ``permission`` or super-admin wildcard."""
        return self.is_super_admin or permission in self.permissions

    def has_any_permission(self, permissions: Iterable[Permission]) -> bool:
        """Return True if the actor holds at least one of ``permissions``."""
        if self.is_super_admin:
            return True
        return any(perm in self.permissions for perm in permissions)

    def has_all_permissions(self, permissions: Iterable[Permission]) -> bool:
        """Return True if the actor holds every permission in ``permissions``."""
        if self.is_super_admin:
            return True
        return all(perm in self.permissions for perm in permissions)

    def is_owner(self, target_user_id: int) -> bool:
        """Return True when the actor is acting on their own user record."""
        return self.user_id == target_user_id

    def supervises(self, target_user_id: int) -> bool:
        """Return True when ``target_user_id`` is a subordinate of the actor."""
        return target_user_id in self.subordinate_ids

    def same_tenant(self, tenant_id: UUID) -> bool:
        """Return True when ``tenant_id`` matches the actor's tenant boundary."""
        return self.tenant_id == tenant_id

    def can_access_user_scope(
        self,
        target_user_id: int,
        *,
        target_tenant_id: UUID | None = None,
        broad_permission: Permission | None = None,
        team_permission: Permission | None = None,
        own_permission: Permission | None = None,
    ) -> bool:
        """Evaluate combined tenant, RBAC, ownership, and hierarchy access rules."""
        if target_tenant_id is not None and not self.same_tenant(target_tenant_id):
            return False
        if self.is_super_admin:
            return True
        if broad_permission is not None and self.has_permission(broad_permission):
            return True
        if (
            team_permission is not None
            and self.has_permission(team_permission)
            and self.supervises(target_user_id)
        ):
            return True
        return (
            own_permission is not None
            and self.has_permission(own_permission)
            and self.is_owner(target_user_id)
        )


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """Result of an authorization policy evaluation."""

    allowed: bool
    reason: str | None = None
    required_permission: Permission | None = None

    @classmethod
    def allow(cls) -> PolicyDecision:
        """Construct an allow decision."""
        return cls(allowed=True)

    @classmethod
    def deny(
        cls,
        reason: str,
        *,
        required_permission: Permission | None = None,
    ) -> PolicyDecision:
        """Construct a deny decision with a human-readable explanation."""
        return cls(allowed=False, reason=reason, required_permission=required_permission)


@runtime_checkable
class AuthorizationPolicy(Protocol):
    """Central authorization policy interface evaluated by use cases and dependencies."""

    def authorize(
        self,
        actor: ActorContext,
        permission: Permission,
        *,
        resource_tenant_id: UUID | None = None,
        resource_owner_id: int | None = None,
        resource: Any = None,
    ) -> PolicyDecision: ...

    def require(
        self,
        actor: ActorContext,
        permission: Permission,
        *,
        resource_tenant_id: UUID | None = None,
        resource_owner_id: int | None = None,
        resource: Any = None,
    ) -> None: ...


class BaseAuthorizationPolicy:
    """Default tenant-isolated RBAC authorization policy extended in Phase 2."""

    def authorize(
        self,
        actor: ActorContext,
        permission: Permission,
        *,
        resource_tenant_id: UUID | None = None,
        resource_owner_id: int | None = None,
        resource: Any = None,
    ) -> PolicyDecision:
        """Enforce tenant isolation first, then verify RBAC permission."""
        _ = resource_owner_id
        _ = resource
        if resource_tenant_id is not None and not actor.same_tenant(resource_tenant_id):
            return PolicyDecision.deny(
                "Cross-tenant access denied",
                required_permission=permission,
            )
        if not actor.has_permission(permission):
            return PolicyDecision.deny(
                f"Missing required permission: {permission.value}",
                required_permission=permission,
            )
        return PolicyDecision.allow()

    def require(
        self,
        actor: ActorContext,
        permission: Permission,
        *,
        resource_tenant_id: UUID | None = None,
        resource_owner_id: int | None = None,
        resource: Any = None,
    ) -> None:
        """Raise :class:`AuthorizationError` when authorization fails."""
        decision = self.authorize(
            actor,
            permission,
            resource_tenant_id=resource_tenant_id,
            resource_owner_id=resource_owner_id,
            resource=resource,
        )
        if not decision.allowed:
            raise AuthorizationError(
                decision.reason or "Insufficient permissions to perform this action",
                required_permission=(
                    decision.required_permission.value
                    if decision.required_permission is not None
                    else permission.value
                ),
            )

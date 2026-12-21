"""Unit tests for domain authorization policies and protocol contracts."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import TracebackType
from typing import Self
from uuid import UUID, uuid4

import pytest
from app.domain.enums import Permission, RoleName
from app.domain.exceptions import AuthorizationError
from app.domain.policies import (
    ActorContext,
    AuthorizationPolicy,
    BaseAuthorizationPolicy,
    PolicyDecision,
)
from app.domain.ports import (
    BloomFilterPort,
    ClockPort,
    PasswordHasherPort,
    UnitOfWork,
)


def test_actor_context_rbac_and_rebac_scope() -> None:
    tenant_a = uuid4()
    tenant_b = uuid4()

    manager = ActorContext(
        user_id=10,
        tenant_id=tenant_a,
        roles=frozenset({RoleName.MANAGER}),
        permissions=frozenset(
            {
                Permission.VIEW_OWN_ATTENDANCE,
                Permission.VIEW_TEAM_ATTENDANCE,
                Permission.CLOCK_IN,
            }
        ),
        subordinate_ids=frozenset({20, 21}),
    )

    assert manager.is_super_admin is False
    assert manager.has_permission(Permission.VIEW_TEAM_ATTENDANCE) is True
    assert manager.has_permission(Permission.VIEW_ALL_ATTENDANCE) is False
    assert manager.has_any_permission([Permission.DELETE_LOGS, Permission.CLOCK_IN]) is True
    assert (
        manager.has_all_permissions([Permission.CLOCK_IN, Permission.VIEW_TEAM_ATTENDANCE]) is True
    )
    assert manager.has_all_permissions([Permission.CLOCK_IN, Permission.DELETE_LOGS]) is False

    # Own record allowed via own_permission
    assert (
        manager.can_access_user_scope(
            10,
            target_tenant_id=tenant_a,
            broad_permission=Permission.VIEW_ALL_ATTENDANCE,
            team_permission=Permission.VIEW_TEAM_ATTENDANCE,
            own_permission=Permission.VIEW_OWN_ATTENDANCE,
        )
        is True
    )
    # Direct subordinate allowed via team_permission
    assert (
        manager.can_access_user_scope(
            20,
            target_tenant_id=tenant_a,
            broad_permission=Permission.VIEW_ALL_ATTENDANCE,
            team_permission=Permission.VIEW_TEAM_ATTENDANCE,
            own_permission=Permission.VIEW_OWN_ATTENDANCE,
        )
        is True
    )
    # Non-subordinate peer denied
    assert (
        manager.can_access_user_scope(
            99,
            target_tenant_id=tenant_a,
            broad_permission=Permission.VIEW_ALL_ATTENDANCE,
            team_permission=Permission.VIEW_TEAM_ATTENDANCE,
            own_permission=Permission.VIEW_OWN_ATTENDANCE,
        )
        is False
    )
    # Cross-tenant access ALWAYS denied even for same user ID
    assert (
        manager.can_access_user_scope(
            10,
            target_tenant_id=tenant_b,
            broad_permission=Permission.VIEW_ALL_ATTENDANCE,
            team_permission=Permission.VIEW_TEAM_ATTENDANCE,
            own_permission=Permission.VIEW_OWN_ATTENDANCE,
        )
        is False
    )

    super_admin = ActorContext(
        user_id=1,
        tenant_id=tenant_a,
        roles=frozenset({RoleName.SUPER_ADMIN}),
        permissions=frozenset({Permission.ALL_PERMISSIONS}),
    )
    assert super_admin.is_super_admin is True
    assert super_admin.has_permission(Permission.DELETE_LOGS) is True
    # Super-admin is STILL isolated to their own tenant
    assert super_admin.can_access_user_scope(99, target_tenant_id=tenant_b) is False
    assert super_admin.can_access_user_scope(99, target_tenant_id=tenant_a) is True


def test_base_authorization_policy_allow_deny_and_require() -> None:
    policy = BaseAuthorizationPolicy()
    assert isinstance(policy, AuthorizationPolicy)

    tenant_a = uuid4()
    tenant_b = uuid4()
    actor = ActorContext(
        user_id=5,
        tenant_id=tenant_a,
        permissions=frozenset({Permission.CLOCK_IN}),
    )

    assert (
        policy.authorize(actor, Permission.CLOCK_IN, resource_tenant_id=tenant_a)
        == PolicyDecision.allow()
    )
    policy.require(actor, Permission.CLOCK_IN, resource_tenant_id=tenant_a)

    denied_perm = policy.authorize(actor, Permission.DELETE_LOGS, resource_tenant_id=tenant_a)
    assert denied_perm.allowed is False
    assert denied_perm.required_permission == Permission.DELETE_LOGS

    with pytest.raises(AuthorizationError) as exc_info:
        policy.require(actor, Permission.DELETE_LOGS, resource_tenant_id=tenant_a)
    assert exc_info.value.required_permission == Permission.DELETE_LOGS.value

    denied_tenant = policy.authorize(actor, Permission.CLOCK_IN, resource_tenant_id=tenant_b)
    assert denied_tenant.allowed is False
    assert denied_tenant.reason == "Cross-tenant access denied"


def test_runtime_checkable_port_protocols() -> None:
    class FakeClock:
        def now(self) -> datetime:
            return datetime(2026, 6, 15, tzinfo=UTC)

        def today(self) -> date:
            return date(2026, 6, 15)

    class FakeBloom:
        def add(self, item: str) -> None:
            _ = item

        def might_contain(self, item: str) -> bool:
            return bool(item)

        def clear(self) -> None:
            return None

    class FakeHasher:
        def hash(self, plain_password: str) -> str:
            return f"hashed:{plain_password}"

        def verify(self, plain_password: str, password_hash: str) -> bool:
            return password_hash == f"hashed:{plain_password}"

        def needs_rehash(self, password_hash: str) -> bool:
            return not password_hash.startswith("hashed:")

    class FakeUoW:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc_val: BaseException | None,
            exc_tb: TracebackType | None,
        ) -> None:
            return None

        async def set_tenant_context(self, tenant_id: UUID, *, user_id: int | None = None) -> None:
            _ = (tenant_id, user_id)

        async def flush(self) -> None:
            return None

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            return None

    assert isinstance(FakeClock(), ClockPort)
    assert isinstance(FakeBloom(), BloomFilterPort)
    assert isinstance(FakeHasher(), PasswordHasherPort)
    assert isinstance(FakeUoW(), UnitOfWork)

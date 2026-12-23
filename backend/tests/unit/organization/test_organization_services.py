"""Unit tests for organization services and domain invariants."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

import pytest
from app.application.dto.onboarding import RegisterTenantCommand
from app.application.dto.organization import (
    AssignUserDepartmentCommand,
    AssignUserRoleCommand,
    CreateDepartmentCommand,
    CreateEmergencyContactCommand,
    CreateHierarchyCommand,
    CreateUserCommand,
    UpdateOwnProfileCommand,
    UpdateUserDepartmentCommand,
)
from app.application.services import (
    AuditService,
    DepartmentService,
    EmergencyContactService,
    HierarchyService,
    OnboardingService,
    RoleService,
    SystemLogService,
    UserService,
)
from app.domain.enums import (
    Permission,
    PermissionGroup,
    RoleName,
    get_permissions_for_group,
)
from app.domain.exceptions import (
    AuthorizationError,
    BusinessRuleViolationError,
    ConflictError,
)
from app.domain.policies import ActorContext
from tests.unit.identity.fakes import FakeClock, FakePasswordHasher, FakeTokenProvider
from tests.unit.organization.fakes import InMemoryOrgStore, InMemoryOrgUnitOfWork


async def _bootstrap_org() -> tuple[
    InMemoryOrgStore,
    UUID,
    ActorContext,
    int,
    UserService,
    RoleService,
    DepartmentService,
    HierarchyService,
    EmergencyContactService,
    SystemLogService,
]:
    store = InMemoryOrgStore()
    clock = FakeClock()
    hasher = FakePasswordHasher()
    audit = AuditService(clock)
    uow_factory = lambda: InMemoryOrgUnitOfWork(store)  # noqa: E731

    onboarding = OnboardingService(
        uow_factory=uow_factory,
        password_hasher=hasher,
        token_provider=FakeTokenProvider(clock),
        clock=clock,
        audit_service=audit,
    )
    reg = await onboarding.register_tenant(
        RegisterTenantCommand(
            tenant_slug="acme",
            tenant_name="Acme Corp",
            admin_email="admin@acme.com",
            admin_password="AdminPassword123!",
            admin_first_name="Admin",
            admin_last_name="User",
        )
    )
    tid = reg.tenant.tenant_id
    admin_actor = ActorContext(
        user_id=reg.session.user.user_id,
        tenant_id=tid,
        roles=frozenset({RoleName.SUPER_ADMIN}),
        permissions=frozenset({Permission.ALL_PERMISSIONS}),
    )
    return (
        store,
        tid,
        admin_actor,
        reg.default_department_id,
        UserService(
            uow_factory=uow_factory,
            password_hasher=hasher,
            clock=clock,
            audit_service=audit,
        ),
        RoleService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        DepartmentService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        HierarchyService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        EmergencyContactService(uow_factory=uow_factory, clock=clock, audit_service=audit),
        SystemLogService(uow_factory=uow_factory),
    )


async def test_user_subordinate_deletion_guard_and_own_profile_update() -> None:
    _, tid, admin, dept_id, users, _, _, _, _, _ = await _bootstrap_org()

    manager = await users.create_user(
        admin,
        CreateUserCommand(
            email="mgr@acme.com",
            password="Password123!",
            first_name="Mary",
            last_name="Manager",
            department_id=dept_id,
        ),
    )
    sub = await users.create_user(
        admin,
        CreateUserCommand(
            email="emp@acme.com",
            password="Password123!",
            first_name="Evan",
            last_name="Employee",
            supervisor_id=manager.user_id,
            department_id=dept_id,
        ),
    )

    # Cannot delete manager while subordinate still reports to them
    with pytest.raises(BusinessRuleViolationError):
        await users.delete_user(admin, manager.user_id)

    # Employee can update own profile allow-list fields
    emp_actor = ActorContext(
        user_id=sub.user_id,
        tenant_id=tid,
        roles=frozenset({RoleName.EMPLOYEE}),
        permissions=get_permissions_for_group(PermissionGroup.EMPLOYEE),
    )
    updated = await users.update_own_profile(
        emp_actor,
        UpdateOwnProfileCommand(phone="+1 415-555-0102", job_title="Senior Engineer"),
    )
    assert updated.phone == "+1 415-555-0102"
    assert updated.job_title == "Senior Engineer"

    # Deleting subordinate first unlocks deleting manager
    await users.delete_user(admin, sub.user_id)
    await users.delete_user(admin, manager.user_id)


async def test_role_deletion_guard_last_role_guard_and_permissions_no_recursion() -> None:
    store, _, admin, dept_id, users, roles, _, _, _, _ = await _bootstrap_org()

    emp = await users.create_user(
        admin,
        CreateUserCommand(
            email="bob@acme.com",
            password="Password123!",
            first_name="Bob",
            last_name="Jones",
            department_id=dept_id,
        ),
    )
    emp_role = next(r for r in store.roles.values() if r.role_name == RoleName.EMPLOYEE)
    mgr_role = next(r for r in store.roles.values() if r.role_name == RoleName.MANAGER)
    assert emp_role.role_id is not None and mgr_role.role_id is not None

    ur1 = await roles.assign_user_role(
        admin, AssignUserRoleCommand(user_id=emp.user_id, role_id=emp_role.role_id)
    )

    # Cannot delete role with active user assignment
    with pytest.raises(BusinessRuleViolationError):
        await roles.delete_role(admin, emp_role.role_id)

    # Cannot revoke user's last remaining active role
    with pytest.raises(BusinessRuleViolationError):
        await roles.revoke_user_role(admin, ur1.user_role_id)

    # Assigning a second role allows revoking the first, and get_user_permissions has no recursion
    await roles.assign_user_role(
        admin, AssignUserRoleCommand(user_id=emp.user_id, role_id=mgr_role.role_id)
    )
    perms_dto = await roles.get_user_permissions(admin, emp.user_id)
    assert RoleName.EMPLOYEE in perms_dto.roles
    assert RoleName.MANAGER in perms_dto.roles
    assert Permission.APPROVE_LEAVE in perms_dto.permissions

    await roles.revoke_user_role(admin, ur1.user_role_id)


async def test_department_primary_sync_and_deletion_guards() -> None:
    store, tid, admin, general_id, users, _, depts, _, _, _ = await _bootstrap_org()

    eng = await depts.create_department(
        admin,
        CreateDepartmentCommand(department_name="Engineering", budget=Decimal("250000.00")),
    )
    emp = await users.create_user(
        admin,
        CreateUserCommand(
            email="dev@acme.com",
            password="Password123!",
            first_name="Dev",
            last_name="Ops",
            department_id=general_id,
        ),
    )
    assert store.users[(tid, emp.user_id)].department_id == general_id

    # Assign Engineering as secondary first, then promote to primary -> syncs users.department_id
    eng_ud = await depts.assign_user_department(
        admin,
        AssignUserDepartmentCommand(
            user_id=emp.user_id, department_id=eng.department_id, is_primary=False
        ),
    )
    assert store.users[(tid, emp.user_id)].department_id == general_id

    await depts.update_user_department(
        admin, eng_ud.user_department_id, UpdateUserDepartmentCommand(is_primary=True)
    )
    assert store.users[(tid, emp.user_id)].department_id == eng.department_id
    active_primary = [
        m for m in store.user_departments.values() if m.user_id == emp.user_id and m.is_primary
    ]
    assert len(active_primary) == 1
    assert active_primary[0].department_id == eng.department_id

    # Cannot delete primary UserDepartment or department with active members
    with pytest.raises(BusinessRuleViolationError):
        await depts.delete_user_department(admin, eng_ud.user_department_id)
    with pytest.raises(BusinessRuleViolationError):
        await depts.delete_department(admin, eng.department_id)


async def test_hierarchy_transitive_cycle_detection_and_subordinate_delete_guard() -> None:
    _, _, admin, dept_id, users, _, _, hierarchy, _, _ = await _bootstrap_org()

    a = await users.create_user(
        admin,
        CreateUserCommand(
            email="a@acme.com",
            password="Password123!",
            first_name="A",
            last_name="One",
            department_id=dept_id,
        ),
    )
    b = await users.create_user(
        admin,
        CreateUserCommand(
            email="b@acme.com",
            password="Password123!",
            first_name="B",
            last_name="Two",
            department_id=dept_id,
        ),
    )
    c = await users.create_user(
        admin,
        CreateUserCommand(
            email="c@acme.com",
            password="Password123!",
            first_name="C",
            last_name="Three",
            department_id=dept_id,
        ),
    )

    # C reports to B, B reports to A
    h_bc = await hierarchy.create_hierarchy(
        admin, CreateHierarchyCommand(employee_id=c.user_id, supervisor_id=b.user_id)
    )
    h_ab = await hierarchy.create_hierarchy(
        admin, CreateHierarchyCommand(employee_id=b.user_id, supervisor_id=a.user_id)
    )

    # Attempting A -> C creates 3-node cycle A -> C -> B -> A and MUST fail
    with pytest.raises(BusinessRuleViolationError) as cycle_err:
        await hierarchy.create_hierarchy(
            admin, CreateHierarchyCommand(employee_id=a.user_id, supervisor_id=c.user_id)
        )
    assert "Cyclic reporting hierarchy" in cycle_err.value.message

    # Cannot delete B's hierarchy node while C reports to B
    with pytest.raises(BusinessRuleViolationError):
        await hierarchy.delete_hierarchy(admin, h_ab.hierarchy_id)

    # Deleting leaf C->B first allows deleting B->A
    await hierarchy.delete_hierarchy(admin, h_bc.hierarchy_id)
    await hierarchy.delete_hierarchy(admin, h_ab.hierarchy_id)


async def test_emergency_contacts_max_3_cap_duplicate_phone_and_system_logs() -> None:
    _, tid, admin, dept_id, users, _, _, _, contacts, logs = await _bootstrap_org()

    emp = await users.create_user(
        admin,
        CreateUserCommand(
            email="ec@acme.com",
            password="Password123!",
            first_name="Emma",
            last_name="Contact",
            department_id=dept_id,
        ),
    )
    emp_actor = ActorContext(
        user_id=emp.user_id,
        tenant_id=tid,
        roles=frozenset({RoleName.EMPLOYEE}),
        permissions=get_permissions_for_group(PermissionGroup.EMPLOYEE),
    )

    await contacts.create_contact(
        emp_actor,
        CreateEmergencyContactCommand(
            user_id=emp.user_id,
            contact_name="One",
            relationship="Parent",
            phone="+1 415-555-0101",
        ),
    )
    # Duplicate phone rejected (even with different formatting)
    with pytest.raises(ConflictError):
        await contacts.create_contact(
            emp_actor,
            CreateEmergencyContactCommand(
                user_id=emp.user_id,
                contact_name="Dup",
                relationship="Sibling",
                phone="+14155550101",
            ),
        )

    await contacts.create_contact(
        emp_actor,
        CreateEmergencyContactCommand(
            user_id=emp.user_id,
            contact_name="Two",
            relationship="Sibling",
            phone="+1 415-555-0102",
        ),
    )
    await contacts.create_contact(
        emp_actor,
        CreateEmergencyContactCommand(
            user_id=emp.user_id,
            contact_name="Three",
            relationship="Friend",
            phone="+1 415-555-0103",
        ),
    )
    # 4th contact exceeds MAX_EMERGENCY_CONTACTS=3
    with pytest.raises(BusinessRuleViolationError):
        await contacts.create_contact(
            emp_actor,
            CreateEmergencyContactCommand(
                user_id=emp.user_id,
                contact_name="Four",
                relationship="Neighbor",
                phone="+1 415-555-0104",
            ),
        )

    # System logs: employee denied, admin allowed, delete rejected as immutable
    with pytest.raises(AuthorizationError):
        await logs.list_logs(emp_actor)
    summary = await logs.get_action_summary(admin)
    assert summary.total >= 5
    with pytest.raises(BusinessRuleViolationError):
        await logs.delete_log(admin, 1)

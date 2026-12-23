"""Unit tests for OnboardingService (tenant registration, invites, acceptance, checklist)."""

from __future__ import annotations

from datetime import time, timedelta

import pytest
from app.application.dto.onboarding import (
    AcceptInvitationCommand,
    CreateInvitationCommand,
    RegisterTenantCommand,
)
from app.application.services import AuditService, OnboardingService
from app.domain.entities import EmergencyContact, ShiftPattern
from app.domain.enums import (
    EmployeeType,
    InvitationStatus,
    Permission,
    PermissionGroup,
    RoleName,
    ShiftType,
    SystemAction,
    get_permissions_for_group,
)
from app.domain.exceptions import (
    AuthorizationError,
    BusinessRuleViolationError,
    ConflictError,
)
from app.domain.policies import ActorContext
from tests.unit.identity.fakes import FakeClock, FakeMailer, FakePasswordHasher, FakeTokenProvider
from tests.unit.organization.fakes import InMemoryOrgStore, InMemoryOrgUnitOfWork


def _make_onboarding_service() -> tuple[InMemoryOrgStore, FakeClock, FakeMailer, OnboardingService]:
    store = InMemoryOrgStore()
    clock = FakeClock()
    mailer = FakeMailer()
    service = OnboardingService(
        uow_factory=lambda: InMemoryOrgUnitOfWork(store),
        password_hasher=FakePasswordHasher(),
        token_provider=FakeTokenProvider(clock),
        clock=clock,
        audit_service=AuditService(clock),
        mailer=mailer,
    )
    return store, clock, mailer, service


async def test_register_tenant_seeds_roles_policies_department_admin_and_session() -> None:
    store, _, mailer, service = _make_onboarding_service()

    result = await service.register_tenant(
        RegisterTenantCommand(
            tenant_slug="Acme-HQ",
            tenant_name="Acme Headquarters",
            admin_email="Founder@Acme.com",
            admin_password="SuperSecretPassword1!",
            admin_first_name="Ada",
            admin_last_name="Lovelace",
        )
    )

    tid = result.tenant.tenant_id
    assert result.tenant.slug == "acme-hq"
    assert len(result.seeded_roles) == 5
    assert result.session.user.roles == (RoleName.SUPER_ADMIN,)
    assert result.session.refresh_token.startswith(f"{tid}.")
    assert len(store.roles) == 5
    assert len(store.leave_policies) == 2
    assert len(store.leave_balances) == 2
    assert len(mailer.sent) == 1
    assert store.system_logs[-1].action == SystemAction.TENANT_REGISTER

    # Duplicate slug rejected
    with pytest.raises(ConflictError):
        await service.register_tenant(
            RegisterTenantCommand(
                tenant_slug="acme-hq",
                tenant_name="Duplicate",
                admin_email="other@acme.com",
                admin_password="SuperSecretPassword1!",
                admin_first_name="Other",
                admin_last_name="Admin",
            )
        )


async def test_invitation_accept_provisions_employee_and_checklist() -> None:
    store, _, mailer, service = _make_onboarding_service()

    reg = await service.register_tenant(
        RegisterTenantCommand(
            tenant_slug="globex",
            tenant_name="Globex Corp",
            admin_email="ceo@globex.com",
            admin_password="FounderPassword123!",
            admin_first_name="Hank",
            admin_last_name="Scorpio",
        )
    )
    tid = reg.tenant.tenant_id
    admin_id = reg.session.user.user_id
    admin_actor = ActorContext(
        user_id=admin_id,
        tenant_id=tid,
        roles=frozenset({RoleName.SUPER_ADMIN}),
        permissions=frozenset({Permission.ALL_PERMISSIONS}),
    )

    # Seed a shift pattern to attach to the invitation
    shift = ShiftPattern(
        tenant_id=tid,
        pattern_id=store.next_id("shift_pattern"),
        pattern_name="Standard Day",
        shift_type=ShiftType.MORNING,
        start_time=time(9, 0),
        end_time=time(17, 0),
        break_duration=30,
    )
    assert shift.pattern_id is not None
    store.shift_patterns[shift.pattern_id] = shift

    employee_role = next(r for r in store.roles.values() if r.role_name == RoleName.EMPLOYEE)
    assert employee_role.role_id is not None

    inv_res = await service.create_invitation(
        admin_actor,
        CreateInvitationCommand(
            email="bob@globex.com",
            role_id=employee_role.role_id,
            department_id=reg.default_department_id,
            supervisor_id=admin_id,
            shift_pattern_id=shift.pattern_id,
            employee_type=EmployeeType.FULL_TIME,
            job_title="Software Engineer",
        ),
    )
    assert inv_res.invitation.status == InvitationStatus.PENDING
    assert inv_res.invite_token.startswith(f"{tid}.")
    assert len(mailer.sent) == 2

    # Employee accepts invitation
    session = await service.accept_invitation(
        AcceptInvitationCommand(
            token=inv_res.invite_token,
            password="BobStrongPassword9!",
            first_name="Bob",
            last_name="Builder",
            phone="+1 415-555-0199",
        )
    )
    bob_id = session.user.user_id
    assert session.user.email == "bob@globex.com"
    assert session.user.roles == (RoleName.EMPLOYEE,)
    assert session.user.department_id == reg.default_department_id

    # Verify all provisioned records
    bob_balances = [b for b in store.leave_balances.values() if b.user_id == bob_id]
    assert len(bob_balances) == 2
    assert any(
        h.employee_id == bob_id and h.supervisor_id == admin_id for h in store.hierarchy.values()
    )
    assert any(
        a.user_id == bob_id and a.pattern_id == shift.pattern_id
        for a in store.shift_assignments.values()
    )

    # Replaying accepted invite token fails
    with pytest.raises(BusinessRuleViolationError):
        await service.accept_invitation(
            AcceptInvitationCommand(
                token=inv_res.invite_token,
                password="BobStrongPassword9!",
                first_name="Bob",
                last_name="Builder",
            )
        )

    # Check onboarding status checklist
    bob_actor = ActorContext(
        user_id=bob_id,
        tenant_id=tid,
        roles=frozenset({RoleName.EMPLOYEE}),
        permissions=get_permissions_for_group(PermissionGroup.EMPLOYEE),
    )
    status = await service.get_onboarding_status(bob_actor)
    assert status.profile_completed is True
    assert status.has_primary_department is True
    assert status.has_active_shift is True
    assert status.has_emergency_contact is False
    assert status.has_passkey is False
    assert status.completion_percentage == 60

    # Adding an emergency contact raises completion to 80%
    cid = store.next_id("contact")
    store.emergency_contacts[cid] = EmergencyContact(
        tenant_id=tid,
        contact_id=cid,
        user_id=bob_id,
        contact_name="Wendy",
        relationship="Partner",
        phone="+1 415-555-0155",
    )
    status2 = await service.get_onboarding_status(bob_actor)
    assert status2.has_emergency_contact is True
    assert status2.completion_percentage == 80


async def test_expired_and_revoked_invitations_cannot_be_accepted_and_employee_cannot_invite() -> (
    None
):
    store, clock, _, service = _make_onboarding_service()
    reg = await service.register_tenant(
        RegisterTenantCommand(
            tenant_slug="initech",
            tenant_name="Initech",
            admin_email="boss@initech.com",
            admin_password="BossPassword123!",
            admin_first_name="Bill",
            admin_last_name="Lumbergh",
        )
    )
    tid = reg.tenant.tenant_id
    admin_actor = ActorContext(
        user_id=reg.session.user.user_id,
        tenant_id=tid,
        roles=frozenset({RoleName.SUPER_ADMIN}),
        permissions=frozenset({Permission.ALL_PERMISSIONS}),
    )
    employee_role = next(r for r in store.roles.values() if r.role_name == RoleName.EMPLOYEE)
    assert employee_role.role_id is not None

    # Regular employee cannot invite
    emp_actor = ActorContext(
        user_id=999,
        tenant_id=tid,
        roles=frozenset({RoleName.EMPLOYEE}),
        permissions=get_permissions_for_group(PermissionGroup.EMPLOYEE),
    )
    with pytest.raises(AuthorizationError):
        await service.create_invitation(
            emp_actor,
            CreateInvitationCommand(email="x@initech.com", role_id=employee_role.role_id),
        )

    # Revoked invitation rejected
    rev_inv = await service.create_invitation(
        admin_actor,
        CreateInvitationCommand(email="revoked@initech.com", role_id=employee_role.role_id),
    )
    await service.revoke_invitation(admin_actor, rev_inv.invitation.invitation_id)
    with pytest.raises(BusinessRuleViolationError):
        await service.accept_invitation(
            AcceptInvitationCommand(
                token=rev_inv.invite_token,
                password="Password123!",
                first_name="Rev",
                last_name="Oked",
            )
        )

    # Expired invitation rejected
    exp_inv = await service.create_invitation(
        admin_actor,
        CreateInvitationCommand(email="expired@initech.com", role_id=employee_role.role_id),
    )
    clock.advance(timedelta(hours=73))
    with pytest.raises(BusinessRuleViolationError):
        await service.accept_invitation(
            AcceptInvitationCommand(
                token=exp_inv.invite_token,
                password="Password123!",
                first_name="Exp",
                last_name="Ired",
            )
        )

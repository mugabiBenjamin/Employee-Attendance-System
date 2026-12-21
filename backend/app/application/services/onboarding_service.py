"""Multi-tenant SaaS onboarding use cases (tenant signup, invites, acceptance, checklist)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from app.application.dto.auth import AuthenticatedUserDTO, AuthSessionDTO
from app.application.dto.onboarding import (
    AcceptInvitationCommand,
    CreateInvitationCommand,
    CreateInvitationResultDTO,
    InvitationDTO,
    OnboardingStatusDTO,
    RegisterTenantCommand,
    RegisterTenantResultDTO,
    TenantDTO,
)
from app.application.services.audit_service import AuditService
from app.domain.entities import (
    Department,
    EmployeeHierarchy,
    EmployeeInvitation,
    LeaveBalance,
    LeavePolicy,
    RefreshToken,
    Role,
    ShiftAssignment,
    Tenant,
    User,
    UserDepartment,
    UserRole,
)
from app.domain.enums import (
    EmployeeType,
    InvitationStatus,
    LeaveType,
    Permission,
    RoleName,
    SystemAction,
    get_default_role_permissions_map,
)
from app.domain.exceptions import (
    AuthenticationError,
    BusinessRuleViolationError,
    ConflictError,
    NotFoundError,
)
from app.domain.policies import (
    ActorContext,
    CentralAuthorizationPolicy,
    PolicyAction,
    PolicyResource,
)
from app.domain.ports import (
    ClockPort,
    EmailMessage,
    MailerPort,
    OrganizationUnitOfWork,
    PasswordHasherPort,
    TokenProviderPort,
)
from app.domain.value_objects import AuditContext

_DEFAULT_INVITE_TTL_HOURS = 72
_DEFAULT_REFRESH_TTL_DAYS = 7


class OnboardingService:
    """Orchestrates atomic tenant signup, employee invitations, acceptance, and checklists."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], OrganizationUnitOfWork],
        password_hasher: PasswordHasherPort,
        token_provider: TokenProviderPort,
        clock: ClockPort,
        audit_service: AuditService,
        mailer: MailerPort | None = None,
        policy: CentralAuthorizationPolicy | None = None,
        invite_ttl_hours: int = _DEFAULT_INVITE_TTL_HOURS,
        refresh_token_ttl_days: int = _DEFAULT_REFRESH_TTL_DAYS,
        invite_url_template: str = "/onboarding/accept?token={token}",
    ) -> None:
        self._uow_factory = uow_factory
        self._hasher = password_hasher
        self._tokens = token_provider
        self._clock = clock
        self._audit = audit_service
        self._mailer = mailer
        self._policy = policy or CentralAuthorizationPolicy()
        self._invite_ttl_hours = invite_ttl_hours
        self._refresh_ttl_days = refresh_token_ttl_days
        self._invite_url_template = invite_url_template

    # ------------------------------------------------------------------
    # 1. Tenant Registration
    # ------------------------------------------------------------------

    async def register_tenant(
        self,
        command: RegisterTenantCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> RegisterTenantResultDTO:
        """Atomically create tenant, roles, policies, default department, admin, and session."""
        now = self._clock.now()
        today = self._clock.today()

        async with self._uow_factory() as uow:
            existing_tenant = await uow.tenants.get_by_slug(command.tenant_slug)
            if existing_tenant is not None:
                raise ConflictError(f"Tenant slug {command.tenant_slug!r} is already taken")

            tenant = await uow.tenants.create(
                Tenant(
                    tenant_id=uuid4(),
                    slug=command.tenant_slug,
                    name=command.tenant_name,
                    timezone=command.timezone,
                    plan=command.plan,
                    created_at=now,
                    updated_at=now,
                )
            )
            await uow.set_tenant_context(tenant.tenant_id)

            # Seed the 5 standard tenant RBAC roles
            seeded_roles: dict[RoleName, Role] = {}
            for role_name in RoleName:
                role = await uow.roles.create(
                    Role(
                        tenant_id=tenant.tenant_id,
                        role_name=role_name,
                        description=f"Default {role_name.value} role",
                        permissions=get_default_role_permissions_map(role_name),
                        created_at=now,
                        updated_at=now,
                    )
                )
                seeded_roles[role_name] = role

            # Seed starter tenant leave policies (Annual & Sick)
            starter_policies = [
                await uow.leave_policies.create(
                    LeavePolicy(
                        tenant_id=tenant.tenant_id,
                        employee_type=EmployeeType.ALL,
                        leave_type=LeaveType.ANNUAL,
                        annual_allocation=20,
                        carry_forward_limit=5,
                        max_consecutive_days=15,
                        requires_approval=True,
                        approval_levels=1,
                        effective_from=today,
                        created_at=now,
                        updated_at=now,
                    )
                ),
                await uow.leave_policies.create(
                    LeavePolicy(
                        tenant_id=tenant.tenant_id,
                        employee_type=EmployeeType.ALL,
                        leave_type=LeaveType.SICK,
                        annual_allocation=10,
                        carry_forward_limit=0,
                        max_consecutive_days=10,
                        requires_approval=True,
                        approval_levels=1,
                        effective_from=today,
                        created_at=now,
                        updated_at=now,
                    )
                ),
            ]

            # Seed default "General" department
            general_dept = await uow.departments.create(
                Department(
                    tenant_id=tenant.tenant_id,
                    department_name="General",
                    description="Default organization department",
                    created_at=now,
                    updated_at=now,
                )
            )
            assert general_dept.department_id is not None

            # Create founding super_admin user
            admin_user = await uow.users.create(
                User(
                    tenant_id=tenant.tenant_id,
                    email=command.admin_email,
                    password_hash=self._hasher.hash(command.admin_password),
                    first_name=command.admin_first_name,
                    last_name=command.admin_last_name,
                    hire_date=today,
                    employee_type=EmployeeType.FULL_TIME,
                    department_id=general_dept.department_id,
                    last_login=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert admin_user.user_id is not None
            await uow.set_tenant_context(tenant.tenant_id, user_id=admin_user.user_id)

            # Assign super_admin role & primary General department
            super_role = seeded_roles[RoleName.SUPER_ADMIN]
            assert super_role.role_id is not None
            await uow.user_roles.create(
                UserRole(
                    tenant_id=tenant.tenant_id,
                    user_id=admin_user.user_id,
                    role_id=super_role.role_id,
                    assigned_by=admin_user.user_id,
                    assigned_at=now,
                    updated_at=now,
                )
            )
            await uow.user_departments.create(
                UserDepartment(
                    tenant_id=tenant.tenant_id,
                    user_id=admin_user.user_id,
                    department_id=general_dept.department_id,
                    assigned_by=admin_user.user_id,
                    assigned_at=now,
                    is_primary=True,
                    updated_at=now,
                )
            )

            # Provision starter leave balances for founding admin
            for policy in starter_policies:
                await uow.leave_balances.create(
                    LeaveBalance(
                        tenant_id=tenant.tenant_id,
                        user_id=admin_user.user_id,
                        leave_type=policy.leave_type,
                        year=today.year,
                        allocated_days=Decimal(policy.annual_allocation),
                        created_at=now,
                        updated_at=now,
                    )
                )

            session = await self._issue_session(
                uow,
                user=admin_user,
                roles=(RoleName.SUPER_ADMIN,),
                permissions=tuple(sorted(super_role.enabled_permissions(), key=lambda p: p.value)),
                audit_context=audit_context,
            )

            await self._audit.record(
                uow.system_logs,
                tenant_id=tenant.tenant_id,
                user_id=admin_user.user_id,
                action=SystemAction.TENANT_REGISTER,
                table_affected="tenants",
                record_id=tenant.tenant_id,
                new_values={
                    "slug": tenant.slug,
                    "name": tenant.name,
                    "plan": tenant.plan.value,
                    "admin_user_id": admin_user.user_id,
                },
                audit_context=audit_context,
            )
            await uow.commit()

        if self._mailer is not None:
            await self._mailer.send(
                EmailMessage(
                    to=(admin_user.email,),
                    subject=f"Welcome to {tenant.name}",
                    text_body=(
                        f"Hi {admin_user.first_name},\n\n"
                        f"Your organization '{tenant.name}' ({tenant.slug}) has been created.\n"
                    ),
                )
            )

        return RegisterTenantResultDTO(
            tenant=TenantDTO(
                tenant_id=tenant.tenant_id,
                slug=tenant.slug,
                name=tenant.name,
                timezone=tenant.timezone,
                plan=tenant.plan,
                is_active=tenant.is_active,
                created_at=tenant.created_at,
            ),
            session=session,
            default_department_id=general_dept.department_id,
            seeded_roles=tuple(RoleName),
        )

    # ------------------------------------------------------------------
    # 2. Employee Invitations
    # ------------------------------------------------------------------

    async def create_invitation(
        self,
        actor: ActorContext,
        command: CreateInvitationCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> CreateInvitationResultDTO:
        """Create a 72-hour single-use hashed employee invitation and dispatch invite email."""
        self._policy.authorize(
            actor,
            PolicyAction.INVITE,
            PolicyResource.INVITATION,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)

            existing_user = await uow.users.get_by_email(actor.tenant_id, command.email)
            if existing_user is not None and existing_user.is_active:
                raise ConflictError(f"User with email {command.email!r} already exists in tenant")

            role = await uow.roles.get_by_id(actor.tenant_id, command.role_id)
            if role is None or not role.is_active:
                raise NotFoundError(resource="Role", identifier=command.role_id)

            if command.department_id is not None:
                dept = await uow.departments.get_by_id(actor.tenant_id, command.department_id)
                if dept is None or not dept.is_active:
                    raise NotFoundError(resource="Department", identifier=command.department_id)

            if command.supervisor_id is not None:
                sup = await uow.users.get_by_id(actor.tenant_id, command.supervisor_id)
                if sup is None or not sup.is_active:
                    raise NotFoundError(resource="Supervisor", identifier=command.supervisor_id)

            if command.shift_pattern_id is not None:
                pattern = await uow.shift_patterns.get_by_id(
                    actor.tenant_id, command.shift_pattern_id
                )
                if pattern is None or not pattern.is_active:
                    raise NotFoundError(
                        resource="ShiftPattern", identifier=command.shift_pattern_id
                    )

            raw_secret = self._tokens.generate_opaque_token(nbytes=32)
            raw_token = f"{actor.tenant_id}.{raw_secret}"
            token_hash = self._tokens.hash_opaque_token(raw_token)

            invitation = await uow.invitations.create(
                EmployeeInvitation(
                    tenant_id=actor.tenant_id,
                    invitation_id=uuid4(),
                    email=command.email,
                    token_hash=token_hash,
                    invited_by=actor.user_id,
                    role_id=command.role_id,
                    department_id=command.department_id,
                    supervisor_id=command.supervisor_id,
                    shift_pattern_id=command.shift_pattern_id,
                    employee_type=command.employee_type,
                    job_title=command.job_title,
                    status=InvitationStatus.PENDING,
                    expires_at=now + timedelta(hours=self._invite_ttl_hours),
                    created_at=now,
                    updated_at=now,
                )
            )
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.INVITATION_CREATE,
                table_affected="employee_invitations",
                record_id=invitation.invitation_id,
                new_values={
                    "email": invitation.email,
                    "role_id": invitation.role_id,
                    "department_id": invitation.department_id,
                },
                audit_context=audit_context,
            )
            await uow.commit()

        if self._mailer is not None:
            invite_link = self._invite_url_template.format(token=raw_token)
            await self._mailer.send(
                EmailMessage(
                    to=(invitation.email,),
                    subject="You have been invited to join the organization",
                    text_body=(
                        f"You have been invited to join our Employee Attendance workspace.\n\n"
                        f"Accept your invitation within {self._invite_ttl_hours} hours: "
                        f"{invite_link}\n"
                    ),
                )
            )

        return CreateInvitationResultDTO(
            invitation=self._to_invitation_dto(invitation),
            invite_token=raw_token,
        )

    async def list_invitations(
        self,
        actor: ActorContext,
        *,
        status: InvitationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[InvitationDTO]:
        """List invitations within the actor's tenant."""
        self._policy.authorize(
            actor,
            PolicyAction.LIST,
            PolicyResource.INVITATION,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.invitations.list_for_tenant(
                actor.tenant_id,
                status=status,
                limit=limit,
                offset=offset,
            )
            return [self._to_invitation_dto(row) for row in rows]

    async def revoke_invitation(
        self,
        actor: ActorContext,
        invitation_id: UUID,
        *,
        audit_context: AuditContext | None = None,
    ) -> InvitationDTO:
        """Revoke a pending invitation so it can no longer be accepted."""
        self._policy.authorize(
            actor,
            PolicyAction.REVOKE,
            PolicyResource.INVITATION,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            invitation = await uow.invitations.get_by_id(actor.tenant_id, invitation_id)
            if invitation is None:
                raise NotFoundError(resource="EmployeeInvitation", identifier=invitation_id)
            invitation.revoke(now)
            saved = await uow.invitations.update(invitation)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.INVITATION_REVOKE,
                table_affected="employee_invitations",
                record_id=invitation.invitation_id,
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_invitation_dto(saved)

    # ------------------------------------------------------------------
    # 3. Invitation Acceptance
    # ------------------------------------------------------------------

    async def accept_invitation(
        self,
        command: AcceptInvitationCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> AuthSessionDTO:
        """Accept a single-use invite token and provision user, role, dept, balances, shift."""
        now = self._clock.now()
        today = self._clock.today()
        token_hash = self._tokens.hash_opaque_token(command.token)

        async with self._uow_factory() as uow:
            hint_tenant_id = await self._resolve_hint_tenant_id(uow, command)
            if hint_tenant_id is not None:
                await uow.set_tenant_context(hint_tenant_id)

            invitation = await uow.invitations.get_by_token_hash(token_hash)
            if invitation is None:
                raise AuthenticationError("Invalid or expired invitation token")

            await uow.set_tenant_context(invitation.tenant_id)
            if not invitation.can_accept(now):
                if invitation.status == InvitationStatus.PENDING and invitation.is_expired(now):
                    invitation.status = InvitationStatus.EXPIRED
                    invitation.updated_at = now
                    await uow.invitations.update(invitation)
                    await uow.commit()
                    raise BusinessRuleViolationError("Invitation has expired")
                raise BusinessRuleViolationError(
                    f"Invitation cannot be accepted in status {invitation.status.value!r}"
                )

            existing_user = await uow.users.get_by_email(invitation.tenant_id, invitation.email)
            if existing_user is not None and existing_user.is_active:
                raise ConflictError(f"User with email {invitation.email!r} already exists")

            if invitation.role_id is None:
                raise BusinessRuleViolationError("Invitation is missing an assigned role")
            role = await uow.roles.get_by_id(invitation.tenant_id, invitation.role_id)
            if role is None or not role.is_active:
                raise NotFoundError(resource="Role", identifier=invitation.role_id)

            # Create User
            user = await uow.users.create(
                User(
                    tenant_id=invitation.tenant_id,
                    email=invitation.email,
                    password_hash=self._hasher.hash(command.password),
                    first_name=command.first_name,
                    last_name=command.last_name,
                    phone=command.phone,
                    job_title=invitation.job_title,
                    hire_date=today,
                    employee_type=invitation.employee_type,
                    supervisor_id=invitation.supervisor_id,
                    department_id=invitation.department_id,
                    last_login=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert user.user_id is not None
            await uow.set_tenant_context(invitation.tenant_id, user_id=user.user_id)

            # Assign role
            await uow.user_roles.create(
                UserRole(
                    tenant_id=invitation.tenant_id,
                    user_id=user.user_id,
                    role_id=invitation.role_id,
                    assigned_by=invitation.invited_by,
                    assigned_at=now,
                    updated_at=now,
                )
            )

            # Assign primary department (already synced with user.department_id)
            if invitation.department_id is not None:
                await uow.user_departments.create(
                    UserDepartment(
                        tenant_id=invitation.tenant_id,
                        user_id=user.user_id,
                        department_id=invitation.department_id,
                        assigned_by=invitation.invited_by,
                        assigned_at=now,
                        is_primary=True,
                        updated_at=now,
                    )
                )

            # Create reporting hierarchy entry when supervisor was specified
            if invitation.supervisor_id is not None:
                await uow.employee_hierarchy.create(
                    EmployeeHierarchy(
                        tenant_id=invitation.tenant_id,
                        employee_id=user.user_id,
                        supervisor_id=invitation.supervisor_id,
                        level=1,
                        effective_from=today,
                        created_at=now,
                        updated_at=now,
                    )
                )

            # Provision initial leave balances from active matching tenant policies
            await self._provision_leave_balances(uow, user=user, today=today, now=now)

            # Create optional initial shift assignment
            if invitation.shift_pattern_id is not None:
                await uow.shift_assignments.create(
                    ShiftAssignment(
                        tenant_id=invitation.tenant_id,
                        user_id=user.user_id,
                        pattern_id=invitation.shift_pattern_id,
                        effective_from=today,
                        created_at=now,
                        updated_at=now,
                    )
                )

            invitation.mark_accepted(user.user_id, now)
            await uow.invitations.update(invitation)

            session = await self._issue_session(
                uow,
                user=user,
                roles=(role.role_name,),
                permissions=tuple(sorted(role.enabled_permissions(), key=lambda p: p.value)),
                audit_context=audit_context,
            )
            await self._audit.record(
                uow.system_logs,
                tenant_id=invitation.tenant_id,
                user_id=user.user_id,
                action=SystemAction.INVITATION_ACCEPT,
                table_affected="employee_invitations",
                record_id=invitation.invitation_id,
                new_values={"accepted_user_id": user.user_id, "email": user.email},
                audit_context=audit_context,
            )
            await uow.commit()
            return session

    # ------------------------------------------------------------------
    # 4. Onboarding Status Checklist
    # ------------------------------------------------------------------

    async def get_onboarding_status(
        self,
        actor: ActorContext,
        *,
        target_user_id: int | None = None,
    ) -> OnboardingStatusDTO:
        """Compute onboarding completion checklist for the actor (or HR-selected employee)."""
        uid = target_user_id if target_user_id is not None else actor.user_id
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.ONBOARDING,
            target_user_id=uid,
            target_tenant_id=actor.tenant_id,
        )
        today = self._clock.today()

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, uid)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=uid)

            profile_completed = bool(
                user.first_name and user.last_name and user.phone and user.job_title
            )
            contact_count = await uow.emergency_contacts.count_active_for_user(actor.tenant_id, uid)
            passkeys = await uow.webauthn_credentials.list_active_for_user(actor.tenant_id, uid)
            depts = await uow.user_departments.list_for_user(actor.tenant_id, uid)
            active_shift = await uow.shift_assignments.get_active_for_user_on_date(
                actor.tenant_id, uid, today
            )

            has_emergency_contact = contact_count > 0
            has_passkey = len(passkeys) > 0
            has_primary_department = user.department_id is not None or any(
                d.is_primary and d.is_active for d in depts
            )
            has_active_shift = active_shift is not None

            flags = (
                profile_completed,
                has_emergency_contact,
                has_passkey,
                has_primary_department,
                has_active_shift,
            )
            completion_percentage = round(sum(1 for f in flags if f) / len(flags) * 100)

            return OnboardingStatusDTO(
                user_id=uid,
                tenant_id=actor.tenant_id,
                profile_completed=profile_completed,
                has_emergency_contact=has_emergency_contact,
                has_passkey=has_passkey,
                has_primary_department=has_primary_department,
                has_active_shift=has_active_shift,
                completion_percentage=completion_percentage,
            )

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    async def _provision_leave_balances(
        self,
        uow: OrganizationUnitOfWork,
        *,
        user: User,
        today: object,
        now: object,
    ) -> None:
        from datetime import date, datetime

        assert isinstance(today, date)
        assert isinstance(now, datetime)
        assert user.user_id is not None

        active_policies = await uow.leave_policies.list_active(user.tenant_id)
        selected_by_type: dict[LeaveType, LeavePolicy] = {}
        for pol in active_policies:
            if not pol.is_effective_on(today):
                continue
            if pol.employee_type not in {user.employee_type, EmployeeType.ALL}:
                continue
            existing = selected_by_type.get(pol.leave_type)
            # Prefer employee-type-specific policy over EmployeeType.ALL
            if existing is None or (
                existing.employee_type == EmployeeType.ALL
                and pol.employee_type == user.employee_type
            ):
                selected_by_type[pol.leave_type] = pol

        for leave_type, pol in selected_by_type.items():
            await uow.leave_balances.create(
                LeaveBalance(
                    tenant_id=user.tenant_id,
                    user_id=user.user_id,
                    leave_type=leave_type,
                    year=today.year,
                    allocated_days=Decimal(pol.annual_allocation),
                    created_at=now,
                    updated_at=now,
                )
            )

    async def _resolve_hint_tenant_id(
        self,
        uow: OrganizationUnitOfWork,
        command: AcceptInvitationCommand,
    ) -> UUID | None:
        if command.tenant_id is not None:
            return command.tenant_id
        if command.tenant_slug is not None:
            tenant = await uow.tenants.get_by_slug(command.tenant_slug)
            if tenant is not None and tenant.is_active:
                return tenant.tenant_id
        prefix, sep, _ = command.token.partition(".")
        if sep:
            try:
                return UUID(prefix)
            except ValueError:
                return None
        return None

    async def _issue_session(
        self,
        uow: OrganizationUnitOfWork,
        *,
        user: User,
        roles: tuple[RoleName, ...],
        permissions: tuple[Permission, ...],
        audit_context: AuditContext | None = None,
    ) -> AuthSessionDTO:
        assert user.user_id is not None
        access_token, payload = self._tokens.create_access_token(
            tenant_id=user.tenant_id,
            user_id=user.user_id,
            roles=tuple(r.value for r in roles),
        )
        now = self._clock.now()
        raw_refresh = f"{user.tenant_id}.{self._tokens.generate_opaque_token(nbytes=48)}"
        refresh_hash = self._tokens.hash_opaque_token(raw_refresh)
        refresh_ttl = timedelta(days=self._refresh_ttl_days)
        await uow.refresh_tokens.create(
            RefreshToken(
                tenant_id=user.tenant_id,
                token_id=uuid4(),
                user_id=user.user_id,
                family_id=uuid4(),
                token_hash=refresh_hash,
                expires_at=now + refresh_ttl,
                ip_address=audit_context.ip_address if audit_context is not None else None,
                user_agent=audit_context.user_agent if audit_context is not None else None,
                created_at=now,
            )
        )
        expires_in = max(1, int((payload.expires_at - payload.issued_at).total_seconds()))
        return AuthSessionDTO(
            access_token=access_token,
            expires_in=expires_in,
            refresh_token=raw_refresh,
            refresh_expires_in=int(refresh_ttl.total_seconds()),
            user=AuthenticatedUserDTO(
                user_id=user.user_id,
                tenant_id=user.tenant_id,
                employee_id=user.employee_id,
                email=user.email,
                first_name=user.first_name,
                last_name=user.last_name,
                full_name=user.full_name,
                job_title=user.job_title,
                department_id=user.department_id,
                roles=roles,
                permissions=permissions,
            ),
        )

    @staticmethod
    def _to_invitation_dto(inv: EmployeeInvitation) -> InvitationDTO:
        return InvitationDTO(
            invitation_id=inv.invitation_id,
            tenant_id=inv.tenant_id,
            email=inv.email,
            role_id=inv.role_id,
            department_id=inv.department_id,
            supervisor_id=inv.supervisor_id,
            shift_pattern_id=inv.shift_pattern_id,
            employee_type=inv.employee_type,
            job_title=inv.job_title,
            status=inv.status,
            expires_at=inv.expires_at,
            accepted_at=inv.accepted_at,
            accepted_user_id=inv.accepted_user_id,
            created_at=inv.created_at,
        )

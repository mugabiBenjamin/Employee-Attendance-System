"""Concrete async SQLAlchemy repositories for onboarding and organization domains."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import UUID

from sqlalchemy import and_, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.entities import (
    Department,
    EmergencyContact,
    EmployeeInvitation,
    LeaveBalance,
    LeavePolicy,
    ShiftAssignment,
    ShiftPattern,
    UserDepartment,
)
from app.domain.enums import EmployeeType, InvitationStatus, LeaveType
from app.domain.exceptions import NotFoundError, OptimisticLockError
from app.infrastructure.db.models import (
    DepartmentModel,
    EmployeeEmergencyContactModel,
    EmployeeInvitationModel,
    LeaveBalanceModel,
    LeavePolicyModel,
    ShiftAssignmentModel,
    ShiftPatternModel,
    UserDepartmentModel,
)


def _to_department(row: DepartmentModel) -> Department:
    return Department(
        tenant_id=row.tenant_id,
        department_id=row.department_id,
        department_name=row.department_name,
        description=row.description,
        supervisor_id=row.supervisor_id,
        budget=row.budget,
        location=row.location,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_user_department(row: UserDepartmentModel) -> UserDepartment:
    return UserDepartment(
        tenant_id=row.tenant_id,
        user_department_id=row.user_department_id,
        user_id=row.user_id,
        department_id=row.department_id,
        assigned_by=row.assigned_by,
        assigned_at=row.assigned_at,
        is_primary=row.is_primary,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        updated_at=row.updated_at,
    )


def _to_invitation(row: EmployeeInvitationModel) -> EmployeeInvitation:
    return EmployeeInvitation(
        tenant_id=row.tenant_id,
        invitation_id=row.invitation_id,
        email=row.email,
        token_hash=row.token_hash,
        expires_at=row.expires_at,
        invited_by=row.invited_by,
        role_id=row.role_id,
        department_id=row.department_id,
        supervisor_id=row.supervisor_id,
        shift_pattern_id=row.shift_pattern_id,
        employee_type=row.employee_type,
        job_title=row.job_title,
        status=row.status,
        accepted_at=row.accepted_at,
        accepted_user_id=row.accepted_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_emergency_contact(row: EmployeeEmergencyContactModel) -> EmergencyContact:
    return EmergencyContact(
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        user_id=row.user_id,
        contact_name=row.contact_name,
        relationship=row.relationship_type,
        phone=row.phone,
        alternate_phone=row.alternate_phone,
        email=row.email,
        address=row.address,
        is_primary=row.is_primary,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_leave_policy(row: LeavePolicyModel) -> LeavePolicy:
    return LeavePolicy(
        tenant_id=row.tenant_id,
        policy_id=row.policy_id,
        employee_type=row.employee_type,
        leave_type=row.leave_type,
        annual_allocation=row.annual_allocation,
        carry_forward_limit=row.carry_forward_limit,
        max_consecutive_days=row.max_consecutive_days,
        requires_approval=row.requires_approval,
        approval_levels=row.approval_levels,
        accrual_rate=row.accrual_rate,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        version=row.version,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_leave_balance(row: LeaveBalanceModel) -> LeaveBalance:
    return LeaveBalance(
        tenant_id=row.tenant_id,
        balance_id=row.balance_id,
        user_id=row.user_id,
        leave_type=row.leave_type,
        allocated_days=row.allocated_days,
        used_days=row.used_days,
        carried_forward=row.carried_forward,
        year=row.year,
        version=row.version,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_shift_pattern(row: ShiftPatternModel) -> ShiftPattern:
    return ShiftPattern(
        tenant_id=row.tenant_id,
        pattern_id=row.pattern_id,
        pattern_name=row.pattern_name,
        shift_type=row.shift_type,
        start_time=row.start_time,
        end_time=row.end_time,
        break_duration=row.break_duration,
        is_overnight=row.is_overnight,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_shift_assignment(row: ShiftAssignmentModel) -> ShiftAssignment:
    return ShiftAssignment(
        tenant_id=row.tenant_id,
        assignment_id=row.assignment_id,
        user_id=row.user_id,
        pattern_id=row.pattern_id,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlAlchemyDepartmentRepository:
    """Async SQLAlchemy implementation of ``DepartmentRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, department_id: int) -> Department | None:
        stmt = select(DepartmentModel).where(
            DepartmentModel.tenant_id == tenant_id,
            DepartmentModel.department_id == department_id,
            DepartmentModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_department(row) if row is not None else None

    async def get_by_name(self, tenant_id: UUID, department_name: str) -> Department | None:
        stmt = select(DepartmentModel).where(
            DepartmentModel.tenant_id == tenant_id,
            DepartmentModel.department_name == department_name.strip(),
            DepartmentModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_department(row) if row is not None else None

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[Department]:
        stmt = (
            select(DepartmentModel)
            .where(
                DepartmentModel.tenant_id == tenant_id,
                DepartmentModel.is_active.is_(True),
                DepartmentModel.deleted_at.is_(None),
            )
            .order_by(DepartmentModel.department_id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_department(r) for r in rows]

    async def create(self, department: Department) -> Department:
        model = DepartmentModel(
            tenant_id=department.tenant_id,
            department_name=department.department_name,
            description=department.description,
            supervisor_id=department.supervisor_id,
            budget=department.budget,
            location=department.location,
            is_active=department.is_active,
            deleted_at=department.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_department(model)

    async def update(self, department: Department) -> Department:
        if department.department_id is None:
            raise NotFoundError(resource="Department", identifier=None)
        stmt = select(DepartmentModel).where(
            DepartmentModel.tenant_id == department.tenant_id,
            DepartmentModel.department_id == department.department_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="Department", identifier=department.department_id)
        model.department_name = department.department_name
        model.description = department.description
        model.supervisor_id = department.supervisor_id
        model.budget = department.budget
        model.location = department.location
        model.is_active = department.is_active
        model.deleted_at = department.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_department(model)


class SqlAlchemyUserDepartmentRepository:
    """Async SQLAlchemy implementation of ``UserDepartmentRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(
        self, tenant_id: UUID, user_department_id: int
    ) -> UserDepartment | None:
        stmt = select(UserDepartmentModel).where(
            UserDepartmentModel.tenant_id == tenant_id,
            UserDepartmentModel.user_department_id == user_department_id,
            UserDepartmentModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_user_department(row) if row is not None else None

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[UserDepartment]:
        stmt = (
            select(UserDepartmentModel)
            .where(
                UserDepartmentModel.tenant_id == tenant_id,
                UserDepartmentModel.user_id == user_id,
                UserDepartmentModel.is_active.is_(True),
                UserDepartmentModel.deleted_at.is_(None),
            )
            .order_by(UserDepartmentModel.is_primary.desc(), UserDepartmentModel.user_department_id)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_user_department(r) for r in rows]

    async def list_for_department(
        self, tenant_id: UUID, department_id: int
    ) -> Sequence[UserDepartment]:
        stmt = select(UserDepartmentModel).where(
            UserDepartmentModel.tenant_id == tenant_id,
            UserDepartmentModel.department_id == department_id,
            UserDepartmentModel.is_active.is_(True),
            UserDepartmentModel.deleted_at.is_(None),
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_user_department(r) for r in rows]

    async def clear_primary_for_user(self, tenant_id: UUID, user_id: int) -> None:
        stmt = (
            update(UserDepartmentModel)
            .where(
                UserDepartmentModel.tenant_id == tenant_id,
                UserDepartmentModel.user_id == user_id,
                UserDepartmentModel.is_primary.is_(True),
                UserDepartmentModel.deleted_at.is_(None),
            )
            .values(is_primary=False)
        )
        await self._session.execute(stmt)
        await self._session.flush()

    async def create(self, membership: UserDepartment) -> UserDepartment:
        model = UserDepartmentModel(
            tenant_id=membership.tenant_id,
            user_id=membership.user_id,
            department_id=membership.department_id,
            assigned_by=membership.assigned_by,
            is_primary=membership.is_primary,
            is_active=membership.is_active,
            deleted_at=membership.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_user_department(model)

    async def update(self, membership: UserDepartment) -> UserDepartment:
        if membership.user_department_id is None:
            raise NotFoundError(resource="UserDepartment", identifier=None)
        stmt = select(UserDepartmentModel).where(
            UserDepartmentModel.tenant_id == membership.tenant_id,
            UserDepartmentModel.user_department_id == membership.user_department_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="UserDepartment", identifier=membership.user_department_id)
        model.is_primary = membership.is_primary
        model.is_active = membership.is_active
        model.deleted_at = membership.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_user_department(model)


class SqlAlchemyEmployeeInvitationRepository:
    """Async SQLAlchemy implementation of ``EmployeeInvitationRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def resolve_tenant_id(self, token_hash: str) -> UUID | None:
        result = await self._session.execute(
            text("SELECT resolve_tenant_for_invitation(:token_hash)"),
            {"token_hash": token_hash},
        )
        value = result.scalar_one_or_none()
        return value if isinstance(value, UUID) else (UUID(str(value)) if value else None)

    async def get_by_id(
        self, tenant_id: UUID, invitation_id: UUID
    ) -> EmployeeInvitation | None:
        stmt = select(EmployeeInvitationModel).where(
            EmployeeInvitationModel.tenant_id == tenant_id,
            EmployeeInvitationModel.invitation_id == invitation_id,
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_invitation(row) if row is not None else None

    async def get_by_token_hash(self, token_hash: str) -> EmployeeInvitation | None:
        current = (
            await self._session.execute(
                text("SELECT NULLIF(current_setting('app.current_tenant_id', true), '')")
            )
        ).scalar_one_or_none()
        if current is None:
            tenant_id = await self.resolve_tenant_id(token_hash)
            if tenant_id is None:
                return None
            await self._session.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
        stmt = select(EmployeeInvitationModel).where(
            EmployeeInvitationModel.token_hash == token_hash
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_invitation(row) if row is not None else None

    async def list_for_tenant(
        self,
        tenant_id: UUID,
        *,
        status: InvitationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[EmployeeInvitation]:
        conditions = [EmployeeInvitationModel.tenant_id == tenant_id]
        if status is not None:
            conditions.append(EmployeeInvitationModel.status == status)
        stmt = (
            select(EmployeeInvitationModel)
            .where(and_(*conditions))
            .order_by(EmployeeInvitationModel.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_invitation(r) for r in rows]

    async def create(self, invitation: EmployeeInvitation) -> EmployeeInvitation:
        assert invitation.role_id is not None, "role_id is required on EmployeeInvitationModel"
        model = EmployeeInvitationModel(
            invitation_id=invitation.invitation_id,
            tenant_id=invitation.tenant_id,
            email=invitation.email,
            token_hash=invitation.token_hash,
            invited_by=invitation.invited_by,
            role_id=invitation.role_id,
            department_id=invitation.department_id,
            supervisor_id=invitation.supervisor_id,
            shift_pattern_id=invitation.shift_pattern_id,
            employee_type=invitation.employee_type,
            job_title=invitation.job_title,
            status=invitation.status,
            expires_at=invitation.expires_at,
            accepted_at=invitation.accepted_at,
            accepted_user_id=invitation.accepted_user_id,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_invitation(model)

    async def update(self, invitation: EmployeeInvitation) -> EmployeeInvitation:
        stmt = select(EmployeeInvitationModel).where(
            EmployeeInvitationModel.tenant_id == invitation.tenant_id,
            EmployeeInvitationModel.invitation_id == invitation.invitation_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="EmployeeInvitation", identifier=invitation.invitation_id)
        model.status = invitation.status
        model.accepted_at = invitation.accepted_at
        model.accepted_user_id = invitation.accepted_user_id
        model.expires_at = invitation.expires_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_invitation(model)


class SqlAlchemyEmergencyContactRepository:
    """Async SQLAlchemy implementation of ``EmergencyContactRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, contact_id: int) -> EmergencyContact | None:
        stmt = select(EmployeeEmergencyContactModel).where(
            EmployeeEmergencyContactModel.tenant_id == tenant_id,
            EmployeeEmergencyContactModel.contact_id == contact_id,
            EmployeeEmergencyContactModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_emergency_contact(row) if row is not None else None

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[EmergencyContact]:
        stmt = (
            select(EmployeeEmergencyContactModel)
            .where(
                EmployeeEmergencyContactModel.tenant_id == tenant_id,
                EmployeeEmergencyContactModel.user_id == user_id,
                EmployeeEmergencyContactModel.is_active.is_(True),
                EmployeeEmergencyContactModel.deleted_at.is_(None),
            )
            .order_by(
                EmployeeEmergencyContactModel.is_primary.desc(),
                EmployeeEmergencyContactModel.contact_id.asc(),
            )
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_emergency_contact(r) for r in rows]

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[EmergencyContact]:
        conditions = [
            EmployeeEmergencyContactModel.tenant_id == tenant_id,
            EmployeeEmergencyContactModel.is_active.is_(True),
            EmployeeEmergencyContactModel.deleted_at.is_(None),
        ]
        if user_id is not None:
            conditions.append(EmployeeEmergencyContactModel.user_id == user_id)
        stmt = (
            select(EmployeeEmergencyContactModel)
            .where(and_(*conditions))
            .order_by(
                EmployeeEmergencyContactModel.is_primary.desc(),
                EmployeeEmergencyContactModel.contact_id.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_emergency_contact(r) for r in rows]

    async def count_active_for_user(self, tenant_id: UUID, user_id: int) -> int:
        contacts = await self.list_for_user(tenant_id, user_id)
        return len(contacts)

    async def create(self, contact: EmergencyContact) -> EmergencyContact:
        model = EmployeeEmergencyContactModel(
            tenant_id=contact.tenant_id,
            user_id=contact.user_id,
            contact_name=contact.contact_name,
            relationship_type=contact.relationship,
            phone=contact.phone,
            alternate_phone=contact.alternate_phone,
            email=contact.email,
            address=contact.address,
            is_primary=contact.is_primary,
            is_active=contact.is_active,
            deleted_at=contact.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_emergency_contact(model)

    async def update(self, contact: EmergencyContact) -> EmergencyContact:
        if contact.contact_id is None:
            raise NotFoundError(resource="EmergencyContact", identifier=None)
        stmt = select(EmployeeEmergencyContactModel).where(
            EmployeeEmergencyContactModel.tenant_id == contact.tenant_id,
            EmployeeEmergencyContactModel.contact_id == contact.contact_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="EmergencyContact", identifier=contact.contact_id)
        model.contact_name = contact.contact_name
        model.relationship_type = contact.relationship
        model.phone = contact.phone
        model.alternate_phone = contact.alternate_phone
        model.email = contact.email
        model.address = contact.address
        model.is_primary = contact.is_primary
        model.is_active = contact.is_active
        model.deleted_at = contact.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_emergency_contact(model)


class SqlAlchemyLeavePolicyRepository:
    """Async SQLAlchemy implementation of ``LeavePolicyRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, policy_id: int) -> LeavePolicy | None:
        stmt = select(LeavePolicyModel).where(
            LeavePolicyModel.tenant_id == tenant_id,
            LeavePolicyModel.policy_id == policy_id,
            LeavePolicyModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_leave_policy(row) if row is not None else None

    async def get_effective_policy(
        self,
        tenant_id: UUID,
        employee_type: EmployeeType,
        leave_type: LeaveType,
        on_date: date,
    ) -> LeavePolicy | None:
        stmt = (
            select(LeavePolicyModel)
            .where(
                LeavePolicyModel.tenant_id == tenant_id,
                LeavePolicyModel.employee_type.in_([employee_type, EmployeeType.ALL]),
                LeavePolicyModel.leave_type == leave_type,
                LeavePolicyModel.is_active.is_(True),
                LeavePolicyModel.deleted_at.is_(None),
                LeavePolicyModel.effective_from <= on_date,
                or_(
                    LeavePolicyModel.effective_to.is_(None),
                    LeavePolicyModel.effective_to >= on_date,
                ),
            )
            .order_by(LeavePolicyModel.effective_from.desc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        if not rows:
            return None
        # Prefer exact employee_type match over EmployeeType.ALL fallback
        for row in rows:
            if row.employee_type == employee_type:
                return _to_leave_policy(row)
        return _to_leave_policy(rows[0])

    async def list_active(self, tenant_id: UUID) -> Sequence[LeavePolicy]:
        stmt = (
            select(LeavePolicyModel)
            .where(
                LeavePolicyModel.tenant_id == tenant_id,
                LeavePolicyModel.is_active.is_(True),
                LeavePolicyModel.deleted_at.is_(None),
            )
            .order_by(LeavePolicyModel.policy_id.asc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_leave_policy(r) for r in rows]

    async def create(self, policy: LeavePolicy) -> LeavePolicy:
        model = LeavePolicyModel(
            tenant_id=policy.tenant_id,
            employee_type=policy.employee_type,
            leave_type=policy.leave_type,
            annual_allocation=policy.annual_allocation,
            carry_forward_limit=policy.carry_forward_limit,
            max_consecutive_days=policy.max_consecutive_days,
            requires_approval=policy.requires_approval,
            approval_levels=policy.approval_levels,
            accrual_rate=policy.accrual_rate,
            effective_from=policy.effective_from,
            effective_to=policy.effective_to,
            version=policy.version,
            is_active=policy.is_active,
            deleted_at=policy.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_leave_policy(model)

    async def update(self, policy: LeavePolicy) -> LeavePolicy:
        if policy.policy_id is None:
            raise NotFoundError(resource="LeavePolicy", identifier=None)
        stmt = select(LeavePolicyModel).where(
            LeavePolicyModel.tenant_id == policy.tenant_id,
            LeavePolicyModel.policy_id == policy.policy_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="LeavePolicy", identifier=policy.policy_id)
        model.annual_allocation = policy.annual_allocation
        model.carry_forward_limit = policy.carry_forward_limit
        model.max_consecutive_days = policy.max_consecutive_days
        model.requires_approval = policy.requires_approval
        model.approval_levels = policy.approval_levels
        model.accrual_rate = policy.accrual_rate
        model.effective_from = policy.effective_from
        model.effective_to = policy.effective_to
        model.version = policy.version
        model.is_active = policy.is_active
        model.deleted_at = policy.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_leave_policy(model)


    async def update_with_version(
        self,
        policy: LeavePolicy,
        expected_version: int,
    ) -> LeavePolicy:
        if policy.policy_id is None:
            raise NotFoundError(resource="LeavePolicy", identifier=None)
        stmt = (
            update(LeavePolicyModel)
            .where(
                LeavePolicyModel.tenant_id == policy.tenant_id,
                LeavePolicyModel.policy_id == policy.policy_id,
                LeavePolicyModel.version == expected_version,
            )
            .values(
                annual_allocation=policy.annual_allocation,
                carry_forward_limit=policy.carry_forward_limit,
                max_consecutive_days=policy.max_consecutive_days,
                requires_approval=policy.requires_approval,
                approval_levels=policy.approval_levels,
                accrual_rate=policy.accrual_rate,
                effective_from=policy.effective_from,
                effective_to=policy.effective_to,
                version=expected_version + 1,
                is_active=policy.is_active,
                deleted_at=policy.deleted_at,
            )
        )
        result = await self._session.execute(stmt)
        if int(getattr(result, "rowcount", 0) or 0) == 0:
            current = await self.get_by_id(policy.tenant_id, policy.policy_id)
            if current is None:
                raise NotFoundError(resource="LeavePolicy", identifier=policy.policy_id)
            raise OptimisticLockError(
                expected_version=expected_version,
                actual_version=current.version,
            )
        await self._session.flush()
        updated = await self.get_by_id(policy.tenant_id, policy.policy_id)
        assert updated is not None
        return updated


class SqlAlchemyLeaveBalanceRepository:
    """Async SQLAlchemy implementation of ``LeaveBalanceRepository`` with optimistic locking."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, balance_id: int) -> LeaveBalance | None:
        stmt = select(LeaveBalanceModel).where(
            LeaveBalanceModel.tenant_id == tenant_id,
            LeaveBalanceModel.balance_id == balance_id,
            LeaveBalanceModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_leave_balance(row) if row is not None else None

    async def get_for_user_type_year(
        self,
        tenant_id: UUID,
        user_id: int,
        leave_type: LeaveType,
        year: int,
    ) -> LeaveBalance | None:
        stmt = select(LeaveBalanceModel).where(
            LeaveBalanceModel.tenant_id == tenant_id,
            LeaveBalanceModel.user_id == user_id,
            LeaveBalanceModel.leave_type == leave_type,
            LeaveBalanceModel.year == year,
            LeaveBalanceModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_leave_balance(row) if row is not None else None

    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        year: int | None = None,
    ) -> Sequence[LeaveBalance]:
        conditions = [
            LeaveBalanceModel.tenant_id == tenant_id,
            LeaveBalanceModel.user_id == user_id,
            LeaveBalanceModel.is_active.is_(True),
            LeaveBalanceModel.deleted_at.is_(None),
        ]
        if year is not None:
            conditions.append(LeaveBalanceModel.year == year)
        stmt = (
            select(LeaveBalanceModel)
            .where(and_(*conditions))
            .order_by(LeaveBalanceModel.year.desc(), LeaveBalanceModel.balance_id.asc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_leave_balance(r) for r in rows]

    async def create(self, balance: LeaveBalance) -> LeaveBalance:
        model = LeaveBalanceModel(
            tenant_id=balance.tenant_id,
            user_id=balance.user_id,
            leave_type=balance.leave_type,
            allocated_days=balance.allocated_days,
            used_days=balance.used_days,
            carried_forward=balance.carried_forward,
            year=balance.year,
            version=balance.version,
            is_active=balance.is_active,
            deleted_at=balance.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_leave_balance(model)

    async def update_with_version(
        self,
        balance: LeaveBalance,
        expected_version: int,
    ) -> LeaveBalance:
        if balance.balance_id is None:
            raise NotFoundError(resource="LeaveBalance", identifier=None)
        stmt = (
            update(LeaveBalanceModel)
            .where(
                LeaveBalanceModel.tenant_id == balance.tenant_id,
                LeaveBalanceModel.balance_id == balance.balance_id,
                LeaveBalanceModel.version == expected_version,
            )
            .values(
                allocated_days=balance.allocated_days,
                used_days=balance.used_days,
                carried_forward=balance.carried_forward,
                version=expected_version + 1,
                is_active=balance.is_active,
                deleted_at=balance.deleted_at,
            )
        )
        result = await self._session.execute(stmt)
        if int(getattr(result, "rowcount", 0) or 0) == 0:
            current = await self.get_by_id(balance.tenant_id, balance.balance_id)
            if current is None:
                raise NotFoundError(resource="LeaveBalance", identifier=balance.balance_id)
            raise OptimisticLockError(
                expected_version=expected_version,
                actual_version=current.version,
            )
        await self._session.flush()
        updated = await self.get_by_id(balance.tenant_id, balance.balance_id)
        assert updated is not None
        return updated


class SqlAlchemyShiftPatternRepository:
    """Async SQLAlchemy implementation of ``ShiftPatternRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, pattern_id: int) -> ShiftPattern | None:
        stmt = select(ShiftPatternModel).where(
            ShiftPatternModel.tenant_id == tenant_id,
            ShiftPatternModel.pattern_id == pattern_id,
            ShiftPatternModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_shift_pattern(row) if row is not None else None

    async def get_by_name(self, tenant_id: UUID, pattern_name: str) -> ShiftPattern | None:
        stmt = select(ShiftPatternModel).where(
            ShiftPatternModel.tenant_id == tenant_id,
            ShiftPatternModel.pattern_name == pattern_name.strip(),
            ShiftPatternModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_shift_pattern(row) if row is not None else None

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[ShiftPattern]:
        stmt = (
            select(ShiftPatternModel)
            .where(
                ShiftPatternModel.tenant_id == tenant_id,
                ShiftPatternModel.is_active.is_(True),
                ShiftPatternModel.deleted_at.is_(None),
            )
            .order_by(ShiftPatternModel.pattern_id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_shift_pattern(r) for r in rows]

    async def create(self, pattern: ShiftPattern) -> ShiftPattern:
        model = ShiftPatternModel(
            tenant_id=pattern.tenant_id,
            pattern_name=pattern.pattern_name,
            shift_type=pattern.shift_type,
            start_time=pattern.start_time,
            end_time=pattern.end_time,
            break_duration=pattern.break_duration,
            is_overnight=pattern.is_overnight,
            is_active=pattern.is_active,
            deleted_at=pattern.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_shift_pattern(model)

    async def update(self, pattern: ShiftPattern) -> ShiftPattern:
        if pattern.pattern_id is None:
            raise NotFoundError(resource="ShiftPattern", identifier=None)
        stmt = select(ShiftPatternModel).where(
            ShiftPatternModel.tenant_id == pattern.tenant_id,
            ShiftPatternModel.pattern_id == pattern.pattern_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="ShiftPattern", identifier=pattern.pattern_id)
        model.pattern_name = pattern.pattern_name
        model.shift_type = pattern.shift_type
        model.start_time = pattern.start_time
        model.end_time = pattern.end_time
        model.break_duration = pattern.break_duration
        model.is_overnight = pattern.is_overnight
        model.is_active = pattern.is_active
        model.deleted_at = pattern.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_shift_pattern(model)


class SqlAlchemyShiftAssignmentRepository:
    """Async SQLAlchemy implementation of ``ShiftAssignmentRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, assignment_id: int) -> ShiftAssignment | None:
        stmt = select(ShiftAssignmentModel).where(
            ShiftAssignmentModel.tenant_id == tenant_id,
            ShiftAssignmentModel.assignment_id == assignment_id,
            ShiftAssignmentModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_shift_assignment(row) if row is not None else None

    async def get_active_for_user_on_date(
        self,
        tenant_id: UUID,
        user_id: int,
        target_date: date,
    ) -> ShiftAssignment | None:
        stmt = (
            select(ShiftAssignmentModel)
            .where(
                ShiftAssignmentModel.tenant_id == tenant_id,
                ShiftAssignmentModel.user_id == user_id,
                ShiftAssignmentModel.is_active.is_(True),
                ShiftAssignmentModel.deleted_at.is_(None),
                ShiftAssignmentModel.effective_from <= target_date,
                or_(
                    ShiftAssignmentModel.effective_to.is_(None),
                    ShiftAssignmentModel.effective_to >= target_date,
                ),
            )
            .order_by(ShiftAssignmentModel.effective_from.desc())
            .limit(1)
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_shift_assignment(row) if row is not None else None

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[ShiftAssignment]:
        stmt = (
            select(ShiftAssignmentModel)
            .where(
                ShiftAssignmentModel.tenant_id == tenant_id,
                ShiftAssignmentModel.user_id == user_id,
                ShiftAssignmentModel.is_active.is_(True),
                ShiftAssignmentModel.deleted_at.is_(None),
            )
            .order_by(ShiftAssignmentModel.effective_from.desc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_shift_assignment(r) for r in rows]

    async def list_for_pattern(
        self, tenant_id: UUID, pattern_id: int
    ) -> Sequence[ShiftAssignment]:
        stmt = (
            select(ShiftAssignmentModel)
            .where(
                ShiftAssignmentModel.tenant_id == tenant_id,
                ShiftAssignmentModel.pattern_id == pattern_id,
                ShiftAssignmentModel.is_active.is_(True),
                ShiftAssignmentModel.deleted_at.is_(None),
            )
            .order_by(ShiftAssignmentModel.effective_from.desc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_shift_assignment(r) for r in rows]

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
        pattern_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[ShiftAssignment]:
        conditions = [
            ShiftAssignmentModel.tenant_id == tenant_id,
            ShiftAssignmentModel.is_active.is_(True),
            ShiftAssignmentModel.deleted_at.is_(None),
        ]
        if user_id is not None:
            conditions.append(ShiftAssignmentModel.user_id == user_id)
        if pattern_id is not None:
            conditions.append(ShiftAssignmentModel.pattern_id == pattern_id)
        stmt = (
            select(ShiftAssignmentModel)
            .where(and_(*conditions))
            .order_by(
                ShiftAssignmentModel.effective_from.desc(),
                ShiftAssignmentModel.assignment_id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_shift_assignment(r) for r in rows]

    async def create(self, assignment: ShiftAssignment) -> ShiftAssignment:
        model = ShiftAssignmentModel(
            tenant_id=assignment.tenant_id,
            user_id=assignment.user_id,
            pattern_id=assignment.pattern_id,
            effective_from=assignment.effective_from,
            effective_to=assignment.effective_to,
            is_active=assignment.is_active,
            deleted_at=assignment.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_shift_assignment(model)

    async def update(self, assignment: ShiftAssignment) -> ShiftAssignment:
        if assignment.assignment_id is None:
            raise NotFoundError(resource="ShiftAssignment", identifier=None)
        stmt = select(ShiftAssignmentModel).where(
            ShiftAssignmentModel.tenant_id == assignment.tenant_id,
            ShiftAssignmentModel.assignment_id == assignment.assignment_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="ShiftAssignment", identifier=assignment.assignment_id)
        model.pattern_id = assignment.pattern_id
        model.effective_from = assignment.effective_from
        model.effective_to = assignment.effective_to
        model.is_active = assignment.is_active
        model.deleted_at = assignment.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_shift_assignment(model)

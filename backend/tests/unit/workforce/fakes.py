"""In-memory WorkforceUnitOfWork extending organization doubles for fast workforce unit tests."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import UUID

from app.domain.entities import (
    AttendanceRecord,
    AttendanceSummary,
    Holiday,
    LeaveApprovalWorkflow,
    LeavePolicy,
    LeaveRequest,
    OvertimeRecord,
    ShiftAssignment,
    ShiftPattern,
    TimeCorrection,
)
from app.domain.enums import CorrectionStatus, LeaveRequestStatus, OvertimeStatus
from app.domain.exceptions import OptimisticLockError
from tests.unit.organization.fakes import InMemoryOrgStore, InMemoryOrgUnitOfWork


class InMemoryWorkforceStore(InMemoryOrgStore):
    def __init__(self) -> None:
        super().__init__()
        self.holidays: dict[int, Holiday] = {}
        self.attendance_records: dict[int, AttendanceRecord] = {}
        self.attendance_summaries: list[AttendanceSummary] = []
        self.summary_refresh_count: int = 0
        self.time_corrections: dict[int, TimeCorrection] = {}
        self.overtime_records: dict[int, OvertimeRecord] = {}
        self.leave_requests: dict[int, LeaveRequest] = {}
        self.leave_approval_workflows: dict[int, LeaveApprovalWorkflow] = {}


class _ShiftPatternRepoExt:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, pattern_id: int) -> ShiftPattern | None:
        p = self._s.shift_patterns.get(pattern_id)
        return p if p is not None and p.tenant_id == tenant_id else None

    async def get_by_name(self, tenant_id: UUID, pattern_name: str) -> ShiftPattern | None:
        return next(
            (
                p
                for p in self._s.shift_patterns.values()
                if p.tenant_id == tenant_id and p.pattern_name == pattern_name and p.is_active
            ),
            None,
        )

    async def list_active(
        self, tenant_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> Sequence[ShiftPattern]:
        items = [
            p for p in self._s.shift_patterns.values() if p.tenant_id == tenant_id and p.is_active
        ]
        return items[offset : offset + limit]

    async def create(self, pattern: ShiftPattern) -> ShiftPattern:
        if pattern.pattern_id is None:
            pattern.pattern_id = self._s.next_id("shift_pattern")
        self._s.shift_patterns[pattern.pattern_id] = pattern
        return pattern

    async def update(self, pattern: ShiftPattern) -> ShiftPattern:
        assert pattern.pattern_id is not None
        self._s.shift_patterns[pattern.pattern_id] = pattern
        return pattern


class _ShiftAssignmentRepoExt:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, assignment_id: int) -> ShiftAssignment | None:
        a = self._s.shift_assignments.get(assignment_id)
        return a if a is not None and a.tenant_id == tenant_id else None

    async def get_active_for_user_on_date(
        self, tenant_id: UUID, user_id: int, target_date: date
    ) -> ShiftAssignment | None:
        return next(
            (
                a
                for a in self._s.shift_assignments.values()
                if a.tenant_id == tenant_id
                and a.user_id == user_id
                and a.is_effective_on(target_date)
            ),
            None,
        )

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[ShiftAssignment]:
        return [
            a
            for a in self._s.shift_assignments.values()
            if a.tenant_id == tenant_id and a.user_id == user_id and a.is_active
        ]

    async def list_for_pattern(self, tenant_id: UUID, pattern_id: int) -> Sequence[ShiftAssignment]:
        return [
            a
            for a in self._s.shift_assignments.values()
            if a.tenant_id == tenant_id and a.pattern_id == pattern_id and a.is_active
        ]

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
        pattern_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[ShiftAssignment]:
        items = [
            a
            for a in self._s.shift_assignments.values()
            if a.tenant_id == tenant_id
            and a.is_active
            and (user_id is None or a.user_id == user_id)
            and (pattern_id is None or a.pattern_id == pattern_id)
        ]
        return items[offset : offset + limit]

    async def create(self, assignment: ShiftAssignment) -> ShiftAssignment:
        if assignment.assignment_id is None:
            assignment.assignment_id = self._s.next_id("shift_assignment")
        self._s.shift_assignments[assignment.assignment_id] = assignment
        return assignment

    async def update(self, assignment: ShiftAssignment) -> ShiftAssignment:
        assert assignment.assignment_id is not None
        self._s.shift_assignments[assignment.assignment_id] = assignment
        return assignment


class _HolidayRepo:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, holiday_id: int) -> Holiday | None:
        h = self._s.holidays.get(holiday_id)
        return h if h is not None and h.tenant_id == tenant_id else None

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        year: int | None = None,
        department_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[Holiday]:
        items = [
            h
            for h in self._s.holidays.values()
            if h.tenant_id == tenant_id
            and h.is_active
            and (year is None or h.year == year)
            and (department_id is None or h.applies_to_department(department_id))
        ]
        return items[offset : offset + limit]

    async def list_in_range(
        self,
        tenant_id: UUID,
        start_date: date,
        end_date: date,
        *,
        department_id: int | None = None,
    ) -> Sequence[Holiday]:
        return [
            h
            for h in self._s.holidays.values()
            if h.tenant_id == tenant_id
            and h.is_active
            and start_date <= h.holiday_date <= end_date
            and (department_id is None or h.applies_to_department(department_id))
        ]

    async def create(self, holiday: Holiday) -> Holiday:
        if holiday.holiday_id is None:
            holiday.holiday_id = self._s.next_id("holiday")
        self._s.holidays[holiday.holiday_id] = holiday
        return holiday

    async def update(self, holiday: Holiday) -> Holiday:
        assert holiday.holiday_id is not None
        self._s.holidays[holiday.holiday_id] = holiday
        return holiday


class _AttendanceRepo:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, attendance_id: int) -> AttendanceRecord | None:
        r = self._s.attendance_records.get(attendance_id)
        return r if r is not None and r.tenant_id == tenant_id else None

    async def get_for_user_on_date(
        self, tenant_id: UUID, user_id: int, target_date: date
    ) -> AttendanceRecord | None:
        return next(
            (
                r
                for r in self._s.attendance_records.values()
                if r.tenant_id == tenant_id
                and r.user_id == user_id
                and r.date == target_date
                and r.is_active
            ),
            None,
        )

    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[AttendanceRecord]:
        return await self.list_records(
            tenant_id,
            user_ids=[user_id],
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            offset=offset,
        )

    async def list_records(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[AttendanceRecord]:
        uid_set = set(user_ids) if user_ids is not None else None
        items = [
            r
            for r in self._s.attendance_records.values()
            if r.tenant_id == tenant_id
            and r.is_active
            and (uid_set is None or r.user_id in uid_set)
            and (start_date is None or r.date >= start_date)
            and (end_date is None or r.date <= end_date)
        ]
        return items[offset : offset + limit]

    async def create(self, record: AttendanceRecord) -> AttendanceRecord:
        if record.attendance_id is None:
            record.attendance_id = self._s.next_id("attendance")
        self._s.attendance_records[record.attendance_id] = record
        return record

    async def update(self, record: AttendanceRecord) -> AttendanceRecord:
        assert record.attendance_id is not None
        self._s.attendance_records[record.attendance_id] = record
        return record


class _AttendanceSummaryRepo:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def list_summaries(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[AttendanceSummary]:
        uid_set = set(user_ids) if user_ids is not None else None
        items = [
            s
            for s in self._s.attendance_summaries
            if s.tenant_id == tenant_id
            and (uid_set is None or s.user_id in uid_set)
            and (start_date is None or s.attendance_summary_date >= start_date)
            and (end_date is None or s.attendance_summary_date <= end_date)
        ]
        return items[offset : offset + limit]

    async def refresh_materialized_view(self, *, concurrently: bool = True) -> None:
        _ = concurrently
        self._s.summary_refresh_count += 1
        self._s.attendance_summaries = [
            AttendanceSummary(
                tenant_id=r.tenant_id,
                user_id=r.user_id,
                attendance_summary_date=r.date,
                status=r.status,
                total_hours=r.total_hours,
                overtime_hours=r.overtime_hours,
                clock_in_time=r.clock_in_time,
                clock_out_time=r.clock_out_time,
            )
            for r in self._s.attendance_records.values()
            if r.is_active
        ]


class _TimeCorrectionRepo:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, correction_id: int) -> TimeCorrection | None:
        c = self._s.time_corrections.get(correction_id)
        return c if c is not None and c.tenant_id == tenant_id else None

    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        status: CorrectionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[TimeCorrection]:
        return await self.list_corrections(
            tenant_id, user_ids=[user_id], status=status, limit=limit, offset=offset
        )

    async def list_corrections(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        status: CorrectionStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[TimeCorrection]:
        uid_set = set(user_ids) if user_ids is not None else None
        items = [
            c
            for c in self._s.time_corrections.values()
            if c.tenant_id == tenant_id
            and c.is_active
            and (uid_set is None or c.user_id in uid_set)
            and (status is None or c.status == status)
        ]
        return items[offset : offset + limit]

    async def create(self, correction: TimeCorrection) -> TimeCorrection:
        if correction.correction_id is None:
            correction.correction_id = self._s.next_id("correction")
        self._s.time_corrections[correction.correction_id] = correction
        return correction

    async def update(self, correction: TimeCorrection) -> TimeCorrection:
        assert correction.correction_id is not None
        self._s.time_corrections[correction.correction_id] = correction
        return correction


class _OvertimeRepo:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, overtime_id: int) -> OvertimeRecord | None:
        r = self._s.overtime_records.get(overtime_id)
        return r if r is not None and r.tenant_id == tenant_id else None

    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        status: OvertimeStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[OvertimeRecord]:
        return await self.list_records(
            tenant_id, user_ids=[user_id], status=status, limit=limit, offset=offset
        )

    async def list_records(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        status: OvertimeStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[OvertimeRecord]:
        uid_set = set(user_ids) if user_ids is not None else None
        items = [
            r
            for r in self._s.overtime_records.values()
            if r.tenant_id == tenant_id
            and r.is_active
            and (uid_set is None or r.user_id in uid_set)
            and (status is None or r.status == status)
        ]
        return items[offset : offset + limit]

    async def list_for_attendance(
        self, tenant_id: UUID, attendance_id: int
    ) -> Sequence[OvertimeRecord]:
        return [
            r
            for r in self._s.overtime_records.values()
            if r.tenant_id == tenant_id and r.attendance_id == attendance_id and r.is_active
        ]

    async def create(self, record: OvertimeRecord) -> OvertimeRecord:
        if record.overtime_id is None:
            record.overtime_id = self._s.next_id("overtime")
        self._s.overtime_records[record.overtime_id] = record
        return record

    async def update(self, record: OvertimeRecord) -> OvertimeRecord:
        assert record.overtime_id is not None
        self._s.overtime_records[record.overtime_id] = record
        return record


class _LeavePolicyRepoExt:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, policy_id: int) -> LeavePolicy | None:
        p = self._s.leave_policies.get(policy_id)
        return p if p is not None and p.tenant_id == tenant_id else None

    async def get_effective_policy(
        self, tenant_id: UUID, employee_type: object, leave_type: object, on_date: date
    ) -> LeavePolicy | None:
        from app.domain.enums import EmployeeType

        matches = [
            p
            for p in self._s.leave_policies.values()
            if p.tenant_id == tenant_id
            and p.leave_type == leave_type
            and p.employee_type in {employee_type, EmployeeType.ALL}
            and p.is_effective_on(on_date)
        ]
        if not matches:
            return None
        matches.sort(
            key=lambda p: (p.employee_type == EmployeeType.ALL, -p.effective_from.toordinal())
        )
        return matches[0]

    async def list_active(self, tenant_id: UUID) -> Sequence[LeavePolicy]:
        return [
            p for p in self._s.leave_policies.values() if p.tenant_id == tenant_id and p.is_active
        ]

    async def create(self, policy: LeavePolicy) -> LeavePolicy:
        if policy.policy_id is None:
            policy.policy_id = self._s.next_id("leave_policy")
        self._s.leave_policies[policy.policy_id] = policy
        return policy

    async def update(self, policy: LeavePolicy) -> LeavePolicy:
        assert policy.policy_id is not None
        self._s.leave_policies[policy.policy_id] = policy
        return policy

    async def update_with_version(self, policy: LeavePolicy, expected_version: int) -> LeavePolicy:
        assert policy.policy_id is not None
        existing = self._s.leave_policies.get(policy.policy_id)
        if existing is None or existing.version not in {expected_version, policy.version}:
            raise OptimisticLockError(expected_version=expected_version)
        self._s.leave_policies[policy.policy_id] = policy
        return policy


class _LeaveBalanceRepoExt:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, balance_id: int) -> object:
        b = self._s.leave_balances.get(balance_id)
        return b if b is not None and b.tenant_id == tenant_id else None

    async def get_for_user_type_year(
        self, tenant_id: UUID, user_id: int, leave_type: object, year: int
    ) -> object:
        return next(
            (
                b
                for b in self._s.leave_balances.values()
                if b.tenant_id == tenant_id
                and b.user_id == user_id
                and b.leave_type == leave_type
                and b.year == year
                and b.is_active
            ),
            None,
        )

    async def list_for_user(
        self, tenant_id: UUID, user_id: int, *, year: int | None = None
    ) -> Sequence[object]:
        return [
            b
            for b in self._s.leave_balances.values()
            if b.tenant_id == tenant_id
            and b.user_id == user_id
            and b.is_active
            and (year is None or b.year == year)
        ]

    async def create(self, balance: object) -> object:
        from app.domain.entities import LeaveBalance

        assert isinstance(balance, LeaveBalance)
        if balance.balance_id is None:
            balance.balance_id = self._s.next_id("leave_balance")
        self._s.leave_balances[balance.balance_id] = balance
        return balance

    async def update_with_version(self, balance: object, expected_version: int) -> object:
        from app.domain.entities import LeaveBalance

        assert isinstance(balance, LeaveBalance)
        assert balance.balance_id is not None
        existing = self._s.leave_balances.get(balance.balance_id)
        if existing is None or existing.version not in {expected_version, balance.version}:
            raise OptimisticLockError(expected_version=expected_version)
        self._s.leave_balances[balance.balance_id] = balance
        return balance


class _LeaveRequestRepo:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, leave_id: int) -> LeaveRequest | None:
        r = self._s.leave_requests.get(leave_id)
        return r if r is not None and r.tenant_id == tenant_id else None

    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        status: LeaveRequestStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[LeaveRequest]:
        return await self.list_requests(
            tenant_id, user_ids=[user_id], status=status, limit=limit, offset=offset
        )

    async def list_requests(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        status: LeaveRequestStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[LeaveRequest]:
        uid_set = set(user_ids) if user_ids is not None else None
        items = [
            r
            for r in self._s.leave_requests.values()
            if r.tenant_id == tenant_id
            and r.is_active
            and (uid_set is None or r.user_id in uid_set)
            and (status is None or r.status == status)
        ]
        return items[offset : offset + limit]

    async def has_overlapping_request(
        self,
        tenant_id: UUID,
        user_id: int,
        start_date: date,
        end_date: date,
        *,
        exclude_leave_id: int | None = None,
    ) -> bool:
        for r in self._s.leave_requests.values():
            if (
                r.tenant_id == tenant_id
                and r.user_id == user_id
                and r.is_active
                and r.leave_id != exclude_leave_id
                and r.status not in {LeaveRequestStatus.REJECTED, LeaveRequestStatus.CANCELLED}
                and r.start_date <= end_date
                and start_date <= r.end_date
            ):
                return True
        return False

    async def create(self, request: LeaveRequest) -> LeaveRequest:
        if request.leave_id is None:
            request.leave_id = self._s.next_id("leave_request")
        self._s.leave_requests[request.leave_id] = request
        return request

    async def update(self, request: LeaveRequest) -> LeaveRequest:
        assert request.leave_id is not None
        self._s.leave_requests[request.leave_id] = request
        return request


class _LeaveWorkflowRepo:
    def __init__(self, store: InMemoryWorkforceStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, workflow_id: int) -> LeaveApprovalWorkflow | None:
        w = self._s.leave_approval_workflows.get(workflow_id)
        return w if w is not None and w.tenant_id == tenant_id else None

    async def list_for_leave(
        self, tenant_id: UUID, leave_id: int
    ) -> Sequence[LeaveApprovalWorkflow]:
        return [
            w
            for w in self._s.leave_approval_workflows.values()
            if w.tenant_id == tenant_id and w.leave_id == leave_id and w.is_active
        ]

    async def create(self, step: LeaveApprovalWorkflow) -> LeaveApprovalWorkflow:
        if step.workflow_id is None:
            step.workflow_id = self._s.next_id("workflow")
        self._s.leave_approval_workflows[step.workflow_id] = step
        return step

    async def update(self, step: LeaveApprovalWorkflow) -> LeaveApprovalWorkflow:
        assert step.workflow_id is not None
        self._s.leave_approval_workflows[step.workflow_id] = step
        return step


class InMemoryWorkforceUnitOfWork(InMemoryOrgUnitOfWork):
    """In-memory WorkforceUnitOfWork for workforce unit tests."""

    def __init__(self, store: InMemoryWorkforceStore) -> None:
        super().__init__(store)
        self.shift_patterns = _ShiftPatternRepoExt(store)  # type: ignore[assignment]
        self.shift_assignments = _ShiftAssignmentRepoExt(store)  # type: ignore[assignment]
        self.leave_policies = _LeavePolicyRepoExt(store)  # type: ignore[assignment]
        self.leave_balances = _LeaveBalanceRepoExt(store)  # type: ignore[assignment]
        self.holidays = _HolidayRepo(store)
        self.attendance_records = _AttendanceRepo(store)
        self.attendance_summaries = _AttendanceSummaryRepo(store)
        self.time_corrections = _TimeCorrectionRepo(store)
        self.overtime_records = _OvertimeRepo(store)
        self.leave_requests = _LeaveRequestRepo(store)
        self.leave_approval_workflows = _LeaveWorkflowRepo(store)

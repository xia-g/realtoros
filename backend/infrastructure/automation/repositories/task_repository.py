"""SQLAlchemy adapter — ``AutomationTaskRepository`` (freeze §4.1, plan §5.1/§5.2).

Org isolation (I17/O1/O3): every method requires organization_id; org is
immutable after create (no method accepts a new org); org-less creation is
rejected with ``MissingOrganization``. CAS (I23) on all lifecycle transitions
and on the embedded assignment columns (S2 ownership boundary).
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.automation.repositories._base import (
    cas_or_raise,
    ensure_utc,
    insert_ignore,
    utcnow,
)
from backend.models.automation_task import AutomationTask
from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.errors import (
    AutomationNotFound,
    DuplicateCommand,
    MissingOrganization,
)
from backend.services.automation.repositories import (
    MAX_PAGE_SIZE,
    Page,
    TaskRecord,
    clamp_page,
)


class SQLAlchemyAutomationTaskRepository:
    """Org-scoped task store — flush only, never commits (service owns the tx)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------ #
    # mapping
    # ------------------------------------------------------------------ #

    def _to_record(self, row: AutomationTask) -> TaskRecord:
        return TaskRecord(
            id=row.id,
            organization_id=row.organization_id,
            deal_id=row.deal_id,
            task_type=row.task_type,
            job_key=row.job_key,
            title=row.title,
            description=row.description,
            priority=row.priority,
            status=row.status,
            due_date=ensure_utc(row.due_date) if row.due_date else None,
            assigned_to=row.assigned_to,
            assigned_role=row.assigned_role,
            assigned_by=row.assigned_by,
            assigned_at=ensure_utc(row.assigned_at) if row.assigned_at else None,
            reassigned_from=row.reassigned_from,
            completed_by=row.completed_by,
            completed_at=ensure_utc(row.completed_at) if row.completed_at else None,
            cancelled_by=row.cancelled_by,
            cancelled_at=ensure_utc(row.cancelled_at) if row.cancelled_at else None,
            expired_at=ensure_utc(row.expired_at) if row.expired_at else None,
            trigger_event_id=row.trigger_event_id,
            trigger_event_type=row.trigger_event_type,
            created_at=ensure_utc(row.created_at) if row.created_at else None,
            updated_at=ensure_utc(row.updated_at) if row.updated_at else None,
        )

    async def _get(self, organization_id: UUID, task_id: UUID) -> AutomationTask | None:
        result = await self._session.execute(
            select(AutomationTask).where(
                AutomationTask.id == task_id,
                AutomationTask.organization_id == organization_id,
            )
        )
        return result.scalar_one_or_none()

    # ------------------------------------------------------------------ #
    # writes
    # ------------------------------------------------------------------ #

    async def create(self, record: TaskRecord) -> TaskRecord:
        if record.organization_id is None:
            raise MissingOrganization(details={"table": "automation_tasks"})
        # Deterministic idempotency (ID5): lookup-first, UNIQUE backstops the race.
        existing = await self.find_by_job_key(record.organization_id, record.job_key)
        if existing is not None:
            raise DuplicateCommand(record.job_key)
        values = asdict(record)
        values.pop("created_at", None)
        values.pop("updated_at", None)
        if values.get("id") is None:
            values["id"] = uuid4()
        await insert_ignore(self._session, AutomationTask, values, ("job_key",), record.job_key)
        row = await self._get(record.organization_id, values["id"])
        assert row is not None
        return self._to_record(row)

    async def update_assignment(
        self,
        organization_id: UUID,
        task_id: UUID,
        *,
        expected_assigned_to: UUID | None,
        assigned_to: UUID | None,
        assigned_role: str | None = None,
        assigned_by: UUID | None = None,
        assigned_at: datetime | None = None,
    ) -> TaskRecord:
        # Same-assignee no-op → idempotent success (deterministic, no write).
        if assigned_to == expected_assigned_to:
            row = await self._get(organization_id, task_id)
            if row is None:
                raise AutomationNotFound("automation_task", task_id)
            return self._to_record(row)
        values = {
            "assigned_to": assigned_to,
            "assigned_role": assigned_role,
            "assigned_by": assigned_by,
            "assigned_at": require_utc_aware(assigned_at) if assigned_at is not None else None,
            # Previous-metadata preservation (plan §5.2): reassign records the
            # prior assignee; first assign (expected None) keeps reassigned_from NULL.
            "reassigned_from": expected_assigned_to,
            "updated_at": utcnow(),
        }
        row = await cas_or_raise(
            self._session,
            AutomationTask,
            row_id=task_id,
            where_extra=[
                AutomationTask.organization_id == organization_id,
                AutomationTask.assigned_to == expected_assigned_to,
            ],
            read_where=[AutomationTask.organization_id == organization_id],
            values=values,
            aggregate="automation_task",
            target=f"assigned_to={assigned_to}",
            status_attr="assigned_to",
        )
        return self._to_record(row)

    async def claim(self, organization_id: UUID, task_id: UUID, *, claimed_at: datetime) -> TaskRecord:
        return await self._transition(
            organization_id, task_id, expected=("PENDING",), target="IN_PROGRESS",
            values={"updated_at": utcnow()},
        )

    async def complete(
        self,
        organization_id: UUID,
        task_id: UUID,
        *,
        completed_by: UUID | None,
        completed_at: datetime,
    ) -> TaskRecord:
        return await self._transition(
            organization_id, task_id, expected=("IN_PROGRESS",), target="COMPLETED",
            values={
                "completed_by": completed_by,
                "completed_at": require_utc_aware(completed_at, what="completed_at"),
                "updated_at": utcnow(),
            },
        )

    async def cancel(
        self,
        organization_id: UUID,
        task_id: UUID,
        *,
        cancelled_by: UUID | None,
        cancelled_at: datetime,
    ) -> TaskRecord:
        return await self._transition(
            organization_id, task_id, expected=("PENDING", "IN_PROGRESS"), target="CANCELLED",
            values={
                "cancelled_by": cancelled_by,
                "cancelled_at": require_utc_aware(cancelled_at, what="cancelled_at"),
                "updated_at": utcnow(),
            },
        )

    async def expire(self, organization_id: UUID, task_id: UUID, *, expired_at: datetime) -> TaskRecord:
        return await self._transition(
            organization_id, task_id, expected=("PENDING",), target="EXPIRED",
            values={
                "expired_at": require_utc_aware(expired_at, what="expired_at"),
                "updated_at": utcnow(),
            },
        )

    async def fail(self, organization_id: UUID, task_id: UUID, *, failed_at: datetime) -> TaskRecord:
        return await self._transition(
            organization_id, task_id, expected=("IN_PROGRESS",), target="FAILED",
            values={"updated_at": utcnow()},
        )

    async def _transition(
        self,
        organization_id: UUID,
        task_id: UUID,
        *,
        expected: tuple[str, ...],
        target: str,
        values: dict,
    ) -> TaskRecord:
        row = await cas_or_raise(
            self._session,
            AutomationTask,
            row_id=task_id,
            where_extra=[
                AutomationTask.organization_id == organization_id,
                AutomationTask.status.in_(expected),
            ],
            read_where=[AutomationTask.organization_id == organization_id],
            values={**values, "status": target},
            aggregate="automation_task",
            target=target,
        )
        return self._to_record(row)

    # ------------------------------------------------------------------ #
    # reads
    # ------------------------------------------------------------------ #

    async def get(self, organization_id: UUID, task_id: UUID) -> TaskRecord | None:
        row = await self._get(organization_id, task_id)
        return self._to_record(row) if row is not None else None

    async def find_by_job_key(self, organization_id: UUID, job_key: str) -> TaskRecord | None:
        result = await self._session.execute(
            select(AutomationTask).where(
                AutomationTask.organization_id == organization_id,
                AutomationTask.job_key == job_key,
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        task_type: str | None = None,
        assigned_to: UUID | None = None,
        priority: str | None = None,
        due_from: datetime | None = None,
        due_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[TaskRecord]:
        limit, offset = clamp_page(limit, offset)
        conds = [AutomationTask.organization_id == organization_id]
        if status is not None:
            conds.append(AutomationTask.status == status)
        if task_type is not None:
            conds.append(AutomationTask.task_type == task_type)
        if assigned_to is not None:
            conds.append(AutomationTask.assigned_to == assigned_to)
        if priority is not None:
            conds.append(AutomationTask.priority == priority)
        if due_from is not None:
            conds.append(AutomationTask.due_date >= require_utc_aware(due_from, what="due_from"))
        if due_to is not None:
            conds.append(AutomationTask.due_date <= require_utc_aware(due_to, what="due_to"))
        where = and_(*conds)
        total = (
            await self._session.execute(select(func.count()).select_from(AutomationTask).where(where))
        ).scalar_one()
        result = await self._session.execute(
            select(AutomationTask)
            .where(where)
            .order_by(AutomationTask.created_at.desc(), AutomationTask.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = [self._to_record(r) for r in result.scalars().all()]
        return Page(items=items, total=int(total), limit=limit, offset=offset)

    async def list_overdue(
        self, organization_id: UUID, *, now: datetime, limit: int = 200
    ) -> list[TaskRecord]:
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(AutomationTask)
            .where(
                AutomationTask.organization_id == organization_id,
                AutomationTask.status == "PENDING",
                AutomationTask.due_date < now,
            )
            .order_by(AutomationTask.due_date.asc(), AutomationTask.id.asc())
            .limit(max(1, min(limit, MAX_PAGE_SIZE)))
        )
        return [self._to_record(r) for r in result.scalars().all()]

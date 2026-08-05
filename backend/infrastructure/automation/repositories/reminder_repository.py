"""SQLAlchemy adapter — ``AutomationReminderRepository`` (freeze §4.2, plan §5.3).

Org isolation (I17/O1/O3) + parent-child org rule: a reminder linked to a task
must carry the SAME org as the parent task (cross-org linkage rejected with
``OrganizationMismatch`` — there is no cross-table FK invariant, so this is the
application boundary enforcement, plan §11.2). Due-send scan + atomic send
claim (CAS: status=PENDING AND sent_at IS NULL) in the same tx as the side
effect (I23/S5). Flush only — never commits.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.automation.repositories._base import (
    cas_or_raise,
    ensure_utc,
    insert_ignore,
    utcnow,
)
from backend.models.automation_reminder import AutomationReminder
from backend.models.automation_task import AutomationTask
from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.errors import (
    AutomationNotFound,
    DuplicateCommand,
    MissingOrganization,
    OrganizationMismatch,
)
from backend.services.automation.repositories import (
    MAX_PAGE_SIZE,
    Page,
    ReminderRecord,
    clamp_page,
)


class SQLAlchemyAutomationReminderRepository:
    """Org-scoped reminder store."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _to_record(self, row: AutomationReminder) -> ReminderRecord:
        return ReminderRecord(
            id=row.id,
            organization_id=row.organization_id,
            deal_id=row.deal_id,
            task_id=row.task_id,
            recipient_user_id=row.recipient_user_id,
            reminder_type=row.reminder_type,
            job_key=row.job_key,
            status=row.status,
            send_at=ensure_utc(row.send_at),
            sent_at=ensure_utc(row.sent_at) if row.sent_at else None,
            cancelled_at=ensure_utc(row.cancelled_at) if row.cancelled_at else None,
            created_at=ensure_utc(row.created_at) if row.created_at else None,
            updated_at=ensure_utc(row.updated_at) if row.updated_at else None,
        )

    async def _get(self, organization_id: UUID, reminder_id: UUID) -> AutomationReminder | None:
        result = await self._session.execute(
            select(AutomationReminder).where(
                AutomationReminder.id == reminder_id,
                AutomationReminder.organization_id == organization_id,
            )
        )
        return result.scalar_one_or_none()

    async def create(self, record: ReminderRecord) -> ReminderRecord:
        if record.organization_id is None:
            raise MissingOrganization(details={"table": "automation_reminders"})
        # Parent-child org rule (application boundary, plan §11.2): the linked
        # task's org snapshot must match the reminder org.
        if record.task_id is not None:
            result = await self._session.execute(
                select(AutomationTask.organization_id).where(AutomationTask.id == record.task_id)
            )
            task_org = result.scalar_one_or_none()
            if task_org is None:
                raise AutomationNotFound("automation_task", record.task_id)
            if task_org != record.organization_id:
                raise OrganizationMismatch(
                    expected=record.organization_id,
                    actual=task_org,
                    details={"table": "automation_reminders", "task_id": str(record.task_id)},
                )
        existing = await self.find_by_job_key(record.organization_id, record.job_key)
        if existing is not None:
            raise DuplicateCommand(record.job_key)
        values = asdict(record)
        values.pop("created_at", None)
        values.pop("updated_at", None)
        if values.get("id") is None:
            values["id"] = uuid4()
        values["send_at"] = require_utc_aware(record.send_at, what="send_at")
        await insert_ignore(self._session, AutomationReminder, values, ("job_key",), record.job_key)
        row = await self._get(record.organization_id, values["id"])
        assert row is not None
        return self._to_record(row)

    async def send(self, organization_id: UUID, reminder_id: UUID, *, sent_at: datetime) -> ReminderRecord:
        row = await cas_or_raise(
            self._session,
            AutomationReminder,
            row_id=reminder_id,
            where_extra=[
                AutomationReminder.organization_id == organization_id,
                AutomationReminder.status == "PENDING",
                AutomationReminder.sent_at.is_(None),
            ],
            read_where=[AutomationReminder.organization_id == organization_id],
            values={
                "status": "SENT",
                "sent_at": require_utc_aware(sent_at, what="sent_at"),
                "updated_at": utcnow(),
            },
            aggregate="automation_reminder",
            target="SENT",
        )
        return self._to_record(row)

    async def cancel(self, organization_id: UUID, reminder_id: UUID, *, cancelled_at: datetime) -> ReminderRecord:
        row = await cas_or_raise(
            self._session,
            AutomationReminder,
            row_id=reminder_id,
            where_extra=[
                AutomationReminder.organization_id == organization_id,
                AutomationReminder.status == "PENDING",
            ],
            read_where=[AutomationReminder.organization_id == organization_id],
            values={
                "status": "CANCELLED",
                "cancelled_at": require_utc_aware(cancelled_at, what="cancelled_at"),
                "updated_at": utcnow(),
            },
            aggregate="automation_reminder",
            target="CANCELLED",
        )
        return self._to_record(row)

    async def get(self, organization_id: UUID, reminder_id: UUID) -> ReminderRecord | None:
        row = await self._get(organization_id, reminder_id)
        return self._to_record(row) if row is not None else None

    async def find_by_job_key(self, organization_id: UUID, job_key: str) -> ReminderRecord | None:
        result = await self._session.execute(
            select(AutomationReminder).where(
                AutomationReminder.organization_id == organization_id,
                AutomationReminder.job_key == job_key,
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        reminder_type: str | None = None,
        deal_id: UUID | None = None,
        due_from: datetime | None = None,
        due_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[ReminderRecord]:
        limit, offset = clamp_page(limit, offset)
        conds = [AutomationReminder.organization_id == organization_id]
        if status is not None:
            conds.append(AutomationReminder.status == status)
        if reminder_type is not None:
            conds.append(AutomationReminder.reminder_type == reminder_type)
        if deal_id is not None:
            conds.append(AutomationReminder.deal_id == deal_id)
        if due_from is not None:
            conds.append(AutomationReminder.send_at >= require_utc_aware(due_from, what="due_from"))
        if due_to is not None:
            conds.append(AutomationReminder.send_at <= require_utc_aware(due_to, what="due_to"))
        where = and_(*conds)
        total = (
            await self._session.execute(
                select(func.count()).select_from(AutomationReminder).where(where)
            )
        ).scalar_one()
        result = await self._session.execute(
            select(AutomationReminder)
            .where(where)
            .order_by(AutomationReminder.created_at.desc(), AutomationReminder.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = [self._to_record(r) for r in result.scalars().all()]
        return Page(items=items, total=int(total), limit=limit, offset=offset)

    async def list_due(
        self, organization_id: UUID, *, now: datetime, limit: int = 200
    ) -> list[ReminderRecord]:
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(AutomationReminder)
            .where(
                AutomationReminder.organization_id == organization_id,
                AutomationReminder.status == "PENDING",
                AutomationReminder.sent_at.is_(None),
                AutomationReminder.send_at <= now,
            )
            .order_by(AutomationReminder.send_at.asc(), AutomationReminder.id.asc())
            .limit(max(1, min(limit, MAX_PAGE_SIZE)))
        )
        return [self._to_record(r) for r in result.scalars().all()]

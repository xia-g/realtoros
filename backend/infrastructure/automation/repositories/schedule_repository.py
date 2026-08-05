"""SQLAlchemy adapter — ``AutomationScheduleRepository`` (freeze §4.6, plan §5.5).

STRICT scope model (review ruling): ``automation_schedules`` has NO
organization_id column — ONLY strictly system-wide schedules are representable.
The adapter exposes NO org parameter anywhere; there is no ambiguous unscoped
list (``list_system`` is the only list path); scope (system-only) can never
change after creation because no method touches a scope attribute. When a
future migration adds organization_id for tenant schedules, tenant support must
arrive as SEPARATE methods (``list_tenant``/``get_tenant``) — never a shared
unscoped list. Flush only.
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
from backend.models.automation_schedule import AutomationSchedule
from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.errors import (
    AutomationNotFound,
    ConcurrencyConflict,
    DuplicateCommand,
)
from backend.services.automation.repositories import (
    MAX_PAGE_SIZE,
    Page,
    ScheduleRecord,
    clamp_page,
)


class SQLAlchemyAutomationScheduleRepository:
    """System-wide schedule store (source of truth for periodic execution, I21)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _to_record(self, row: AutomationSchedule) -> ScheduleRecord:
        return ScheduleRecord(
            id=row.id,
            schedule_key=row.schedule_key,
            schedule_type=row.schedule_type,
            cron_expression=row.cron_expression,
            interval_seconds=row.interval_seconds,
            handler=row.handler,
            next_run_at=ensure_utc(row.next_run_at) if row.next_run_at else None,
            last_run_at=ensure_utc(row.last_run_at) if row.last_run_at else None,
            is_active=bool(row.is_active),
            created_at=ensure_utc(row.created_at) if row.created_at else None,
            updated_at=ensure_utc(row.updated_at) if row.updated_at else None,
        )

    async def _by_key(self, schedule_key: str) -> AutomationSchedule | None:
        result = await self._session.execute(
            select(AutomationSchedule).where(AutomationSchedule.schedule_key == schedule_key)
        )
        return result.scalar_one_or_none()

    async def create(self, record: ScheduleRecord) -> ScheduleRecord:
        existing = await self.get_by_key(record.schedule_key)
        if existing is not None:
            raise DuplicateCommand(record.schedule_key)
        values = asdict(record)
        values.pop("created_at", None)
        values.pop("updated_at", None)
        if values.get("id") is None:
            values["id"] = uuid4()
        for what in ("next_run_at", "last_run_at"):
            if values.get(what) is not None:
                values[what] = require_utc_aware(values[what], what=what)
        await insert_ignore(self._session, AutomationSchedule, values, ("schedule_key",), record.schedule_key)
        row = await self._by_key(record.schedule_key)
        assert row is not None
        return self._to_record(row)

    async def get(self, schedule_id: UUID) -> ScheduleRecord | None:
        result = await self._session.execute(
            select(AutomationSchedule).where(AutomationSchedule.id == schedule_id)
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def get_by_key(self, schedule_key: str) -> ScheduleRecord | None:
        row = await self._by_key(schedule_key)
        return self._to_record(row) if row is not None else None

    async def list_system(
        self,
        *,
        is_active: bool | None = None,
        schedule_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[ScheduleRecord]:
        limit, offset = clamp_page(limit, offset)
        conds: list = []
        if is_active is not None:
            conds.append(AutomationSchedule.is_active.is_(is_active))
        if schedule_type is not None:
            conds.append(AutomationSchedule.schedule_type == schedule_type)
        count_stmt = select(func.count()).select_from(AutomationSchedule)
        list_stmt = select(AutomationSchedule)
        if conds:
            count_stmt = count_stmt.where(and_(*conds))
            list_stmt = list_stmt.where(and_(*conds))
        total = (await self._session.execute(count_stmt)).scalar_one()
        result = await self._session.execute(
            list_stmt.order_by(AutomationSchedule.created_at.desc(), AutomationSchedule.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = [self._to_record(r) for r in result.scalars().all()]
        return Page(items=items, total=int(total), limit=limit, offset=offset)

    async def set_active(
        self, schedule_key: str, *, expected: bool, is_active: bool
    ) -> ScheduleRecord:
        row = await cas_or_raise(
            self._session,
            AutomationSchedule,
            row_id=(await self._require_key(schedule_key)),
            where_extra=[AutomationSchedule.is_active.is_(expected)],
            values={"is_active": is_active, "updated_at": utcnow()},
            aggregate="automation_schedule",
            target=f"is_active={is_active}",
            status_attr="is_active",
        )
        return self._to_record(row)

    async def update_next_run_at(
        self,
        schedule_key: str,
        *,
        expected_next_run_at: datetime,
        next_run_at: datetime,
    ) -> ScheduleRecord:
        # M8 coalesce: CAS on is_active AND the previously seen next_run_at.
        # Another tick already advanced it → ConcurrencyConflict (no double-advance).
        row = await cas_or_raise(
            self._session,
            AutomationSchedule,
            row_id=(await self._require_key(schedule_key)),
            where_extra=[
                AutomationSchedule.is_active.is_(True),
                AutomationSchedule.next_run_at == require_utc_aware(expected_next_run_at, what="expected_next_run_at"),
            ],
            values={
                "next_run_at": require_utc_aware(next_run_at, what="next_run_at"),
                "updated_at": utcnow(),
            },
            aggregate="automation_schedule",
            target=f"next_run_at={next_run_at.isoformat()}",
            stale_factory=ConcurrencyConflict,
        )
        return self._to_record(row)

    async def touch_heartbeat(
        self, schedule_key: str, *, last_run_at: datetime
    ) -> ScheduleRecord:
        row = await cas_or_raise(
            self._session,
            AutomationSchedule,
            row_id=(await self._require_key(schedule_key)),
            where_extra=[AutomationSchedule.is_active.is_(True)],
            values={"last_run_at": require_utc_aware(last_run_at, what="last_run_at"), "updated_at": utcnow()},
            aggregate="automation_schedule",
            target="heartbeat",
        )
        return self._to_record(row)

    async def list_active_due(
        self, *, now: datetime, limit: int = 100
    ) -> list[ScheduleRecord]:
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(AutomationSchedule)
            .where(
                AutomationSchedule.is_active.is_(True),
                AutomationSchedule.next_run_at <= now,
            )
            .order_by(AutomationSchedule.next_run_at.asc(), AutomationSchedule.id.asc())
            .limit(max(1, min(limit, MAX_PAGE_SIZE)))
        )
        return [self._to_record(r) for r in result.scalars().all()]

    async def _require_key(self, schedule_key: str) -> UUID:
        row = await self._by_key(schedule_key)
        if row is None:
            raise AutomationNotFound("automation_schedule", schedule_key)  # type: ignore[arg-type]
        return row.id

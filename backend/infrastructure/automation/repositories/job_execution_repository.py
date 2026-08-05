"""SQLAlchemy adapter — ``AutomationJobExecutionRepository`` (freeze §4.4, plan §7).

Durable claiming protocol (plan §7.2): eligible scan (read-only) → atomic claim
(CAS on unclaimed-or-expired lease; None = another worker took it → skip) →
finalize in the SAME transaction as the action (I22/ID2/ID3, no lost-ack).

Global-lookup safety (proven): ``get_by_key_attempt`` / ``find_success`` /
``history`` query by (job_key, attempt) / job_key only. ``UNIQUE(job_key,
attempt)`` (ID2) guarantees at most ONE row per key across ALL orgs — a key
lookup cannot return a different tenant's row (no org dimension to leak).
Tenant-bound ``get``/``list`` still require org; system rows (org NULL) are
reachable only via ``get_system``/``list_system`` — the two scopes never mix.
Flush only.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.automation.repositories._base import (
    cas_or_raise,
    cas_update,
    ensure_utc,
    insert_ignore,
    read_back,
    utcnow,
)
from backend.models.automation_job_execution import AutomationJobExecution
from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.errors import DuplicateCommand
from backend.services.automation.repositories import (
    MAX_PAGE_SIZE,
    JobExecutionRecord,
    Page,
    clamp_page,
)


class SQLAlchemyAutomationJobExecutionRepository:
    """Idempotent execution-attempt store."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _to_record(self, row: AutomationJobExecution) -> JobExecutionRecord:
        return JobExecutionRecord(
            id=row.id,
            organization_id=row.organization_id,
            job_key=row.job_key,
            attempt=row.attempt,
            job_type=row.job_type,
            status=row.status,
            started_at=ensure_utc(row.started_at) if row.started_at else None,
            completed_at=ensure_utc(row.completed_at) if row.completed_at else None,
            next_attempt_at=ensure_utc(row.next_attempt_at) if row.next_attempt_at else None,
            claimed_by=row.claimed_by,
            claimed_at=ensure_utc(row.claimed_at) if row.claimed_at else None,
            claim_expires_at=ensure_utc(row.claim_expires_at) if row.claim_expires_at else None,
            error_message=row.error_message,
            error_type=row.error_type,
            created_at=ensure_utc(row.created_at) if row.created_at else None,
            updated_at=ensure_utc(row.updated_at) if row.updated_at else None,
        )

    async def create(self, record: JobExecutionRecord) -> JobExecutionRecord:
        # Deterministic idempotency (ID2): global lookup-first; UNIQUE backstops.
        existing = await self.get_by_key_attempt(record.job_key, record.attempt)
        if existing is not None:
            raise DuplicateCommand(f"{record.job_key}#{record.attempt}")
        values = asdict(record)
        values.pop("created_at", None)
        values.pop("updated_at", None)
        if values.get("id") is None:
            values["id"] = uuid4()
        for what in ("started_at", "completed_at", "next_attempt_at", "claimed_at", "claim_expires_at"):
            if values.get(what) is not None:
                values[what] = require_utc_aware(values[what], what=what)
        await insert_ignore(
            self._session,
            AutomationJobExecution,
            values,
            ("job_key", "attempt"),
            f"{record.job_key}#{record.attempt}",
        )
        row = await self._by_key_attempt(record.job_key, record.attempt)
        assert row is not None
        return self._to_record(row)

    async def _by_key_attempt(self, job_key: str, attempt: int) -> AutomationJobExecution | None:
        result = await self._session.execute(
            select(AutomationJobExecution).where(
                AutomationJobExecution.job_key == job_key,
                AutomationJobExecution.attempt == attempt,
            )
        )
        return result.scalar_one_or_none()

    async def get_by_key_attempt(self, job_key: str, attempt: int) -> JobExecutionRecord | None:
        row = await self._by_key_attempt(job_key, attempt)
        return self._to_record(row) if row is not None else None

    async def find_success(self, job_key: str) -> JobExecutionRecord | None:
        result = await self._session.execute(
            select(AutomationJobExecution)
            .where(AutomationJobExecution.job_key == job_key, AutomationJobExecution.status == "SUCCESS")
            .order_by(AutomationJobExecution.attempt.asc())
            .limit(1)
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def get(self, organization_id: UUID, execution_id: UUID) -> JobExecutionRecord | None:
        result = await self._session.execute(
            select(AutomationJobExecution).where(
                AutomationJobExecution.id == execution_id,
                AutomationJobExecution.organization_id == organization_id,
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def get_system(self, execution_id: UUID) -> JobExecutionRecord | None:
        result = await self._session.execute(
            select(AutomationJobExecution).where(
                AutomationJobExecution.id == execution_id,
                AutomationJobExecution.organization_id.is_(None),
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[JobExecutionRecord]:
        limit, offset = clamp_page(limit, offset)
        conds = [AutomationJobExecution.organization_id == organization_id]
        if status is not None:
            conds.append(AutomationJobExecution.status == status)
        if job_type is not None:
            conds.append(AutomationJobExecution.job_type == job_type)
        where = and_(*conds)
        total = (
            await self._session.execute(
                select(func.count()).select_from(AutomationJobExecution).where(where)
            )
        ).scalar_one()
        result = await self._session.execute(
            select(AutomationJobExecution)
            .where(where)
            .order_by(AutomationJobExecution.created_at.desc(), AutomationJobExecution.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = [self._to_record(r) for r in result.scalars().all()]
        return Page(items=items, total=int(total), limit=limit, offset=offset)

    async def list_system(
        self,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[JobExecutionRecord]:
        limit, offset = clamp_page(limit, offset)
        conds = [AutomationJobExecution.organization_id.is_(None)]
        if status is not None:
            conds.append(AutomationJobExecution.status == status)
        if job_type is not None:
            conds.append(AutomationJobExecution.job_type == job_type)
        where = and_(*conds)
        total = (
            await self._session.execute(
                select(func.count()).select_from(AutomationJobExecution).where(where)
            )
        ).scalar_one()
        result = await self._session.execute(
            select(AutomationJobExecution)
            .where(where)
            .order_by(AutomationJobExecution.created_at.desc(), AutomationJobExecution.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = [self._to_record(r) for r in result.scalars().all()]
        return Page(items=items, total=int(total), limit=limit, offset=offset)

    async def history(
        self, job_key: str, *, limit: int = 50, offset: int = 0
    ) -> Page[JobExecutionRecord]:
        limit, offset = clamp_page(limit, offset)
        where = AutomationJobExecution.job_key == job_key
        total = (
            await self._session.execute(
                select(func.count()).select_from(AutomationJobExecution).where(where)
            )
        ).scalar_one()
        result = await self._session.execute(
            select(AutomationJobExecution)
            .where(where)
            .order_by(desc(AutomationJobExecution.attempt))
            .limit(limit)
            .offset(offset)
        )
        items = [self._to_record(r) for r in result.scalars().all()]
        return Page(items=items, total=int(total), limit=limit, offset=offset)

    async def list_eligible_retries(
        self, *, now: datetime, limit: int = 50
    ) -> list[JobExecutionRecord]:
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(AutomationJobExecution)
            .where(
                AutomationJobExecution.status == "RETRYING",
                AutomationJobExecution.next_attempt_at <= now,
                or_(
                    AutomationJobExecution.claimed_by.is_(None),
                    AutomationJobExecution.claim_expires_at < now,
                ),
            )
            .order_by(AutomationJobExecution.next_attempt_at.asc(), AutomationJobExecution.id.asc())
            .limit(max(1, min(limit, MAX_PAGE_SIZE)))
        )
        return [self._to_record(r) for r in result.scalars().all()]

    async def claim(
        self, execution_id: UUID, *, worker_id: str, lease_seconds: int, now: datetime
    ) -> JobExecutionRecord | None:
        now = require_utc_aware(now, what="now")
        lease_until = now + timedelta(seconds=lease_seconds)
        rc = await cas_update(
            self._session,
            AutomationJobExecution,
            row_id=execution_id,
            where_extra=[
                AutomationJobExecution.status == "RETRYING",
                or_(
                    AutomationJobExecution.claimed_by.is_(None),
                    AutomationJobExecution.claim_expires_at < now,
                ),
            ],
            values={
                "claimed_by": worker_id,
                "claimed_at": now,
                "claim_expires_at": lease_until,
                "updated_at": utcnow(),
            },
        )
        if rc == 0:
            # Another worker holds the lease (plan §7.2 step 2) → skip, not error.
            return None
        row = await read_back(self._session, AutomationJobExecution, execution_id)
        return self._to_record(row) if row is not None else None

    async def finalize(
        self,
        execution_id: UUID,
        *,
        status: str,
        completed_at: datetime,
        next_attempt_at: datetime | None = None,
        error_message: str | None = None,
        error_type: str | None = None,
    ) -> JobExecutionRecord:
        values = {
            "status": status,
            "completed_at": require_utc_aware(completed_at, what="completed_at"),
            "next_attempt_at": require_utc_aware(next_attempt_at) if next_attempt_at else None,
            "error_message": error_message,
            "error_type": error_type,
            "updated_at": utcnow(),
        }
        row = await cas_or_raise(
            self._session,
            AutomationJobExecution,
            row_id=execution_id,
            where_extra=[AutomationJobExecution.status == "RETRYING"],
            values=values,
            aggregate="automation_job_execution",
            target=status,
        )
        return self._to_record(row)

    async def list_expired_claims(
        self, *, now: datetime, limit: int = 50
    ) -> list[JobExecutionRecord]:
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(AutomationJobExecution)
            .where(
                AutomationJobExecution.status == "RETRYING",
                AutomationJobExecution.claimed_by.is_not(None),
                AutomationJobExecution.claim_expires_at < now,
            )
            .order_by(AutomationJobExecution.claim_expires_at.asc(), AutomationJobExecution.id.asc())
            .limit(max(1, min(limit, MAX_PAGE_SIZE)))
        )
        return [self._to_record(r) for r in result.scalars().all()]

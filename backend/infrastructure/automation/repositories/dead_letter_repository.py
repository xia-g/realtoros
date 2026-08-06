"""SQLAlchemy adapter — ``AutomationDeadLetterRepository`` (freeze §4.5, plan §5.7).

Org-preserving (O6): org-scoped rows carry their org snapshot; system rows
carry NULL. ``get``/``resolve`` require the caller to pass the row's scope
explicitly (org or None) — no ambiguous lookup. ``find_by_job_key`` is global
and safe: ``UNIQUE(job_key)`` (ID7) ⇒ at most one row per key. Resolve is a
CAS (PENDING_REVIEW → RESOLVED/IGNORED, R4) that NEVER touches organization_id
— replay prep preserves org. Flush only.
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
from backend.models.automation_dead_letter import AutomationDeadLetter
from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.errors import DuplicateCommand
from backend.services.automation.repositories import (
    MAX_PAGE_SIZE,
    DeadLetterRecord,
    Page,
    clamp_page,
)


class SQLAlchemyAutomationDeadLetterRepository:
    """Dead-letter store (manual recovery, R2/R4)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _to_record(self, row: AutomationDeadLetter) -> DeadLetterRecord:
        return DeadLetterRecord(
            id=row.id,
            organization_id=row.organization_id,
            job_key=row.job_key,
            job_type=row.job_type,
            status=row.status,
            max_attempts=row.max_attempts,
            last_error=row.last_error,
            last_error_type=row.last_error_type,
            last_attempt_at=ensure_utc(row.last_attempt_at) if row.last_attempt_at else None,
            resolved_by=row.resolved_by,
            resolution_notes=row.resolution_notes,
            resolved_at=ensure_utc(row.resolved_at) if row.resolved_at else None,
            created_at=ensure_utc(row.created_at) if row.created_at else None,
            updated_at=ensure_utc(row.updated_at) if row.updated_at else None,
        )

    async def _get(self, dead_letter_id: UUID) -> AutomationDeadLetter | None:
        result = await self._session.execute(
            select(AutomationDeadLetter).where(AutomationDeadLetter.id == dead_letter_id)
        )
        return result.scalar_one_or_none()

    @staticmethod
    def _org_where(organization_id: UUID | None):
        if organization_id is None:
            return AutomationDeadLetter.organization_id.is_(None)
        return AutomationDeadLetter.organization_id == organization_id

    async def create(self, record: DeadLetterRecord) -> DeadLetterRecord:
        existing = await self.find_by_job_key(record.job_key)
        if existing is not None:
            raise DuplicateCommand(record.job_key)
        values = asdict(record)
        values.pop("created_at", None)
        values.pop("updated_at", None)
        if values.get("id") is None:
            values["id"] = uuid4()
        if values.get("last_attempt_at") is not None:
            values["last_attempt_at"] = require_utc_aware(values["last_attempt_at"], what="last_attempt_at")
        await insert_ignore(self._session, AutomationDeadLetter, values, ("job_key",), record.job_key)
        row = await self._get(values["id"])
        assert row is not None
        return self._to_record(row)

    async def resolve(
        self,
        dead_letter_id: UUID,
        *,
        organization_id: UUID | None,
        resolution: str,
        resolved_by: UUID | None = None,
        resolution_notes: str | None = None,
        resolved_at: datetime,
        replay: bool = False,
    ) -> DeadLetterRecord:
        if resolution not in ("RESOLVED", "IGNORED"):
            raise ValueError(f"Invalid DLQ resolution {resolution!r} (RESOLVED/IGNORED)")
        resolved_at = require_utc_aware(resolved_at, what="resolved_at")
        notes = resolution_notes or ""
        if replay:
            notes = f"[replay-requested {resolved_at.isoformat()}] {notes}".rstrip()
        # Org-preserving: organization_id is NEVER in the SET clause.
        row = await cas_or_raise(
            self._session,
            AutomationDeadLetter,
            row_id=dead_letter_id,
            where_extra=[
                self._org_where(organization_id),
                AutomationDeadLetter.status == "PENDING_REVIEW",
            ],
            read_where=[self._org_where(organization_id)],
            values={
                "status": resolution,
                "resolved_by": resolved_by,
                "resolution_notes": notes or None,
                "resolved_at": resolved_at,
                "updated_at": utcnow(),
            },
            aggregate="automation_dead_letter",
            target=resolution,
        )
        return self._to_record(row)

    async def get(self, organization_id: UUID | None, dead_letter_id: UUID) -> DeadLetterRecord | None:
        result = await self._session.execute(
            select(AutomationDeadLetter).where(
                AutomationDeadLetter.id == dead_letter_id,
                self._org_where(organization_id),
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def get_system(self, dead_letter_id: UUID) -> DeadLetterRecord | None:
        return await self.get(None, dead_letter_id)

    async def find_by_job_key(self, job_key: str) -> DeadLetterRecord | None:
        result = await self._session.execute(
            select(AutomationDeadLetter).where(AutomationDeadLetter.job_key == job_key)
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def count_pending_review(self) -> int:
        """Observability: PENDING_REVIEW DLQ rows (``dead_letter_backlog`` gauge,
        freeze R6 alert source). Org-less aggregate count — never rows (I28)."""
        result = await self._session.execute(
            select(func.count())
            .select_from(AutomationDeadLetter)
            .where(AutomationDeadLetter.status == "PENDING_REVIEW")
        )
        return int(result.scalar_one())

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[DeadLetterRecord]:
        limit, offset = clamp_page(limit, offset)
        conds = [AutomationDeadLetter.organization_id == organization_id]
        if status is not None:
            conds.append(AutomationDeadLetter.status == status)
        if job_type is not None:
            conds.append(AutomationDeadLetter.job_type == job_type)
        where = and_(*conds)
        total = (
            await self._session.execute(
                select(func.count()).select_from(AutomationDeadLetter).where(where)
            )
        ).scalar_one()
        result = await self._session.execute(
            select(AutomationDeadLetter)
            .where(where)
            .order_by(AutomationDeadLetter.created_at.desc(), AutomationDeadLetter.id.asc())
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
    ) -> Page[DeadLetterRecord]:
        limit, offset = clamp_page(limit, offset)
        conds = [AutomationDeadLetter.organization_id.is_(None)]
        if status is not None:
            conds.append(AutomationDeadLetter.status == status)
        if job_type is not None:
            conds.append(AutomationDeadLetter.job_type == job_type)
        where = and_(*conds)
        total = (
            await self._session.execute(
                select(func.count()).select_from(AutomationDeadLetter).where(where)
            )
        ).scalar_one()
        result = await self._session.execute(
            select(AutomationDeadLetter)
            .where(where)
            .order_by(AutomationDeadLetter.created_at.desc(), AutomationDeadLetter.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = [self._to_record(r) for r in result.scalars().all()]
        return Page(items=items, total=int(total), limit=limit, offset=offset)

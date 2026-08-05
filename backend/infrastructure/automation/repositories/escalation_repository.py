"""SQLAlchemy adapter — ``AutomationEscalationRepository`` (freeze §4.3, plan §5.4).

Org isolation (I17/O1/O3); TRIGGERED → RESOLVED/DISMISSED via CAS (I23).
Note: escalations have NO task_id column — the only automation-internal parent
is via deal_id (org equality enforced at create time by the S4 trigger path,
O1 snapshot); the repository enforces org scope on every read/update and
rejects cross-org access with not-found semantics (I28). Flush only.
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
from backend.models.automation_escalation import AutomationEscalation
from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.errors import DuplicateCommand, MissingOrganization
from backend.services.automation.repositories import (
    MAX_PAGE_SIZE,
    EscalationRecord,
    Page,
    clamp_page,
)


class SQLAlchemyAutomationEscalationRepository:
    """Org-scoped escalation store."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _to_record(self, row: AutomationEscalation) -> EscalationRecord:
        return EscalationRecord(
            id=row.id,
            organization_id=row.organization_id,
            deal_id=row.deal_id,
            sla_id=row.sla_id,
            escalated_to_user_id=row.escalated_to_user_id,
            level=row.level,
            job_key=row.job_key,
            status=row.status,
            triggered_at=ensure_utc(row.triggered_at) if row.triggered_at else None,
            resolved_at=ensure_utc(row.resolved_at) if row.resolved_at else None,
            created_at=ensure_utc(row.created_at) if row.created_at else None,
            updated_at=ensure_utc(row.updated_at) if row.updated_at else None,
        )

    async def _get(self, organization_id: UUID, escalation_id: UUID) -> AutomationEscalation | None:
        result = await self._session.execute(
            select(AutomationEscalation).where(
                AutomationEscalation.id == escalation_id,
                AutomationEscalation.organization_id == organization_id,
            )
        )
        return result.scalar_one_or_none()

    async def create(self, record: EscalationRecord) -> EscalationRecord:
        if record.organization_id is None:
            raise MissingOrganization(details={"table": "automation_escalations"})
        existing = await self.find_by_job_key(record.organization_id, record.job_key)
        if existing is not None:
            raise DuplicateCommand(record.job_key)
        values = asdict(record)
        values.pop("created_at", None)
        values.pop("updated_at", None)
        if values.get("id") is None:
            values["id"] = uuid4()
        # triggered_at has a server_default — an explicit NULL would violate
        # NOT NULL; omit it and let the DB stamp the trigger time.
        if values.get("triggered_at") is None:
            values.pop("triggered_at")
        await insert_ignore(self._session, AutomationEscalation, values, ("job_key",), record.job_key)
        row = await self._get(record.organization_id, values["id"])
        assert row is not None
        return self._to_record(row)

    async def resolve(self, organization_id: UUID, escalation_id: UUID, *, resolved_at: datetime) -> EscalationRecord:
        return await self._terminal(
            organization_id, escalation_id, target="RESOLVED",
            resolved_at=require_utc_aware(resolved_at, what="resolved_at"),
        )

    async def dismiss(self, organization_id: UUID, escalation_id: UUID, *, resolved_at: datetime) -> EscalationRecord:
        return await self._terminal(
            organization_id, escalation_id, target="DISMISSED",
            resolved_at=require_utc_aware(resolved_at, what="resolved_at"),
        )

    async def _terminal(
        self, organization_id: UUID, escalation_id: UUID, *, target: str, resolved_at: datetime
    ) -> EscalationRecord:
        row = await cas_or_raise(
            self._session,
            AutomationEscalation,
            row_id=escalation_id,
            where_extra=[
                AutomationEscalation.organization_id == organization_id,
                AutomationEscalation.status == "TRIGGERED",
            ],
            read_where=[AutomationEscalation.organization_id == organization_id],
            values={"status": target, "resolved_at": resolved_at, "updated_at": utcnow()},
            aggregate="automation_escalation",
            target=target,
        )
        return self._to_record(row)

    async def get(self, organization_id: UUID, escalation_id: UUID) -> EscalationRecord | None:
        row = await self._get(organization_id, escalation_id)
        return self._to_record(row) if row is not None else None

    async def find_by_job_key(self, organization_id: UUID, job_key: str) -> EscalationRecord | None:
        result = await self._session.execute(
            select(AutomationEscalation).where(
                AutomationEscalation.organization_id == organization_id,
                AutomationEscalation.job_key == job_key,
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def list(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        deal_id: UUID | None = None,
        level: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[EscalationRecord]:
        limit, offset = clamp_page(limit, offset)
        conds = [AutomationEscalation.organization_id == organization_id]
        if status is not None:
            conds.append(AutomationEscalation.status == status)
        if deal_id is not None:
            conds.append(AutomationEscalation.deal_id == deal_id)
        if level is not None:
            conds.append(AutomationEscalation.level == level)
        where = and_(*conds)
        total = (
            await self._session.execute(
                select(func.count()).select_from(AutomationEscalation).where(where)
            )
        ).scalar_one()
        result = await self._session.execute(
            select(AutomationEscalation)
            .where(where)
            .order_by(AutomationEscalation.created_at.desc(), AutomationEscalation.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = [self._to_record(r) for r in result.scalars().all()]
        return Page(items=items, total=int(total), limit=limit, offset=offset)

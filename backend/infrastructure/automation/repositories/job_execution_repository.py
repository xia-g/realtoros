"""SQLAlchemy adapter — ``AutomationJobExecutionRepository`` (freeze §4.4, plan §7).

Durable claiming protocol (plan §7.2, S6 part 1):

- ``claim_due_work`` — the batch claiming primitive: eligible scan (claimable
  status PENDING/RETRYABLE_FAILED, due by next_attempt_at, claim absent or
  lease expired) with ``SELECT … FOR UPDATE SKIP LOCKED`` + deterministic
  ordering (next_attempt_at ASC, id ASC) + atomic claim UPDATE (status →
  CLAIMED, claimed_by, claim_token uuid4, claimed_at, claim_expires_at) +
  COMMIT, all in one transaction. COMMIT is deliberate (deviation from the
  flush-only convention, documented in the method): the claim transaction must
  END before the handler runs — no long-running tx during the handler; the
  lease, not the tx, protects the work while it executes.
- ``claim`` — atomic single-row claim (CAS on claimable status AND
  unclaimed-or-expired lease); returns None when another worker holds it.
- ``finalize`` — CLAIMED/RUNNING → SUCCEEDED | RETRYABLE_FAILED |
  PERMANENTLY_FAILED in the SAME transaction as the action (I22/ID2/ID3, no
  lost-ack window).
- Eligibility/lease anchor: the DATABASE clock when no ``now`` is injected
  (less clock skew, T5); tests pass a fixed clock.

Lifecycle (migration 055): PENDING → CLAIMED → RUNNING → SUCCEEDED /
RETRYABLE_FAILED (backoff scheduled) / PERMANENTLY_FAILED (poison) /
ABANDONED (expired claim, recovery) / DEAD_LETTERED (DLQ).

Global-lookup safety (proven): ``get_by_key_attempt`` / ``find_success`` /
``history`` query by (job_key, attempt) / job_key only. ``UNIQUE(job_key,
attempt)`` (ID2) guarantees at most ONE row per key across ALL orgs — a key
lookup cannot return a different tenant's row (no org dimension to leak).
Tenant-bound ``get``/``list`` still require org; system rows (org NULL) are
reachable only via ``get_system``/``list_system`` — the two scopes never mix.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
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
from backend.services.automation.domain.enums import (
    EXECUTION_ACTIVE_CLAIM_STATES,
    EXECUTION_CLAIMABLE_STATES,
    ExecutionAttemptStatus,
)
from backend.services.automation.domain.primitives import require_utc_aware
from backend.services.automation.errors import DuplicateCommand
from backend.services.automation.repositories import (
    MAX_PAGE_SIZE,
    ClaimDescriptor,
    JobExecutionRecord,
    Page,
    clamp_page,
)

#: Claimable status values (state machine single source, enums.py).
_CLAIMABLE = tuple(s.value for s in EXECUTION_CLAIMABLE_STATES)
#: Active-claim status values (expired-claim lookup / recovery target).
_ACTIVE_CLAIM = tuple(s.value for s in EXECUTION_ACTIVE_CLAIM_STATES)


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
            work_id=row.work_id,
            status=row.status,
            started_at=ensure_utc(row.started_at) if row.started_at else None,
            completed_at=ensure_utc(row.completed_at) if row.completed_at else None,
            next_attempt_at=ensure_utc(row.next_attempt_at) if row.next_attempt_at else None,
            claimed_by=row.claimed_by,
            claimed_at=ensure_utc(row.claimed_at) if row.claimed_at else None,
            claim_expires_at=ensure_utc(row.claim_expires_at) if row.claim_expires_at else None,
            claim_token=row.claim_token,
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
            .where(
                AutomationJobExecution.job_key == job_key,
                AutomationJobExecution.status == ExecutionAttemptStatus.SUCCEEDED.value,
            )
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

    async def _db_now(self) -> datetime:
        """Database clock (T5): ``SELECT now()`` — eligibility/lease anchor.

        SQLite returns the CURRENT_TIMESTAMP string form (UTC); PostgreSQL
        returns a tz-aware datetime. Both normalize to aware UTC (I18).
        """
        result = await self._session.execute(select(func.now()))
        raw = result.scalar_one()
        if isinstance(raw, datetime):
            return ensure_utc(raw)
        return datetime.fromisoformat(str(raw).replace(" ", "T")).replace(tzinfo=timezone.utc)

    async def list_eligible_retries(
        self, *, now: datetime, limit: int = 50
    ) -> list[JobExecutionRecord]:
        """Read-only eligible scan (plan §7.2 step 1) — no row locks.

        The claiming primitive is ``claim_due_work``; this is the lock-free
        inspection view over the same predicate.
        """
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(AutomationJobExecution)
            .where(
                AutomationJobExecution.status.in_(_CLAIMABLE),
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

    async def claim_due_work(
        self,
        batch_size: int,
        worker_id: str,
        *,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> list[ClaimDescriptor]:
        """Durable batch claim (S6 part 1, plan §7.2) — one transaction:

        1. Eligible scan: claimable status (PENDING/RETRYABLE_FAILED), due
           (next_attempt_at <= now), claim absent or lease expired —
           ``SELECT … FOR UPDATE SKIP LOCKED``, deterministic ordering
           (next_attempt_at ASC, id ASC), bounded batch.
        2. Atomic claim per row (CAS re-check): status → CLAIMED, claimed_by,
           claim_token (uuid4, UNIQUE), claimed_at, claim_expires_at.
        3. Flush + COMMIT, then return immutable ClaimDescriptors.

        Multi-worker safety: SKIP LOCKED skips rows locked by other workers
        (PostgreSQL); the CAS guard re-checks the predicate on every dialect
        (SQLite has no FOR UPDATE — CAS is the portable protection). A row that
        lost the CAS race is skipped, not an error.

        The COMMIT is deliberate: no long-running transaction during the
        handler — the lease, not the tx, protects the work while it executes.
        This is the one repository method that owns its commit (deviation from
        the flush-only convention, required by the claiming protocol).

        ``now`` is the eligibility/lease anchor (``None`` → database clock,
        less clock skew, T5). ``batch_size`` is clamped to ``MAX_PAGE_SIZE``.
        """
        if now is None:
            now = await self._db_now()
        now = require_utc_aware(now, what="now")
        batch = max(1, min(batch_size, MAX_PAGE_SIZE))
        lease_until = now + timedelta(seconds=lease_seconds)
        result = await self._session.execute(
            select(AutomationJobExecution)
            .where(
                AutomationJobExecution.status.in_(_CLAIMABLE),
                AutomationJobExecution.next_attempt_at <= now,
                or_(
                    AutomationJobExecution.claimed_by.is_(None),
                    AutomationJobExecution.claim_expires_at < now,
                ),
            )
            .order_by(AutomationJobExecution.next_attempt_at.asc(), AutomationJobExecution.id.asc())
            .limit(batch)
            .with_for_update(skip_locked=True)
        )
        rows = result.scalars().all()
        claimed: list[ClaimDescriptor] = []
        for row in rows:
            descriptor = await self._claim_row(
                row, worker_id=worker_id, claimed_at=now, lease_until=lease_until
            )
            if descriptor is not None:
                claimed.append(descriptor)
        await self._session.flush()
        await self._session.commit()
        return claimed

    async def _claim_row(
        self,
        row: AutomationJobExecution,
        *,
        worker_id: str,
        claimed_at: datetime,
        lease_until: datetime,
    ) -> ClaimDescriptor | None:
        """Atomic claim of one eligible row (CAS re-check); None = lost race."""
        token = str(uuid4())
        rc = await cas_update(
            self._session,
            AutomationJobExecution,
            row_id=row.id,
            where_extra=[
                AutomationJobExecution.status.in_(_CLAIMABLE),
                or_(
                    AutomationJobExecution.claimed_by.is_(None),
                    AutomationJobExecution.claim_expires_at < claimed_at,
                ),
            ],
            values={
                "status": ExecutionAttemptStatus.CLAIMED.value,
                "claimed_by": worker_id,
                "claim_token": token,
                "claimed_at": claimed_at,
                "claim_expires_at": lease_until,
                "updated_at": utcnow(),
            },
        )
        if rc == 0:
            # Another worker took it between the SELECT and the UPDATE → skip.
            return None
        return ClaimDescriptor(
            execution_id=row.id,
            execution_key=f"{row.job_key}#{row.attempt}",
            work_type=row.job_type,
            work_id=row.work_id,
            attempt=row.attempt,
            scheduled_for=ensure_utc(row.next_attempt_at) if row.next_attempt_at else None,
            organization_id=row.organization_id,
            claim_token=token,
            claimed_by=worker_id,
            claim_expires_at=lease_until,
            claimed_at=claimed_at,
        )

    async def claim(
        self, execution_id: UUID, *, worker_id: str, lease_seconds: int, now: datetime
    ) -> JobExecutionRecord | None:
        """Atomic single-row claim (plan §7.2 step 2): CAS on claimable status
        AND unclaimed-or-expired lease; mints a claim_token. None = another
        worker holds the lease (skip, not an error)."""
        now = require_utc_aware(now, what="now")
        lease_until = now + timedelta(seconds=lease_seconds)
        token = str(uuid4())
        rc = await cas_update(
            self._session,
            AutomationJobExecution,
            row_id=execution_id,
            where_extra=[
                AutomationJobExecution.status.in_(_CLAIMABLE),
                or_(
                    AutomationJobExecution.claimed_by.is_(None),
                    AutomationJobExecution.claim_expires_at < now,
                ),
            ],
            values={
                "status": ExecutionAttemptStatus.CLAIMED.value,
                "claimed_by": worker_id,
                "claim_token": token,
                "claimed_at": now,
                "claim_expires_at": lease_until,
                "updated_at": utcnow(),
            },
        )
        if rc == 0:
            return None
        row = await read_back(self._session, AutomationJobExecution, execution_id)
        return self._to_record(row) if row is not None else None

    async def mark_running(
        self,
        execution_id: UUID,
        *,
        claim_token: str,
        worker_id: str,
        started_at: datetime,
    ) -> JobExecutionRecord | None:
        """CLAIMED → RUNNING (CAS on status + claim_token, S6 part 2).

        The claim token is the lease proof: ``WHERE status='CLAIMED' AND
        claim_token = :token AND claimed_by = :worker``. None = the CAS lost
        (foreign/stale token, or the row already moved past CLAIMED) — the
        AutomationExecutionService reads the row back to distinguish an
        idempotent re-ack (same token, terminal) from a conflict.
        """
        started_at = require_utc_aware(started_at, what="started_at")
        rc = await cas_update(
            self._session,
            AutomationJobExecution,
            row_id=execution_id,
            where_extra=[
                AutomationJobExecution.status == ExecutionAttemptStatus.CLAIMED.value,
                AutomationJobExecution.claim_token == claim_token,
                AutomationJobExecution.claimed_by == worker_id,
            ],
            values={
                "status": ExecutionAttemptStatus.RUNNING.value,
                "started_at": started_at,
                "updated_at": utcnow(),
            },
        )
        if rc == 0:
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
            where_extra=[AutomationJobExecution.status.in_(_ACTIVE_CLAIM)],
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
                AutomationJobExecution.status.in_(_ACTIVE_CLAIM),
                AutomationJobExecution.claimed_by.is_not(None),
                AutomationJobExecution.claim_expires_at < now,
            )
            .order_by(AutomationJobExecution.claim_expires_at.asc(), AutomationJobExecution.id.asc())
            .limit(max(1, min(limit, MAX_PAGE_SIZE)))
        )
        return [self._to_record(r) for r in result.scalars().all()]

    async def list_expired_claims_locked(
        self, *, now: datetime, limit: int = 50
    ) -> list[JobExecutionRecord]:
        """Recovery scan (S6 part 3): expired CLAIMED/RUNNING leases with
        ``SELECT … FOR UPDATE SKIP LOCKED`` (PostgreSQL). SQLite has no FOR
        UPDATE — the per-row CAS in ``recover_claim`` is the portable guard
        (SKIP LOCKED only reduces contention; correctness never depends on it).
        Deterministic order (claim_expires_at ASC, id ASC), bounded batch.
        """
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(AutomationJobExecution)
            .where(
                AutomationJobExecution.status.in_(_ACTIVE_CLAIM),
                AutomationJobExecution.claimed_by.is_not(None),
                AutomationJobExecution.claim_expires_at < now,
            )
            .order_by(AutomationJobExecution.claim_expires_at.asc(), AutomationJobExecution.id.asc())
            .limit(max(1, min(limit, MAX_PAGE_SIZE)))
            .with_for_update(skip_locked=True)
        )
        return [self._to_record(r) for r in result.scalars().all()]

    async def recover_claim(
        self,
        execution_id: UUID,
        *,
        status: str,
        now: datetime,
        next_attempt_at: datetime | None = None,
        error_message: str | None = None,
        error_type: str | None = None,
    ) -> JobExecutionRecord | None:
        """Recover ONE expired claim (S6 part 3): single CAS on
        ``status IN (CLAIMED, RUNNING) AND claim_expires_at <= now`` that
        atomically clears the stale claim token (claimed_by/claim_token/
        claimed_at/claim_expires_at → NULL) and writes the recovery outcome.

        The lease guard in the WHERE re-checks the scan predicate at UPDATE
        time: an executor ack (row now SUCCEEDED/…), another recovery worker,
        or a lease refresh that landed between the scan and this UPDATE fails
        the CAS → None → the caller skips (idempotent, never an error).
        """
        now = require_utc_aware(now, what="now")
        rc = await cas_update(
            self._session,
            AutomationJobExecution,
            row_id=execution_id,
            where_extra=[
                AutomationJobExecution.status.in_(_ACTIVE_CLAIM),
                AutomationJobExecution.claim_expires_at <= now,
            ],
            values={
                "status": status,
                "claimed_by": None,
                "claim_token": None,
                "claimed_at": None,
                "claim_expires_at": None,
                "completed_at": now,
                "next_attempt_at": require_utc_aware(next_attempt_at) if next_attempt_at else None,
                "error_message": error_message,
                "error_type": error_type,
                "updated_at": utcnow(),
            },
        )
        if rc == 0:
            return None
        row = await read_back(self._session, AutomationJobExecution, execution_id)
        return self._to_record(row) if row is not None else None

    async def db_now(self) -> datetime:
        """Database clock (T5): ``SELECT now()`` — lease/eligibility anchor."""
        return await self._db_now()

    async def count_claimable_due(self, *, now: datetime) -> int:
        """Observability: claimable due executions (plan §17.2 gauge)."""
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(func.count())
            .select_from(AutomationJobExecution)
            .where(
                AutomationJobExecution.status.in_(_CLAIMABLE),
                AutomationJobExecution.next_attempt_at <= now,
                or_(
                    AutomationJobExecution.claimed_by.is_(None),
                    AutomationJobExecution.claim_expires_at < now,
                ),
            )
        )
        return int(result.scalar_one())

    async def count_expired_claims(self, *, now: datetime) -> int:
        """Observability: expired CLAIMED/RUNNING leases (plan §17.2 gauge)."""
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(func.count())
            .select_from(AutomationJobExecution)
            .where(
                AutomationJobExecution.status.in_(_ACTIVE_CLAIM),
                AutomationJobExecution.claimed_by.is_not(None),
                AutomationJobExecution.claim_expires_at < now,
            )
        )
        return int(result.scalar_one())

    async def oldest_claimable_due_at(self, *, now: datetime) -> datetime | None:
        """Observability: min(next_attempt_at) over the claimable due set."""
        now = require_utc_aware(now, what="now")
        result = await self._session.execute(
            select(func.min(AutomationJobExecution.next_attempt_at))
            .where(
                AutomationJobExecution.status.in_(_CLAIMABLE),
                AutomationJobExecution.next_attempt_at <= now,
                or_(
                    AutomationJobExecution.claimed_by.is_(None),
                    AutomationJobExecution.claim_expires_at < now,
                ),
            )
        )
        raw = result.scalar_one()
        return ensure_utc(raw) if raw is not None else None

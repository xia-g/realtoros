"""SQLAlchemy adapter — ``NotificationDeliveryRepository`` (B5 ND2).

Implements the claiming / ack / recovery primitives of the Notification
delivery runtime (nd1-delivery-audit.md §3/§8, decision B — child table
``notification_delivery_attempts``). Mirrors the S6 durable claiming
protocol (055 / job_execution_repository.py):

- ``claim_due_notifications`` — the batch claiming primitive (Transaction
  A): eligible scan (claimable parent status, due by next_attempt_at,
  claim absent or lease expired, provenance-routed) with ``SELECT … FOR
  UPDATE SKIP LOCKED`` + deterministic ordering (next_attempt_at ASC,
  id ASC) + atomic attempt INSERT (UNIQUE(notification_id, attempt_number)
  backstop) + COMMIT. COMMIT is deliberate (deviation from the flush-only
  convention, documented in the method): the claim transaction must END
  before the provider call — no long-running tx during the provider; the
  lease, not the tx, protects the work.
- ``recover_claim`` — atomic single-row recovery CAS (status IN
  (CLAIMED, SENDING) AND lease expired → RETRYABLE_FAILED /
  PERMANENTLY_FAILED + claim fields cleared); None when another worker /
  an ack won the race.
- ``acknowledge_attempt`` — atomic attempt CAS keyed by (notification_id,
  attempt_number, organization_id, claim_token, active-claim status).
- ``update_parent_delivery`` — parent CAS (claimable statuses only):
  the parent reflects the attempt outcome; a lost CAS (e.g. request
  cancelled while the provider call was in flight) leaves the parent
  untouched — the attempt history still records the outcome.

Eligibility/lease anchor: the DATABASE clock when no ``now`` is injected
(less clock skew, T5); tests pass a fixed clock.

Multi-worker safety: SKIP LOCKED skips rows locked by other workers
(PostgreSQL); the CAS guards re-check the predicate on every dialect
(SQLite has no FOR UPDATE — CAS + the UNIQUE backstop are the portable
protection). A row that lost the race is skipped, not an error.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.automation.repositories._base import cas_update, ensure_utc
from backend.models.notification import Notification
from backend.models.notification_delivery_attempt import NotificationDeliveryAttempt
from backend.services.automation.notification_delivery_service import (
    ACTIVE_CLAIM_STATUSES,
    ATTEMPT_STATUS_CLAIMED,
    ATTEMPT_STATUS_DELIVERED,
    ATTEMPT_STATUS_PERMANENTLY_FAILED,
    ATTEMPT_STATUS_RETRYABLE_FAILED,
    ATTEMPT_STATUS_SENT,
    PARENT_CLAIMABLE_STATUSES,
    PARENT_STATUS_CANCELLED,
    DeliveryClaim,
    NotificationDeliveryAttemptRecord,
)
from backend.services.automation.observability import (
    NOTIFICATION_DELIVERY_CLAIM_CONFLICT_TOTAL,
    AutomationMetrics,
)

#: Batch ceiling (same as the automation repositories' MAX_PAGE_SIZE).
MAX_PAGE_SIZE: int = 200


def _insert_cls(session: AsyncSession):
    dialect = session.get_bind().dialect.name
    if dialect == "sqlite":
        return sqlite_insert
    return pg_insert


def _due_delivery_filters(now: datetime) -> list:
    """Claim-scan predicate — SINGLE source for claiming AND the due-count
    health read (ND5), so the gauge can never drift from what a dispatch
    cycle would actually claim: claimable parent status, due by
    ``next_attempt_at``, provenance-routed (automation-originated rows only),
    and no active claim with an unexpired lease (in-flight work is not due).
    """
    return [
        Notification.status.in_(PARENT_CLAIMABLE_STATUSES),
        or_(
            Notification.next_attempt_at.is_(None),
            Notification.next_attempt_at <= now,
        ),
        # Provenance routing (ND1 §11): automation-originated rows only.
        # Legacy rows (dedup_key NULL AND source_aggregate_type NULL) are
        # invisible to the worker — E11 handles them.
        or_(
            Notification.dedup_key.is_not(None),
            Notification.source_aggregate_type.is_not(None),
        ),
        # Claim absent or lease expired: no active attempt with an unexpired
        # lease (recovery re-queues the stale history row).
        ~select(NotificationDeliveryAttempt.id)
        .where(
            NotificationDeliveryAttempt.notification_id == Notification.id,
            NotificationDeliveryAttempt.status.in_(ACTIVE_CLAIM_STATUSES),
            NotificationDeliveryAttempt.claim_expires_at > now,
        )
        .exists(),
    ]


class SQLAlchemyNotificationDeliveryRepository:
    """SQLAlchemy adapter for the delivery attempt ledger (ND2)."""

    def __init__(
        self, session: AsyncSession, metrics: AutomationMetrics | None = None
    ) -> None:
        self._session = session
        self._metrics = metrics

    # ------------------------------------------------------------------ #
    # mapping                                                             #
    # ------------------------------------------------------------------ #

    def _to_record(self, row: NotificationDeliveryAttempt) -> NotificationDeliveryAttemptRecord:
        return NotificationDeliveryAttemptRecord(
            id=row.id,
            notification_id=row.notification_id,
            organization_id=row.organization_id,
            attempt_number=row.attempt_number,
            status=row.status,
            claim_token=row.claim_token,
            claimed_by=row.claimed_by,
            claimed_at=ensure_utc(row.claimed_at) if row.claimed_at else None,
            claim_expires_at=ensure_utc(row.claim_expires_at) if row.claim_expires_at else None,
            provider_type=row.provider_type,
            provider_message_id=row.provider_message_id,
            failure_classification=row.failure_classification,
            last_error=row.last_error,
            attempted_at=ensure_utc(row.attempted_at) if row.attempted_at else None,
            completed_at=ensure_utc(row.completed_at) if row.completed_at else None,
            causation_id=row.causation_id,
            correlation_id=row.correlation_id,
            created_at=ensure_utc(row.created_at) if row.created_at else None,
        )

    async def db_now(self) -> datetime:
        """Database clock (T5): ``SELECT now()`` — eligibility anchor."""
        result = await self._session.execute(select(func.now()))
        raw = result.scalar_one()
        if isinstance(raw, datetime):
            return ensure_utc(raw)
        return datetime.fromisoformat(str(raw).replace(" ", "T")).replace(tzinfo=timezone.utc)

    # ------------------------------------------------------------------ #
    # transaction helpers (the SERVICE owns the ack/recovery boundaries) #
    # ------------------------------------------------------------------ #

    async def flush(self) -> None:
        await self._session.flush()

    async def commit(self) -> None:
        await self._session.commit()

    # ------------------------------------------------------------------ #
    # claiming (Transaction A — owns its commit, S6 claim_due_work)       #
    # ------------------------------------------------------------------ #

    async def claim_due_notifications(
        self,
        batch_size: int,
        worker_id: str,
        *,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> list[DeliveryClaim]:
        """Durable batch claim (ND2, mirror S6 claim_due_work) — one tx:

        1. Eligible scan on the PARENT: claimable status (pending /
           retryable_failed), due (next_attempt_at IS NULL or <= now),
           provenance-routed (automation-originated rows only — legacy
           rows keep being handled by the E11 read-back agent, ND1 §11),
           and claim absent or lease expired (no active CLAIMED/SENDING
           attempt with an unexpired lease) — ``SELECT … FOR UPDATE SKIP
           LOCKED``, deterministic ordering (next_attempt_at ASC, id
           ASC), bounded batch.
        2. Atomic attempt INSERT per eligible row: attempt_number =
           max(attempt_number)+1, status CLAIMED, claim_token (uuid4,
           partial UNIQUE), claimed_by, claimed_at, claim_expires_at.
           ``INSERT … ON CONFLICT DO NOTHING`` (UNIQUE(notification_id,
           attempt_number) backstop) absorbs the benign duplicate race —
           a row that lost the race is skipped, never an error.
        3. Flush + COMMIT, then return immutable DeliveryClaims.

        The COMMIT is deliberate: no long-running transaction during the
        provider call — the lease, not the tx, protects the work while it
        executes. This is the one repository method that owns its commit
        (deviation from the flush-only convention, required by the
        claiming protocol — same as S6).

        ``now`` is the eligibility/lease anchor (``None`` → database
        clock). ``batch_size`` is clamped to ``MAX_PAGE_SIZE``.
        """
        if now is None:
            now = await self.db_now()
        assert now is not None  # db clock or injected anchor
        now = ensure_utc(now)
        batch = max(1, min(batch_size, MAX_PAGE_SIZE))
        lease_until = now + timedelta(seconds=lease_seconds)

        result = await self._session.execute(
            select(Notification)
            .where(*_due_delivery_filters(now))
            .order_by(Notification.next_attempt_at.asc(), Notification.id.asc())
            .limit(batch)
            .with_for_update(skip_locked=True)
        )
        rows = result.scalars().all()

        claims: list[DeliveryClaim] = []
        for row in rows:
            token = str(uuid4())
            attempt_number = await self._next_attempt_number(row.id)
            inserted = await self._insert_claim_row(
                row, attempt_number=attempt_number, token=token, worker_id=worker_id,
                claimed_at=now, lease_until=lease_until,
            )
            if not inserted:
                # Lost the UNIQUE race (another worker claimed concurrently
                # on a dialect without FOR UPDATE) → skip, not an error.
                # ND5: counted — a claim conflict is a real multi-worker
                # signal (org-less, ND1 §9.3).
                if self._metrics is not None:
                    self._metrics.increment(NOTIFICATION_DELIVERY_CLAIM_CONFLICT_TOTAL)
                continue
            claims.append(
                DeliveryClaim(
                    notification_id=row.id,
                    attempt_number=attempt_number,
                    organization_id=row.organization_id,
                    claim_token=token,
                    claimed_by=worker_id,
                    claimed_at=now,
                    claim_expires_at=lease_until,
                    causation_id=row.causation_id,
                    correlation_id=row.correlation_id,
                    notification_type=row.notification_type,
                    template_key=row.template_key,
                    # ND3 content snapshot — the executor resolves the
                    # recipient + builds the message from the claim WITHOUT
                    # re-reading the row (recipient resolution and the
                    # provider call happen after the claim tx committed).
                    user_id=row.user_id,
                    title=row.title,
                    body=row.body,
                    payload=row.payload,
                )
            )
        await self._session.flush()
        await self._session.commit()
        return claims

    async def _next_attempt_number(self, notification_id: UUID) -> int:
        """1-based next attempt number: max(attempt_number)+1 (never 0)."""
        result = await self._session.execute(
            select(func.coalesce(func.max(NotificationDeliveryAttempt.attempt_number), 0)).where(
                NotificationDeliveryAttempt.notification_id == notification_id
            )
        )
        raw = result.scalar_one()
        assert raw is not None  # coalesce never yields NULL
        return int(raw) + 1

    async def _insert_claim_row(
        self,
        row: Notification,
        *,
        attempt_number: int,
        token: str,
        worker_id: str,
        claimed_at: datetime,
        lease_until: datetime,
    ) -> bool:
        """Atomic attempt INSERT (UNIQUE backstop); False = lost race."""
        stmt = (
            _insert_cls(self._session)(NotificationDeliveryAttempt)
            .values(
                id=uuid4(),
                notification_id=row.id,
                organization_id=row.organization_id,
                attempt_number=attempt_number,
                status=ATTEMPT_STATUS_CLAIMED,
                claim_token=token,
                claimed_by=worker_id,
                claimed_at=claimed_at,
                claim_expires_at=lease_until,
                causation_id=row.causation_id,
                correlation_id=row.correlation_id,
                created_at=claimed_at,
            )
            .on_conflict_do_nothing(index_elements=["notification_id", "attempt_number"])
        )
        result = await self._session.execute(stmt)
        return int(result.rowcount or 0) == 1

    # ------------------------------------------------------------------ #
    # acknowledges (CAS — flush only; the SERVICE commits)                #
    # ------------------------------------------------------------------ #

    async def acknowledge_attempt(
        self,
        notification_id: UUID,
        attempt_number: int,
        *,
        organization_id: UUID | None,
        claim_token: str,
        status: str,
        attempted_at: datetime | None = None,
        completed_at: datetime | None = None,
        provider_type: str | None = None,
        provider_message_id: str | None = None,
        failure_classification: str | None = None,
        last_error: str | None = None,
    ) -> NotificationDeliveryAttemptRecord | None:
        """Atomic attempt CAS: CLAIMED/SENDING → terminal/retryable outcome.

        The claim token is the lease proof: ``WHERE notification_id AND
        attempt_number AND organization_id AND claim_token AND status IN
        (CLAIMED, SENDING)``. None = the CAS lost (foreign/stale token,
        already-finalized attempt, or the attempt moved past the active
        claim states) — the caller skips, never an error.
        """
        values: dict = {"status": status}
        if attempted_at is not None:
            values["attempted_at"] = attempted_at
        if completed_at is not None:
            values["completed_at"] = completed_at
        if provider_type is not None:
            values["provider_type"] = provider_type
        if provider_message_id is not None:
            values["provider_message_id"] = provider_message_id
        if failure_classification is not None:
            values["failure_classification"] = failure_classification
        if last_error is not None:
            values["last_error"] = last_error
        result = await self._session.execute(
            update(NotificationDeliveryAttempt)
            .where(
                NotificationDeliveryAttempt.notification_id == notification_id,
                NotificationDeliveryAttempt.attempt_number == attempt_number,
                NotificationDeliveryAttempt.organization_id == organization_id,
                NotificationDeliveryAttempt.claim_token == claim_token,
                NotificationDeliveryAttempt.status.in_(ACTIVE_CLAIM_STATUSES),
            )
            .values(**values)
        )
        if int(result.rowcount or 0) == 0:
            return None
        return await self.get_attempt(notification_id, attempt_number)

    async def update_parent_delivery(
        self,
        notification_id: UUID,
        *,
        organization_id: UUID | None,
        values: dict,
    ) -> int:
        """Parent CAS: claimable statuses → the attempt outcome mirror.

        Returns the affected-row count (0 = the parent moved past the
        claimable statuses — e.g. cancelled while the provider call was in
        flight — or the row is not found under the org scope). The attempt
        history still records the outcome.
        """
        result = await self._session.execute(
            update(Notification)
            .where(
                Notification.id == notification_id,
                Notification.organization_id == organization_id,
                Notification.status.in_(PARENT_CLAIMABLE_STATUSES),
            )
            .values(**values)
        )
        return int(result.rowcount or 0)

    async def cancel_notification(
        self,
        notification_id: UUID,
        *,
        organization_id: UUID | None,
        now: datetime,
    ) -> bool:
        """Parent cancel CAS (ND1 §12.1): ``status IN (pending,
        retryable_failed) → cancelled`` (terminal — a cancelled request is
        NEVER deliverable without a new request).

        ``now`` clears the due-delivery anchor (``next_attempt_at``) so the
        cancelled row is invisible to the due-delivery scan. Returns True
        when the CAS won; False when the parent is missing under the org
        scope OR moved past the claimable statuses (a concurrent ack/claim/
        another cancel won — the ack history still records the outcome).
        """
        result = await self._session.execute(
            update(Notification)
            .where(
                Notification.id == notification_id,
                Notification.organization_id == organization_id,
                Notification.status.in_(PARENT_CLAIMABLE_STATUSES),
            )
            .values(
                status=PARENT_STATUS_CANCELLED,
                next_attempt_at=None,
            )
        )
        return int(result.rowcount or 0) == 1

    # ------------------------------------------------------------------ #
    # recovery (CAS — flush only; the SERVICE commits per row)            #
    # ------------------------------------------------------------------ #

    async def list_expired_claims_locked(
        self,
        *,
        now: datetime,
        limit: int = 50,
    ) -> list[NotificationDeliveryAttemptRecord]:
        """Recovery scan (ND2, mirror S6): expired CLAIMED/SENDING leases
        with ``SELECT … FOR UPDATE SKIP LOCKED`` (PostgreSQL). SQLite has
        no FOR UPDATE — the per-row CAS in ``recover_claim`` is the
        portable guard. Deterministic order (claim_expires_at ASC, id
        ASC), bounded batch.
        """
        now = ensure_utc(now)
        result = await self._session.execute(
            select(NotificationDeliveryAttempt)
            .where(
                NotificationDeliveryAttempt.status.in_(ACTIVE_CLAIM_STATUSES),
                NotificationDeliveryAttempt.claimed_by.is_not(None),
                NotificationDeliveryAttempt.claim_expires_at < now,
            )
            .order_by(
                NotificationDeliveryAttempt.claim_expires_at.asc(),
                NotificationDeliveryAttempt.id.asc(),
            )
            .limit(max(1, min(limit, MAX_PAGE_SIZE)))
            .with_for_update(skip_locked=True)
        )
        return [self._to_record(r) for r in result.scalars().all()]

    async def recover_claim(
        self,
        attempt_id: UUID,
        *,
        now: datetime,
        last_error: str | None = None,
        status: str = ATTEMPT_STATUS_RETRYABLE_FAILED,
    ) -> NotificationDeliveryAttemptRecord | None:
        """Recover ONE expired claim: single CAS on ``status IN (CLAIMED,
        SENDING) AND claim_expires_at <= now`` that atomically clears the
        stale claim (claim_token/claimed_by/claimed_at/claim_expires_at →
        NULL) and writes the recovery outcome.

        The lease guard in the WHERE re-checks the scan predicate at
        UPDATE time: a success ack, another recovery worker, or a lease
        refresh that landed between the scan and this UPDATE fails the
        CAS → None → the caller skips (idempotent, never an error).
        """
        now = ensure_utc(now)
        rc = await cas_update(
            self._session,
            NotificationDeliveryAttempt,
            row_id=attempt_id,
            where_extra=[
                NotificationDeliveryAttempt.status.in_(ACTIVE_CLAIM_STATUSES),
                NotificationDeliveryAttempt.claim_expires_at <= now,
            ],
            values={
                "status": status,
                "claim_token": None,
                "claimed_by": None,
                "claimed_at": None,
                "claim_expires_at": None,
                "completed_at": now,
                "last_error": last_error,
            },
        )
        if rc == 0:
            return None
        return await self.get_attempt_by_id(attempt_id)

    # ------------------------------------------------------------------ #
    # reads                                                               #
    # ------------------------------------------------------------------ #

    async def get_attempt(
        self, notification_id: UUID, attempt_number: int
    ) -> NotificationDeliveryAttemptRecord | None:
        result = await self._session.execute(
            select(NotificationDeliveryAttempt).where(
                NotificationDeliveryAttempt.notification_id == notification_id,
                NotificationDeliveryAttempt.attempt_number == attempt_number,
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def get_attempt_by_id(
        self, attempt_id: UUID
    ) -> NotificationDeliveryAttemptRecord | None:
        result = await self._session.execute(
            select(NotificationDeliveryAttempt).where(
                NotificationDeliveryAttempt.id == attempt_id
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row is not None else None

    async def list_attempts(
        self, notification_id: UUID, *, limit: int = 50
    ) -> list[NotificationDeliveryAttemptRecord]:
        """Full attempt history of one request (R5-style audit trail)."""
        result = await self._session.execute(
            select(NotificationDeliveryAttempt)
            .where(NotificationDeliveryAttempt.notification_id == notification_id)
            .order_by(NotificationDeliveryAttempt.attempt_number.asc())
            .limit(max(1, min(limit, MAX_PAGE_SIZE)))
        )
        return [self._to_record(r) for r in result.scalars().all()]

    # ------------------------------------------------------------------ #
    # health reads (ND5 — org-less aggregates ONLY, the health-builder    #
    # contract; never rows, never org-scoped, I28)                        #
    # ------------------------------------------------------------------ #

    async def count_due_deliveries(self, *, now: datetime) -> int:
        """Claimable due parents (ND5) — org-less COUNT over the SAME
        ``_due_delivery_filters`` predicate the claiming scan uses, so the
        ``notification_delivery_due_count`` gauge can never drift from what
        a dispatch cycle would actually claim.
        """
        now = ensure_utc(now)
        result = await self._session.execute(
            select(func.count())
            .select_from(Notification)
            .where(*_due_delivery_filters(now))
        )
        raw = result.scalar_one()
        assert raw is not None  # count() never yields NULL
        return int(raw)

    async def count_expired_claims(self, *, now: datetime) -> int:
        """Expired CLAIMED/SENDING leases (ND5) — org-less COUNT mirroring
        the ``list_expired_claims_locked`` scan predicate exactly (stale
        leases awaiting the recovery worker).
        """
        now = ensure_utc(now)
        result = await self._session.execute(
            select(func.count())
            .select_from(NotificationDeliveryAttempt)
            .where(
                NotificationDeliveryAttempt.status.in_(ACTIVE_CLAIM_STATUSES),
                NotificationDeliveryAttempt.claimed_by.is_not(None),
                NotificationDeliveryAttempt.claim_expires_at < now,
            )
        )
        raw = result.scalar_one()
        assert raw is not None  # count() never yields NULL
        return int(raw)

    async def oldest_due_anchor(self, *, now: datetime) -> datetime | None:
        """Oldest due row's anchor (``requested_at``, fallback ``created_at``)
        over the due-delivery predicate (ND5) — None when the due queue is
        empty. The health builder derives the backlog age from it.
        """
        now = ensure_utc(now)
        result = await self._session.execute(
            select(
                func.min(
                    func.coalesce(
                        Notification.requested_at, Notification.created_at
                    )
                )
            )
            .select_from(Notification)
            .where(*_due_delivery_filters(now))
        )
        raw = result.scalar_one()
        if raw is None:
            return None
        if isinstance(raw, datetime):
            return ensure_utc(raw)
        return datetime.fromisoformat(str(raw).replace(" ", "T")).replace(
            tzinfo=timezone.utc
        )

    async def last_delivery_success_at(self) -> datetime | None:
        """Most recent terminal success (SENT/DELIVERED attempt's
        ``completed_at``) — None when the ledger has none (ND5). Org-less
        MAX over the attempt table, never rows.
        """
        result = await self._session.execute(
            select(func.max(NotificationDeliveryAttempt.completed_at)).where(
                NotificationDeliveryAttempt.status.in_(
                    (ATTEMPT_STATUS_SENT, ATTEMPT_STATUS_DELIVERED)
                )
            )
        )
        raw = result.scalar_one()
        if raw is None:
            return None
        if isinstance(raw, datetime):
            return ensure_utc(raw)
        return datetime.fromisoformat(str(raw).replace(" ", "T")).replace(
            tzinfo=timezone.utc
        )

    async def last_delivery_failure_at(self) -> datetime | None:
        """Most recent terminal failure (PERMANENTLY_FAILED attempt's
        ``completed_at``) — None when the ledger has none (ND5). Org-less
        MAX over the attempt table, never rows.
        """
        result = await self._session.execute(
            select(func.max(NotificationDeliveryAttempt.completed_at)).where(
                NotificationDeliveryAttempt.status
                == ATTEMPT_STATUS_PERMANENTLY_FAILED
            )
        )
        raw = result.scalar_one()
        if raw is None:
            return None
        if isinstance(raw, datetime):
            return ensure_utc(raw)
        return datetime.fromisoformat(str(raw).replace(" ", "T")).replace(
            tzinfo=timezone.utc
        )

    async def last_delivery_failure_classification(self) -> str | None:
        """Bounded classification of the most recent terminal failure (GAP3b).

        The ``failure_classification`` of the newest PERMANENTLY_FAILED
        attempt (``completed_at`` DESC, 1 row) — None when the ledger has
        none. The classification is a FROZEN bounded enum value
        (``DeliveryFailureClassification`` — ND1 §8.3), never a free-text
        error: safe to expose in the health view (no recipient, no SMTP
        error body). Org-less MAX-style read, never rows.
        """
        result = await self._session.execute(
            select(NotificationDeliveryAttempt.failure_classification)
            .where(
                NotificationDeliveryAttempt.status
                == ATTEMPT_STATUS_PERMANENTLY_FAILED
            )
            .order_by(NotificationDeliveryAttempt.completed_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_notification(self, notification_id: UUID) -> Notification | None:
        """Parent read-back (tests / ops)."""
        result = await self._session.execute(
            select(Notification).where(Notification.id == notification_id)
        )
        return result.scalar_one_or_none()

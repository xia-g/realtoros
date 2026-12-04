"""PostgreSQL Transactional Outbox Publisher with SKIP LOCKED claiming and DLQ triage."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.database import async_session_factory
from backend.platform.outbox.models import OutboxEvent


class OutboxEventNotVisibleError(RuntimeError):
    """The failure state was not written: the event row is not visible to its tenant.

    ``outbox.outbox_events`` is protected by FORCE RLS, so an UPDATE without the
    event's tenant bound in the session matches zero rows and PostgreSQL reports
    no error. Treating that as success would tell the caller an event is FAILED or
    DEAD_LETTER while it stays in PROCESSING until its lease expires.
    """


class PostgresOutboxPublisher:
    """Outbox publisher daemon claiming events via FOR UPDATE SKIP LOCKED.
    
    Guarantees:
    1. Lock-free concurrent claiming across multiple worker processes (FOR UPDATE SKIP LOCKED).
    2. Partition-aware queries (filtering on occurred_at and event_id).
    3. Exponential backoff with full jitter on delivery failure.
    4. Poison pill quarantine into outbox.outbox_dead_letter after 5 failed attempts.
    """

    BASE_BACKOFF_SECONDS = 1.0
    MAX_BACKOFF_SECONDS = 300.0
    MAX_ATTEMPTS = 5

    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        worker_id: str = "worker-1",
    ):
        self._session_factory = session_factory or async_session_factory
        self._worker_id = worker_id

    def calculate_backoff(self, attempts: int) -> float:
        """Calculate truncated exponential backoff with full jitter per C08 §6.5."""
        nominal_delay = min(self.MAX_BACKOFF_SECONDS, self.BASE_BACKOFF_SECONDS * (2 ** attempts))
        jitter = random.uniform(0, 0.5 * nominal_delay)
        return nominal_delay + jitter

    def _require_written(self, rowcount: int, target_status: str, event_id: UUID, tenant_id: UUID) -> None:
        """A failed UPDATE reports itself; it must never be reported as a state change."""
        if rowcount != 1:
            raise OutboxEventNotVisibleError(
                f"event {event_id} was not moved to {target_status}: UPDATE for tenant "
                f"{tenant_id} affected {rowcount} rows"
            )

    async def claim_batch(self, batch_size: int = 50, lease_seconds: int = 60) -> List[Dict[str, Any]]:
        """Claim a batch of pending events using canonical outbox.claim_batch()."""
        async with self._session_factory() as session:
            result = await session.execute(
                text("SELECT * FROM outbox.claim_batch(:batch_size, :lease_seconds)"),
                {
                    "batch_size": batch_size,
                    "lease_seconds": lease_seconds,
                },
            )
            rows = result.mappings().all()
            await session.commit()
            return [dict(r) for r in rows]

    async def inactive_tenant_backlog(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Events waiting behind a tenant that is not ACTIVE (P0-C2, W-2).

        Observability only: an unapplied migration 094 must never stop the
        publisher, so a missing function yields an empty backlog.
        """
        async with self._session_factory() as session:
            try:
                result = await session.execute(
                    text("SELECT * FROM outbox.inactive_tenant_backlog(:limit)"),
                    {"limit": limit},
                )
                rows = result.mappings().all()
            except ProgrammingError:
                await session.rollback()
                return []
        return [dict(r) for r in rows]

    async def mark_published(
        self,
        event_id: UUID,
        occurred_at: datetime,
        tenant_id: Optional[UUID] = None,
    ) -> None:
        """Acknowledge delivery using canonical outbox.mark_published(), gated on the owner.

        Since 091 ``outbox.mark_published()`` takes the owner's tenant
        (``p_tenant_id``) and raises when the event is not visible in that tenant, so
        the ownership predicate lives in SQL. The publisher still refuses to call it
        without a tenant: a missing owner is a programming error, not a reason to let
        the SECURITY DEFINER function decide, and the guard keeps holding for a worker
        role that bypasses RLS.
        """
        if tenant_id is None:
            raise OutboxEventNotVisibleError(
                f"mark_published needs the tenant of event {event_id}: refusing to "
                "acknowledge an event whose owner is unknown"
            )
        async with self._session_factory() as session:
            await session.execute(
                text("SELECT app.bind_session(:tenant_id, NULL, 'WORKER', :service_id)"),
                {"tenant_id": str(tenant_id), "service_id": self._worker_id},
            )
            owned = (
                await session.execute(
                    text("""
                        SELECT 1
                        FROM outbox.outbox_events
                        WHERE event_id = :event_id
                          AND occurred_at = :occurred_at
                          AND tenant_id = :tenant_id;
                    """),
                    {
                        "event_id": str(event_id),
                        "occurred_at": occurred_at,
                        "tenant_id": str(tenant_id),
                    },
                )
            ).first()
            if owned is None:
                raise OutboxEventNotVisibleError(
                    f"event {event_id} does not belong to tenant {tenant_id}; "
                    "no acknowledgement was written"
                )
            await session.execute(
                text("""
                    SELECT outbox.mark_published(
                        :event_id, :occurred_at, 'PUBLISHED', NULL, :tenant_id)
                """),
                {
                    "event_id": str(event_id),
                    "occurred_at": occurred_at,
                    "tenant_id": str(tenant_id),
                },
            )
            await session.commit()

    async def mark_failed(
        self,
        event_id: UUID,
        occurred_at: datetime,
        error_message: str,
        tenant_id: Optional[UUID] = None,
    ) -> None:
        """Record failure: increment attempts, re-arm PENDING with backoff or quarantine.

        Delegates the state transition to outbox.mark_failed (SECURITY DEFINER owned
        by outbox_definer), which carries the event tenant and refuses anything that
        is not a PROCESSING event of that tenant. The publisher keeps deciding HOW
        MUCH was attempted: it reads the attempts it claimed, computes the next
        attempt count and either re-arms PENDING with the calculated backoff
        (next_attempt_at) or routes the poison pill to DEAD_LETTER at
        MAX_ATTEMPTS (the function archives MAX_ATTEMPTS into
        outbox.outbox_dead_letter). A missing tenant or an invisible row raises
        ``OutboxEventNotVisibleError`` instead of silently leaving the event
        PROCESSING.
        """
        if tenant_id is None:
            raise OutboxEventNotVisibleError(
                f"mark_failed needs the tenant of event {event_id}: without it the RLS "
                "policy hides the row and no failure state can be written"
            )
        async with self._session_factory() as session:
            await session.execute(
                text("SELECT app.bind_session(:tenant_id, NULL, 'WORKER', :service_id)"),
                {"tenant_id": str(tenant_id), "service_id": self._worker_id},
            )
            owned = (
                await session.execute(
                    text("""
                        SELECT 1
                        FROM outbox.outbox_events
                        WHERE event_id = :event_id AND occurred_at = :occurred_at
                          AND tenant_id = :tenant_id AND status = 'PROCESSING'
                    """),
                    {
                        "event_id": str(event_id),
                        "occurred_at": occurred_at,
                        "tenant_id": str(tenant_id),
                    },
                )
            ).scalar()
            if owned is None:
                raise OutboxEventNotVisibleError(
                    f"event {event_id} is not a PROCESSING event of tenant {tenant_id}; "
                    "no failure state was written"
                )

            current_attempts = (
                await session.execute(
                    text("""
                        SELECT attempts FROM outbox.outbox_events
                        WHERE event_id = :event_id AND occurred_at = :occurred_at
                          AND tenant_id = :tenant_id
                    """),
                    {
                        "event_id": str(event_id),
                        "occurred_at": occurred_at,
                        "tenant_id": str(tenant_id),
                    },
                )
            ).scalar()
            new_attempts = current_attempts + 1

            if new_attempts >= self.MAX_ATTEMPTS:
                fn_status = "DEAD_LETTER"
                next_attempt_at = None
            else:
                fn_status = "PENDING"
                next_attempt_at = (
                    datetime.now(timezone.utc)
                    + timedelta(seconds=self.calculate_backoff(new_attempts))
                )

            await session.execute(
                text("""
                    SELECT outbox.mark_failed(
                        :event_id, :occurred_at, :tenant_id, :status, :error,
                        :attempts, :next_attempt_at)
                """),
                {
                    "event_id": str(event_id),
                    "occurred_at": occurred_at,
                    "tenant_id": str(tenant_id),
                    "status": fn_status,
                    "error": error_message,
                    "attempts": new_attempts,
                    "next_attempt_at": next_attempt_at,
                },
            )
            self._require_written(1, fn_status, event_id, tenant_id)

            await session.commit()

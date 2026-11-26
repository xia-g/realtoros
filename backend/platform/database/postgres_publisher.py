"""PostgreSQL Transactional Outbox Publisher with SKIP LOCKED claiming and DLQ triage."""
from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.database import async_session_factory
from backend.platform.outbox.models import OutboxEvent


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

    async def mark_published(self, event_id: UUID, occurred_at: datetime) -> None:
        """Mark event as PUBLISHED using canonical outbox.mark_published()."""
        async with self._session_factory() as session:
            await session.execute(
                text("SELECT outbox.mark_published(:event_id, :occurred_at, 'PUBLISHED')"),
                {"event_id": str(event_id), "occurred_at": occurred_at},
            )
            await session.commit()

    async def mark_failed(self, event_id: UUID, occurred_at: datetime, error_message: str) -> None:
        """Record failure, increment attempts, apply backoff or quarantine to dead-letter queue."""
        async with self._session_factory() as session:
            await session.execute(text("SELECT set_config('app.worker_mode', 'true', true);"))
            # Check current attempts
            fetch_query = text("""
                SELECT attempts, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
                       event_type, event_version, event_payload
                FROM outbox.outbox_events
                WHERE event_id = :event_id AND occurred_at = :occurred_at;
            """)
            row = (await session.execute(fetch_query, {"event_id": str(event_id), "occurred_at": occurred_at})).mappings().first()
            if not row:
                return

            new_attempts = row["attempts"] + 1
            if new_attempts >= self.MAX_ATTEMPTS:
                # Poison pill -> DEAD_LETTER
                dl_update = text("""
                    UPDATE outbox.outbox_events
                    SET status = 'DEAD_LETTER',
                        attempts = :attempts,
                        last_error = :error,
                        claimed_at = NULL,
                        claimed_by = NULL,
                        locked_until = NULL
                    WHERE event_id = :event_id AND occurred_at = :occurred_at;
                """)
                await session.execute(dl_update, {"event_id": str(event_id), "occurred_at": occurred_at, "attempts": new_attempts, "error": error_message})

                # Insert into dead letter queue
                dl_insert = text("""
                    INSERT INTO outbox.outbox_dead_letter (
                        dead_letter_id, event_id, occurred_at, tenant_id, aggregate_type, aggregate_id,
                        aggregate_seq, event_type, event_version, event_payload, total_attempts,
                        dead_letter_reason, last_error, archived_at
                    ) VALUES (
                        :dl_id, :event_id, :occurred_at, :tenant_id, :aggregate_type, :aggregate_id,
                        :aggregate_seq, :event_type, :event_version, :payload, :attempts,
                        'MAX_ATTEMPTS', :last_error, clock_timestamp()
                    )
                    ON CONFLICT (dead_letter_id) DO NOTHING;
                """)
                await session.execute(
                    dl_insert,
                    {
                        "dl_id": str(uuid4()),
                        "event_id": str(event_id),
                        "occurred_at": occurred_at,
                        "tenant_id": str(row["tenant_id"]),
                        "aggregate_type": row["aggregate_type"],
                        "aggregate_id": str(row["aggregate_id"]),
                        "aggregate_seq": row["aggregate_seq"],
                        "event_type": row["event_type"],
                        "event_version": row["event_version"],
                        "payload": json.dumps(row["event_payload"]) if not isinstance(row["event_payload"], str) else row["event_payload"],
                        "attempts": new_attempts,
                        "last_error": error_message,
                    },
                )
            else:
                backoff_secs = self.calculate_backoff(new_attempts)
                retry_update = text("""
                    UPDATE outbox.outbox_events
                    SET status = 'PENDING',
                        attempts = :attempts,
                        last_error = :error,
                        claimed_at = NULL,
                        claimed_by = NULL,
                        locked_until = NULL,
                        next_attempt_at = clock_timestamp() + (INTERVAL '1 second' * :backoff)
                    WHERE event_id = :event_id AND occurred_at = :occurred_at;
                """)
                await session.execute(
                    retry_update,
                    {
                        "event_id": str(event_id),
                        "occurred_at": occurred_at,
                        "attempts": new_attempts,
                        "error": error_message,
                        "backoff": backoff_secs,
                    },
                )

            await session.commit()

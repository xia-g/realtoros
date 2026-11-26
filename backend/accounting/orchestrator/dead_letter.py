"""Dead letter queue — events that exceeded retry limit."""

from __future__ import annotations

from datetime import datetime, timezone

import asyncpg

from backend.accounting.db.pool import get_pool


async def send_to_dlq(event_id: str, reason: str) -> None:
    """Move an event to the dead letter queue (marks it with DLQ flag)."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        now = datetime.now(timezone.utc)
        await conn.execute(
            """UPDATE accounting.accounting_event SET
                processing_state = 'failed',
                last_error = $2,
                next_retry_at = NULL,
                updated_at = $3
               WHERE id = $1 AND is_current = true""",
            event_id,
            f"DLQ: {reason}",
            now,
        )


async def get_dlq_events(limit: int = 100, canary_batch_id: str | None = None) -> list[dict]:
    """Get events in the dead letter queue (failed with no retry).

    Args:
        limit: Maximum number of events to return.
        canary_batch_id: If provided, only return synthetic events matching this exact
            canary batch. If None (normal operation), exclude all synthetic events.
    """
    from backend.config import settings
    cutoff = settings.ACCOUNTING_EVENT_CUTOFF
    
    pool = await get_pool()
    async with pool.acquire() as conn:
        if canary_batch_id is not None:
            # Canary mode: return ONLY synthetic events matching the exact canary batch ID
            query = """
                SELECT id, company_id, event_type, last_error, attempt_count, created_at, canary_batch_id
                FROM accounting.accounting_event
                WHERE processing_state = 'failed'
                  AND is_current = true
                  AND next_retry_at IS NULL
                  AND is_synthetic = true
                  AND canary_batch_id = $2
                  AND created_at >= $3
                ORDER BY updated_at DESC
                LIMIT $1
            """
            rows = await conn.fetch(query, limit, canary_batch_id, cutoff)
        else:
            # Normal operation: EXCLUDE all synthetic events
            query = """
                SELECT id, company_id, event_type, last_error, attempt_count, created_at
                FROM accounting.accounting_event
                WHERE processing_state = 'failed'
                  AND is_current = true
                  AND next_retry_at IS NULL
                  AND (is_synthetic = false OR is_synthetic IS NULL)
                  AND created_at >= $2
                ORDER BY updated_at DESC
                LIMIT $1
            """
            rows = await conn.fetch(query, limit, cutoff)
        return [dict(r) for r in rows]


async def reprocess_manually(event_id: str, canary_batch_id: str | None = None) -> bool:
    """Reset a DLQ'd event back to NEW for manual reprocessing (clears decision and resets attempt count).

    Args:
        event_id: The event to reprocess.
        canary_batch_id: If provided, only reprocess synthetic events matching this exact
            canary batch. If None (normal operation), exclude all synthetic events.
            This prevents accidental reprocessing of unrelated events.
    """
    from backend.accounting.orchestrator.event_dispatcher import transition_state
    from backend.accounting.models.enums import ProcessingState
    from backend.config import settings
    cutoff = settings.ACCOUNTING_EVENT_CUTOFF

    # Verify event identity and scope before reprocessing
    pool = await get_pool()
    async with pool.acquire() as conn:
        if canary_batch_id is not None:
            # Canary mode: verify event belongs to this canary batch
            row = await conn.fetchrow(
                """SELECT id FROM accounting.accounting_event
                   WHERE id = $1 AND is_current = true
                   AND is_synthetic = true AND canary_batch_id = $2
                   AND created_at >= $3""",
                event_id, canary_batch_id, cutoff,
            )
        else:
            # Normal operation: verify event is NOT synthetic
            row = await conn.fetchrow(
                """SELECT id FROM accounting.accounting_event
                   WHERE id = $1 AND is_current = true
                   AND (is_synthetic = false OR is_synthetic IS NULL)
                   AND created_at >= $2""",
                event_id, cutoff,
            )
        if not row:
            return False

    return await transition_state(
        event_id,
        ProcessingState.NEW,
        clear_decision=True,
        reset_attempts=True,
    )

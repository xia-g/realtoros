"""Orchestrator — event pipeline state transitions and atomic claiming.

Manages: NEW → RECOGNIZING → READY_FOR_DECISION → DECIDING → DONE / FAILED
Provides atomic batch claiming, conditional lease renewal, stale lease reclamation,
and fencing-token protected completions using the dedicated orchestrator worker pool.
"""

from __future__ import annotations

import random
import time
import uuid
from datetime import datetime, timedelta, timezone

import asyncpg

from backend.accounting.metrics import metrics
from backend.accounting.models.enums import ProcessingState
from backend.accounting.orchestrator.db import get_worker_pool
from backend.accounting.orchestrator.exceptions import StaleLeaseError
from backend.accounting.orchestrator.retry_policy import DEFAULT_RETRY


def _get_cutoff_sql() -> str:
    """Get the SQL representation of the accounting event cutoff from settings."""
    from backend.config import settings
    # Ensure proper quoting for SQL
    cutoff = settings.ACCOUNTING_EVENT_CUTOFF
    return f"'{cutoff}'"


async def transition_state(
    event_id: str,
    new_state: ProcessingState,
    error: str | None = None,
    clear_decision: bool = False,
    reset_attempts: bool = False,
) -> bool:
    """Move an event to a new processing state. Returns True if successful."""
    pool = await get_worker_pool()
    async with pool.acquire() as conn:
        # Prevent stale transitions — only allow valid path
        allowed = {
            ProcessingState.NEW: [ProcessingState.RECOGNIZING, ProcessingState.FAILED],
            ProcessingState.RECOGNIZING: [ProcessingState.READY_FOR_DECISION, ProcessingState.FAILED],
            ProcessingState.READY_FOR_DECISION: [ProcessingState.DECIDING, ProcessingState.FAILED],
            ProcessingState.DECIDING: [ProcessingState.DONE, ProcessingState.FAILED],
            ProcessingState.FAILED: [
                ProcessingState.NEW,
                ProcessingState.RECOGNIZING,
                ProcessingState.READY_FOR_DECISION,
                ProcessingState.DECIDING,
            ],
        }

        # Get current state
        row = await conn.fetchrow(
            "SELECT processing_state FROM accounting.accounting_event WHERE id = $1 AND is_current = true",
            event_id,
        )
        if not row:
            return False

        current = ProcessingState(row["processing_state"])
        if new_state not in allowed.get(current, []):
            # Allow DONE/FAILED from DECIDING
            if current == ProcessingState.DECIDING and new_state in (ProcessingState.DONE, ProcessingState.FAILED):
                pass
            elif current == ProcessingState.FAILED and new_state in (
                ProcessingState.NEW,
                ProcessingState.RECOGNIZING,
                ProcessingState.READY_FOR_DECISION,
                ProcessingState.DECIDING,
            ):
                pass
            else:
                return False

        now = datetime.now(timezone.utc)
        if new_state == ProcessingState.FAILED:
            attempt = await conn.fetchval(
                "SELECT attempt_count FROM accounting.accounting_event WHERE id = $1",
                event_id,
            ) or 0
            new_attempt = attempt + 1
            if DEFAULT_RETRY.should_dlq(new_attempt):
                next_retry_at = None
            else:
                base_delay = min(
                    DEFAULT_RETRY.initial_backoff_sec * (DEFAULT_RETRY.backoff_multiplier ** new_attempt),
                    DEFAULT_RETRY.max_backoff_sec,
                )
                jitter = random.uniform(-0.1, 0.1) * base_delay
                delay = max(1.0, base_delay + jitter)
                next_retry_at = now + timedelta(seconds=delay)

            await conn.execute(
                """UPDATE accounting.accounting_event SET
                    processing_state = $2, last_error = $3, attempt_count = $4,
                    next_retry_at = $5, updated_at = $6
                   WHERE id = $1 AND is_current = true""",
                event_id, new_state.value, error, new_attempt,
                next_retry_at, now,
            )
        elif new_state == ProcessingState.NEW:
            if clear_decision and reset_attempts:
                await conn.execute(
                    """UPDATE accounting.accounting_event SET
                        processing_state = $2, decision_state = 'pending',
                        last_error = NULL, next_retry_at = NULL,
                        attempt_count = 0, updated_at = $3
                       WHERE id = $1 AND is_current = true""",
                    event_id, new_state.value, now,
                )
            elif clear_decision:
                await conn.execute(
                    """UPDATE accounting.accounting_event SET
                        processing_state = $2, decision_state = 'pending',
                        last_error = NULL, next_retry_at = NULL,
                        updated_at = $3
                       WHERE id = $1 AND is_current = true""",
                    event_id, new_state.value, now,
                )
            elif reset_attempts:
                await conn.execute(
                    """UPDATE accounting.accounting_event SET
                        processing_state = $2, last_error = NULL, next_retry_at = NULL,
                        attempt_count = 0, updated_at = $3
                       WHERE id = $1 AND is_current = true""",
                    event_id, new_state.value, now,
                )
            else:
                await conn.execute(
                    """UPDATE accounting.accounting_event SET
                        processing_state = $2, last_error = NULL, next_retry_at = NULL,
                        updated_at = $3
                       WHERE id = $1 AND is_current = true""",
                    event_id, new_state.value, now,
                )
        elif new_state == ProcessingState.DONE and clear_decision:
            await conn.execute(
                """UPDATE accounting.accounting_event SET
                    processing_state = $2, decision_state = 'pending',
                    updated_at = $3 WHERE id = $1 AND is_current = true""",
                event_id, new_state.value, now,
            )
        else:
            await conn.execute(
                "UPDATE accounting.accounting_event SET processing_state = $2, updated_at = $3 WHERE id = $1 AND is_current = true",
                event_id, new_state.value, now,
            )
        return True


async def set_ready_for_decision(event_id: str) -> bool:
    """Mark event as ready for decision engine (after recognition)."""
    return await transition_state(event_id, ProcessingState.READY_FOR_DECISION)


async def mark_failed(event_id: str, error: str) -> bool:
    """Mark event as failed with error message."""
    return await transition_state(event_id, ProcessingState.FAILED, error=error)


async def reset_failed(event_id: str, reset_attempts: bool = False) -> bool:
    """Reset a failed event back to NEW for reprocessing."""
    return await transition_state(
        event_id,
        ProcessingState.NEW,
        clear_decision=True,
        reset_attempts=reset_attempts,
    )


async def get_next_batch(processing_state: ProcessingState, limit: int = 100) -> list[dict]:
    """Get events ready for the next processing stage.

    For FAILED events, only returns those past their retry time.
    Fenced to exclude historical events using ACCOUNTING_EVENT_CUTOFF setting.
    """
    pool = await get_worker_pool()
    cutoff_sql = _get_cutoff_sql()
    async with pool.acquire() as conn:
        if processing_state == ProcessingState.FAILED:
            query = f"""
                SELECT id, company_id, event_type, event_fingerprint, version, event_date
                   FROM accounting.accounting_event
                   WHERE processing_state = 'failed' AND is_current = true
                   AND created_at >= {cutoff_sql}
                   AND next_retry_at IS NOT NULL AND next_retry_at <= statement_timestamp()
                   ORDER BY attempt_count, next_retry_at
                   LIMIT $1"""
            rows = await conn.fetch(query, limit)
        else:
            query = f"""
                SELECT id, company_id, event_type, event_fingerprint, version, event_date
                   FROM accounting.accounting_event
                   WHERE processing_state = $1 AND is_current = true
                   AND created_at >= {cutoff_sql}
                   ORDER BY created_at
                   LIMIT $2"""
            rows = await conn.fetch(query, processing_state.value, limit)
        return [dict(r) for r in rows]


async def claim_recognition_batch(
    limit: int = 50,
    canary_batch_id: str | None = None,
) -> list[dict]:
    """Atomically claim a batch of NEW events for recognition using FOR UPDATE SKIP LOCKED.

    Transitions claimed events from NEW to RECOGNIZING and increments their version.
    Fenced to exclude historical events using ACCOUNTING_EVENT_CUTOFF setting.

    Args:
        limit: Maximum number of events to claim.
        canary_batch_id: If provided, only claim synthetic events belonging to this exact
            canary batch. If None (normal worker), exclude all synthetic events.
    """
    start = time.perf_counter()
    pool = await get_worker_pool()
    cutoff_sql = _get_cutoff_sql()
    async with pool.acquire() as conn:
        if canary_batch_id is not None:
            # Canary mode: claim ONLY synthetic events matching the exact canary batch ID
            query = f"""
                WITH claimable AS (
                    SELECT id, event_date
                    FROM accounting.accounting_event
                    WHERE processing_state = 'new'
                      AND is_current = true
                      AND is_synthetic = true
                      AND canary_batch_id = $2
                      AND created_at >= {cutoff_sql}
                    ORDER BY created_at ASC
                    LIMIT $1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE accounting.accounting_event e
                SET processing_state = 'recognizing',
                    version = e.version + 1,
                    updated_at = statement_timestamp()
                FROM claimable c
                WHERE e.id = c.id AND e.event_date = c.event_date
                RETURNING e.id, e.company_id, e.event_type, e.version, e.event_date, e.canary_batch_id;
            """
            rows = await conn.fetch(query, limit, canary_batch_id)
        else:
            # Normal worker mode: EXCLUDE all synthetic events
            query = f"""
                WITH claimable AS (
                    SELECT id, event_date
                    FROM accounting.accounting_event
                    WHERE processing_state = 'new'
                      AND is_current = true
                      AND (is_synthetic = false OR is_synthetic IS NULL)
                      AND created_at >= {cutoff_sql}
                    ORDER BY created_at ASC
                    LIMIT $1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE accounting.accounting_event e
                SET processing_state = 'recognizing',
                    version = e.version + 1,
                    updated_at = statement_timestamp()
                FROM claimable c
                WHERE e.id = c.id AND e.event_date = c.event_date
                RETURNING e.id, e.company_id, e.event_type, e.version, e.event_date;
            """
            rows = await conn.fetch(query, limit)
        elapsed = time.perf_counter() - start
        metrics.db_query_duration_seconds.labels(operation="claim").observe(elapsed)
        metrics.claim_duration_seconds.labels(stage="recognition").observe(elapsed)
        metrics.events_claimed_total.labels(stage="recognition").inc(len(rows))
        return [dict(r) for r in rows]


async def claim_decision_batch(
    limit: int = 50,
    canary_batch_id: str | None = None,
) -> list[dict]:
    """Atomically claim a batch of READY_FOR_DECISION events for decision evaluation.

    Transitions claimed events from READY_FOR_DECISION to DECIDING and increments their version.
    Fenced to exclude historical events using ACCOUNTING_EVENT_CUTOFF setting.

    Args:
        limit: Maximum number of events to claim.
        canary_batch_id: If provided, only claim synthetic events belonging to this exact
            canary batch. If None (normal worker), exclude all synthetic events.
    """
    start = time.perf_counter()
    pool = await get_worker_pool()
    cutoff_sql = _get_cutoff_sql()
    async with pool.acquire() as conn:
        if canary_batch_id is not None:
            # Canary mode: claim ONLY synthetic events matching the exact canary batch ID
            query = f"""
                WITH claimable AS (
                    SELECT id, event_date
                    FROM accounting.accounting_event
                    WHERE processing_state = 'ready_for_decision'
                      AND is_current = true
                      AND is_synthetic = true
                      AND canary_batch_id = $2
                      AND created_at >= {cutoff_sql}
                    ORDER BY created_at ASC
                    LIMIT $1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE accounting.accounting_event e
                SET processing_state = 'deciding',
                    version = e.version + 1,
                    updated_at = statement_timestamp()
                FROM claimable c
                WHERE e.id = c.id AND e.event_date = c.event_date
                RETURNING e.id, e.company_id, e.event_type, e.version, e.event_date, e.canary_batch_id;
            """
            rows = await conn.fetch(query, limit, canary_batch_id)
        else:
            # Normal worker mode: EXCLUDE all synthetic events
            query = f"""
                WITH claimable AS (
                    SELECT id, event_date
                    FROM accounting.accounting_event
                    WHERE processing_state = 'ready_for_decision'
                      AND is_current = true
                      AND (is_synthetic = false OR is_synthetic IS NULL)
                      AND created_at >= {cutoff_sql}
                    ORDER BY created_at ASC
                    LIMIT $1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE accounting.accounting_event e
                SET processing_state = 'deciding',
                    version = e.version + 1,
                    updated_at = statement_timestamp()
                FROM claimable c
                WHERE e.id = c.id AND e.event_date = c.event_date
                RETURNING e.id, e.company_id, e.event_type, e.version, e.event_date;
            """
            rows = await conn.fetch(query, limit)
        elapsed = time.perf_counter() - start
        metrics.db_query_duration_seconds.labels(operation="claim").observe(elapsed)
        metrics.claim_duration_seconds.labels(stage="decision").observe(elapsed)
        metrics.events_claimed_total.labels(stage="decision").inc(len(rows))
        return [dict(r) for r in rows]


async def claim_retry_batch(
    limit: int = 50,
    canary_batch_id: str | None = None,
) -> list[dict]:
    """Atomically claim eligible FAILED events for retry.

    Transitions eligible events back to NEW, clears error state, and increments version.
    Fenced to exclude historical events using ACCOUNTING_EVENT_CUTOFF setting.
    Only claims events where next_retry_at <= now() and attempt_count < 5.

    Args:
        limit: Maximum number of events to claim.
        canary_batch_id: If provided, only claim synthetic events belonging to this exact
            canary batch. If None (normal worker), exclude all synthetic events.
    """
    start = time.perf_counter()
    pool = await get_worker_pool()
    cutoff_sql = _get_cutoff_sql()
    async with pool.acquire() as conn:
        if canary_batch_id is not None:
            # Canary mode: claim ONLY synthetic events matching the exact canary batch ID
            query = f"""
                WITH claimable AS (
                    SELECT id, event_date
                    FROM accounting.accounting_event
                    WHERE processing_state = 'failed'
                      AND is_current = true
                      AND is_synthetic = true
                      AND canary_batch_id = $2
                      AND created_at >= {cutoff_sql}
                      AND next_retry_at IS NOT NULL
                      AND next_retry_at <= statement_timestamp()
                      AND attempt_count < 5
                    ORDER BY attempt_count ASC, next_retry_at ASC
                    LIMIT $1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE accounting.accounting_event e
                SET processing_state = 'new',
                    decision_state = 'pending',
                    next_retry_at = NULL,
                    last_error = NULL,
                    version = e.version + 1,
                    updated_at = statement_timestamp()
                FROM claimable c
                WHERE e.id = c.id AND e.event_date = c.event_date
                RETURNING e.id, e.attempt_count, e.version, e.event_date, e.canary_batch_id;
            """
            rows = await conn.fetch(query, limit, canary_batch_id)
        else:
            # Normal worker mode: EXCLUDE all synthetic events
            query = f"""
                WITH claimable AS (
                    SELECT id, event_date
                    FROM accounting.accounting_event
                    WHERE processing_state = 'failed'
                      AND is_current = true
                      AND (is_synthetic = false OR is_synthetic IS NULL)
                      AND created_at >= {cutoff_sql}
                      AND next_retry_at IS NOT NULL
                      AND next_retry_at <= statement_timestamp()
                      AND attempt_count < 5
                    ORDER BY attempt_count ASC, next_retry_at ASC
                    LIMIT $1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE accounting.accounting_event e
                SET processing_state = 'new',
                    decision_state = 'pending',
                    next_retry_at = NULL,
                    last_error = NULL,
                    version = e.version + 1,
                    updated_at = statement_timestamp()
                FROM claimable c
                WHERE e.id = c.id AND e.event_date = c.event_date
                RETURNING e.id, e.attempt_count, e.version, e.event_date;
            """
            rows = await conn.fetch(query, limit)
        elapsed = time.perf_counter() - start
        metrics.db_query_duration_seconds.labels(operation="claim").observe(elapsed)
        metrics.claim_duration_seconds.labels(stage="retry").observe(elapsed)
        metrics.events_claimed_total.labels(stage="retry").inc(len(rows))
        metrics.retries_attempted_total.inc(len(rows))
        return [dict(r) for r in rows]


async def reclaim_stale_leases(
    lease_timeout_sec: int = 300,
    limit: int = 50,
    canary_batch_id: str | None = None,
) -> list[dict]:
    """Atomically reclaim events whose processing lease has expired.

    Transitions stale events in RECOGNIZING or DECIDING to FAILED, increments attempt_count,
    schedules retry backoff, and increments version (invalidating any stale worker's fencing token).
    Fenced to exclude historical events using ACCOUNTING_EVENT_CUTOFF setting.

    Args:
        lease_timeout_sec: Lease timeout in seconds (default 300s).
        limit: Maximum number of events to reclaim.
        canary_batch_id: If provided, only reclaim synthetic events belonging to this exact
            canary batch. If None (normal worker), exclude all synthetic events.
    """
    start = time.perf_counter()
    pool = await get_worker_pool()
    cutoff_sql = _get_cutoff_sql()
    async with pool.acquire() as conn:
        if canary_batch_id is not None:
            # Canary mode: reclaim ONLY synthetic events matching the exact canary batch ID
            query = f"""
                WITH stale AS (
                    SELECT id, event_date
                    FROM accounting.accounting_event
                    WHERE processing_state IN ('recognizing', 'deciding')
                      AND updated_at < statement_timestamp() - ($1 * interval '1 second')
                      AND is_current = true
                      AND is_synthetic = true
                      AND canary_batch_id = $3
                      AND created_at >= {cutoff_sql}
                    ORDER BY updated_at ASC
                    LIMIT $2
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE accounting.accounting_event e
                SET processing_state = 'failed',
                    last_error = 'Worker lease expired: processing timed out after ' || $1 || 's',
                    attempt_count = e.attempt_count + 1,
                    next_retry_at = CASE
                        WHEN e.attempt_count + 1 >= 5 THEN NULL
                        ELSE statement_timestamp() + interval '30 seconds'
                    END,
                    version = e.version + 1,
                    updated_at = statement_timestamp()
                FROM stale s
                WHERE e.id = s.id AND e.event_date = s.event_date
                RETURNING e.id, e.processing_state, e.attempt_count, e.version, e.event_date, e.canary_batch_id;
            """
            rows = await conn.fetch(query, lease_timeout_sec, limit, canary_batch_id)
        else:
            # Normal worker mode: EXCLUDE all synthetic events
            query = f"""
                WITH stale AS (
                    SELECT id, event_date
                    FROM accounting.accounting_event
                    WHERE processing_state IN ('recognizing', 'deciding')
                      AND updated_at < statement_timestamp() - ($1 * interval '1 second')
                      AND is_current = true
                      AND (is_synthetic = false OR is_synthetic IS NULL)
                      AND created_at >= {cutoff_sql}
                    ORDER BY updated_at ASC
                    LIMIT $2
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE accounting.accounting_event e
                SET processing_state = 'failed',
                    last_error = 'Worker lease expired: processing timed out after ' || $1 || 's',
                    attempt_count = e.attempt_count + 1,
                    next_retry_at = CASE
                        WHEN e.attempt_count + 1 >= 5 THEN NULL
                        ELSE statement_timestamp() + interval '30 seconds'
                    END,
                    version = e.version + 1,
                    updated_at = statement_timestamp()
                FROM stale s
                WHERE e.id = s.id AND e.event_date = s.event_date
                RETURNING e.id, e.processing_state, e.attempt_count, e.version, e.event_date;
            """
            rows = await conn.fetch(query, lease_timeout_sec, limit)
        elapsed = time.perf_counter() - start
        metrics.claim_duration_seconds.labels(stage="stale_leases").observe(elapsed)
        metrics.events_claimed_total.labels(stage="stale_leases").inc(len(rows))
        metrics.leases_expired_total.inc(len(rows))
        for r in rows:
            if r.get("attempt_count", 0) >= 5:
                metrics.retries_exhausted_total.inc()
                metrics.dlq_events_routed_total.inc()
        return [dict(r) for r in rows]


async def renew_lease(
    event_id: str,
    expected_version: int,
    event_date: datetime | None = None,
    extension_sec: int = 300,
    canary_batch_id: str | None = None,
) -> bool:
    """Conditionally extend the processing lease for an in-flight event.

    Uses the event's current version as a fencing token. If the version
    does not match, the lease is not renewed and False is returned.

    Args:
        event_id: UUID of the event.
        expected_version: Current version of the event (fencing token).
        event_date: Event date for partition routing.
        extension_sec: Lease extension in seconds (default: 300s = 5 min).
        canary_batch_id: If provided, only renew events in this canary batch.
            If None (normal worker), only renew non-synthetic events.

    Returns:
        True if lease was extended, False if fencing check failed.
    """
    pool = await get_worker_pool()
    cutoff_sql = _get_cutoff_sql()
    async with pool.acquire() as conn:
        if canary_batch_id is not None:
            # Canary mode: only renew synthetic events matching the exact canary batch ID
            query = f"""
                UPDATE accounting.accounting_event
                SET updated_at = statement_timestamp()
                WHERE id = $1
                  AND version = $2
                  AND processing_state IN ('recognizing', 'deciding')
                  AND is_synthetic = true
                  AND canary_batch_id = $3
                  AND created_at >= {cutoff_sql}
                  AND updated_at >= statement_timestamp() - ($4 * interval '1 second')
                RETURNING id;
            """
            start = time.perf_counter()
            res = await conn.fetchval(query, event_id, expected_version, canary_batch_id, extension_sec)
            metrics.db_query_duration_seconds.labels(operation="renew").observe(time.perf_counter() - start)
        else:
            # Normal worker mode: exclude all synthetic events
            query = f"""
                UPDATE accounting.accounting_event
                SET updated_at = statement_timestamp()
                WHERE id = $1
                  AND version = $2
                  AND processing_state IN ('recognizing', 'deciding')
                  AND (is_synthetic = false OR is_synthetic IS NULL)
                  AND created_at >= {cutoff_sql}
                  AND updated_at >= statement_timestamp() - ($3 * interval '1 second')
                RETURNING id;
            """
            start = time.perf_counter()
            res = await conn.fetchval(query, event_id, expected_version, extension_sec)
            metrics.db_query_duration_seconds.labels(operation="renew").observe(time.perf_counter() - start)
        is_renewed = res is not None
        if is_renewed:
            metrics.lease_renewals_total.labels(outcome="success").inc()
        else:
            metrics.lease_renewals_total.labels(outcome="fenced").inc()
            metrics.lease_renewal_failures_total.labels(reason="fenced").inc()
            metrics.fencing_mismatches_total.labels(operation="renew_lease").inc()
        return is_renewed


async def complete_recognition(
    event_id: str,
    expected_version: int,
    event_date: datetime | None = None,
    canary_batch_id: str | None = None,
) -> bool:
    """Transition event from RECOGNIZING to READY_FOR_DECISION enforcing fencing token.

    Raises:
        StaleLeaseError: If version does not match or row was not updated (e.g. lease expired/reclaimed).
    """
    pool = await get_worker_pool()
    cutoff_sql = _get_cutoff_sql()
    async with pool.acquire() as conn:
        if canary_batch_id is not None:
            # Canary mode: only complete synthetic events matching the exact canary batch ID
            query = f"""
                UPDATE accounting.accounting_event
                SET processing_state = 'ready_for_decision',
                    version = version + 1,
                    updated_at = statement_timestamp()
                WHERE id = $1
                  AND event_date = $2
                  AND version = $3
                  AND processing_state = 'recognizing'
                  AND is_current = true
                  AND is_synthetic = true
                  AND canary_batch_id = $4
                  AND created_at >= {cutoff_sql}
                RETURNING id;
            """
            start = time.perf_counter()
            res = await conn.fetchval(query, event_id, event_date, expected_version, canary_batch_id)
            metrics.db_query_duration_seconds.labels(operation="transition").observe(time.perf_counter() - start)
        else:
            # Normal worker mode: exclude all synthetic events
            if event_date is not None:
                query = f"""
                    UPDATE accounting.accounting_event
                    SET processing_state = 'ready_for_decision',
                        version = version + 1,
                        updated_at = statement_timestamp()
                    WHERE id = $1
                      AND event_date = $2
                      AND version = $3
                      AND processing_state = 'recognizing'
                      AND is_current = true
                      AND (is_synthetic = false OR is_synthetic IS NULL)
                      AND created_at >= {cutoff_sql}
                    RETURNING id;
                """
                start = time.perf_counter()
                res = await conn.fetchval(query, event_id, event_date, expected_version)
                metrics.db_query_duration_seconds.labels(operation="transition").observe(time.perf_counter() - start)
            else:
                query = f"""
                    UPDATE accounting.accounting_event
                    SET processing_state = 'ready_for_decision',
                        version = version + 1,
                        updated_at = statement_timestamp()
                    WHERE id = $1
                      AND version = $2
                      AND processing_state = 'recognizing'
                      AND is_current = true
                      AND (is_synthetic = false OR is_synthetic IS NULL)
                      AND created_at >= {cutoff_sql}
                    RETURNING id;
                """
                start = time.perf_counter()
                res = await conn.fetchval(query, event_id, expected_version)
                metrics.db_query_duration_seconds.labels(operation="transition").observe(time.perf_counter() - start)
        if res is None:
            metrics.fencing_mismatches_total.labels(operation="complete_recognition").inc()
            raise StaleLeaseError(
                f"Recognition completion rejected for event {event_id}: lease expired or version mismatch (expected {expected_version})"
            )
        return True


async def mark_failed_with_fence(
    event_id: str,
    expected_version: int,
    error: str,
    event_date: datetime | None = None,
    canary_batch_id: str | None = None,
) -> bool:
    """Mark an in-flight event as FAILED, guarded by the worker's fencing token.

    Applies exponential backoff with jitter or sets next_retry_at to NULL on DLQ (attempt 5).
    If version does not match, does not overwrite and returns False.

    Args:
        event_id: UUID of the event.
        expected_version: Current version of the event (fencing token).
        error: Error message.
        event_date: Event date for partition routing.
        canary_batch_id: If provided, only mark synthetic events in this canary batch.
            If None (normal worker), only mark non-synthetic events.
    """
    pool = await get_worker_pool()
    cutoff_sql = _get_cutoff_sql()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT attempt_count, version FROM accounting.accounting_event WHERE id = $1 AND is_current = true",
            event_id,
        )
        if not row or row["version"] != expected_version:
            metrics.fencing_mismatches_total.labels(operation="transition").inc()
            return False

        attempt = row["attempt_count"] or 0
        new_attempt = attempt + 1
        now = datetime.now(timezone.utc)
        if DEFAULT_RETRY.should_dlq(new_attempt):
            next_retry_at = None
        else:
            base_delay = min(
                DEFAULT_RETRY.initial_backoff_sec * (DEFAULT_RETRY.backoff_multiplier ** new_attempt),
                DEFAULT_RETRY.max_backoff_sec,
            )
            jitter = random.uniform(-0.1, 0.1) * base_delay
            delay = max(1.0, base_delay + jitter)
            next_retry_at = now + timedelta(seconds=delay)

        if canary_batch_id is not None:
            # Canary mode: only mark synthetic events matching the exact canary batch ID
            query = f"""
                UPDATE accounting.accounting_event
                SET processing_state = 'failed',
                    last_error = $3,
                    attempt_count = $4,
                    next_retry_at = $5,
                    version = version + 1,
                    updated_at = statement_timestamp()
                WHERE id = $1
                  AND event_date = $2
                  AND version = $6
                  AND is_current = true
                  AND is_synthetic = true
                  AND canary_batch_id = $7
                  AND created_at >= {cutoff_sql}
                RETURNING id;
            """
            start = time.perf_counter()
            res = await conn.fetchval(query, event_id, event_date, error, new_attempt, next_retry_at, expected_version, canary_batch_id)
            metrics.db_query_duration_seconds.labels(operation="transition").observe(time.perf_counter() - start)
        else:
            # Normal worker mode: exclude all synthetic events
            if event_date is not None:
                query = f"""
                    UPDATE accounting.accounting_event
                    SET processing_state = 'failed',
                        last_error = $3,
                        attempt_count = $4,
                        next_retry_at = $5,
                        version = version + 1,
                        updated_at = statement_timestamp()
                    WHERE id = $1
                      AND event_date = $2
                      AND version = $6
                      AND is_current = true
                      AND (is_synthetic = false OR is_synthetic IS NULL)
                      AND created_at >= {cutoff_sql}
                    RETURNING id;
                """
                start = time.perf_counter()
                res = await conn.fetchval(query, event_id, event_date, error, new_attempt, next_retry_at, expected_version)
                metrics.db_query_duration_seconds.labels(operation="transition").observe(time.perf_counter() - start)
            else:
                query = f"""
                    UPDATE accounting.accounting_event
                    SET processing_state = 'failed',
                        last_error = $2,
                        attempt_count = $3,
                        next_retry_at = $4,
                        version = version + 1,
                        updated_at = statement_timestamp()
                    WHERE id = $1
                      AND version = $5
                      AND is_current = true
                      AND (is_synthetic = false OR is_synthetic IS NULL)
                      AND created_at >= {cutoff_sql}
                    RETURNING id;
                """
                start = time.perf_counter()
                res = await conn.fetchval(query, event_id, error, new_attempt, next_retry_at, expected_version)
                metrics.db_query_duration_seconds.labels(operation="transition").observe(time.perf_counter() - start)

        if res is None:
            return False

        # R-03: Retry exhaustion — increment only after verified committed transition
        if DEFAULT_RETRY.should_dlq(new_attempt):
            metrics.retries_exhausted_total.inc()
            metrics.dlq_events_routed_total.inc()

        return True
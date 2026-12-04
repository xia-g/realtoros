"""Execution budget reservation system for canary workers.

Provides atomic, PostgreSQL-backed reservation of execution budget slots
to ensure exactly-once processing of unique events across concurrent loops.

Design:
- Uses a dedicated reservation table with unique constraint on (scope, event_id)
- Atomic check-and-reserve via INSERT ... ON CONFLICT DO NOTHING
- Budget limit enforced by counting existing reservations
- Reservations scoped by execution scope (canary_batch_id or 'normal')
- Failed processing does NOT release reservation (exactly-once semantics)
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Optional

import asyncpg

from backend.config import settings


@dataclass
class ReservationResult:
    """Result of a budget reservation attempt."""
    reserved: bool
    event_id: uuid.UUID
    reason: str


class ExecutionBudget:
    """
    Manages execution budget reservations for canary workers.
    
    Uses a dedicated reservation table with atomic INSERT ... ON CONFLICT
    to ensure exactly-once processing of unique events across concurrent loops.
    """
    
    def __init__(
        self,
        pool: asyncpg.Pool,
        max_total_events: int,
        scope: str,
    ) -> None:
        """
        Initialize the execution budget manager.
        
        Args:
            pool: asyncpg connection pool
            max_total_events: Maximum unique events allowed (0 = unlimited)
            scope: Execution scope identifier (e.g., canary_batch_id or 'normal')
        """
        self._pool = pool
        self._max_total = max_total_events
        self._scope = scope
        self._initialized = False
    
    async def initialize(self) -> None:
        """Verify the canonical reservation table exists.

        The table is created by controlled DDL and owned by the database, not
        by the application runtime. Creating it here would put an object outside
        DDL, grants and RLS review, so a missing table is a deployment error.
        """
        if self._initialized:
            return

        async with self._pool.acquire() as conn:
            exists = await conn.fetchval(
                "SELECT to_regclass('accounting.execution_budget_reservation') IS NOT NULL"
            )
        if not exists:
            raise RuntimeError(
                "accounting.execution_budget_reservation is missing; apply the "
                "canonical DDL before starting canary workers"
            )
        self._initialized = True
    
    async def reserve(self, event_id: uuid.UUID) -> ReservationResult:
        """
        Attempt to reserve a budget slot for an event.
        
        Uses atomic INSERT ... ON CONFLICT DO NOTHING to ensure exactly-once
        reservation per unique event_id within the scope.
        
        Returns:
            ReservationResult with:
                - reserved: True if reservation succeeded, False if budget exhausted or duplicate
                - event_id: The event ID
                - reason: Human-readable explanation
        """
        if self._max_total <= 0:
            return ReservationResult(
                reserved=True,
                event_id=event_id,
                reason="Unlimited budget (max_total_events=0)"
            )
        
        async with self._pool.acquire() as conn:
            # First check current reservation count
            current_count = await conn.fetchval("""
                SELECT COUNT(*) FROM accounting.execution_budget_reservation
                WHERE scope = $1
            """, self._scope)
            
            if current_count >= self._max_total:
                return ReservationResult(
                    reserved=False,
                    event_id=event_id,
                    reason=f"Budget exhausted: {current_count}/{self._max_total} slots used"
                )
            
            # Attempt atomic reservation
            result = await conn.fetchval("""
                INSERT INTO accounting.execution_budget_reservation (scope, event_id)
                VALUES ($1, $2)
                ON CONFLICT (scope, event_id) DO NOTHING
                RETURNING scope
            """, self._scope, event_id)
            
            if result is not None:
                # Successfully reserved
                return ReservationResult(
                    reserved=True,
                    event_id=event_id,
                    reason=f"Reserved slot {current_count + 1}/{self._max_total}"
                )
            else:
                # Duplicate reservation attempt (already reserved)
                return ReservationResult(
                    reserved=False,
                    event_id=event_id,
                    reason="Event already reserved in this scope"
                )
    
    async def count_reserved(self) -> int:
        """Get current number of reserved slots in this scope."""
        return await self._pool.fetchval("""
            SELECT COUNT(*) FROM accounting.execution_budget_reservation
            WHERE scope = $1
        """, self._scope) or 0
    
    async def release_all(self) -> int:
        """Release all reservations for this scope (for cleanup). Returns count released."""
        result = await self._pool.execute("""
            DELETE FROM accounting.execution_budget_reservation
            WHERE scope = $1
        """, self._scope)
        # asyncpg returns "DELETE N" string
        return int(result.split()[-1]) if result else 0
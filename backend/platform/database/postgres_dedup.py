"""PostgreSQL persistent consumer deduplication store backed by app.consumer_dedup_log."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.core.settings import get_setting
from backend.database import async_session_factory
from backend.platform.outbox.consumer import AbstractConsumerDedupStore


class PostgresConsumerDedupStore(AbstractConsumerDedupStore):
    """Persistent consumer deduplication store implementing AbstractConsumerDedupStore.
    
    Guarantees:
    1. Idempotency across multi-instance worker processes.
    2. Tenant isolation via Row-Level Security on app.consumer_dedup_log.
    3. Atomic deduplication logging via composite primary key (tenant_id, consumer_name, event_id).
    4. 90-day retention pruning routine.
    """

    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        tenant_id: Optional[UUID] = None,
    ):
        self._session_factory = session_factory or async_session_factory
        self._tenant_id = tenant_id

    async def is_processed(self, consumer_name: str, event_id: UUID) -> bool:
        """Check whether event has already been processed by consumer."""
        async with self._session_factory() as session:
            # Bind tenant session if available
            if self._tenant_id is not None:
                await session.execute(
                    text("SELECT app.bind_session(:tenant_id, :tenant_id, 'SERVICE', 'dedup')"),
                    {"tenant_id": str(self._tenant_id)},
                )

            query = text("""
                SELECT 1 FROM app.consumer_dedup_log
                WHERE consumer_name = :consumer_name
                  AND event_id = :event_id
                LIMIT 1;
            """)
            result = await session.scalar(query, {"consumer_name": consumer_name, "event_id": str(event_id)})

            if self._tenant_id is not None:
                try:
                    await session.execute(text("SELECT app.clear_session()"))
                except Exception:
                    pass

            return result is not None

    async def record_processed(
        self,
        consumer_name: str,
        event_id: UUID,
        event_type: str = "UnknownEvent",
        tenant_id: Optional[UUID] = None,
        summary: Optional[dict] = None,
    ) -> bool:
        """Record event as processed. Returns True if inserted, False if already exists."""
        effective_tenant_id = tenant_id or self._tenant_id
        if effective_tenant_id is None:
            raise ValueError("tenant_id must be provided to record_processed.")

        async with self._session_factory() as session:
            await session.execute(
                text("SELECT app.bind_session(:tenant_id, :tenant_id, 'SERVICE', 'dedup')"),
                {"tenant_id": str(effective_tenant_id)},
            )

            import json
            insert_query = text("""
                INSERT INTO app.consumer_dedup_log (
                    tenant_id, consumer_name, event_id, event_type, processed_at, status, result_summary
                ) VALUES (
                    :tenant_id, :consumer_name, :event_id, :event_type, clock_timestamp(), 'completed', :result_summary
                )
                ON CONFLICT (tenant_id, consumer_name, event_id) DO NOTHING
                RETURNING 1;
            """)
            res = await session.scalar(
                insert_query,
                {
                    "tenant_id": str(effective_tenant_id),
                    "consumer_name": consumer_name,
                    "event_id": str(event_id),
                    "event_type": event_type,
                    "result_summary": json.dumps(summary or {}),
                },
            )
            await session.commit()

            try:
                await session.execute(text("SELECT app.clear_session()"))
            except Exception:
                pass

            return res is not None

    async def prune_older_than(self, days: int | None = None) -> int:
        """Prune records older than ``days``.

        ``None`` reads ``retention.outbox_dedup_days`` from the settings table,
        so the retention window is operator-tunable without a deploy.
        """
        async with self._session_factory() as session:
            if days is None:
                days = await get_setting(session, "retention.outbox_dedup_days")
            del_query = text("""
                DELETE FROM app.consumer_dedup_log
                WHERE processed_at < clock_timestamp() - (INTERVAL '1 day' * :days);
            """)
            res = await session.execute(del_query, {"days": days})
            await session.commit()
            return res.rowcount or 0

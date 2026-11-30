"""CanonicalOutboxRepository — async adapter that lets EventPublisher poll the
C2 Transactional Outbox (``outbox.outbox_events``) instead of the legacy
``event_outbox`` table (archived migration 035, absent from the canonical schema).

Reshapes claim_batch rows into the dict shape ``EventPublisher._process_outbox_row``
expects, and maps mark_* calls onto ``PostgresOutboxPublisher``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from structlog import get_logger

logger = get_logger(__name__)


class CanonicalOutboxRepository:
    def __init__(self, session_factory: Any | None = None) -> None:
        from backend.platform.database.postgres_publisher import PostgresOutboxPublisher

        self._publisher = PostgresOutboxPublisher(session_factory=session_factory)
        self._occurred_at: dict[str, datetime] = {}
        self._tenant_id: dict[str, UUID] = {}

    async def fetch_pending(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = await self._publisher.claim_batch(batch_size=limit)
        mapped: list[dict[str, Any]] = []
        for row in rows:
            event_id = row["event_id"]
            occurred_at = row.get("occurred_at")
            if isinstance(occurred_at, str):
                occurred_at = datetime.fromisoformat(occurred_at)
            self._occurred_at[str(event_id)] = occurred_at or datetime.now(timezone.utc)
            if row.get("tenant_id"):
                self._tenant_id[str(event_id)] = UUID(str(row["tenant_id"]))

            payload = row.get("event_payload")
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except (TypeError, ValueError):
                    payload = {"raw": payload}

            metadata: dict[str, Any] = {
                "tenant_id": (
                    str(row["tenant_id"]) if row.get("tenant_id") else None
                ),
                "correlation_id": (
                    str(row["correlation_id"])
                    if row.get("correlation_id")
                    else None
                ),
            }
            # outbox_events has no metadata column, so producers record their
            # envelope identity (``producer``) inside the JSONB payload. Lift it
            # into the envelope metadata the way the legacy adapter's metadata
            # column did — consumers such as KnowledgeRuntimeConsumer gate on it.
            if isinstance(payload, dict) and payload.get("producer"):
                metadata["producer"] = str(payload["producer"])

            mapped.append(
                {
                    "id": str(event_id),
                    "event_type": row["event_type"],
                    "aggregate_type": row["aggregate_type"],
                    "aggregate_id": row["aggregate_id"],
                    "payload": payload,
                    "metadata": metadata,
                    "attempts": row.get("attempts", 0),
                    "occurred_at": occurred_at,
                }
            )
        return mapped

    async def fetch_failed(
        self, max_retries: int = 3, limit: int = 100
    ) -> list[dict[str, Any]]:
        # claim_batch already re-claims retryable events whose backoff elapsed.
        return []

    async def mark_published(self, event_id: Any) -> None:
        key = str(event_id)
        occurred_at = self._occurred_at.pop(key, None) or datetime.now(timezone.utc)
        tenant_id = self._tenant_id.pop(key, None)
        # tenant_id is required: the definer acknowledgement has no tenant of its own,
        # so the publisher refuses to ack an event it cannot attribute.
        await self._publisher.mark_published(
            UUID(key), occurred_at, tenant_id=tenant_id
        )

    async def mark_failed(self, event_id: Any, error: str, max_retries: int = 3) -> None:
        key = str(event_id)
        occurred_at = self._occurred_at.pop(key, None) or datetime.now(timezone.utc)
        tenant_id = self._tenant_id.pop(key, None)
        await self._publisher.mark_failed(UUID(key), occurred_at, error, tenant_id=tenant_id)

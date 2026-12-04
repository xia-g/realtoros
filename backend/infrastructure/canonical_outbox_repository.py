"""CanonicalOutboxRepository — async adapter that lets EventPublisher poll the
C2 Transactional Outbox (``outbox.outbox_events``) instead of the legacy
``event_outbox`` table (archived migration 035, absent from the canonical schema).

Reshapes claim_batch rows into the dict shape ``EventPublisher._process_outbox_row``
expects, and maps mark_* calls onto ``PostgresOutboxPublisher``.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from structlog import get_logger

logger = get_logger(__name__)


class CanonicalOutboxRepository:
    SKIP_LOG_INTERVAL_SECONDS = 60.0

    def __init__(self, session_factory: Any | None = None) -> None:
        from backend.platform.database.postgres_publisher import PostgresOutboxPublisher

        self._publisher = PostgresOutboxPublisher(session_factory=session_factory)
        self._occurred_at: dict[str, datetime] = {}
        self._tenant_id: dict[str, UUID] = {}
        self._next_skip_log_at = 0.0

    async def _log_skipped_inactive_tenants(self) -> None:
        """P0-C2 / W-2: name the tenants whose events the publisher skipped.

        Claiming filters on an ACTIVE tenant before the batch LIMIT, so nothing
        is leased or retried for an inactive one — the skip would otherwise be
        invisible. A short batch is only a hint; the backlog query decides, and
        it runs at most once per ``SKIP_LOG_INTERVAL_SECONDS`` so an idle queue
        does not pay for it on every poll.
        """
        now = time.monotonic()
        if now < self._next_skip_log_at:
            return
        self._next_skip_log_at = now + self.SKIP_LOG_INTERVAL_SECONDS
        try:
            backlog = await self._publisher.inactive_tenant_backlog()
        except Exception:  # noqa: BLE001 - observability must never stop the publisher
            logger.warning("outbox_inactive_tenant_backlog_unavailable", exc_info=True)
            return
        for row in backlog:
            logger.info(
                "outbox_tenant_skipped",
                tenant_id=str(row.get("tenant_id")),
                tenant_status=row.get("tenant_status"),
                pending_count=int(row.get("pending_count") or 0),
                oldest_occurred_at=(
                    row["oldest_occurred_at"].isoformat()
                    if hasattr(row.get("oldest_occurred_at"), "isoformat")
                    else row.get("oldest_occurred_at")
                ),
                reason="tenant_not_active",
            )

    async def fetch_pending(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = await self._publisher.claim_batch(batch_size=limit)
        if len(rows) < limit:
            await self._log_skipped_inactive_tenants()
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

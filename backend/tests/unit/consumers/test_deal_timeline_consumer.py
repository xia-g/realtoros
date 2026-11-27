"""Tests for DealTimelineConsumer — B1 Phase 1.5.

Covers:
- deal.status_changed event produces DealTimelineEvent row
- Missing deal_id is handled gracefully
- Idempotency via BaseConsumer
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from backend.core.integration_event import IntegrationEvent


@pytest.fixture
def sample_status_changed_event():
    """Realistic deal.status_changed IntegrationEvent."""
    return IntegrationEvent(
        event_id=uuid4(),
        event_type="deal.status_changed",
        aggregate_type="Deal",
        aggregate_id="11111111-1111-1111-1111-111111111111",
        occurred_at=datetime.now(timezone.utc),
        payload={
            "deal_id": "11111111-1111-1111-1111-111111111111",
            "old_status": "initiated",
            "new_status": "verification",
            "old_stage": "deal_candidate",
            "new_stage": "deal_candidate",
            "reason": "document.ready event resolved",
            "actor": "system/dcr",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
        metadata={
            "producer": "deal-lifecycle-service",
            "actor": "system/dcr",
            # app.consumer_dedup_log is tenant-scoped: an event without a tenant
            # cannot be deduplicated, and every real envelope carries one.
            "tenant_id": "33333333-3333-3333-3333-333333333333",
            "reason": "document.ready event resolved",
            "correlation_id": "abc123",
        },
    )


class TestDealTimelineConsumer:
    """TimelineConsumer processes deal.status_changed → DealTimelineEvent."""

    @pytest.fixture
    def consumer(self):
        from backend.infrastructure.consumers.deal_timeline_consumer import (
            DealTimelineConsumer,
        )

        session_factory = MagicMock()
        session_factory.return_value.__aenter__.return_value = AsyncMock()

        consumer = DealTimelineConsumer(
            dsn="postgresql://test:***@localhost/test",
            session_factory=session_factory,
        )
        return consumer

    @pytest.mark.asyncio
    async def test_process_creates_timeline_event(self, consumer, sample_status_changed_event):
        """Happy path: event → DealTimelineEvent row committed."""
        # Patch is_processed to False (new event)
        with patch.object(consumer._state_repo, 'is_processed', return_value=False):
            with patch.object(consumer._state_repo, 'mark_processed'):
                result = await consumer.consume(sample_status_changed_event)

        assert result.success, f"Expected success, got: {result.error}"

        # Verify session.add was called with a DealTimelineEvent
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.add.assert_called_once()
        session.commit.assert_awaited_once()

        # Inspect the added DealTimelineEvent
        timeline_event = session.add.call_args[0][0]
        assert timeline_event.deal_id == UUID("11111111-1111-1111-1111-111111111111")
        assert timeline_event.event_type == "status_changed"
        assert timeline_event.source_component == "timeline_consumer"
        assert timeline_event.title == "Status changed: initiated → verification"
        assert timeline_event.actor_id is None  # actor is a string, not UUID
        assert timeline_event.metadata["old_status"] == "initiated"
        assert timeline_event.metadata["new_status"] == "verification"
        assert timeline_event.metadata["old_stage"] == "deal_candidate"
        assert timeline_event.metadata["reason"] == "document.ready event resolved"
        assert timeline_event.metadata["actor"] == "system/dcr"

    @pytest.mark.asyncio
    async def test_process_missing_deal_id_skips_gracefully(self, consumer):
        """Missing deal_id → no timeline event, returns success."""
        event = IntegrationEvent(
            event_id=uuid4(),
            event_type="deal.status_changed",
            aggregate_type="Deal",
            aggregate_id="irrelevant",
            occurred_at=datetime.now(timezone.utc),
            payload={
                # No deal_id!
                "old_status": "initiated",
                "new_status": "verification",
                "reason": "",
                "actor": "system",
            },
        )

        with patch.object(consumer._state_repo, 'is_processed', return_value=False):
            with patch.object(consumer._state_repo, 'mark_processed'):
                result = await consumer.consume(event)

        assert result.success
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.add.assert_not_called()

    @pytest.mark.asyncio
    async def test_duplicate_event_is_idempotent(self, consumer, sample_status_changed_event):
        """Duplicate event → skipped (BaseConsumer dedup)."""
        with patch.object(consumer._state_repo, 'is_processed', return_value=True):
            with patch.object(consumer._state_repo, 'mark_processed') as mock_mark:
                result = await consumer.consume(sample_status_changed_event)

        assert result.success
        mock_mark.assert_not_called()
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.add.assert_not_called()

    @pytest.mark.asyncio
    async def test_title_without_reason(self, consumer):
        """When reason is empty, description falls back to generic message."""
        event = IntegrationEvent(
            event_id=uuid4(),
            event_type="deal.status_changed",
            aggregate_type="Deal",
            aggregate_id="11111111-1111-1111-1111-111111111111",
            occurred_at=datetime.now(timezone.utc),
            payload={
                "deal_id": "11111111-1111-1111-1111-111111111111",
                "old_status": "closing",
                "new_status": "completed",
                "reason": "",
                "actor": "user-1",
            },
        )

        with patch.object(consumer._state_repo, 'is_processed', return_value=False):
            with patch.object(consumer._state_repo, 'mark_processed'):
                result = await consumer.consume(event)

        assert result.success
        session = consumer._session_factory.return_value.__aenter__.return_value
        timeline_event = session.add.call_args[0][0]
        assert timeline_event.title == "Status changed: closing → completed"
        assert "Deal status changed from closing to completed by user-1" in timeline_event.description

    @pytest.mark.asyncio
    async def test_registration_consumer_name(self, consumer):
        """Consumer name is 'deal_timeline'."""
        assert consumer._consumer_name == "deal_timeline"

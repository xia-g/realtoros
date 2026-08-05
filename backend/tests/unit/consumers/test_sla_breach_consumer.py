"""Tests for SLABreachConsumer — B5 Phase 1.

Covers:
- sla.breached event creates escalation notification
- Missing deal_id is handled gracefully
- Idempotency via BaseConsumer
- Notification has correct escalation fields
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from backend.core.integration_event import IntegrationEvent


@pytest.fixture
def sample_sla_breached_event():
    """Realistic sla.breached IntegrationEvent."""
    return IntegrationEvent(
        event_id=uuid4(),
        event_type="sla.breached",
        aggregate_type="Deal",
        aggregate_id="11111111-1111-1111-1111-111111111111",
        occurred_at=datetime.now(timezone.utc),
        payload={
            "deal_id": "11111111-1111-1111-1111-111111111111",
            "sla_id": "22222222-2222-2222-2222-222222222222",
            "stage_key": "DOCUMENT_COLLECTION",
            "due_date": "2026-07-31",
            "status": "breached",
            "progress": 45.0,
            "organization_id": "33333333-3333-3333-3333-333333333333",
        },
        metadata={
            "producer": "sla-engine",
            "deal_id": "11111111-1111-1111-1111-111111111111",
            "correlation_id": "b5-test-abc123",
        },
    )


class TestSLABreachConsumer:
    """SLABreachConsumer processes sla.breached → escalation notification."""

    @pytest.fixture
    def consumer(self):
        from backend.infrastructure.consumers.sla_breach_consumer import (
            SLABreachConsumer,
        )

        session_factory = MagicMock()
        session_factory.return_value.__aenter__.return_value = AsyncMock()

        consumer = SLABreachConsumer(
            dsn="postgresql://test:***@localhost/test",
            session_factory=session_factory,
        )
        return consumer

    @pytest.mark.asyncio
    async def test_process_creates_escalation_notification(
        self, consumer, sample_sla_breached_event
    ):
        """Happy path: event → escalation notification committed."""
        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(sample_sla_breached_event)

        assert result.success, f"Expected success, got: {result.error}"
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.add.assert_called_once()
        session.commit.assert_awaited_once()

        notification = session.add.call_args[0][0]
        assert notification.notification_type == "sla_breach"
        assert "SLA Breached" in notification.title
        assert "DOCUMENT_COLLECTION" in notification.title
        assert "breached" in notification.body
        assert "11111111-1111-1111-1111-111111111111" in notification.body

        payload = notification.payload
        assert payload["deal_id"] == "11111111-1111-1111-1111-111111111111"
        assert payload["stage_key"] == "DOCUMENT_COLLECTION"
        assert payload["status"] == "breached"
        assert payload["progress"] == 45.0
        assert payload["escalation_level"] == 1
        assert "source_event_id" in payload

    @pytest.mark.asyncio
    async def test_process_missing_deal_id_skips_gracefully(self, consumer):
        """Missing deal_id → no notification, returns success."""
        event = IntegrationEvent(
            event_id=uuid4(),
            event_type="sla.breached",
            aggregate_type="Deal",
            aggregate_id="irrelevant",
            occurred_at=datetime.now(timezone.utc),
            payload={
                "stage_key": "DOCUMENT_COLLECTION",
                "due_date": "2026-07-31",
                "status": "breached",
            },
        )

        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(event)

        assert result.success
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.add.assert_not_called()

    @pytest.mark.asyncio
    async def test_duplicate_event_is_idempotent(
        self, consumer, sample_sla_breached_event
    ):
        """Duplicate event → skipped (BaseConsumer dedup)."""
        with patch.object(consumer._state_repo, "is_processed", return_value=True):
            with patch.object(
                consumer._state_repo, "mark_processed"
            ) as mock_mark:
                result = await consumer.consume(sample_sla_breached_event)

        assert result.success
        mock_mark.assert_not_called()
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.add.assert_not_called()

    @pytest.mark.asyncio
    async def test_consumer_name(self, consumer):
        """Consumer name is 'sla_breach'."""
        assert consumer._consumer_name == "sla_breach"

    @pytest.mark.asyncio
    async def test_notification_body_includes_progress(self, consumer):
        """Notification body reports progress percentage."""
        event = IntegrationEvent(
            event_id=uuid4(),
            event_type="sla.breached",
            aggregate_type="Deal",
            aggregate_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            occurred_at=datetime.now(timezone.utc),
            payload={
                "deal_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "sla_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "stage_key": "BANK_APPROVAL",
                "due_date": "2026-07-15",
                "status": "breached",
                "progress": 78.0,
            },
        )

        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(event)

        assert result.success
        notification = (
            consumer._session_factory.return_value.__aenter__.return_value.add.call_args[0][0]
        )
        assert "78%" in notification.body
        assert "BANK_APPROVAL" in notification.title

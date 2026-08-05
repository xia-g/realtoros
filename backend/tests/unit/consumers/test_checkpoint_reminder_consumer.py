"""Tests for CheckpointReminderConsumer — B5 Phase 1.

Covers:
- checkpoint.completed event creates reminder notification
- Missing deal_id is handled gracefully
- Idempotency via BaseConsumer
- Notification body includes checkpoint label, stage, and required flag
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from backend.core.integration_event import IntegrationEvent


@pytest.fixture
def sample_checkpoint_completed_event():
    """Realistic checkpoint.completed IntegrationEvent."""
    return IntegrationEvent(
        event_id=uuid4(),
        event_type="checkpoint.completed",
        aggregate_type="Deal",
        aggregate_id="11111111-1111-1111-1111-111111111111",
        occurred_at=datetime.now(timezone.utc),
        payload={
            "deal_id": "11111111-1111-1111-1111-111111111111",
            "organization_id": "33333333-3333-3333-3333-333333333333",
            "checkpoint_key": "verify_passport",
            "stage": "DOCUMENT_COLLECTION",
            "label": "Проверить паспортные данные",
            "description": "Проверить паспорт продавца и покупателя",
            "is_required": True,
            "completed_by": "44444444-4444-4444-4444-444444444444",
            "evidence": "Паспорта проверены, данные совпадают",
        },
        metadata={
            "producer": "checkpoint-engine",
            "deal_id": "11111111-1111-1111-1111-111111111111",
            "correlation_id": "b5-test-ghi789",
        },
    )


class TestCheckpointReminderConsumer:
    """CheckpointReminderConsumer processes checkpoint.completed → reminder."""

    @pytest.fixture
    def consumer(self):
        from backend.infrastructure.consumers.checkpoint_reminder_consumer import (
            CheckpointReminderConsumer,
        )

        session_factory = MagicMock()
        session_factory.return_value.__aenter__.return_value = AsyncMock()

        consumer = CheckpointReminderConsumer(
            dsn="postgresql://test:***@localhost/test",
            session_factory=session_factory,
        )
        return consumer

    @pytest.mark.asyncio
    async def test_process_creates_reminder_notification(
        self, consumer, sample_checkpoint_completed_event
    ):
        """Happy path: checkpoint completed → reminder notification."""
        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(sample_checkpoint_completed_event)

        assert result.success, f"Expected success, got: {result.error}"
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.add.assert_called_once()
        session.commit.assert_awaited_once()

        notification = session.add.call_args[0][0]
        assert notification.notification_type == "checkpoint_completed"
        assert "Checkpoint Completed" in notification.title
        assert "Проверить паспортные данные" in notification.title
        assert "11111111-1111-1111-1111-111111111111" in notification.body
        assert "DOCUMENT_COLLECTION" in notification.body
        assert "Required: yes" in notification.body

        payload = notification.payload
        assert payload["deal_id"] == "11111111-1111-1111-1111-111111111111"
        assert payload["checkpoint_key"] == "verify_passport"
        assert payload["stage"] == "DOCUMENT_COLLECTION"
        assert payload["label"] == "Проверить паспортные данные"
        assert payload["is_required"] is True
        assert payload["completed_by"] == "44444444-4444-4444-4444-444444444444"
        assert "source_event_id" in payload

    @pytest.mark.asyncio
    async def test_process_missing_deal_id_skips_gracefully(self, consumer):
        """Missing deal_id → no notification, returns success."""
        event = IntegrationEvent(
            event_id=uuid4(),
            event_type="checkpoint.completed",
            aggregate_type="Deal",
            aggregate_id="irrelevant",
            occurred_at=datetime.now(timezone.utc),
            payload={
                "checkpoint_key": "verify_passport",
                "stage": "DOCUMENT_COLLECTION",
                "label": "Test",
                "is_required": False,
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
        self, consumer, sample_checkpoint_completed_event
    ):
        """Duplicate event → skipped (BaseConsumer dedup)."""
        with patch.object(consumer._state_repo, "is_processed", return_value=True):
            with patch.object(
                consumer._state_repo, "mark_processed"
            ) as mock_mark:
                result = await consumer.consume(sample_checkpoint_completed_event)

        assert result.success
        mock_mark.assert_not_called()
        session = consumer._session_factory.return_value.__aenter__.return_value
        session.add.assert_not_called()

    @pytest.mark.asyncio
    async def test_consumer_name(self, consumer):
        """Consumer name is 'checkpoint_reminder'."""
        assert consumer._consumer_name == "checkpoint_reminder"

    @pytest.mark.asyncio
    async def test_non_required_checkpoint_still_creates_notification(self, consumer):
        """Even non-required checkpoints create notifications."""
        event = IntegrationEvent(
            event_id=uuid4(),
            event_type="checkpoint.completed",
            aggregate_type="Deal",
            aggregate_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            occurred_at=datetime.now(timezone.utc),
            payload={
                "deal_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "checkpoint_key": "optional_review",
                "stage": "NEGOTIATION",
                "label": "Optional Review",
                "is_required": False,
                "completed_by": None,
                "evidence": None,
            },
        )

        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(event)

        assert result.success
        notification = (
            consumer._session_factory.return_value.__aenter__.return_value.add.call_args[0][0]
        )
        assert "Required: no" in notification.body
        assert notification.payload["is_required"] is False

    @pytest.mark.asyncio
    async def test_unknown_label_falls_back_to_checkpoint_key(self, consumer):
        """When label is missing, checkpoint_key is used as fallback."""
        event = IntegrationEvent(
            event_id=uuid4(),
            event_type="checkpoint.completed",
            aggregate_type="Deal",
            aggregate_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            occurred_at=datetime.now(timezone.utc),
            payload={
                "deal_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "checkpoint_key": "unknown_key",
                "stage": "SIGNING",
                "label": "",
                "is_required": True,
            },
        )

        with patch.object(consumer._state_repo, "is_processed", return_value=False):
            with patch.object(consumer._state_repo, "mark_processed"):
                result = await consumer.consume(event)

        assert result.success
        notification = (
            consumer._session_factory.return_value.__aenter__.return_value.add.call_args[0][0]
        )
        # Defaults to checkpoint_key when label is empty
        assert "unknown_key" in notification.title

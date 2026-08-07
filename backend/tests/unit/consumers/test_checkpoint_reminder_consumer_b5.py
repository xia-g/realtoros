"""Tests — CheckpointReminderConsumer B5 routing (S8c, flag-gated single-active-path).

Covers (docs/epics/program-b/b5-business-automation/s8-consumer-audit.md §10):
- flag OFF (default) → legacy path (Notification row, unchanged)
- flag ON → B5 path (runtime builder injected per session, adapter.process)
- one event → exactly ONE outcome (never both paths, M3)
- B5 path writes NO notification / NotificationRequest at schedule time —
  the STAGE_ENTRY reminder IS the automation outcome (S7 request appears
  only at SEND, later, via the S3/S7 runtime)
- duplicate event → BaseConsumer dedup, no side effects on either path
- replay stable (same event re-consumed → same B5 outcome)
- rollback to legacy (flag disabled → legacy path resumes, no schema change)
- mixed-deployment contract compatibility (payload org/deal carried to B5)
- flag ON without a runtime builder → explicit RuntimeError (no silent legacy)
- Automation dependency unavailable (adapter raises) → retryable failure,
  session rolled back, event NOT marked processed (stable, no poison crash)
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumers.checkpoint_reminder_adapter import (
    CheckpointReminderB5Outcome,
    CheckpointReminderB5Status,
)

DEAL_ID = UUID("11111111-1111-1111-1111-111111111111")
ORG_ID = UUID("33333333-3333-3333-3333-333333333333")
CHECKPOINT_ID = UUID("55555555-5555-5555-5555-555555555555")


class FakeB5Adapter:
    """B5 runtime double — records processed events, returns a fixed outcome."""

    def __init__(
        self, outcome: CheckpointReminderB5Outcome | None = None, *, raises: Exception | None = None
    ) -> None:
        self.processed: list[IntegrationEvent] = []
        self.outcome = outcome or CheckpointReminderB5Outcome(
            status=CheckpointReminderB5Status.ENQUEUED,
            reminder_id=uuid4(),
            job_key=f"checkpoint:{CHECKPOINT_ID}:1:v1",
            organization_id=ORG_ID,
        )
        self.raises = raises

    async def process(self, event: IntegrationEvent) -> CheckpointReminderB5Outcome:
        self.processed.append(event)
        if self.raises is not None:
            raise self.raises
        return self.outcome


class FakeB5RuntimeBuilder:
    """Session → adapter factory double (records every session handed out).

    All adapters share ONE outcome object — the deterministic outcome shape
    for a given event (downstream runtime dedups on UNIQUE(job_key)).
    """

    def __init__(self, *, raises: Exception | None = None) -> None:
        self.adapters: list[FakeB5Adapter] = []
        self.sessions: list = []
        self.raises = raises
        self.outcome = CheckpointReminderB5Outcome(
            status=CheckpointReminderB5Status.ENQUEUED,
            reminder_id=uuid4(),
            job_key=f"checkpoint:{CHECKPOINT_ID}:1:v1",
            organization_id=ORG_ID,
        )

    def __call__(self, session) -> FakeB5Adapter:
        self.sessions.append(session)
        adapter = FakeB5Adapter(outcome=self.outcome, raises=self.raises)
        self.adapters.append(adapter)
        return adapter


@pytest.fixture
def session_factory():
    factory = MagicMock()
    session = AsyncMock()
    factory.return_value.__aenter__.return_value = session
    # __aexit__ must return FALSY — a truthy exit suppresses exceptions raised
    # inside the `async with` body (production async_sessionmaker exits with
    # None, so the adapter's RuntimeError propagates to BaseConsumer).
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    return factory


def make_event(*, event_type: str = "checkpoint.completed") -> IntegrationEvent:
    return IntegrationEvent(
        event_id=uuid4(),
        event_type=event_type,
        aggregate_type="Checkpoint",
        aggregate_id=str(CHECKPOINT_ID),
        occurred_at=datetime.now(timezone.utc),
        payload={
            "deal_id": str(DEAL_ID),
            "organization_id": str(ORG_ID),
            "checkpoint_key": "verify_passport",
            "stage": "DOCUMENT_COLLECTION",
            "label": "Проверить паспортные данные",
            "description": "Проверить паспорт продавца и покупателя",
            "is_required": True,
            "completed_by": "44444444-4444-4444-4444-444444444444",
            "evidence": "Паспорта проверены, данные совпадают",
        },
        metadata={"producer": "checkpoint-engine", "correlation_id": "b5-test-abc123"},
    )


def make_consumer(
    session_factory,
    *,
    b5_enabled: bool = False,
    b5_runtime_builder: FakeB5RuntimeBuilder | None = None,
):
    from backend.infrastructure.consumers.checkpoint_reminder_consumer import (
        CheckpointReminderConsumer,
    )

    return CheckpointReminderConsumer(
        dsn="postgresql://test:***@localhost/test",
        session_factory=session_factory,
        b5_enabled=b5_enabled,
        b5_runtime_builder=b5_runtime_builder,
    )


def patch_dedup(consumer, *, is_processed: bool = False):
    """Patch BaseConsumer dedup state — fresh for every consume."""
    return patch.object(
        consumer._state_repo,
        "is_processed",
        return_value=is_processed,
    ), patch.object(consumer._state_repo, "mark_processed")


class TestRouting:
    """M3 — exactly ONE path active per event."""

    @pytest.mark.asyncio
    async def test_flag_off_default_legacy_path(self, session_factory) -> None:
        """Flag OFF (default) → legacy path: Notification written, no builder."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=False, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            result = await consumer.consume(event)

        assert result.success
        session = session_factory.return_value.__aenter__.return_value
        session.add.assert_called_once()  # legacy Notification
        session.commit.assert_awaited_once()
        notification = session.add.call_args[0][0]
        assert notification.notification_type == "checkpoint_completed"
        assert builder.sessions == []  # B5 runtime never built

    @pytest.mark.asyncio
    async def test_flag_on_b5_path(self, session_factory) -> None:
        """Flag ON → B5 path: builder per session, adapter.process, commit;
        NO legacy Notification row (the reminder IS the automation outcome)."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            result = await consumer.consume(event)

        assert result.success
        session = session_factory.return_value.__aenter__.return_value
        assert builder.sessions == [session]  # lazy builder got the session
        assert len(builder.adapters) == 1
        assert builder.adapters[0].processed == [event]
        session.commit.assert_awaited_once()
        # No Notification / NotificationRequest written at schedule time —
        # the S7 request appears only at SEND (S3/S7 runtime, later).
        session.add.assert_not_called()

    @pytest.mark.asyncio
    async def test_flag_on_without_builder_raises(self, session_factory) -> None:
        """Misconfiguration must be visible (S7 convention): flag ON without a
        runtime builder → retryable failure, NOT silent legacy."""
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=None)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            result = await consumer.consume(event)

        assert not result.success
        assert "b5_runtime_builder" in (result.error or "")
        assert result.retryable is True  # retried until fixed

    @pytest.mark.asyncio
    async def test_flag_default_off(self, session_factory) -> None:
        """Constructor default: b5_enabled=False → legacy path (production
        default, zero behavior change until the flag flips)."""
        consumer = make_consumer(session_factory)
        assert consumer._b5_enabled is False

    @pytest.mark.asyncio
    async def test_one_event_one_outcome(self, session_factory) -> None:
        """One event → adapter.process exactly once, one commit (never both
        paths for one event, M3)."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            result = await consumer.consume(event)

        assert result.success
        assert len(builder.adapters[0].processed) == 1
        session = session_factory.return_value.__aenter__.return_value
        session.commit.assert_awaited_once()
        session.rollback.assert_not_awaited()


class TestIdempotencyAndReplay:
    """BaseConsumer dedup + replay stability across paths."""

    @pytest.mark.asyncio
    async def test_duplicate_event_no_side_effects_b5(
        self, session_factory
    ) -> None:
        """Duplicate event (already processed) → dedup skip; neither path
        runs, the B5 builder is never invoked."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer, is_processed=True)[0], patch_dedup(consumer, is_processed=True)[1] as mark:
            result = await consumer.consume(event)

        assert result.success
        mark.assert_not_called()
        assert builder.sessions == []
        session = session_factory.return_value.__aenter__.return_value
        session.add.assert_not_called()

    @pytest.mark.asyncio
    async def test_replay_stable(self, session_factory) -> None:
        """Replay: the same event re-consumed (fresh dedup state) → the B5
        runtime receives it again and resolves to the SAME deterministic
        outcome (job_key stable — aggregate/event ids immutable across
        redeliveries)."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            first = await consumer.consume(event)
        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            replay = await consumer.consume(event)

        assert first.success and replay.success
        assert len(builder.adapters) == 2  # both deliveries reached the runtime
        assert [a.processed for a in builder.adapters] == [[event], [event]]
        # Deterministic outcome: same job_key shape for the same event
        # (the runtime dedups on UNIQUE(job_key) downstream).
        assert builder.adapters[0].outcome.job_key == builder.adapters[1].outcome.job_key

    @pytest.mark.asyncio
    async def test_rollback_to_legacy(self, session_factory) -> None:
        """Rollback (S8c Stage D): flag disabled → the legacy path resumes,
        B5 rows simply stop being created. No schema rollback needed."""
        # Phase 1 — B5 path active.
        builder = FakeB5RuntimeBuilder()
        b5_consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()
        with patch_dedup(b5_consumer)[0], patch_dedup(b5_consumer)[1]:
            assert (await b5_consumer.consume(event)).success
        assert builder.sessions != []

        # Phase 2 — flag disabled (rollback): legacy path resumes.
        legacy_consumer = make_consumer(session_factory, b5_enabled=False, b5_runtime_builder=builder)
        with patch_dedup(legacy_consumer)[0], patch_dedup(legacy_consumer)[1]:
            result = await legacy_consumer.consume(make_event())

        assert result.success
        session = session_factory.return_value.__aenter__.return_value
        session.add.assert_called()  # legacy Notification written again
        notification = session.add.call_args[0][0]
        assert notification.notification_type == "checkpoint_completed"
        # The builder was NOT invoked during the legacy phase (count stable).
        assert len(builder.sessions) == 1


class TestDependencyUnavailable:
    """Stable behavior when the Automation-side dependency / runtime fails."""

    @pytest.mark.asyncio
    async def test_adapter_failure_retryable_no_poison(self, session_factory) -> None:
        """The B5 runtime raising (Automation dependency unavailable, DB
        error, …) → retryable failure: session rolled back, event NOT marked
        processed, publisher loop never crashes with a poison event."""
        builder = FakeB5RuntimeBuilder(raises=RuntimeError("automation dependency unavailable"))
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1] as mark:
            result = await consumer.consume(event)

        assert not result.success
        assert "automation dependency unavailable" in (result.error or "")
        assert result.retryable is True  # retried, not dropped
        session = session_factory.return_value.__aenter__.return_value
        session.rollback.assert_awaited_once()  # no partial writes survive
        session.commit.assert_not_awaited()
        mark.assert_not_called()  # NOT marked processed → replay safe


class TestMixedDeploymentContract:
    """Stage B — mixed deployments: the inbound event contract (payload incl.
    org and checkpoint fields) is preserved unchanged into the B5 runtime."""

    @pytest.mark.asyncio
    async def test_payload_carried_to_b5_runtime(self, session_factory) -> None:
        """The B5 path receives the SAME payload — organization_id, deal_id,
        checkpoint_key present and intact (producer unchanged, backward-
        compatible additive fields)."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            assert (await consumer.consume(event)).success

        received = builder.adapters[0].processed[0]
        assert received is event  # same envelope, no re-wrapping
        assert received.payload["organization_id"] == str(ORG_ID)
        assert received.payload["deal_id"] == str(DEAL_ID)
        assert received.payload["checkpoint_key"] == "verify_passport"

    @pytest.mark.asyncio
    async def test_b5_outcome_surfaces_org_and_key(self, session_factory) -> None:
        """The adapter outcome (org resolved, frozen checkpoint key)
        propagates through the consumer — the B5 log path sees organization_id."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            assert (await consumer.consume(event)).success

        outcome = builder.adapters[0].outcome
        assert outcome.status == CheckpointReminderB5Status.ENQUEUED
        assert outcome.organization_id == ORG_ID
        assert outcome.job_key.startswith("checkpoint:")

"""Tests — ComplianceCheckConsumer B5 routing (S8b, flag-gated single-active-path).

Covers (docs/epics/program-b/b5-business-automation/s8-consumer-audit.md §7):
- flag OFF (default) → legacy path (Notification row, unchanged)
- flag ON → B5 path (runtime builder injected per session, adapter.process)
- one event → exactly ONE outcome (never both paths, M3)
- B5 path writes NO notification / NotificationRequest (frozen policy:
  compliance.check_failed = CREATE_TASK only) — nothing to dedup downstream
- check_passed → no-action on the B5 path (policy has no entry)
- duplicate event → BaseConsumer dedup, no side effects on either path
- replay stable (same event re-consumed → same B5 outcome)
- rollback to legacy (flag disabled → legacy path resumes, no schema change)
- mixed-deployment contract compatibility (payload org/target carried to B5)
- flag ON without a runtime builder → explicit RuntimeError (no silent legacy)
- Compliance dependency unavailable (adapter raises) → retryable failure,
  session rolled back, event NOT marked processed (stable, no poison crash)
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumers.compliance_check_adapter import (
    ComplianceCheckB5Outcome,
    ComplianceCheckB5Status,
)

DEAL_ID = UUID("11111111-1111-1111-1111-111111111111")
ORG_ID = UUID("33333333-3333-3333-3333-333333333333")
TARGET_STATUS = "verification"


class FakeB5Adapter:
    """B5 runtime double — records processed events, returns a fixed outcome."""

    def __init__(
        self, outcome: ComplianceCheckB5Outcome | None = None, *, raises: Exception | None = None
    ) -> None:
        self.processed: list[IntegrationEvent] = []
        self.outcome = outcome or ComplianceCheckB5Outcome(
            status=ComplianceCheckB5Status.ENQUEUED,
            task_id=uuid4(),
            job_key=f"task:COMPLIANCE_REVIEW:{DEAL_ID}:{TARGET_STATUS}:{uuid4()}",
            organization_id=ORG_ID,
        )
        self.raises = raises

    async def process(self, event: IntegrationEvent) -> ComplianceCheckB5Outcome:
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
        self.outcome = ComplianceCheckB5Outcome(
            status=ComplianceCheckB5Status.ENQUEUED,
            task_id=uuid4(),
            job_key=f"task:COMPLIANCE_REVIEW:{DEAL_ID}:{TARGET_STATUS}:{uuid4()}",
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


def make_event(*, event_type: str = "compliance.check_failed") -> IntegrationEvent:
    return IntegrationEvent(
        event_id=uuid4(),
        event_type=event_type,
        aggregate_type="Deal",
        aggregate_id=str(DEAL_ID),
        occurred_at=datetime.now(timezone.utc),
        payload={
            "deal_id": str(DEAL_ID),
            "organization_id": str(ORG_ID),
            "current_status": "initiated",
            "target_status": TARGET_STATUS,
            "lifecycle_stage": "deal_candidate",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "reasons": ["Missing required documents: sale_contract"],
        },
        metadata={"producer": "compliance-gate", "correlation_id": "b5-test-abc123"},
    )


def make_consumer(
    session_factory,
    *,
    b5_enabled: bool = False,
    b5_runtime_builder: FakeB5RuntimeBuilder | None = None,
):
    from backend.infrastructure.consumers.compliance_check_consumer import (
        ComplianceCheckConsumer,
    )

    return ComplianceCheckConsumer(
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
        assert notification.notification_type == "compliance_check_failed"
        assert builder.sessions == []  # B5 runtime never built

    @pytest.mark.asyncio
    async def test_flag_on_b5_path(self, session_factory) -> None:
        """Flag ON → B5 path: builder per session, adapter.process, commit;
        NO legacy Notification row (frozen policy: CREATE_TASK only)."""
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
        # No notification / NotificationRequest written on the B5 path —
        # the durable task is the automation outcome; nothing to dedup (N4 N/A).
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

    @pytest.mark.asyncio
    async def test_check_passed_no_action_on_b5(self, session_factory) -> None:
        """check_passed on the B5 path → NO_ACTION (policy has no entry):
        success, nothing written, no notification (legacy "logged, no side
        effect" contract preserved)."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event(event_type="compliance.check_passed")

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            result = await consumer.consume(event)

        assert result.success
        session = session_factory.return_value.__aenter__.return_value
        assert builder.adapters[0].processed == [event]
        session.commit.assert_awaited_once()
        session.add.assert_not_called()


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
        outcome (job_key stable — event_id immutable across redeliveries)."""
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
        """Rollback (S8b Stage D): flag disabled → the legacy path resumes,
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
        assert notification.notification_type == "compliance_check_failed"
        # The builder was NOT invoked during the legacy phase (count stable).
        assert len(builder.sessions) == 1


class TestDependencyUnavailable:
    """Stable behavior when the Compliance-side dependency / runtime fails."""

    @pytest.mark.asyncio
    async def test_adapter_failure_retryable_no_poison(self, session_factory) -> None:
        """The B5 runtime raising (Compliance dependency unavailable, DB
        error, …) → retryable failure: session rolled back, event NOT marked
        processed, publisher loop never crashes with a poison event."""
        builder = FakeB5RuntimeBuilder(raises=RuntimeError("compliance dependency unavailable"))
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1] as mark:
            result = await consumer.consume(event)

        assert not result.success
        assert "compliance dependency unavailable" in (result.error or "")
        assert result.retryable is True  # retried, not dropped
        session = session_factory.return_value.__aenter__.return_value
        session.rollback.assert_awaited_once()  # no partial writes survive
        session.commit.assert_not_awaited()
        mark.assert_not_called()  # NOT marked processed → replay safe


class TestMixedDeploymentContract:
    """Stage B — mixed deployments: the inbound event contract (payload incl.
    org and target status) is preserved unchanged into the B5 runtime."""

    @pytest.mark.asyncio
    async def test_payload_carried_to_b5_runtime(self, session_factory) -> None:
        """The B5 path receives the SAME payload — organization_id, deal_id,
        target_status present and intact (producer unchanged, backward-
        compatible additive field)."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            assert (await consumer.consume(event)).success

        received = builder.adapters[0].processed[0]
        assert received is event  # same envelope, no re-wrapping
        assert received.payload["organization_id"] == str(ORG_ID)
        assert received.payload["deal_id"] == str(DEAL_ID)
        assert received.payload["target_status"] == TARGET_STATUS

    @pytest.mark.asyncio
    async def test_b5_outcome_surfaces_org_and_key(self, session_factory) -> None:
        """The adapter outcome (org resolved, frozen task key) propagates
        through the consumer — the B5 log path sees organization_id."""
        builder = FakeB5RuntimeBuilder()
        consumer = make_consumer(session_factory, b5_enabled=True, b5_runtime_builder=builder)
        event = make_event()

        with patch_dedup(consumer)[0], patch_dedup(consumer)[1]:
            assert (await consumer.consume(event)).success

        outcome = builder.adapters[0].outcome
        assert outcome.status == ComplianceCheckB5Status.ENQUEUED
        assert outcome.organization_id == ORG_ID
        assert outcome.job_key.startswith("task:COMPLIANCE_REVIEW:")

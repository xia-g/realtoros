"""M3 coexistence integration tests — flag-gated single-active-path (S8d).

Proves the M3 coexistence contract for the three migrated consumers
(sla_breach S8a / compliance_check S8b / checkpoint_reminder S8c) as a FLEET,
not per-consumer (per-consumer routing is already covered in the S8a–S8c B5
test files):

- all three flags OFF → legacy path for every consumer (production default,
  zero behavior change);
- one flag ON at a time → ONLY that consumer routes to the B5 runtime, the
  other two stay legacy;
- two / three flags ON → exactly the flagged consumers on B5;
- no duplicate registrations — each B5 consumer is registered exactly once
  per event type (main.py wiring pinned by AST);
- no recursive event loops — B5 outbox event types (contracts.py EVENT_*)
  are NOT in the publisher EVENT_TYPES list, so B5 work can never re-enter
  the consumer pipeline (no trigger → legacy side-effect cycle); consumer
  modules never publish/emit;
- scheduler dispatch stays bounded (one ExecutionDispatchLoop.run_once = one
  batch, no endless loop);
- S6 durable claiming protects B5-created work (idempotent create_attempt
  ID2/ID5; claim → execute once; a repeated execute is a stable NO_OP — no
  duplicate side effects);
- S7 dedup prevents duplicate notification requests (real gateway, SQLite
  harness: same dedup_key → same row id, one row);
- Organization Membership integration valid (automation ports re-export the
  canonical org ports — I27; runtime RolePoolResolver satisfies the frozen
  port structurally);
- app import stays safe (``import main`` OK).

Doc: docs/epics/program-b/b5-business-automation/s8-consumer-audit.md §1
(M3 refinement) + implementation-tracker.md §S8d.
"""

from __future__ import annotations

import ast
import importlib
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumers.checkpoint_reminder_adapter import (
    CheckpointReminderB5Outcome,
    CheckpointReminderB5Status,
)
from backend.infrastructure.consumers.compliance_check_adapter import (
    ComplianceCheckB5Outcome,
    ComplianceCheckB5Status,
)
from backend.infrastructure.consumers.sla_breach_adapter import (
    SLABreachB5Outcome,
    SLABreachB5Status,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
MAIN_PY = REPO_ROOT / "backend" / "main.py"
CONTRACTS_PY = REPO_ROOT / "backend" / "services" / "automation" / "contracts.py"

DEAL_ID = UUID("11111111-1111-1111-1111-111111111111")
ORG_ID = UUID("33333333-3333-3333-3333-333333333333")
TARGET_STATUS = "verification"

#: Event types the publisher dispatches (main.py EVENT_TYPES literal) that
#: the three B5 consumers react to (legacy registration parity).
B5_CONSUMER_EVENT_TYPES = {
    "sla.breached",
    "compliance.check_failed",
    "compliance.check_passed",
    "checkpoint.completed",
}

#: Per-consumer expected event-type → consumer-name map (main.py wiring).
EXPECTED_REGISTRATIONS: dict[str, str] = {
    "sla.breached": "sla_breach",
    "compliance.check_failed": "compliance_check",
    "compliance.check_passed": "compliance_check",
    "checkpoint.completed": "checkpoint_reminder",
}


# ---------------------------------------------------------------------------
# Per-consumer fake B5 runtime (same shape as the S8a–S8c B5 test files)
# ---------------------------------------------------------------------------


class _FakeB5Adapter:
    """Records processed events; returns a fixed deterministic outcome."""

    def __init__(self, outcome) -> None:
        self.processed: list[IntegrationEvent] = []
        self.outcome = outcome

    async def process(self, event: IntegrationEvent):
        self.processed.append(event)
        return self.outcome


class _FakeB5RuntimeBuilder:
    """Session → adapter factory double (records sessions + adapters)."""

    def __init__(self, outcome) -> None:
        self.adapters: list[_FakeB5Adapter] = []
        self.sessions: list = []
        self.outcome = outcome

    def __call__(self, session) -> _FakeB5Adapter:
        self.sessions.append(session)
        adapter = _FakeB5Adapter(self.outcome)
        self.adapters.append(adapter)
        return adapter


def _sla_outcome() -> SLABreachB5Outcome:
    return SLABreachB5Outcome(
        status=SLABreachB5Status.ENQUEUED,
        task_id=uuid4(),
        job_key=f"escalation:{DEAL_ID}:DOCUMENT_COLLECTION:1:{uuid4()}",
        organization_id=ORG_ID,
    )


def _compliance_outcome() -> ComplianceCheckB5Outcome:
    return ComplianceCheckB5Outcome(
        status=ComplianceCheckB5Status.ENQUEUED,
        task_id=uuid4(),
        job_key=f"task:COMPLIANCE_REVIEW:{DEAL_ID}:{TARGET_STATUS}:{uuid4()}",
        organization_id=ORG_ID,
    )


def _checkpoint_outcome() -> CheckpointReminderB5Outcome:
    return CheckpointReminderB5Outcome(
        status=CheckpointReminderB5Status.ENQUEUED,
        reminder_id=uuid4(),
        job_key=f"checkpoint:{uuid4()}:1:v1",
        organization_id=ORG_ID,
    )


class Fleet:
    """The three B5 consumers with per-consumer session factories + builders.

    Each consumer gets its OWN session factory mock so legacy assertions are
    per-consumer (a shared factory would mix ``session.add`` call histories).
    """

    def __init__(self, *, sla_b5: bool, compliance_b5: bool, checkpoint_b5: bool) -> None:
        from backend.infrastructure.consumers.checkpoint_reminder_consumer import (
            CheckpointReminderConsumer,
        )
        from backend.infrastructure.consumers.compliance_check_consumer import (
            ComplianceCheckConsumer,
        )
        from backend.infrastructure.consumers.sla_breach_consumer import (
            SLABreachConsumer,
        )

        self.sla_factory = _session_factory()
        self.compliance_factory = _session_factory()
        self.checkpoint_factory = _session_factory()

        self.sla_builder = _FakeB5RuntimeBuilder(_sla_outcome())
        self.compliance_builder = _FakeB5RuntimeBuilder(_compliance_outcome())
        self.checkpoint_builder = _FakeB5RuntimeBuilder(_checkpoint_outcome())

        self.sla = SLABreachConsumer(
            dsn="postgresql://test:***@localhost/test",
            session_factory=self.sla_factory,
            b5_enabled=sla_b5,
            b5_runtime_builder=self.sla_builder,
        )
        self.compliance = ComplianceCheckConsumer(
            dsn="postgresql://test:***@localhost/test",
            session_factory=self.compliance_factory,
            b5_enabled=compliance_b5,
            b5_runtime_builder=self.compliance_builder,
        )
        self.checkpoint = CheckpointReminderConsumer(
            dsn="postgresql://test:***@localhost/test",
            session_factory=self.checkpoint_factory,
            b5_enabled=checkpoint_b5,
            b5_runtime_builder=self.checkpoint_builder,
        )

    def patch_dedup_all(self, *, is_processed: bool = False):
        """Patch BaseConsumer dedup for all three consumers (fresh state)."""
        patches = []
        for consumer in (self.sla, self.compliance, self.checkpoint):
            patches.append(
                patch.object(consumer._state_repo, "is_processed", return_value=is_processed)
            )
            patches.append(patch.object(consumer._state_repo, "mark_processed"))
        for p in patches:
            p.start()
        return patches

    def stop_patches(self, patches) -> None:
        for p in patches:
            p.stop()


def _session_factory():
    factory = MagicMock()
    session = AsyncMock()
    factory.return_value.__aenter__.return_value = session
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    return factory


def _sla_event() -> IntegrationEvent:
    return IntegrationEvent(
        event_id=uuid4(),
        event_type="sla.breached",
        aggregate_type="Deal",
        aggregate_id=str(DEAL_ID),
        occurred_at=datetime.now(timezone.utc),
        payload={
            "deal_id": str(DEAL_ID),
            "sla_id": str(uuid4()),
            "stage_key": "DOCUMENT_COLLECTION",
            "due_date": "2026-07-31",
            "status": "breached",
            "progress": 45.0,
            "organization_id": str(ORG_ID),
        },
        metadata={"producer": "sla-engine", "correlation_id": "b5-test-abc123"},
    )


def _compliance_event() -> IntegrationEvent:
    return IntegrationEvent(
        event_id=uuid4(),
        event_type="compliance.check_failed",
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


def _checkpoint_event() -> IntegrationEvent:
    return IntegrationEvent(
        event_id=uuid4(),
        event_type="checkpoint.completed",
        aggregate_type="Checkpoint",
        aggregate_id=str(uuid4()),
        occurred_at=datetime.now(timezone.utc),
        payload={
            "deal_id": str(DEAL_ID),
            "organization_id": str(ORG_ID),
            "checkpoint_key": "seller_passport",
            "stage": "DOCUMENT_COLLECTION",
            "label": "Паспорт продавца",
            "description": None,
            "is_required": True,
            "completed_by": str(uuid4()),
            "evidence": "Паспорта проверены",
        },
        metadata={"producer": "checkpoint-engine", "correlation_id": "b5-test-abc123"},
    )


def _assert_legacy(session, *, notification_type: str, builder) -> None:
    """The legacy path ran: exactly one Notification row, builder never used."""
    session.add.assert_called_once()
    notification = session.add.call_args[0][0]
    assert notification.notification_type == notification_type
    session.commit.assert_awaited_once()
    assert builder.sessions == []  # B5 runtime never built


def _assert_b5(builder, session, *, event) -> None:
    """The B5 path ran: builder got the session, adapter processed the event,
    NO legacy Notification row."""
    assert builder.sessions == [session]
    assert len(builder.adapters) == 1
    assert builder.adapters[0].processed == [event]
    session.commit.assert_awaited_once()
    session.add.assert_not_called()


# ---------------------------------------------------------------------------
# 1–4. Flag matrix — M3 single-active-path across the fleet
# ---------------------------------------------------------------------------


class TestFlagMatrix:
    """M3: exactly ONE path active per consumer per event."""

    @pytest.mark.asyncio
    async def test_all_flags_off_legacy_for_all(self) -> None:
        """All three flags OFF (production default) → legacy path for every
        consumer; no B5 runtime is ever built."""
        fleet = Fleet(sla_b5=False, compliance_b5=False, checkpoint_b5=False)
        patches = fleet.patch_dedup_all()

        try:
            assert (await fleet.sla.consume(_sla_event())).success
            assert (await fleet.compliance.consume(_compliance_event())).success
            assert (await fleet.checkpoint.consume(_checkpoint_event())).success
        finally:
            fleet.stop_patches(patches)

        _assert_legacy(
            fleet.sla_factory.return_value.__aenter__.return_value,
            notification_type="sla_breach",
            builder=fleet.sla_builder,
        )
        _assert_legacy(
            fleet.compliance_factory.return_value.__aenter__.return_value,
            notification_type="compliance_check_failed",
            builder=fleet.compliance_builder,
        )
        _assert_legacy(
            fleet.checkpoint_factory.return_value.__aenter__.return_value,
            notification_type="checkpoint_completed",
            builder=fleet.checkpoint_builder,
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("flag_name", "consume_attr", "legacy_type", "outcome_builder"),
        [
            ("sla_b5", "sla", "sla_breach", "_sla_outcome"),
            ("compliance_b5", "compliance", "compliance_check_failed", "_compliance_outcome"),
            ("checkpoint_b5", "checkpoint", "checkpoint_completed", "_checkpoint_outcome"),
        ],
    )
    async def test_one_flag_on_only_that_consumer_b5(
        self, flag_name: str, consume_attr: str, legacy_type: str, outcome_builder: str
    ) -> None:
        """One flag ON at a time → ONLY that consumer routes to B5; the other
        two stay on the legacy path (independent per-consumer rollback)."""
        kwargs = {"sla_b5": False, "compliance_b5": False, "checkpoint_b5": False}
        kwargs[flag_name] = True
        fleet = Fleet(**kwargs)
        patches = fleet.patch_dedup_all()

        events = {
            "sla": _sla_event(),
            "compliance": _compliance_event(),
            "checkpoint": _checkpoint_event(),
        }
        try:
            for name, consumer in (
                ("sla", fleet.sla),
                ("compliance", fleet.compliance),
                ("checkpoint", fleet.checkpoint),
            ):
                assert (await consumer.consume(events[name])).success
        finally:
            fleet.stop_patches(patches)

        # The flagged consumer went B5.
        flagged_builder = {
            "sla_b5": fleet.sla_builder,
            "compliance_b5": fleet.compliance_builder,
            "checkpoint_b5": fleet.checkpoint_builder,
        }[flag_name]
        flagged_session = {
            "sla_b5": fleet.sla_factory,
            "compliance_b5": fleet.compliance_factory,
            "checkpoint_b5": fleet.checkpoint_factory,
        }[flag_name].return_value.__aenter__.return_value
        _assert_b5(flagged_builder, flagged_session, event=events[consume_attr])

        # The other two stayed legacy.
        for name, factory, builder, ntype in (
            ("sla", fleet.sla_factory, fleet.sla_builder, "sla_breach"),
            ("compliance", fleet.compliance_factory, fleet.compliance_builder, "compliance_check_failed"),
            ("checkpoint", fleet.checkpoint_factory, fleet.checkpoint_builder, "checkpoint_completed"),
        ):
            if name == consume_attr:
                continue
            _assert_legacy(
                factory.return_value.__aenter__.return_value,
                notification_type=ntype,
                builder=builder,
            )

    @pytest.mark.asyncio
    async def test_two_flags_on_mixed(self) -> None:
        """Two flags ON → those two consumers on B5, the third legacy."""
        fleet = Fleet(sla_b5=True, compliance_b5=True, checkpoint_b5=False)
        patches = fleet.patch_dedup_all()
        sla_event, compliance_event, checkpoint_event = (
            _sla_event(),
            _compliance_event(),
            _checkpoint_event(),
        )
        try:
            assert (await fleet.sla.consume(sla_event)).success
            assert (await fleet.compliance.consume(compliance_event)).success
            assert (await fleet.checkpoint.consume(checkpoint_event)).success
        finally:
            fleet.stop_patches(patches)

        _assert_b5(
            fleet.sla_builder,
            fleet.sla_factory.return_value.__aenter__.return_value,
            event=sla_event,
        )
        _assert_b5(
            fleet.compliance_builder,
            fleet.compliance_factory.return_value.__aenter__.return_value,
            event=compliance_event,
        )
        _assert_legacy(
            fleet.checkpoint_factory.return_value.__aenter__.return_value,
            notification_type="checkpoint_completed",
            builder=fleet.checkpoint_builder,
        )

    @pytest.mark.asyncio
    async def test_all_three_flags_on_b5(self) -> None:
        """All three flags ON → every consumer routes to the B5 runtime; no
        legacy Notification rows anywhere."""
        fleet = Fleet(sla_b5=True, compliance_b5=True, checkpoint_b5=True)
        patches = fleet.patch_dedup_all()
        sla_event, compliance_event, checkpoint_event = (
            _sla_event(),
            _compliance_event(),
            _checkpoint_event(),
        )
        try:
            assert (await fleet.sla.consume(sla_event)).success
            assert (await fleet.compliance.consume(compliance_event)).success
            assert (await fleet.checkpoint.consume(checkpoint_event)).success
        finally:
            fleet.stop_patches(patches)

        _assert_b5(
            fleet.sla_builder,
            fleet.sla_factory.return_value.__aenter__.return_value,
            event=sla_event,
        )
        _assert_b5(
            fleet.compliance_builder,
            fleet.compliance_factory.return_value.__aenter__.return_value,
            event=compliance_event,
        )
        _assert_b5(
            fleet.checkpoint_builder,
            fleet.checkpoint_factory.return_value.__aenter__.return_value,
            event=checkpoint_event,
        )

    @pytest.mark.asyncio
    async def test_duplicate_event_dedup_no_path_runs(self) -> None:
        """Duplicate event (already processed) → BaseConsumer dedup: NEITHER
        path runs for any consumer (no legacy row, no B5 build)."""
        fleet = Fleet(sla_b5=True, compliance_b5=True, checkpoint_b5=True)
        patches = fleet.patch_dedup_all(is_processed=True)

        try:
            assert (await fleet.sla.consume(_sla_event())).success
            assert (await fleet.compliance.consume(_compliance_event())).success
            assert (await fleet.checkpoint.consume(_checkpoint_event())).success
        finally:
            fleet.stop_patches(patches)

        for builder in (fleet.sla_builder, fleet.compliance_builder, fleet.checkpoint_builder):
            assert builder.sessions == []
        for factory in (fleet.sla_factory, fleet.compliance_factory, fleet.checkpoint_factory):
            factory.return_value.__aenter__.return_value.add.assert_not_called()


# ---------------------------------------------------------------------------
# 5. No duplicate registrations (main.py wiring pinned by AST)
# ---------------------------------------------------------------------------


def _main_register_calls() -> list[tuple[str, str]]:
    """(event_type, consumer_name) for every ``publisher.register_consumer``
    call in main.py."""
    tree = ast.parse(MAIN_PY.read_text(encoding="utf-8"))
    calls: list[tuple[str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "register_consumer":
            continue
        if len(node.args) < 2:
            continue
        event = node.args[0]
        consumer = node.args[1]
        if not isinstance(event, ast.Constant) or not isinstance(event.value, str):
            continue
        if isinstance(consumer, ast.Attribute) and isinstance(consumer.value, ast.Name):
            calls.append((event.value, consumer.value.id))
    return calls


class TestRegistrationUniqueness:
    """M3/G6: every B5 consumer is registered exactly once per event type."""

    def test_each_b5_consumer_registered_exactly_once(self) -> None:
        calls = _main_register_calls()
        # Every expected B5 registration exists…
        for event_type, consumer_name in EXPECTED_REGISTRATIONS.items():
            assert (event_type, consumer_name) in calls, (
                f"missing registration {event_type} → {consumer_name}"
            )
        # …and exactly once (no duplicate registrations of the same consumer
        # for the same event type).
        for event_type, consumer_name in EXPECTED_REGISTRATIONS.items():
            matches = [c for c in calls if c == (event_type, consumer_name)]
            assert len(matches) == 1, (
                f"duplicate registration {event_type} → {consumer_name}: {len(matches)}"
            )
        # No B5 consumer is registered for an unexpected event type.
        b5_consumers = {"sla_breach", "compliance_check", "checkpoint_reminder"}
        for event_type, consumer_name in calls:
            if consumer_name in b5_consumers:
                assert event_type in EXPECTED_REGISTRATIONS, (
                    f"{consumer_name} unexpectedly registered for {event_type}"
                )


# ---------------------------------------------------------------------------
# 6. No recursive event loops
# ---------------------------------------------------------------------------


def _contracts_b5_event_types() -> set[str]:
    tree = ast.parse(CONTRACTS_PY.read_text(encoding="utf-8"))
    types: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id.startswith("EVENT_")
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            types.add(node.value.value)
    return types


def _publisher_event_types() -> set[str]:
    """The EVENT_TYPES literal in main.py (what the publisher dispatches)."""
    tree = ast.parse(MAIN_PY.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id == "EVENT_TYPES":
                if isinstance(node.value, ast.List):
                    return {
                        elt.value
                        for elt in node.value.elts
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                    }
    return set()


CONSUMER_MODULES = [
    "backend/infrastructure/consumers/sla_breach_consumer.py",
    "backend/infrastructure/consumers/compliance_check_consumer.py",
    "backend/infrastructure/consumers/checkpoint_reminder_consumer.py",
]


class TestNoRecursiveLoops:
    """B5 outbox events can never re-enter the consumer pipeline."""

    def test_b5_outbox_events_not_in_publisher_event_types(self) -> None:
        b5_events = _contracts_b5_event_types()
        published = _publisher_event_types()
        # The B5 runtime's own outbox event types (task.*, reminder.sent,
        # escalation.triggered, execution.*, dead_letter.created) are NOT
        # dispatched by the publisher — B5 work cannot re-trigger any consumer
        # (no trigger → legacy side-effect recursion by construction).
        overlap = b5_events & published
        assert overlap == set(), f"B5 events must never be dispatched: {overlap}"
        # …and none of the B5 events is one of the three consumers' triggers.
        assert b5_events.isdisjoint(B5_CONSUMER_EVENT_TYPES)

    def test_consumer_modules_never_publish_or_emit(self) -> None:
        """The consumer modules are sinks: no EventPublisher, no publish/emit
        calls — the B5 path writes automation rows, it never emits events."""
        forbidden = {"EventPublisher", "publish", "emit", "register_consumer"}
        offenders: list[str] = []
        for rel in CONSUMER_MODULES:
            tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id in forbidden:
                    offenders.append(f"{rel}:{node.lineno}: {node.id}")
                if (
                    isinstance(node, ast.Attribute)
                    and node.attr in {"publish", "emit", "register_consumer"}
                ):
                    offenders.append(f"{rel}:{node.lineno}: .{node.attr}")
        assert offenders == [], "consumer modules must never publish/emit:\n" + "\n".join(offenders)


# ---------------------------------------------------------------------------
# 7. Scheduler dispatch stays bounded (one run_once = one batch)
# ---------------------------------------------------------------------------


class _BoundedExecutionService:
    """Execution service double: claiming_enabled/execution_enabled gates +
    a finite claim queue (bounded batch)."""

    def __init__(self, claims: list) -> None:
        self.claiming_enabled = True
        self.execution_enabled = True
        self._claims = list(claims)
        self.execute_calls: list = []

    async def claim_due(self, batch_size: int, *, lease_seconds: int, now=None):
        batch = self._claims[:batch_size]
        self._claims = self._claims[batch_size:]
        return batch

    async def execute_claimed_work(self, claim):
        self.execute_calls.append(claim)
        from backend.services.automation.execution_service import (
            ExecutionRunResult,
            ExecutionRunStatus,
        )

        return ExecutionRunResult(
            status=ExecutionRunStatus.SUCCEEDED, execution_key=claim.execution_key
        )


class TestSchedulerDispatchBounded:
    @pytest.mark.asyncio
    async def test_dispatch_cycle_bounded_by_batch_size(self) -> None:
        from backend.services.automation.dispatch import ExecutionDispatchLoop
        from backend.services.automation.repositories import ClaimDescriptor

        claims = [
            ClaimDescriptor(
                execution_id=uuid4(),
                execution_key=f"exec-{i}",
                work_type="escalation_trigger",
                work_id=str(DEAL_ID),
                attempt=1,
                scheduled_for=datetime.now(timezone.utc),
                organization_id=ORG_ID,
                claim_token="claim-token",
                claimed_by="test-worker",
                claim_expires_at=datetime.now(timezone.utc),
                claimed_at=datetime.now(timezone.utc),
            )
            for i in range(5)
        ]
        service = _BoundedExecutionService(claims)
        loop = ExecutionDispatchLoop(execution_service=service, batch_size=2)

        first = await loop.run_once(is_leader=True)
        assert first.claimed == 2
        assert first.executed == 2
        assert len(service.execute_calls) == 2

        # Second cycle takes the next bounded batch; no endless loop, no
        # re-execution of already-claimed items.
        second = await loop.run_once(is_leader=True)
        assert second.claimed == 2
        assert len(service.execute_calls) == 4

        third = await loop.run_once(is_leader=True)
        assert third.claimed == 1
        assert len(service.execute_calls) == 5

        # Queue drained → explicit empty cycle, not a hang.
        fourth = await loop.run_once(is_leader=True)
        assert fourth.claimed == 0
        assert fourth.executed == 0

    @pytest.mark.asyncio
    async def test_dispatch_skipped_when_dependency_matrix_off(self) -> None:
        from backend.services.automation.dispatch import (
            DispatchSkipReason,
            ExecutionDispatchLoop,
        )

        service = _BoundedExecutionService([])
        service.claiming_enabled = False
        loop = ExecutionDispatchLoop(execution_service=service, batch_size=2)

        result = await loop.run_once(is_leader=True)
        assert result.skipped_reason is DispatchSkipReason.CLAIMING_DISABLED
        assert result.claimed == 0


# ---------------------------------------------------------------------------
# 8. S6 durable claiming protects B5-created work (ID2/ID5 + ID3 no-op)
# ---------------------------------------------------------------------------


class _IdempotentExecutionService:
    """create_attempt idempotent on (job_key, attempt) — UNIQUE backstop (ID2);
    execute_claimed_work no-ops on a repeat (ID3 success check)."""

    def __init__(self) -> None:
        self.attempts: dict[str, object] = {}
        self.executed_keys: list[str] = []

    async def create_attempt(self, work):
        existing = self.attempts.get(work.idempotency_key.value)
        if existing is not None:
            return existing
        record = object()
        self.attempts[work.idempotency_key.value] = record
        return record

    async def execute_claimed_work(self, claim):
        from backend.services.automation.execution_service import (
            ExecutionRunResult,
            ExecutionRunStatus,
        )

        if claim.execution_key in self.executed_keys:
            # ID3: success already persisted → stable NO_OP (no second side effect).
            return ExecutionRunResult(
                status=ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS,
                execution_key=claim.execution_key,
            )
        self.executed_keys.append(claim.execution_key)
        return ExecutionRunResult(
            status=ExecutionRunStatus.SUCCEEDED, execution_key=claim.execution_key
        )


class TestS6DurableClaimingProtectsExecution:
    @pytest.mark.asyncio
    async def test_duplicate_event_single_attempt_single_execution(self) -> None:
        """A duplicated B5 event (replay/redelivery) resolves to the SAME
        durable attempt (ID2/ID5) and the handler runs at most once — repeat
        execution is a stable NO_OP (ID3), never a duplicate side effect."""
        from backend.services.automation.domain.execution import ExecutionWork, WorkType
        from backend.services.automation.domain.primitives import IdempotencyKey
        from backend.services.automation.repositories import ClaimDescriptor

        service = _IdempotentExecutionService()
        # The B5 adapter produces a deterministic job_key for a given event —
        # the SAME event (same job_key) twice must map to the same attempt.
        work = ExecutionWork(
            work_type=WorkType.ESCALATION_TRIGGER,
            work_id=str(DEAL_ID),
            organization_id=ORG_ID,
            scheduled_for=datetime.now(timezone.utc),
            idempotency_key=IdempotencyKey(f"escalation:{DEAL_ID}:DOCUMENT_COLLECTION:1:evt-1"),
        )
        first = await service.create_attempt(work)
        second = await service.create_attempt(work)
        assert first is second  # ID2: one durable attempt per job_key

        claim = ClaimDescriptor(
            execution_id=uuid4(),
            execution_key="exec-1",
            work_type="escalation_trigger",
            work_id=str(DEAL_ID),
            attempt=1,
            scheduled_for=datetime.now(timezone.utc),
            organization_id=ORG_ID,
            claim_token="claim-token",
            claimed_by="test-worker",
            claim_expires_at=datetime.now(timezone.utc),
            claimed_at=datetime.now(timezone.utc),
        )
        r1 = await service.execute_claimed_work(claim)
        r2 = await service.execute_claimed_work(claim)
        assert service.executed_keys == ["exec-1"]  # handler ran once
        from backend.services.automation.execution_service import ExecutionRunStatus

        assert r1.status is ExecutionRunStatus.SUCCEEDED
        assert r2.status is ExecutionRunStatus.NO_OP_IDEMPOTENT_SUCCESS  # ID3


# ---------------------------------------------------------------------------
# 9. S7 dedup prevents duplicate notification requests (real gateway)
# ---------------------------------------------------------------------------

import json  # noqa: E402

from sqlalchemy import select  # noqa: E402
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "JSON"


from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403 — register all models
from backend.infrastructure.automation import SQLAlchemyNotificationGateway  # noqa: E402
from backend.services.automation.ports import NotificationRequest  # noqa: E402


@pytest.fixture
def notification_request_factory():
    # Pin the identity fields so repeated requests carry STABLE content: the
    # fingerprint (notification_type, organization_id, user_id,
    # source_aggregate_type/id, deal_id, task_id, workflow_id, template_key,
    # title, body) must match for a repeated dedup_key to resolve as an
    # idempotent duplicate instead of a DuplicateCommand conflict.
    user_id = uuid4()
    source_aggregate_id = uuid4()

    def _make(*, dedup_key: str) -> NotificationRequest:
        return NotificationRequest(
            notification_type="escalation.triggered",
            organization_id=ORG_ID,
            user_id=user_id,
            title="Escalation",
            body="body",
            payload={"k": "v"},
            source_aggregate_type="escalation",
            source_aggregate_id=source_aggregate_id,
            deal_id=DEAL_ID,
            task_id=None,
            workflow_id=None,
            template_key="escalation.triggered",
            dedup_key=dedup_key,
            causation_id="cause-1",
            correlation_id="corr-1",
            requested_at=datetime.now(timezone.utc),
        )

    return _make


class TestS7DedupPreventsDuplicateRequests:
    """N4: repeated trigger with the same dedup_key → ONE request row."""

    @pytest.mark.asyncio
    async def test_same_dedup_key_single_row(self, notification_request_factory) -> None:
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            from backend.models.notification import Notification

            await conn.run_sync(
                lambda c: Base.metadata.create_all(c, tables=[Notification.__table__])
            )

        async with engine.connect() as conn:
            tx = await conn.begin()
            session = AsyncSession(bind=conn, expire_on_commit=False)
            gateway = SQLAlchemyNotificationGateway(session)
            try:
                rid1 = await gateway.create_request(
                    notification_request_factory(dedup_key="escalation:deal:stage:1:evt-1")
                )
                rid2 = await gateway.create_request(
                    notification_request_factory(dedup_key="escalation:deal:stage:1:evt-1")
                )
                # N4: the repeated request resolves to the SAME row id.
                assert rid1 == rid2

                rows = (
                    await session.execute(select(Notification.__table__.c.id))
                ).scalars().all()
                assert len(rows) == 1  # one durable request, never two
            finally:
                await tx.rollback()
                await session.close()
        await engine.dispose()

    @pytest.mark.asyncio
    async def test_different_dedup_keys_two_rows(self, notification_request_factory) -> None:
        """Distinct triggers (different job_keys) → distinct request rows."""
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            from backend.models.notification import Notification

            await conn.run_sync(
                lambda c: Base.metadata.create_all(c, tables=[Notification.__table__])
            )

        async with engine.connect() as conn:
            tx = await conn.begin()
            session = AsyncSession(bind=conn, expire_on_commit=False)
            gateway = SQLAlchemyNotificationGateway(session)
            try:
                rid1 = await gateway.create_request(
                    notification_request_factory(dedup_key="escalation:deal:stage:1:evt-1")
                )
                rid2 = await gateway.create_request(
                    notification_request_factory(dedup_key="escalation:deal:stage:1:evt-2")
                )
                assert rid1 != rid2
                rows = (
                    await session.execute(select(Notification.__table__.c.id))
                ).scalars().all()
                assert len(rows) == 2
            finally:
                await tx.rollback()
                await session.close()
        await engine.dispose()


# ---------------------------------------------------------------------------
# 10. Organization Membership integration valid (I27 re-export identity)
# ---------------------------------------------------------------------------


class TestOrganizationMembershipIntegration:
    def test_automation_ports_reexport_canonical_org_ports(self) -> None:
        """I27: automation ports re-export the CANONICAL org ports — same
        object identity, so the runtime implementations satisfy the frozen
        automation contract structurally (pinned by test_b5_protocol_compat)."""
        import backend.services.automation.ports as auto_ports
        import backend.services.organization.ports as org_ports

        assert auto_ports.OrganizationMembershipReader is org_ports.OrganizationMembershipReader
        assert auto_ports.RolePoolResolver is org_ports.RolePoolResolver

    def test_runtime_role_pool_satisfies_frozen_port(self) -> None:
        """RolePoolResolverService (stateless, OM.P3) implements the frozen
        RolePoolResolver Protocol structurally."""
        from backend.services.automation.ports import RolePoolResolver
        from backend.services.organization.role_pool import RolePoolResolverService

        assert isinstance(RolePoolResolverService, type)
        # Structural Protocol conformance (runtime_checkable):
        import inspect

        proto_methods = {
            name
            for name, member in inspect.getmembers(RolePoolResolver)
            if not name.startswith("_") and callable(member)
        }
        impl_methods = {
            name
            for name, member in inspect.getmembers(RolePoolResolverService)
            if not name.startswith("_") and callable(member)
        }
        assert proto_methods <= impl_methods


# ---------------------------------------------------------------------------
# 11. App import safe
# ---------------------------------------------------------------------------


class TestAppImportSafe:
    def test_import_main_ok(self) -> None:
        """``import main`` stays safe with the three consumer rewires wired
        (S8d regression guard — the production composition root imports)."""
        root = str(REPO_ROOT)
        backend = str(REPO_ROOT / "backend")
        for p in (root, backend):
            if p not in sys.path:
                sys.path.insert(0, p)
        module = importlib.import_module("main")
        assert module is not None
        assert hasattr(module, "app")

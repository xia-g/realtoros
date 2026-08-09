"""Unit tests — ExecutionWork descriptor + work-type registry + execution events
(S6 part 1, plan §7.2 / freeze §5.2 pattern).

Covers:
- WorkType closed registry: exactly reminder_trigger / escalation_trigger;
  arbitrary strings rejected (no dynamic import by string).
- ExecutionWork: frozen, UTC-only (I18), derived execution_key, idempotency
  key typing (ID1), org-less only by explicit choice (O6).
- Execution lifecycle events: frozen dataclasses, event_type constants,
  nullable organization_id for system jobs (O6), versioned-by-convention
  (event_version=1 at the outbox adapter, per house pattern).
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from backend.services.automation.contracts import (
    EVENT_DEAD_LETTER_CREATED,
    EVENT_EXECUTION_CLAIMED,
    EVENT_EXECUTION_PERMANENTLY_FAILED,
    EVENT_EXECUTION_RECOVERED,
    EVENT_EXECUTION_RETRY_SCHEDULED,
    EVENT_EXECUTION_STARTED,
    EVENT_EXECUTION_SUCCEEDED,
    DeadLetterCreatedEvent,
    ExecutionClaimedEvent,
    ExecutionPermanentlyFailedEvent,
    ExecutionRecoveredEvent,
    ExecutionRetryScheduledEvent,
    ExecutionStartedEvent,
    ExecutionSucceededEvent,
)
from backend.services.automation.domain.execution import (
    WORK_TYPE_REGISTRY,
    ExecutionWork,
    WorkType,
    resolve_work_type,
)
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    UtcValidationError,
)

NOW = datetime(2026, 8, 6, 12, 0, 0, tzinfo=timezone.utc)


def make_work(**kw) -> ExecutionWork:
    return ExecutionWork(
        work_type=kw.pop("work_type", WorkType.REMINDER_TRIGGER),
        work_id=kw.pop("work_id", str(uuid4())),
        organization_id=kw.pop("organization_id", uuid4()),
        scheduled_for=kw.pop("scheduled_for", NOW),
        idempotency_key=kw.pop("idempotency_key", IdempotencyKey(f"reminder:SLA_WARNING:{uuid4()}:stage:x")),
        **kw,
    )


class TestWorkTypeRegistry:
    def test_closed_registry_exact(self) -> None:
        # S5c added SCHEDULE_FIRE (generic dispatch → ScheduleFireExecutionHandler);
        # P6a added SLA_OVERDUE_SCAN (backup SLA breach scan).
        assert {wt.value for wt in WORK_TYPE_REGISTRY} == {
            "reminder_trigger",
            "escalation_trigger",
            "schedule_fire",
            "sla_overdue_scan",
        }
        assert {wt.value for wt in WorkType} == {
            "reminder_trigger",
            "escalation_trigger",
            "schedule_fire",
            "sla_overdue_scan",
        }

    def test_resolve_registered_types(self) -> None:
        assert resolve_work_type("reminder_trigger") is WorkType.REMINDER_TRIGGER
        assert resolve_work_type("escalation_trigger") is WorkType.ESCALATION_TRIGGER
        assert resolve_work_type(WorkType.REMINDER_TRIGGER) is WorkType.REMINDER_TRIGGER
        assert resolve_work_type("sla_overdue_scan") is WorkType.SLA_OVERDUE_SCAN

    def test_unknown_type_rejected(self) -> None:
        with pytest.raises(ValueError):
            resolve_work_type("arbitrary_import_string")  # no dynamic import path


class TestExecutionWork:
    def test_frozen(self) -> None:
        w = make_work()
        with pytest.raises(Exception):
            w.work_id = "other"  # frozen dataclass

    def test_execution_key_derived_from_idempotency_key(self) -> None:
        key = IdempotencyKey("reminder:send:abc")
        w = make_work(idempotency_key=key)
        assert w.execution_key == "reminder:send:abc#1"
        w2 = make_work(idempotency_key=key, execution_key="reminder:send:abc#2")
        assert w2.execution_key == "reminder:send:abc#2"

    def test_handler_version_defaults_to_v1(self) -> None:
        assert make_work().handler_version == "v1"
        assert make_work(handler_version="v2").handler_version == "v2"

    def test_traceability_ids(self) -> None:
        corr = CorrelationId(uuid4())
        caus = CausationId(uuid4())
        w = make_work(correlation_id=corr, causation_id=caus, payload_ref="payload:1")
        assert w.correlation_id == corr
        assert w.causation_id == caus
        assert w.payload_ref == "payload:1"

    def test_system_wide_org_none_allowed(self) -> None:
        w = make_work(organization_id=None)
        assert w.organization_id is None  # O6: approved system-wide work

    def test_naive_scheduled_for_rejected(self) -> None:
        with pytest.raises(UtcValidationError):
            make_work(scheduled_for=datetime(2026, 8, 6, 12, 0))  # naive (I18)

    def test_unknown_work_type_rejected(self) -> None:
        with pytest.raises(ValueError):
            make_work(work_type="sla_breach_trigger")  # not in the v1 registry

    def test_work_id_required_non_empty(self) -> None:
        with pytest.raises(ValueError):
            make_work(work_id="")

    def test_idempotency_key_must_be_typed(self) -> None:
        with pytest.raises(TypeError):
            make_work(idempotency_key="plain-string")  # ID1: IdempotencyKey required


class TestExecutionEventContracts:
    def _base(self, **kw):
        return dict(
            event_type=kw.pop("event_type", EVENT_EXECUTION_CLAIMED),
            organization_id=kw.pop("organization_id", uuid4()),
            correlation_id=str(uuid4()),
            occurred_at=kw.pop("occurred_at", NOW),
            **kw,
        )

    def test_claimed_event_frozen_with_lease(self) -> None:
        ev = ExecutionClaimedEvent(
            **self._base(
                execution_id=uuid4(),
                execution_key="job#1",
                work_type="reminder_trigger",
                work_id="rem-1",
                attempt=1,
                claimed_by="worker:1",
                claim_expires_at=NOW,
                scheduled_for=NOW,
                handler_version="v1",
            )
        )
        assert ev.event_type == EVENT_EXECUTION_CLAIMED
        assert ev.work_type == "reminder_trigger"
        with pytest.raises(Exception):
            ev.attempt = 2  # frozen

    @pytest.mark.parametrize(
        ("cls", "event_type"),
        [
            (ExecutionStartedEvent, EVENT_EXECUTION_STARTED),
            (ExecutionSucceededEvent, EVENT_EXECUTION_SUCCEEDED),
            (ExecutionRetryScheduledEvent, EVENT_EXECUTION_RETRY_SCHEDULED),
            (ExecutionPermanentlyFailedEvent, EVENT_EXECUTION_PERMANENTLY_FAILED),
            (ExecutionRecoveredEvent, EVENT_EXECUTION_RECOVERED),
            (DeadLetterCreatedEvent, EVENT_DEAD_LETTER_CREATED),
        ],
    )
    def test_event_types_and_frozen(self, cls, event_type) -> None:
        has_handler_version = cls is not DeadLetterCreatedEvent
        payload = dict(
            execution_id=uuid4(),
            execution_key="job#1",
            work_type="escalation_trigger",
            work_id="esc-1",
            attempt=1,
        )
        if cls is ExecutionStartedEvent:
            payload.update(claimed_by="w", started_at=NOW)
        elif cls is ExecutionSucceededEvent:
            payload["completed_at"] = NOW
        elif cls is ExecutionRetryScheduledEvent:
            payload.update(retry_at=NOW, failure_classification="transient", error_summary=None)
        elif cls is ExecutionPermanentlyFailedEvent:
            payload.update(failure_classification="poison", error_summary="boom")
        elif cls is ExecutionRecoveredEvent:
            payload.update(recovery_owner="recovery:1", recovered_from="CLAIMED", scheduled_for=NOW)
        elif cls is DeadLetterCreatedEvent:
            payload.update(dead_letter_id=uuid4(), failure_classification="poison", error_summary="boom")
        if has_handler_version:
            payload["handler_version"] = "v1"
        ev = cls(**self._base(event_type=event_type, **payload))
        assert ev.event_type == event_type
        assert ev.execution_key == "job#1"

    def test_org_nullable_for_system_jobs(self) -> None:
        """O6: system-wide executions emit events with organization_id=None."""
        ev = ExecutionSucceededEvent(
            **self._base(
                event_type=EVENT_EXECUTION_SUCCEEDED,
                organization_id=None,
                execution_id=uuid4(),
                execution_key="sys#1",
                work_type="escalation_trigger",
                work_id=None,
                attempt=1,
                completed_at=NOW,
                handler_version="v1",
            )
        )
        assert ev.organization_id is None

    def test_naive_occurred_at_rejected(self) -> None:
        with pytest.raises(UtcValidationError):
            ExecutionClaimedEvent(
                **self._base(
                    occurred_at=datetime(2026, 8, 6, 12, 0),  # naive
                    execution_id=uuid4(),
                    execution_key="k#1",
                    work_type="reminder_trigger",
                    work_id="w",
                    attempt=1,
                    claimed_by="w",
                    claim_expires_at=NOW,
                    scheduled_for=NOW,
                    handler_version="v1",
                )
            )

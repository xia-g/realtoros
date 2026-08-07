"""Unit tests — execution handlers (S6 part 2): ReminderExecutionHandler +
EscalationExecutionHandler delegate to the OWNER services (freeze §3), translate
lifecycle contradictions, and never leak unsanitized errors.

Covers:
- reminder handler: success → SUCCEEDED; CANCELLED/suppressed →
  obsolete_or_skipped (terminal skip, never retried); org-less work rejected;
  unwired service rejected; invalid work_id rejected.
- escalation handler: frozen key (ID1) parsed deterministically →
  trigger_escalation called once with parsed params; unparseable key /
  work_id mismatch / org-less work rejected; deterministic traceability
  fallback (same key → same correlation, stable across retries).
- registry wiring: WORK_TYPE_REGISTRY maps every work type to handler CLASSES.
- schedule-fire handler (S5c): heartbeat on the canonical schedule row through
  the repository PORT; unwired repo → permanent dependency rejection (poison →
  DLQ); stale fire (missing/inactive row) → obsolete_or_skipped (terminal).
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from backend.services.automation.domain.execution import (
    WORK_TYPE_REGISTRY,
    ExecutionContext,
    ExecutionOutcomeStatus,
    ExecutionWork,
    WorkType,
)
from backend.services.automation.domain.failure import FailureClassification, HandlerFailure
from backend.services.automation.domain.primitives import IdempotencyKey
from backend.services.automation.errors import AutomationNotFound, InvalidLifecycleTransition
from backend.services.automation.handlers import (
    ESCALATION_KEY_PREFIX,
    EscalationExecutionHandler,
    ReminderExecutionHandler,
    ScheduleFireExecutionHandler,
    _parse_escalation_job_key,
    wire_work_type_registry,
)

NOW = datetime(2026, 8, 6, 12, 0, 0, tzinfo=timezone.utc)


def _context(attempt: int = 1) -> ExecutionContext:
    return ExecutionContext(claim_token="claim-token-1", attempt_number=attempt)


def reminder_work(**kw) -> ExecutionWork:
    return ExecutionWork(
        work_type=WorkType.REMINDER_TRIGGER,
        work_id=kw.pop("work_id", str(uuid4())),
        organization_id=kw.pop("organization_id", uuid4()),
        scheduled_for=NOW,
        idempotency_key=kw.pop("idempotency_key", IdempotencyKey(f"reminder:SLA_WARNING:{uuid4()}:stage:x")),
        **kw,
    )


_MISSING = object()


def escalation_work(*, deal_id=None, level: int = 1, trigger_event_id=None, organization_id=_MISSING, work_id=None) -> ExecutionWork:
    deal = deal_id or uuid4()
    evt = trigger_event_id or uuid4()
    if organization_id is _MISSING:
        organization_id = uuid4()
    return ExecutionWork(
        work_type=WorkType.ESCALATION_TRIGGER,
        work_id=work_id or str(deal),
        organization_id=organization_id,
        scheduled_for=NOW,
        idempotency_key=IdempotencyKey(f"escalation:{deal}:stage-1:{level}:{evt}"),
    )


class _FakeReminderService:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.raise_exc: Exception | None = None

    async def send_reminder(self, *, reminder_id, organization_id, job_key) -> None:
        if self.raise_exc is not None:
            raise self.raise_exc
        self.calls.append((reminder_id, organization_id, job_key))


class _FakeEscalationService:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.raise_exc: Exception | None = None

    async def trigger_escalation(self, *, deal_id, organization_id, level, trigger_event_id,
                                 correlation_id, causation_id, escalated_to_user_id, job_key) -> None:
        if self.raise_exc is not None:
            raise self.raise_exc
        self.calls.append(
            dict(
                deal_id=deal_id,
                organization_id=organization_id,
                level=level,
                trigger_event_id=trigger_event_id,
                correlation_id=correlation_id,
                causation_id=causation_id,
                escalated_to_user_id=escalated_to_user_id,
                job_key=job_key,
            )
        )


class TestReminderExecutionHandler:
    @pytest.mark.asyncio
    async def test_success_delegates_and_acks(self) -> None:
        svc = _FakeReminderService()
        handler = ReminderExecutionHandler(reminder_service=svc)
        reminder_id = uuid4()
        work = reminder_work(work_id=str(reminder_id))
        outcome = await handler.execute(work, _context())

        assert outcome.status is ExecutionOutcomeStatus.SUCCEEDED
        assert len(svc.calls) == 1
        called_id, called_org, called_key = svc.calls[0]
        assert called_id == reminder_id
        assert called_org == work.organization_id
        assert called_key.value == work.idempotency_key.value  # I4: deterministic job_key

    @pytest.mark.asyncio
    async def test_suppressed_reminder_is_obsolete_not_retried(self) -> None:
        """Freeze §4.2: CANCELLED == suppressed — obsolete terminal skip, NEVER retried."""
        svc = _FakeReminderService()
        svc.raise_exc = InvalidLifecycleTransition("automation_reminder", "CANCELLED", "SENT")
        handler = ReminderExecutionHandler(reminder_service=svc)
        outcome = await handler.execute(reminder_work(), _context())

        assert outcome.status is ExecutionOutcomeStatus.OBSOLETE_OR_SKIPPED
        assert outcome.failure_classification is None

    @pytest.mark.asyncio
    async def test_org_less_reminder_work_rejected(self) -> None:
        svc = _FakeReminderService()
        handler = ReminderExecutionHandler(reminder_service=svc)
        with pytest.raises(HandlerFailure) as ei:
            await handler.execute(reminder_work(organization_id=None), _context())
        assert ei.value.classification is FailureClassification.ORGANIZATION_MISMATCH
        assert ei.value.error_code == "REMINDER_WORK_WITHOUT_ORG"
        assert svc.calls == []  # I17: never delegated

    @pytest.mark.asyncio
    async def test_unwired_service_rejected(self) -> None:
        handler = ReminderExecutionHandler(reminder_service=None)
        with pytest.raises(HandlerFailure) as ei:
            await handler.execute(reminder_work(), _context())
        assert ei.value.classification is FailureClassification.PERMANENT_DEPENDENCY_REJECTION
        assert ei.value.error_code == "REMINDER_SERVICE_NOT_WIRED"

    @pytest.mark.asyncio
    async def test_invalid_work_id_is_invalid_payload(self) -> None:
        svc = _FakeReminderService()
        handler = ReminderExecutionHandler(reminder_service=svc)
        with pytest.raises(HandlerFailure) as ei:
            await handler.execute(reminder_work(work_id="not-a-uuid"), _context())
        assert ei.value.classification is FailureClassification.INVALID_PAYLOAD
        assert ei.value.error_code == "REMINDER_WORK_INVALID_WORK_ID"
        assert svc.calls == []


class TestEscalationExecutionHandler:
    @pytest.mark.asyncio
    async def test_parses_frozen_key_and_triggers_once(self) -> None:
        svc = _FakeEscalationService()
        handler = EscalationExecutionHandler(escalation_service=svc)
        deal_id, level, evt = uuid4(), 2, uuid4()
        work = escalation_work(deal_id=deal_id, level=level, trigger_event_id=evt)
        outcome = await handler.execute(work, _context())

        assert outcome.status is ExecutionOutcomeStatus.SUCCEEDED
        assert len(svc.calls) == 1
        call = svc.calls[0]
        assert call["deal_id"] == deal_id
        assert call["level"] == level
        assert call["trigger_event_id"] == evt
        assert call["organization_id"] == work.organization_id
        assert call["escalated_to_user_id"] is None
        assert call["job_key"].value == work.idempotency_key.value

    @pytest.mark.asyncio
    async def test_traceability_fallback_deterministic(self) -> None:
        """I4: same job_key → same correlation/causation across attempts (retries)."""
        svc = _FakeEscalationService()
        handler = EscalationExecutionHandler(escalation_service=svc)
        work = escalation_work()
        await handler.execute(work, _context(attempt=1))
        await handler.execute(work, _context(attempt=2))  # same key, later attempt

        assert len(svc.calls) == 2
        assert svc.calls[0]["correlation_id"].value == svc.calls[1]["correlation_id"].value
        assert svc.calls[0]["causation_id"].value == svc.calls[1]["causation_id"].value

    @pytest.mark.asyncio
    async def test_unparseable_key_is_invalid_payload(self) -> None:
        svc = _FakeEscalationService()
        handler = EscalationExecutionHandler(escalation_service=svc)
        work = escalation_work()
        bad = ExecutionWork(
            work_type=WorkType.ESCALATION_TRIGGER,
            work_id=work.work_id,
            organization_id=work.organization_id,
            scheduled_for=NOW,
            idempotency_key=IdempotencyKey("escalation:only-two-segments"),
        )
        with pytest.raises(HandlerFailure) as ei:
            await handler.execute(bad, _context())
        assert ei.value.classification is FailureClassification.INVALID_PAYLOAD
        assert ei.value.error_code == "ESCALATION_KEY_UNPARSEABLE"
        assert svc.calls == []

    @pytest.mark.asyncio
    async def test_work_id_mismatch_rejected(self) -> None:
        svc = _FakeEscalationService()
        handler = EscalationExecutionHandler(escalation_service=svc)
        work = escalation_work(work_id=str(uuid4()))  # work_id != deal_id in key
        with pytest.raises(HandlerFailure) as ei:
            await handler.execute(work, _context())
        assert ei.value.classification is FailureClassification.INVALID_PAYLOAD
        assert ei.value.error_code == "ESCALATION_WORK_ID_MISMATCH"
        assert svc.calls == []

    @pytest.mark.asyncio
    async def test_org_less_escalation_work_rejected(self) -> None:
        svc = _FakeEscalationService()
        handler = EscalationExecutionHandler(escalation_service=svc)
        with pytest.raises(HandlerFailure) as ei:
            await handler.execute(escalation_work(organization_id=None), _context())
        assert ei.value.classification is FailureClassification.ORGANIZATION_MISMATCH
        assert ei.value.error_code == "ESCALATION_WORK_WITHOUT_ORG"
        assert svc.calls == []

    @pytest.mark.asyncio
    async def test_unwired_service_rejected(self) -> None:
        handler = EscalationExecutionHandler(escalation_service=None)
        with pytest.raises(HandlerFailure) as ei:
            await handler.execute(escalation_work(), _context())
        assert ei.value.classification is FailureClassification.PERMANENT_DEPENDENCY_REJECTION

    @pytest.mark.asyncio
    async def test_level_zero_key_rejected(self) -> None:
        with pytest.raises(ValueError):
            _parse_escalation_job_key(f"escalation:{uuid4()}:stage-1:0:{uuid4()}")

    def test_parse_roundtrip(self) -> None:
        deal, evt = uuid4(), uuid4()
        key = f"escalation:{deal}:stage-1:3:{evt}"
        parsed_deal, stage, level, parsed_evt = _parse_escalation_job_key(key)
        assert parsed_deal == deal
        assert stage == "stage-1"
        assert level == 3
        assert parsed_evt == evt

    def test_prefix_constant(self) -> None:
        assert ESCALATION_KEY_PREFIX == "escalation"


class _FakeScheduleRepository:
    """Duck-typed ``AutomationScheduleRepository`` port (touch_heartbeat only)."""

    def __init__(self) -> None:
        self.touches: list[tuple[str, datetime]] = []
        self.raise_exc: Exception | None = None

    async def touch_heartbeat(self, schedule_key: str, *, last_run_at: datetime) -> None:
        if self.raise_exc is not None:
            raise self.raise_exc
        self.touches.append((schedule_key, last_run_at))


def schedule_fire_work(*, schedule_key: str = "test.interval") -> ExecutionWork:
    return ExecutionWork(
        work_type=WorkType.SCHEDULE_FIRE,
        work_id=schedule_key,
        organization_id=None,  # O6: system-wide schedules carry no org
        scheduled_for=NOW,
        idempotency_key=IdempotencyKey(f"schedule:{schedule_key}:20260806T120000Z"),
    )


class TestScheduleFireExecutionHandler:
    async def test_unwired_repository_is_permanent_rejection(self) -> None:
        handler = ScheduleFireExecutionHandler()  # no repository wired
        with pytest.raises(HandlerFailure) as excinfo:
            await handler.execute(schedule_fire_work(), _context())
        assert excinfo.value.classification is FailureClassification.PERMANENT_DEPENDENCY_REJECTION
        assert excinfo.value.error_code == "SCHEDULE_REPOSITORY_NOT_WIRED"

    async def test_stale_fire_missing_row_is_obsolete(self) -> None:
        repo = _FakeScheduleRepository()
        repo.raise_exc = AutomationNotFound("schedule", aggregate_id="gone.scan")
        handler = ScheduleFireExecutionHandler(schedule_repository=repo)  # type: ignore[arg-type]
        outcome = await handler.execute(schedule_fire_work(schedule_key="gone.scan"), _context())
        assert outcome.status is ExecutionOutcomeStatus.OBSOLETE_OR_SKIPPED  # terminal, never retried
        assert repo.touches == []

    async def test_success_touches_heartbeat_with_aware_utc(self) -> None:
        repo = _FakeScheduleRepository()
        handler = ScheduleFireExecutionHandler(schedule_repository=repo)  # type: ignore[arg-type]
        outcome = await handler.execute(schedule_fire_work(schedule_key="backup.daily"), _context())
        assert outcome.status is ExecutionOutcomeStatus.SUCCEEDED
        assert len(repo.touches) == 1
        key, last_run_at = repo.touches[0]
        assert key == "backup.daily"
        assert last_run_at.tzinfo is timezone.utc  # I18 — heartbeat is aware UTC


class TestRegistryWiring:
    def test_registry_maps_all_work_types_to_handler_classes(self) -> None:
        assert WORK_TYPE_REGISTRY[WorkType.REMINDER_TRIGGER] is ReminderExecutionHandler
        assert WORK_TYPE_REGISTRY[WorkType.ESCALATION_TRIGGER] is EscalationExecutionHandler
        assert WORK_TYPE_REGISTRY[WorkType.SCHEDULE_FIRE] is ScheduleFireExecutionHandler

    def test_wire_is_idempotent(self) -> None:
        registry: dict = {}
        wire_work_type_registry(registry)
        wire_work_type_registry(registry)
        assert len(registry) == 3
        assert registry[WorkType.REMINDER_TRIGGER] is ReminderExecutionHandler
        assert registry[WorkType.ESCALATION_TRIGGER] is EscalationExecutionHandler
        assert registry[WorkType.SCHEDULE_FIRE] is ScheduleFireExecutionHandler

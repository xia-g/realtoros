"""Unit tests — SLABreachB5Adapter (S8a: sla.breached → B5 runtime).

Covers (docs/epics/program-b/b5-business-automation/s8-consumer-audit.md §7):
- explicit org resolution (I17) — org present → work enqueued under that org
- org-less event → skip + audit (never org-less automation work)
- cross-org mismatch on a pre-existing attempt → skip + audit
- deterministic idempotency keys (ID1): frozen escalation + task formats
- canonical SLA identity (IdempotencyKey.escalation / .task)
- durable S6 attempt integration (create_attempt invoked with the frozen
  ESCALATION_TRIGGER work descriptor)
- replay stability (same event_id → same keys, no duplicate rows)

Fakes (house pattern, fake-repo-and-factory-patterns.md): in-memory
TaskOrchestrator (idempotent on job_key, ID5), idempotent attempt creator
(UNIQUE(job_key, attempt) backstop, ID2), collecting AuditWriter, FixedClock.
No ORM, no DB — pure port-level fakes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumers.sla_breach_adapter import (
    AUDIT_ENQUEUED,
    AUDIT_SKIP_NO_DEAL,
    AUDIT_SKIP_NO_ORG,
    AUDIT_SKIP_ORG_MISMATCH,
    SLABreachB5Adapter,
    SLABreachB5Status,
)
from backend.services.automation.domain.enums import TaskPriority
from backend.services.automation.domain.execution import WorkType
from backend.services.automation.domain.primitives import (
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
)
from backend.services.automation.ports import AuditEntry
from backend.services.automation.repositories import JobExecutionRecord

DEAL_ID = UUID("11111111-1111-1111-1111-111111111111")
SLA_ID = UUID("22222222-2222-2222-2222-222222222222")
ORG_ID = UUID("33333333-3333-3333-3333-333333333333")
OTHER_ORG = UUID("44444444-4444-4444-4444-444444444444")
STAGE = "DOCUMENT_COLLECTION"
FIXED_NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)


class FixedClock:
    """I18: time source returning a fixed UTC-aware timestamp."""

    def __init__(self, now: datetime = FIXED_NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class FakeTaskOrchestrator:
    """S1 double — idempotent create_task on job_key (ID5): a duplicate
    job_key resolves to the EXISTING task id, never a second row."""

    def __init__(self) -> None:
        self.tasks: dict[str, UUID] = {}
        self.create_calls: list[dict] = []

    async def create_task(self, **kwargs) -> UUID:
        self.create_calls.append(kwargs)
        job_key = kwargs["job_key"].value
        existing = self.tasks.get(job_key)
        if existing is not None:
            return existing
        task_id = uuid4()
        self.tasks[job_key] = task_id
        return task_id


class FakeAttemptCreator:
    """S6 double — idempotent create_attempt on UNIQUE(job_key, attempt)
    (ID2): a duplicate resolves to the existing attempt row."""

    def __init__(self) -> None:
        self.calls: list = []
        self.attempts: dict[tuple[str, str], JobExecutionRecord] = {}

    async def create_attempt(self, work) -> JobExecutionRecord:
        self.calls.append(work)
        key = (work.idempotency_key.value, work.execution_key)
        existing = self.attempts.get(key)
        if existing is not None:
            return existing
        record = JobExecutionRecord(
            job_key=work.idempotency_key.value,
            attempt=int(work.execution_key.rsplit("#", 1)[1]),
            job_type=work.work_type.value,
            organization_id=work.organization_id,
            work_id=work.work_id,
            status="PENDING",
            next_attempt_at=work.scheduled_for,
        )
        self.attempts[key] = record
        return record

    def seed(self, *, job_key: str, organization_id: UUID | None) -> None:
        """Seed a pre-existing attempt (cross-org mismatch fixture)."""
        key = (job_key, f"{job_key}#1")
        self.attempts[key] = JobExecutionRecord(
            job_key=job_key,
            attempt=1,
            job_type=WorkType.ESCALATION_TRIGGER.value,
            organization_id=organization_id,
            work_id=str(DEAL_ID),
            status="PENDING",
            next_attempt_at=FIXED_NOW,
        )


class FakeAuditWriter:
    """Collecting AuditWriter — every entry recorded in order."""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


def make_event(
    *,
    event_id: UUID | None = None,
    deal_id: UUID = DEAL_ID,
    organization_id: UUID | None = ORG_ID,
    stage: str = STAGE,
    correlation_id: str | None = None,
    omit_deal: bool = False,
) -> IntegrationEvent:
    payload: dict = {
        "sla_id": str(SLA_ID),
        "stage_key": stage,
        "due_date": "2026-07-31",
        "status": "breached",
        "progress": 45.0,
    }
    if not omit_deal:
        payload["deal_id"] = str(deal_id)
    if organization_id is not None:
        payload["organization_id"] = str(organization_id)
    else:
        payload["organization_id"] = None
    metadata: dict = {"producer": "sla-engine", "deal_id": str(deal_id)}
    if correlation_id is not None:
        metadata["correlation_id"] = correlation_id
    return IntegrationEvent(
        event_id=event_id or uuid4(),
        event_type="sla.breached",
        aggregate_type="Deal",
        aggregate_id=str(deal_id),
        occurred_at=datetime.now(timezone.utc),
        payload=payload,
        metadata=metadata,
    )


def make_adapter(
    *,
    tasks: FakeTaskOrchestrator | None = None,
    executions: FakeAttemptCreator | None = None,
    audit: FakeAuditWriter | None = None,
    escalation_level: int = 1,
) -> SLABreachB5Adapter:
    return SLABreachB5Adapter(
        task_orchestrator=tasks or FakeTaskOrchestrator(),
        execution_service=executions or FakeAttemptCreator(),
        audit_writer=audit,
        clock=FixedClock(),
        escalation_level=escalation_level,
    )


class TestOrgResolution:
    """I17 — org resolved EXPLICITLY from the payload, before any work."""

    @pytest.mark.asyncio
    async def test_org_resolved_explicit_enqueued(self) -> None:
        """Org present → ENQUEUED; task + attempt created under that org."""
        tasks, executions, audit = (
            FakeTaskOrchestrator(),
            FakeAttemptCreator(),
            FakeAuditWriter(),
        )
        adapter = make_adapter(tasks=tasks, executions=executions, audit=audit)
        event = make_event()

        outcome = await adapter.process(event)

        assert outcome.status == SLABreachB5Status.ENQUEUED
        assert outcome.organization_id == ORG_ID
        assert outcome.task_id is not None

        # Org snapshot on the S1 task (I17) — OrganizationId(org) passed.
        assert len(tasks.create_calls) == 1
        task_kwargs = tasks.create_calls[0]
        assert task_kwargs["organization_id"] == OrganizationId(ORG_ID)
        assert task_kwargs["deal_id"] == DEAL_ID
        assert task_kwargs["priority"] == TaskPriority.HIGH
        assert task_kwargs["trigger_event_type"] == "sla.breached"
        assert task_kwargs["trigger_event_id"] == event.event_id
        assert task_kwargs["task_type"] == "ESCALATION"

        # Durable S6 attempt carries the resolved org snapshot (O6).
        assert len(executions.calls) == 1
        assert executions.calls[0].organization_id == ORG_ID

        # One audit entry, enqueued.
        assert [e.event_name for e in audit.entries] == [AUDIT_ENQUEUED]
        assert audit.entries[0].organization_id == ORG_ID
        assert audit.entries[0].trigger_event_id == event.event_id

    @pytest.mark.asyncio
    async def test_org_less_skip_and_audit(self) -> None:
        """Org-less event → skip + audit (I17) — NO work of any kind."""
        tasks, executions, audit = (
            FakeTaskOrchestrator(),
            FakeAttemptCreator(),
            FakeAuditWriter(),
        )
        adapter = make_adapter(tasks=tasks, executions=executions, audit=audit)
        event = make_event(organization_id=None)

        outcome = await adapter.process(event)

        assert outcome.status == SLABreachB5Status.ORG_MISSING_SKIPPED
        assert outcome.task_id is None
        assert outcome.job_key is None
        assert executions.calls == []  # no durable attempt
        assert tasks.create_calls == []  # no task
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_NO_ORG]
        assert audit.entries[0].details == {"reason": "payload_org_missing_or_invalid"}

    @pytest.mark.asyncio
    async def test_cross_org_mismatch_skip_and_audit(self) -> None:
        """Pre-existing attempt under a DIFFERENT org → skip + audit; the
        cross-org check happens BEFORE task creation (E2: no work under the
        wrong org)."""
        tasks, executions, audit = (
            FakeTaskOrchestrator(),
            FakeAttemptCreator(),
            FakeAuditWriter(),
        )
        event = make_event()
        # A previous (different-org) attempt already exists for this event.
        escalation_key = IdempotencyKey.escalation(DEAL_ID, STAGE, 1, event.event_id)
        executions.seed(job_key=escalation_key.value, organization_id=OTHER_ORG)
        adapter = make_adapter(tasks=tasks, executions=executions, audit=audit)

        outcome = await adapter.process(event)

        assert outcome.status == SLABreachB5Status.ORG_MISMATCH_SKIPPED
        assert outcome.organization_id == ORG_ID
        assert tasks.create_calls == []  # never create work under the wrong org
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_ORG_MISMATCH]
        assert audit.entries[0].details == {"stored_org": str(OTHER_ORG)}

    @pytest.mark.asyncio
    async def test_missing_deal_id_skip_and_audit(self) -> None:
        """Missing deal_id → skip + audit (legacy parity), no work."""
        tasks, executions, audit = (
            FakeTaskOrchestrator(),
            FakeAttemptCreator(),
            FakeAuditWriter(),
        )
        adapter = make_adapter(tasks=tasks, executions=executions, audit=audit)
        event = make_event(omit_deal=True)

        outcome = await adapter.process(event)

        assert outcome.status == SLABreachB5Status.INVALID_DEAL_SKIPPED
        assert executions.calls == []
        assert tasks.create_calls == []
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_NO_DEAL]


class TestIdempotencyKeys:
    """ID1 frozen key formats — deterministic and replay-stable."""

    @pytest.mark.asyncio
    async def test_canonical_sla_identity_keys(self) -> None:
        """The adapter produces the FROZEN escalation + task key formats
        (escalation:{deal}:{stage}:1:{event_id} / task:ESCALATION:...)."""
        tasks, executions = FakeTaskOrchestrator(), FakeAttemptCreator()
        adapter = make_adapter(tasks=tasks, executions=executions)
        event = make_event()

        outcome = await adapter.process(event)

        expected_escalation = (
            f"escalation:{DEAL_ID}:{STAGE}:1:{event.event_id}"
        )
        expected_task = f"task:ESCALATION:{DEAL_ID}:{STAGE}:{event.event_id}"
        assert outcome.job_key == expected_escalation
        assert executions.calls[0].idempotency_key.value == expected_escalation
        assert tasks.create_calls[0]["job_key"].value == expected_task
        # Canonical identity helpers agree (primitives.py frozen surface).
        assert IdempotencyKey.escalation(DEAL_ID, STAGE, 1, event.event_id).value == expected_escalation
        assert IdempotencyKey.task("ESCALATION", DEAL_ID, STAGE, event.event_id).value == expected_task

    @pytest.mark.asyncio
    async def test_custom_escalation_level_in_key(self) -> None:
        """The frozen escalation level segment follows the adapter's level."""
        tasks, executions = FakeTaskOrchestrator(), FakeAttemptCreator()
        adapter = make_adapter(tasks=tasks, executions=executions, escalation_level=2)
        event = make_event()

        await adapter.process(event)

        assert (
            executions.calls[0].idempotency_key.value
            == f"escalation:{DEAL_ID}:{STAGE}:2:{event.event_id}"
        )

    @pytest.mark.asyncio
    async def test_duplicate_event_no_duplicate_attempt_or_task(self) -> None:
        """Same event processed twice → ONE attempt row (ID2) and the SAME
        task id (ID5) — layered idempotency at the adapter level."""
        tasks, executions = FakeTaskOrchestrator(), FakeAttemptCreator()
        adapter = make_adapter(tasks=tasks, executions=executions)
        event = make_event()

        first = await adapter.process(event)
        second = await adapter.process(event)

        assert first.status == SLABreachB5Status.ENQUEUED
        assert second.status == SLABreachB5Status.ENQUEUED
        assert first.job_key == second.job_key
        assert first.task_id == second.task_id  # existing task returned (ID5)
        assert len(executions.attempts) == 1  # UNIQUE(job_key, attempt) backstop
        assert len(tasks.tasks) == 1  # one task row for the job_key

    @pytest.mark.asyncio
    async def test_replay_stable_same_outcome(self) -> None:
        """Replay (fresh adapter over the SAME fakes, same immutable event) →
        identical outcome: deterministic keys (event_id immutable across
        redeliveries), the same task row (ID5) and one attempt (ID2)."""
        tasks, executions = FakeTaskOrchestrator(), FakeAttemptCreator()
        event = make_event()  # SAME event_id, payload unchanged

        first = await make_adapter(tasks=tasks, executions=executions).process(event)
        replay = await make_adapter(tasks=tasks, executions=executions).process(event)

        assert first.status == replay.status == SLABreachB5Status.ENQUEUED
        assert first.job_key == replay.job_key  # deterministic escalation key
        assert first.task_id == replay.task_id  # existing task returned (ID5)
        assert first.organization_id == replay.organization_id == ORG_ID
        assert len(executions.attempts) == 1  # UNIQUE(job_key, attempt) backstop


class TestDurableS6Integration:
    """Stage C — the adapter persists the durable execution attempt (S6)."""

    @pytest.mark.asyncio
    async def test_durable_job_attempt_creator_invoked(self) -> None:
        """create_attempt receives the frozen ESCALATION_TRIGGER work
        descriptor: org snapshot, causation/correlation chain (I4), UTC due."""
        tasks, executions, audit = (
            FakeTaskOrchestrator(),
            FakeAttemptCreator(),
            FakeAuditWriter(),
        )
        adapter = make_adapter(tasks=tasks, executions=executions, audit=audit)
        correlation_id = str(uuid4())  # UUID-shaped → propagated as-is (I4)
        event = make_event(correlation_id=correlation_id)

        await adapter.process(event)

        assert len(executions.calls) == 1
        work = executions.calls[0]
        assert work.work_type == WorkType.ESCALATION_TRIGGER
        assert work.work_id == str(DEAL_ID)
        assert work.organization_id == ORG_ID
        assert work.scheduled_for == FIXED_NOW  # UTC, I18
        assert work.scheduled_for.utcoffset() is not None
        assert work.causation_id.value == event.event_id
        assert work.correlation_id.value == UUID(correlation_id)  # I4 chain
        assert work.payload_ref == f"sla_breach:{SLA_ID}"

    @pytest.mark.asyncio
    async def test_correlation_id_uuid5_fallback_deterministic(self) -> None:
        """Non-UUID correlation_id (metadata may carry arbitrary strings) →
        deterministic uuid5 fallback — stable across replays (I4)."""
        executions = FakeAttemptCreator()
        adapter = make_adapter(executions=executions)
        event = make_event(correlation_id="not-a-uuid")

        await adapter.process(event)

        expected = CorrelationId(
            uuid.uuid5(uuid.NAMESPACE_URL, f"automation:sla_breach:{event.event_id}")
        )
        assert executions.calls[0].correlation_id.value == expected.value

    @pytest.mark.asyncio
    async def test_audit_writer_optional(self) -> None:
        """AuditWriter is optional — process succeeds without one."""
        adapter = make_adapter()  # audit=None
        outcome = await adapter.process(make_event())
        assert outcome.status == SLABreachB5Status.ENQUEUED

    @pytest.mark.asyncio
    async def test_audit_entry_utc_aware(self) -> None:
        """Audit entries carry a UTC-aware occurred_at (I18/T4)."""
        audit = FakeAuditWriter()
        adapter = make_adapter(audit=audit)
        await adapter.process(make_event())
        assert audit.entries[0].occurred_at == FIXED_NOW
        assert audit.entries[0].occurred_at.utcoffset() is not None

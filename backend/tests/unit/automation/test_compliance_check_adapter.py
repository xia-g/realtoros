"""Unit tests — ComplianceCheckB5Adapter (S8b: compliance.check_failed → B5 task).

Covers (docs/epics/program-b/b5-business-automation/s8-consumer-audit.md §7):
- explicit org resolution (I17) — org present → task created under that org
- org-less event → skip + audit (never org-less automation work)
- cross-org mismatch on a pre-existing task (same job_key, different org) →
  skip + audit BEFORE any write (global UNIQUE(job_key), ID5)
- check_passed → NO_ACTION (policy has no entry; logged, nothing created)
- deterministic idempotency key (ID1): frozen task format
  ``task:COMPLIANCE_REVIEW:{deal_id}:{target_status}:{trigger_event_id}``
- duplicate event → existing task id returned (ID5), no second row
- replay stability (same event_id → same keys, same task row)
- correlation chain (I4): inbound correlation_id propagated, uuid5 fallback

Fakes (house pattern, fake-repo-and-factory-patterns.md): in-memory
TaskOrchestrator (idempotent on job_key, ID5), job_key→org resolver fake,
collecting AuditWriter, FixedClock. No ORM, no DB — pure port-level fakes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumers.compliance_check_adapter import (
    AUDIT_ENQUEUED,
    AUDIT_NO_ACTION,
    AUDIT_SKIP_NO_DEAL,
    AUDIT_SKIP_NO_ORG,
    AUDIT_SKIP_ORG_MISMATCH,
    COMPLIANCE_REVIEW_TASK_TYPE,
    ComplianceCheckB5Adapter,
    ComplianceCheckB5Status,
)
from backend.services.automation.domain.enums import TaskPriority
from backend.services.automation.domain.primitives import (
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
)
from backend.services.automation.ports import AuditEntry

DEAL_ID = UUID("11111111-1111-1111-1111-111111111111")
ORG_ID = UUID("33333333-3333-3333-3333-333333333333")
OTHER_ORG = UUID("44444444-4444-4444-4444-444444444444")
CURRENT_STATUS = "initiated"
TARGET_STATUS = "verification"
REASONS = [
    "Missing required documents: sale_contract",
    "Incomplete checkpoints for transition initiated→verification: verify_documents",
]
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


class FakeTaskOrgResolver:
    """Cross-org job_key lookup double (UNIQUE(job_key) guard, ID5)."""

    def __init__(self) -> None:
        self.orgs: dict[str, UUID] = {}

    def seed(self, *, job_key: str, organization_id: UUID) -> None:
        self.orgs[job_key] = organization_id

    async def task_org_by_job_key(self, job_key: str) -> UUID | None:
        return self.orgs.get(job_key)


class FakeAuditWriter:
    """Collecting AuditWriter — every entry recorded in order."""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


def make_event(
    *,
    event_id: UUID | None = None,
    event_type: str = "compliance.check_failed",
    deal_id: UUID = DEAL_ID,
    organization_id: UUID | None = ORG_ID,
    current_status: str = CURRENT_STATUS,
    target_status: str = TARGET_STATUS,
    reasons: list[str] | None = REASONS,
    correlation_id: str | None = None,
    omit_deal: bool = False,
) -> IntegrationEvent:
    payload: dict = {
        "current_status": current_status,
        "target_status": target_status,
        "lifecycle_stage": "deal_candidate",
        "timestamp": FIXED_NOW.isoformat(),
        "reasons": reasons,
    }
    if not omit_deal:
        payload["deal_id"] = str(deal_id)
    payload["organization_id"] = (
        str(organization_id) if organization_id is not None else None
    )
    metadata: dict = {"producer": "compliance-gate", "deal_id": str(deal_id)}
    if correlation_id is not None:
        metadata["correlation_id"] = correlation_id
    return IntegrationEvent(
        event_id=event_id or uuid4(),
        event_type=event_type,
        aggregate_type="Deal",
        aggregate_id=str(deal_id),
        occurred_at=datetime.now(timezone.utc),
        payload=payload,
        metadata=metadata,
    )


def make_adapter(
    *,
    tasks: FakeTaskOrchestrator | None = None,
    audit: FakeAuditWriter | None = None,
    resolver: FakeTaskOrgResolver | None = None,
) -> ComplianceCheckB5Adapter:
    return ComplianceCheckB5Adapter(
        task_orchestrator=tasks or FakeTaskOrchestrator(),
        audit_writer=audit,
        clock=FixedClock(),
        task_org_resolver=resolver,
    )


class TestOrgResolution:
    """I17 — org resolved EXPLICITLY from the payload, before any work."""

    @pytest.mark.asyncio
    async def test_check_failed_enqueued_under_payload_org(self) -> None:
        """check_failed with org → ENQUEUED; COMPLIANCE_REVIEW task (HIGH)
        created under that org with the frozen trigger identity."""
        tasks, audit = FakeTaskOrchestrator(), FakeAuditWriter()
        adapter = make_adapter(tasks=tasks, audit=audit)
        event = make_event()

        outcome = await adapter.process(event)

        assert outcome.status == ComplianceCheckB5Status.ENQUEUED
        assert outcome.organization_id == ORG_ID
        assert outcome.task_id is not None

        # Org snapshot on the S1 task (I17) — OrganizationId(org) passed.
        assert len(tasks.create_calls) == 1
        task_kwargs = tasks.create_calls[0]
        assert task_kwargs["organization_id"] == OrganizationId(ORG_ID)
        assert task_kwargs["deal_id"] == DEAL_ID
        assert task_kwargs["priority"] == TaskPriority.HIGH  # policy: HIGH
        assert task_kwargs["task_type"] == COMPLIANCE_REVIEW_TASK_TYPE
        assert task_kwargs["trigger_event_type"] == "compliance.check_failed"
        assert task_kwargs["trigger_event_id"] == event.event_id
        assert task_kwargs["due_date"] is None
        assert CURRENT_STATUS in task_kwargs["title"]
        assert TARGET_STATUS in task_kwargs["title"]
        assert "Missing required documents" in task_kwargs["description"]

        # One audit entry, enqueued.
        assert [e.event_name for e in audit.entries] == [AUDIT_ENQUEUED]
        assert audit.entries[0].organization_id == ORG_ID
        assert audit.entries[0].trigger_event_id == event.event_id

    @pytest.mark.asyncio
    async def test_check_passed_no_action(self) -> None:
        """check_passed → NO_ACTION (policy has no entry): nothing created,
        audited — the legacy "logged, no side effect" contract (S8 audit)."""
        tasks, audit = FakeTaskOrchestrator(), FakeAuditWriter()
        adapter = make_adapter(tasks=tasks, audit=audit)
        event = make_event(event_type="compliance.check_passed")

        outcome = await adapter.process(event)

        assert outcome.status == ComplianceCheckB5Status.NO_ACTION
        assert outcome.task_id is None
        assert outcome.job_key is None
        assert tasks.create_calls == []  # no task
        assert [e.event_name for e in audit.entries] == [AUDIT_NO_ACTION]

    @pytest.mark.asyncio
    async def test_org_less_skip_and_audit(self) -> None:
        """Org-less event → skip + audit (I17) — NO work of any kind."""
        tasks, audit = FakeTaskOrchestrator(), FakeAuditWriter()
        adapter = make_adapter(tasks=tasks, audit=audit)
        event = make_event(organization_id=None)

        outcome = await adapter.process(event)

        assert outcome.status == ComplianceCheckB5Status.ORG_MISSING_SKIPPED
        assert outcome.task_id is None
        assert outcome.job_key is None
        assert tasks.create_calls == []  # no task
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_NO_ORG]
        assert audit.entries[0].details == {"reason": "payload_org_missing_or_invalid"}

    @pytest.mark.asyncio
    async def test_cross_org_mismatch_skip_and_audit(self) -> None:
        """A pre-existing task for the same job_key under a DIFFERENT org →
        skip + audit; the cross-org check happens BEFORE task creation
        (never work under the wrong org; global UNIQUE(job_key), ID5)."""
        tasks, audit, resolver = (
            FakeTaskOrchestrator(),
            FakeAuditWriter(),
            FakeTaskOrgResolver(),
        )
        event = make_event()
        task_key = IdempotencyKey.task(
            COMPLIANCE_REVIEW_TASK_TYPE, DEAL_ID, TARGET_STATUS, event.event_id
        )
        resolver.seed(job_key=task_key.value, organization_id=OTHER_ORG)
        adapter = make_adapter(tasks=tasks, audit=audit, resolver=resolver)

        outcome = await adapter.process(event)

        assert outcome.status == ComplianceCheckB5Status.ORG_MISMATCH_SKIPPED
        assert outcome.organization_id == ORG_ID
        assert tasks.create_calls == []  # never create work under the wrong org
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_ORG_MISMATCH]
        assert audit.entries[0].details == {"stored_org": str(OTHER_ORG)}

    @pytest.mark.asyncio
    async def test_missing_deal_id_skip_and_audit(self) -> None:
        """Missing deal_id → skip + audit (legacy parity), no work."""
        tasks, audit = FakeTaskOrchestrator(), FakeAuditWriter()
        adapter = make_adapter(tasks=tasks, audit=audit)
        event = make_event(omit_deal=True)

        outcome = await adapter.process(event)

        assert outcome.status == ComplianceCheckB5Status.INVALID_DEAL_SKIPPED
        assert tasks.create_calls == []
        assert [e.event_name for e in audit.entries] == [AUDIT_SKIP_NO_DEAL]


class TestIdempotencyKeys:
    """ID1 frozen key formats — deterministic and replay-stable."""

    @pytest.mark.asyncio
    async def test_canonical_frozen_task_key(self) -> None:
        """The adapter produces the FROZEN task key format
        (task:COMPLIANCE_REVIEW:{deal}:{target_status}:{event_id})."""
        tasks = FakeTaskOrchestrator()
        adapter = make_adapter(tasks=tasks)
        event = make_event()

        outcome = await adapter.process(event)

        expected_task = (
            f"task:COMPLIANCE_REVIEW:{DEAL_ID}:{TARGET_STATUS}:{event.event_id}"
        )
        assert outcome.job_key == expected_task
        assert tasks.create_calls[0]["job_key"].value == expected_task
        # Canonical identity helper agrees (primitives.py frozen surface).
        assert (
            IdempotencyKey.task(
                "COMPLIANCE_REVIEW", DEAL_ID, TARGET_STATUS, event.event_id
            ).value
            == expected_task
        )

    @pytest.mark.asyncio
    async def test_duplicate_event_no_duplicate_task(self) -> None:
        """Same event processed twice → the SAME task id (ID5), one row."""
        tasks = FakeTaskOrchestrator()
        adapter = make_adapter(tasks=tasks)
        event = make_event()

        first = await adapter.process(event)
        second = await adapter.process(event)

        assert first.status == ComplianceCheckB5Status.ENQUEUED
        assert second.status == ComplianceCheckB5Status.ENQUEUED
        assert first.job_key == second.job_key
        assert first.task_id == second.task_id  # existing task returned (ID5)
        assert len(tasks.tasks) == 1  # one task row for the job_key

    @pytest.mark.asyncio
    async def test_replay_stable_same_outcome(self) -> None:
        """Replay (fresh adapter over the SAME fakes, same immutable event) →
        identical outcome: deterministic key (event_id immutable across
        redeliveries), the same task row (ID5)."""
        tasks = FakeTaskOrchestrator()
        event = make_event()  # SAME event_id, payload unchanged

        first = await make_adapter(tasks=tasks).process(event)
        replay = await make_adapter(tasks=tasks).process(event)

        assert first.status == replay.status == ComplianceCheckB5Status.ENQUEUED
        assert first.job_key == replay.job_key  # deterministic task key
        assert first.task_id == replay.task_id  # existing task returned (ID5)
        assert first.organization_id == replay.organization_id == ORG_ID
        assert len(tasks.tasks) == 1


class TestTraceabilityAndAudit:
    """I4 correlation chain + audit writer behavior."""

    @pytest.mark.asyncio
    async def test_correlation_id_propagated(self) -> None:
        """UUID-shaped inbound correlation_id propagates into the task (I4)."""
        tasks = FakeTaskOrchestrator()
        adapter = make_adapter(tasks=tasks)
        correlation_id = str(uuid4())
        event = make_event(correlation_id=correlation_id)

        await adapter.process(event)

        assert tasks.create_calls[0]["correlation_id"].value == UUID(correlation_id)
        assert tasks.create_calls[0]["causation_id"].value == event.event_id

    @pytest.mark.asyncio
    async def test_correlation_id_uuid5_fallback_deterministic(self) -> None:
        """Non-UUID correlation_id (metadata may carry arbitrary strings) →
        deterministic uuid5 fallback — stable across replays (I4)."""
        tasks = FakeTaskOrchestrator()
        adapter = make_adapter(tasks=tasks)
        event = make_event(correlation_id="not-a-uuid")

        await adapter.process(event)

        expected = CorrelationId(
            uuid.uuid5(
                uuid.NAMESPACE_URL, f"automation:compliance_check:{event.event_id}"
            )
        )
        assert tasks.create_calls[0]["correlation_id"].value == expected.value

    @pytest.mark.asyncio
    async def test_audit_writer_optional(self) -> None:
        """AuditWriter is optional — process succeeds without one."""
        adapter = make_adapter()  # audit=None
        outcome = await adapter.process(make_event())
        assert outcome.status == ComplianceCheckB5Status.ENQUEUED

    @pytest.mark.asyncio
    async def test_audit_entry_utc_aware(self) -> None:
        """Audit entries carry a UTC-aware occurred_at (I18/T4)."""
        audit = FakeAuditWriter()
        adapter = make_adapter(audit=audit)
        await adapter.process(make_event())
        assert audit.entries[0].occurred_at == FIXED_NOW
        assert audit.entries[0].occurred_at.utcoffset() is not None

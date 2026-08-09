"""SLABreach B5 adapter — `sla.breached` → durable B5 automation (S8a).

Compatibility adapter for the legacy `SLABreachConsumer` (Stage A of the S8a
migration): it preserves the inbound event contract (same payload fields),
resolves the organization EXPLICITLY from the payload (I17 — never inferred
through nullable `deals.organization_id`), and translates the breach signal
into the frozen B5 command/work descriptors (plan §5.1, policy.py):

- ESCALATION task (S1 TaskOrchestrator) — job_key (ID1):
  ``task:ESCALATION:{deal_id}:{stage_key}:{trigger_event_id}``
- durable escalation execution (S6 ``create_attempt``, ID2) — job_key (ID1):
  ``escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}``
  (the frozen escalation format the S6 ``EscalationExecutionHandler`` parses)

The escalation is NOT triggered here: the adapter only persists the durable
execution attempt (Stage C). The S6 runtime (claim → execute_claimed_work →
``EscalationExecutionHandler`` → ``EscalationService.trigger_escalation``)
later performs escalation + durable NotificationRequest (S7 gateway) +
``escalation.triggered`` outbox event + audit in ONE transaction. The trigger
job_key doubles as the notification dedup_key (N4) — repeated triggers never
duplicate requests.

Idempotency (layered): BaseConsumer dedup (event_id) + deterministic job_keys
(replay-stable: event_id is immutable across redeliveries) + UNIQUE(job_key,
attempt) backstop (ID2). ``create_task`` returns the EXISTING task id for a
duplicate job_key (ID5); ``create_attempt`` returns the EXISTING attempt row.

Org rules (I17 / E2): org-less event → skip + audit (no org-less automation
work); a pre-existing attempt under a DIFFERENT org (cross-org mismatch) →
skip + audit. No hardcoded recipient anywhere on this path (I28/ADR-054 §2.9
— SYSTEM_USER_ID is rejected by the S7 gateway, never written here).

Metrics/audit: every outcome is recorded through the ``AuditWriter`` port
(plan §11.2 — structlog event + ``audit.<event_name>`` counter when the
production writer is wired with the composition metrics).

Stdlib-only at module level (Protocol-typed ports); the production runtime
builder (``build_sla_breach_b5_adapter``) is the ONLY infrastructure import
and is lazy — unit tests inject fakes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Callable, Protocol, runtime_checkable
from uuid import UUID

from backend.core.integration_event import IntegrationEvent
from backend.services.automation.contracts import TaskOrchestrator
from backend.services.automation.domain.enums import TaskPriority
from backend.services.automation.domain.execution import ExecutionWork, WorkType
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    require_utc_aware,
)
from backend.services.automation.ports import AuditEntry, AuditWriter, Clock, UTCClock
from backend.services.automation.repositories import JobExecutionRecord

#: Frozen escalation level for a first SLA breach (policy.py sla.breached).
SLA_BREACH_ESCALATION_LEVEL = 1

#: Frozen task type for SLA breach (policy.py sla.breached → ESCALATION task).
SLA_BREACH_TASK_TYPE = "ESCALATION"

#: Notification/audit event names (plan §11.2 audit vocabulary).
AUDIT_ENQUEUED = "sla_breach_b5_enqueued"
AUDIT_SKIP_NO_ORG = "sla_breach_b5_skip_no_org"
AUDIT_SKIP_ORG_MISMATCH = "sla_breach_b5_skip_org_mismatch"
AUDIT_SKIP_NO_DEAL = "sla_breach_b5_skip_no_deal_id"


class SLABreachB5Status(StrEnum):
    """Outcome of one ``sla.breached`` event through the B5 adapter."""

    #: ESCALATION task created (or existing) + durable escalation attempt persisted.
    ENQUEUED = "enqueued"
    #: Org-less event — skipped + audited (I17); nothing created.
    ORG_MISSING_SKIPPED = "org_missing_skipped"
    #: A pre-existing attempt under a different org — skipped + audited.
    ORG_MISMATCH_SKIPPED = "org_mismatch_skipped"
    #: Missing/malformed deal_id — skipped + audited (legacy parity).
    INVALID_DEAL_SKIPPED = "invalid_deal_skipped"


@dataclass(frozen=True, slots=True)
class SLABreachB5Outcome:
    """Immutable result of the adapter run for one event."""

    status: SLABreachB5Status
    task_id: UUID | None = None
    job_key: str | None = None
    organization_id: UUID | None = None


@runtime_checkable
class ExecutionAttemptCreator(Protocol):
    """Minimal S6 surface the adapter needs (ID2/ID5 idempotent enqueue).

    Implemented by ``AutomationExecutionService.create_attempt``: lookup-first
    on UNIQUE(job_key, attempt) — an existing attempt is returned unchanged.
    """

    async def create_attempt(self, work: ExecutionWork) -> JobExecutionRecord:
        """Idempotently create/get the execution attempt row for ``work``."""
        ...


class SLABreachB5Adapter:
    """Pure B5 adapter: ``sla.breached`` event → task + durable escalation work.

    Ports (injected, Protocol-typed): ``TaskOrchestrator`` (S1), an S6 attempt
    creator, ``AuditWriter`` (optional), ``Clock`` (I18). No ORM, no config,
    no hardcoded identity.
    """

    def __init__(
        self,
        *,
        task_orchestrator: TaskOrchestrator,
        execution_service: ExecutionAttemptCreator,
        audit_writer: AuditWriter | None = None,
        clock: Clock | None = None,
        escalation_level: int = SLA_BREACH_ESCALATION_LEVEL,
    ) -> None:
        self._tasks = task_orchestrator
        self._executions = execution_service
        self._audit = audit_writer
        self._clock = clock or UTCClock()
        self._escalation_level = escalation_level

    # ------------------------------------------------------------------ #
    # entry point                                                         #
    # ------------------------------------------------------------------ #

    async def process(self, event: IntegrationEvent) -> SLABreachB5Outcome:
        """Translate one ``sla.breached`` event into B5 work (Stages A/C).

        Order matters: org is resolved and the durable attempt is checked
        BEFORE any task is created — a cross-org mismatch must never create
        work under the wrong org.
        """
        payload = event.payload or {}
        metadata = event.metadata or {}

        deal_id = self._resolve_deal_id(payload.get("deal_id"))
        if deal_id is None:
            await self._audit_entry(
                AUDIT_SKIP_NO_DEAL, event, deal_id=None, organization_id=None,
                details={"reason": "payload_deal_id_missing_or_invalid"},
            )
            return SLABreachB5Outcome(status=SLABreachB5Status.INVALID_DEAL_SKIPPED)

        org = self._resolve_org(payload.get("organization_id"))
        if org is None:
            await self._audit_entry(
                AUDIT_SKIP_NO_ORG, event, deal_id=deal_id, organization_id=None,
                details={"reason": "payload_org_missing_or_invalid"},
            )
            return SLABreachB5Outcome(status=SLABreachB5Status.ORG_MISSING_SKIPPED)

        stage_key = str(payload.get("stage_key") or "unknown")
        sla_id = payload.get("sla_id")
        correlation_id = self._correlation_id(event, fallback_key=f"automation:sla_breach:{event.event_id}")

        # ── 1. Durable escalation attempt (S6, ID2) — frozen escalation key (ID1) ──
        escalation_key = IdempotencyKey.escalation(
            deal_id, stage_key, self._escalation_level, event.event_id
        )
        work = ExecutionWork(
            work_type=WorkType.ESCALATION_TRIGGER,
            work_id=str(deal_id),
            organization_id=org,
            scheduled_for=self._clock.now(),
            idempotency_key=escalation_key,
            causation_id=CausationId(event.event_id),
            correlation_id=correlation_id,
            payload_ref=f"sla_breach:{sla_id or event.event_id}",
        )
        record = await self._executions.create_attempt(work)

        # ── 2. Cross-org guard: an existing attempt under a different org ──
        if record.organization_id is not None and record.organization_id != org:
            await self._audit_entry(
                AUDIT_SKIP_ORG_MISMATCH, event, deal_id=deal_id, organization_id=org,
                details={"stored_org": str(record.organization_id)},
            )
            return SLABreachB5Outcome(
                status=SLABreachB5Status.ORG_MISMATCH_SKIPPED, organization_id=org
            )

        # ── 3. Idempotent ESCALATION task (S1, ID5) — frozen task key (ID1) ──
        task_key = IdempotencyKey.task(SLA_BREACH_TASK_TYPE, deal_id, stage_key, event.event_id)
        task_id = await self._tasks.create_task(
            task_type=SLA_BREACH_TASK_TYPE,
            deal_id=deal_id,
            organization_id=OrganizationId(org),
            priority=TaskPriority.HIGH,
            title=f"⚠️ SLA Breached: Stage {stage_key}",
            description=(
                f"SLA for stage '{stage_key}' was breached (deal {deal_id}). "
                "Escalate immediately."
            ),
            trigger_event_type="sla.breached",
            trigger_event_id=event.event_id,
            correlation_id=correlation_id,
            causation_id=CausationId(event.event_id),
            due_date=None,
            job_key=task_key,
        )

        await self._audit_entry(
            AUDIT_ENQUEUED, event, deal_id=deal_id, organization_id=org,
            details={"job_key": escalation_key.value, "task_id": str(task_id)},
        )
        return SLABreachB5Outcome(
            status=SLABreachB5Status.ENQUEUED,
            task_id=task_id,
            job_key=escalation_key.value,
            organization_id=org,
        )

    # ------------------------------------------------------------------ #
    # helpers                                                             #
    # ------------------------------------------------------------------ #

    def _resolve_deal_id(self, raw) -> UUID | None:
        """deal_id must be a valid UUID string (legacy parity: missing → skip)."""
        if not raw:
            return None
        try:
            return UUID(str(raw))
        except (ValueError, TypeError, AttributeError):
            return None

    def _resolve_org(self, raw) -> UUID | None:
        """Explicit org from the payload (I17). None → skip+audit upstream.

        Never falls back to a DB read of ``deals.organization_id`` (E2/B2:
        join-org-scope is unprovable while the column is nullable).
        """
        if not raw:
            return None
        try:
            return UUID(str(raw))
        except (ValueError, TypeError, AttributeError):
            return None

    def _correlation_id(self, event: IntegrationEvent, *, fallback_key: str) -> CorrelationId:
        """I4: propagate the inbound correlation_id; deterministic fallback.

        The metadata ``correlation_id`` may be an arbitrary string (not a
        UUID) — a deterministic uuid5 over the fallback key keeps the chain
        stable across retries/replays when the payload is not UUID-shaped.
        """
        raw = (event.metadata or {}).get("correlation_id")
        if raw:
            try:
                return CorrelationId(raw)
            except (ValueError, TypeError, AttributeError):
                pass
        return CorrelationId(uuid.uuid5(uuid.NAMESPACE_URL, fallback_key))

    async def _audit_entry(
        self,
        event_name: str,
        event: IntegrationEvent,
        *,
        deal_id: UUID | None,
        organization_id: UUID | None,
        details: dict | None,
    ) -> None:
        if self._audit is None:
            return
        entry = AuditEntry(
            event_name=event_name,
            occurred_at=require_utc_aware(self._clock.now(), what="occurred_at"),
            deal_id=deal_id,
            organization_id=organization_id,
            trigger_event_id=event.event_id,
            details=details,
        )
        await self._audit.write(entry)


# ---------------------------------------------------------------------------
# Production runtime builder (infrastructure — lazy imports, session-bound)
# ---------------------------------------------------------------------------


def build_sla_breach_b5_adapter(
    session,
    *,
    execution_enabled: bool = False,
    claiming_enabled: bool = False,
    recovery_enabled: bool = False,
    notification_requests_enabled: bool = False,
    system_user_id: UUID | None = None,
    metrics: object | None = None,
) -> SLABreachB5Adapter:
    """Build the production B5 adapter over one ``AsyncSession``.

    Wires the REAL S6/S8 + S3/S4 stack (``build_automation_composition``,
    S7 production NotificationGateway included) plus the S1 TaskOrchestrator
    over the same session/transaction conventions. The ``metrics`` instance
    (default: the composition's own) feeds the audit counters (plan §11.2).
    The caller (consumer) owns the session commit/rollback.

    GAP2a (§5): the S6 runtime flags come from the composition root's
    immutable ``ConsumerRuntimePolicy`` (readiness.py) — NEVER the silent
    defaults. With ``notification_requests_enabled`` OFF the S7 gateway
    raises ``NotificationRequestsDisabled`` (EXPLICIT disabled mode).
    """
    from backend.infrastructure.automation.adapters import (
        SQLAlchemyAutomationTaskEventEmitter,
        SQLAlchemyTransaction,
        StructlogAuditWriter,
    )
    from backend.infrastructure.automation.composition import build_automation_composition
    from backend.infrastructure.automation.repositories.task_repository import (
        SQLAlchemyAutomationTaskRepository,
    )
    from backend.services.automation.task_orchestrator import TaskOrchestratorService

    composition = build_automation_composition(
        session,
        execution_enabled=execution_enabled,
        claiming_enabled=claiming_enabled,
        recovery_enabled=recovery_enabled,
        notification_requests_enabled=notification_requests_enabled,
        system_user_id=system_user_id,
    )
    audit_writer = StructlogAuditWriter(metrics=metrics or composition.metrics)
    orchestrator = TaskOrchestratorService(
        task_repository=SQLAlchemyAutomationTaskRepository(session),
        event_emitter=SQLAlchemyAutomationTaskEventEmitter(session),
        audit_writer=audit_writer,
        transaction=SQLAlchemyTransaction(session),
        system_user_id=system_user_id,
    )
    return SLABreachB5Adapter(
        task_orchestrator=orchestrator,
        execution_service=composition.execution_service,
        audit_writer=audit_writer,
    )


#: Type alias for the consumer's injected runtime factory (session → adapter).
SLABreachB5RuntimeBuilder = Callable[[object], SLABreachB5Adapter]

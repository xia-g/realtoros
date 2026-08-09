"""ComplianceCheck B5 adapter — `compliance.check_failed` → COMPLIANCE_REVIEW task (S8b).

Compatibility adapter for the legacy `ComplianceCheckConsumer` (Stage A of the
S8b migration): it preserves the inbound event contract (same payload fields),
resolves the organization EXPLICITLY from the payload (I17 — never inferred
through nullable `deals.organization_id`), and translates the compliance gate
signal into the frozen B5 command descriptor (plan §5.1, policy.py):

- COMPLIANCE_REVIEW task (S1 TaskOrchestrator, HIGH) — job_key (ID1):
  ``task:COMPLIANCE_REVIEW:{deal_id}:{target_status}:{trigger_event_id}``

The frozen policy for ``compliance.check_failed`` is CREATE_TASK only
(policy.py POLICY_REGISTRY; plan §10 — "execute once (создание COMPLIANCE_REVIEW
задачи); повторная доставка события → dedup + job_key"). There is NO deferred
work: the task creation IS the automation outcome, so no S6 execution attempt
and no NotificationRequest are created on this path (the legacy notification
side effect is replaced by the durable automation task; nothing is expanded at
migration time). ``compliance.check_passed`` has NO policy entry — it is a
no-action event (legacy audit: logged, no side effect); the adapter returns
``NO_ACTION`` without creating anything.

Automation does NOT own compliance evaluation: the check result (failed/passed,
current/target status, reasons) arrives in the event payload from
`ComplianceService._emit_compliance_event` (compliance_service.py:360) and is
consumed read-only. No writes into `compliance.organization_profiles`, no
compliance logic duplication.

Idempotency (layered): BaseConsumer dedup (event_id) + deterministic job_key
(replay-stable: event_id is immutable across redeliveries) + the repository's
UNIQUE(job_key) backstop (ID5). ``create_task`` returns the EXISTING task id for
a duplicate job_key (ID5, org-scoped lookup).

Org rules (I17 / E2): org-less event → skip + audit (no org-less automation
work); a pre-existing task for the same job_key under a DIFFERENT org
(cross-org mismatch — pathological, same event_id can only carry the payload
org, but the global UNIQUE(job_key) makes a second insert fail) → skip + audit
BEFORE any write. No hardcoded recipient anywhere on this path (I28/ADR-054
§2.9 — no notification is written here at all).

Metrics/audit: every outcome is recorded through the ``AuditWriter`` port
(plan §11.2 — structlog event + ``audit.<event_name>`` counter when the
production writer is wired with the composition metrics).

Stdlib-only at module level (Protocol-typed ports); the production runtime
builder (``build_compliance_check_b5_adapter``) is the ONLY infrastructure
import and is lazy — unit tests inject fakes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Awaitable, Callable, Protocol, runtime_checkable
from uuid import UUID

from backend.core.integration_event import IntegrationEvent
from backend.services.automation.contracts import TaskOrchestrator
from backend.services.automation.domain.enums import TaskPriority
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    require_utc_aware,
)
from backend.services.automation.ports import AuditEntry, AuditWriter, Clock, UTCClock

#: Frozen task type for a failed compliance check (policy.py compliance.check_failed).
COMPLIANCE_REVIEW_TASK_TYPE = "COMPLIANCE_REVIEW"

#: Inbound trigger event types this adapter reacts to (legacy registration parity).
TRIGGER_EVENT_CHECK_FAILED = "compliance.check_failed"
TRIGGER_EVENT_CHECK_PASSED = "compliance.check_passed"

#: Notification/audit event names (plan §11.2 audit vocabulary).
AUDIT_ENQUEUED = "compliance_check_b5_enqueued"
AUDIT_SKIP_NO_ORG = "compliance_check_b5_skip_no_org"
AUDIT_SKIP_ORG_MISMATCH = "compliance_check_b5_skip_org_mismatch"
AUDIT_SKIP_NO_DEAL = "compliance_check_b5_skip_no_deal_id"
AUDIT_NO_ACTION = "compliance_check_b5_no_action_check_passed"


class ComplianceCheckB5Status(StrEnum):
    """Outcome of one compliance event through the B5 adapter."""

    #: COMPLIANCE_REVIEW task created (or existing) for a failed check.
    ENQUEUED = "enqueued"
    #: ``compliance.check_passed`` — no policy action, nothing created (logged).
    NO_ACTION = "no_action"
    #: Org-less event — skipped + audited (I17); nothing created.
    ORG_MISSING_SKIPPED = "org_missing_skipped"
    #: A pre-existing task for this job_key under a different org — skipped + audited.
    ORG_MISMATCH_SKIPPED = "org_mismatch_skipped"
    #: Missing/malformed deal_id — skipped + audited (legacy parity).
    INVALID_DEAL_SKIPPED = "invalid_deal_skipped"


@dataclass(frozen=True, slots=True)
class ComplianceCheckB5Outcome:
    """Immutable result of the adapter run for one event."""

    status: ComplianceCheckB5Status
    task_id: UUID | None = None
    job_key: str | None = None
    organization_id: UUID | None = None


@runtime_checkable
class TaskOrgResolver(Protocol):
    """Cross-org job_key lookup (defense-in-depth, ID5/UNIQUE(job_key) guard).

    Implemented in production by a lazy closure over the session
    (``SELECT organization_id FROM automation_tasks WHERE job_key = :key``);
    unit tests inject fakes. Optional — when absent the check is skipped and
    the repository's UNIQUE(job_key) backstop remains the last line of defense.
    """

    async def task_org_by_job_key(self, job_key: str) -> UUID | None:
        """Return the org of an existing task with ``job_key``, or None."""
        ...


class ComplianceCheckB5Adapter:
    """Pure B5 adapter: ``compliance.check_failed`` → COMPLIANCE_REVIEW task.

    Ports (injected, Protocol-typed): ``TaskOrchestrator`` (S1), ``AuditWriter``
    (optional), ``Clock`` (I18), ``TaskOrgResolver`` (optional). No ORM, no
    config, no hardcoded identity, no notification writes.
    """

    def __init__(
        self,
        *,
        task_orchestrator: TaskOrchestrator,
        audit_writer: AuditWriter | None = None,
        clock: Clock | None = None,
        task_org_resolver: TaskOrgResolver | None = None,
    ) -> None:
        self._tasks = task_orchestrator
        self._audit = audit_writer
        self._clock = clock or UTCClock()
        self._task_org_resolver = task_org_resolver

    # ------------------------------------------------------------------ #
    # entry point                                                         #
    # ------------------------------------------------------------------ #

    async def process(self, event: IntegrationEvent) -> ComplianceCheckB5Outcome:
        """Translate one compliance event into B5 work (Stages A/C).

        Order matters: the event type gate (check_passed → no action) and the
        org resolution happen BEFORE any task is created; a cross-org mismatch
        must never create work under the wrong org.
        """
        payload = event.payload or {}

        # ── 0. Event-type gate: only check_failed has a policy action ──
        if event.event_type != TRIGGER_EVENT_CHECK_FAILED:
            await self._audit_entry(
                AUDIT_NO_ACTION, event, deal_id=None, organization_id=None,
                details={"event_type": event.event_type},
            )
            return ComplianceCheckB5Outcome(status=ComplianceCheckB5Status.NO_ACTION)

        deal_id = self._resolve_deal_id(payload.get("deal_id"))
        if deal_id is None:
            await self._audit_entry(
                AUDIT_SKIP_NO_DEAL, event, deal_id=None, organization_id=None,
                details={"reason": "payload_deal_id_missing_or_invalid"},
            )
            return ComplianceCheckB5Outcome(status=ComplianceCheckB5Status.INVALID_DEAL_SKIPPED)

        org = self._resolve_org(payload.get("organization_id"))
        if org is None:
            await self._audit_entry(
                AUDIT_SKIP_NO_ORG, event, deal_id=deal_id, organization_id=None,
                details={"reason": "payload_org_missing_or_invalid"},
            )
            return ComplianceCheckB5Outcome(status=ComplianceCheckB5Status.ORG_MISSING_SKIPPED)

        current_status = str(payload.get("current_status") or "unknown")
        target_status = str(payload.get("target_status") or "unknown")
        reasons = payload.get("reasons") or []
        correlation_id = self._correlation_id(
            event, fallback_key=f"automation:compliance_check:{event.event_id}"
        )

        # ── 1. Frozen task key (ID1): task:COMPLIANCE_REVIEW:{deal}:{target}:{event} ──
        # target_status is the blocked transition target — the workflow "stage"
        # being reviewed (deterministic, immutable in the event payload).
        task_key = IdempotencyKey.task(
            COMPLIANCE_REVIEW_TASK_TYPE, deal_id, target_status, event.event_id
        )

        # ── 2. Cross-org guard: a pre-existing task under a different org ──
        if self._task_org_resolver is not None:
            existing_org = await self._task_org_resolver.task_org_by_job_key(task_key.value)
            if existing_org is not None and existing_org != org:
                await self._audit_entry(
                    AUDIT_SKIP_ORG_MISMATCH, event, deal_id=deal_id, organization_id=org,
                    details={"stored_org": str(existing_org)},
                )
                return ComplianceCheckB5Outcome(
                    status=ComplianceCheckB5Status.ORG_MISMATCH_SKIPPED, organization_id=org
                )

        # ── 3. Idempotent COMPLIANCE_REVIEW task (S1, ID5) ──
        reasons_text = "\n".join(f"  • {r}" for r in reasons) if reasons else "No reasons provided"
        task_id = await self._tasks.create_task(
            task_type=COMPLIANCE_REVIEW_TASK_TYPE,
            deal_id=deal_id,
            organization_id=OrganizationId(org),
            priority=TaskPriority.HIGH,
            title=f"❌ Compliance Check Failed: {current_status} → {target_status}",
            description=(
                f"Transition from '{current_status}' to '{target_status}' was denied "
                f"(deal {deal_id}).\nReasons:\n{reasons_text}"
            ),
            trigger_event_type=TRIGGER_EVENT_CHECK_FAILED,
            trigger_event_id=event.event_id,
            correlation_id=correlation_id,
            causation_id=CausationId(event.event_id),
            due_date=None,
            job_key=task_key,
        )

        await self._audit_entry(
            AUDIT_ENQUEUED, event, deal_id=deal_id, organization_id=org,
            details={"job_key": task_key.value, "task_id": str(task_id)},
        )
        return ComplianceCheckB5Outcome(
            status=ComplianceCheckB5Status.ENQUEUED,
            task_id=task_id,
            job_key=task_key.value,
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


class _SessionBoundTaskOrgResolver:
    """Session-bound cross-org job_key resolver (ID5 UNIQUE(job_key) guard).

    The frozen ``TaskOrgResolver`` protocol is called by the adapter as a
    METHOD (``resolver.task_org_by_job_key(...)``) — a bare closure would not
    expose the attribute, so the session closure is wrapped here.
    """

    def __init__(self, resolver: Callable[[str], Awaitable[UUID | None]]) -> None:
        self._resolver = resolver

    async def task_org_by_job_key(self, job_key: str) -> UUID | None:
        return await self._resolver(job_key)


def build_compliance_check_b5_adapter(
    session,
    *,
    execution_enabled: bool = False,
    claiming_enabled: bool = False,
    recovery_enabled: bool = False,
    notification_requests_enabled: bool = False,
    system_user_id: UUID | None = None,
    metrics: object | None = None,
) -> ComplianceCheckB5Adapter:
    """Build the production B5 adapter over one ``AsyncSession``.

    Wires the REAL S1 TaskOrchestrator over the same session/transaction
    conventions (``SQLAlchemyAutomationTaskRepository`` + outbox emitter +
    ``SQLAlchemyTransaction``) plus the ``StructlogAuditWriter`` and a
    session-bound cross-org job_key resolver (UNIQUE(job_key) guard, ID5).
    The caller (consumer) owns the session commit/rollback.

    GAP2a (§3/§5): the S6 runtime flags are accepted for UNIFORM policy
    wiring from the composition root (``ConsumerRuntimePolicy``), but the
    CREATE_TASK-only path consumes NONE of them — the COMPLIANCE_REVIEW task
    IS the automation outcome (no deferred work, no notification), so the
    immediate path needs no scheduler/execution deps. They are deliberately
    not wired anywhere here; the readiness model reports this consumer as
    ``ready`` whenever its routing flag is ON.
    """
    from backend.infrastructure.automation.adapters import (
        SQLAlchemyAutomationTaskEventEmitter,
        SQLAlchemyTransaction,
        StructlogAuditWriter,
    )
    from backend.infrastructure.automation.repositories.task_repository import (
        SQLAlchemyAutomationTaskRepository,
    )
    from backend.models.automation_task import AutomationTask
    from backend.services.automation.task_orchestrator import TaskOrchestratorService

    audit_writer = StructlogAuditWriter(metrics=metrics)
    orchestrator = TaskOrchestratorService(
        task_repository=SQLAlchemyAutomationTaskRepository(session),
        event_emitter=SQLAlchemyAutomationTaskEventEmitter(session),
        audit_writer=audit_writer,
        transaction=SQLAlchemyTransaction(session),
        system_user_id=system_user_id,
    )

    async def _task_org_by_job_key(job_key: str) -> UUID | None:
        from sqlalchemy import select

        row = await session.execute(
            select(AutomationTask.organization_id).where(AutomationTask.job_key == job_key)
        )
        return row.scalar_one_or_none()

    return ComplianceCheckB5Adapter(
        task_orchestrator=orchestrator,
        audit_writer=audit_writer,
        task_org_resolver=_SessionBoundTaskOrgResolver(_task_org_by_job_key),
    )


#: Type alias for the consumer's injected runtime factory (session → adapter).
ComplianceCheckB5RuntimeBuilder = Callable[[object], ComplianceCheckB5Adapter]

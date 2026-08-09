"""CheckpointReminder B5 adapter — `checkpoint.completed` → STAGE_ENTRY reminder (S8c).

Compatibility adapter for the legacy `CheckpointReminderConsumer` (Stage A of
the S8c migration): it preserves the inbound event contract (same payload
fields), resolves the organization EXPLICITLY from the payload (I17 — never
inferred through nullable `deals.organization_id`), and translates the
checkpoint-completion signal into the frozen B5 command descriptor
(plan §5.1, policy.py):

- STAGE_ENTRY reminder (S3 ReminderService, PENDING) — job_key (ID1):
  ``checkpoint:{checkpoint_id}:{reminder_occurrence}:{handler_version}``

The frozen policy for ``checkpoint.completed`` is ADVANCE_READY_HINT only
(policy.py POLICY_REGISTRY; read-only W2, NO CREATE_TASK) — so the B5 outcome
is a reminder/notification, NOT a task: a PENDING reminder is scheduled to the
deal's resolved recipient ("checkpoint completed — review remaining checkpoints
and proceed to the next stage when ready", legacy parity). The notification
itself is produced LATER by the S3/S7 runtime: ``send_reminder`` (S3, CAS
PENDING → SENT) writes the durable NotificationRequest (S7 N1 writer) +
``reminder.sent`` outbox event + audit in ONE transaction (dedup key =
``reminder:send:{reminder_id}``, N4). Nothing is expanded at migration time.

send_at anchor (v1): the v1 WorkflowGateway exposes NO workflow deadline read
for checkpoints, so the anchor is the deterministic ``clock.now() +
CHECKPOINT_REMINDER_SEND_DELAY`` (24 h) — documented v1 choice; a real
deadline anchor (next stage deadline − offset, I19/T3) lands with the
WorkflowGateway deadline read (policy wiring, later slice). SlaDeadline is NOT
used: SLA deadlines belong to deal_slas (SLAService owner), not checkpoints.

Recipient (N3, I28/ADR-054 §2.9): NEVER hardcoded. The adapter resolves the
recipient through the ``RecipientResolver`` port (production: the deal creator
via a DealGateway-shaped read over ``deals.created_by`` — the deal's creator is
the natural recipient of stage-progress nudges; ``created_by`` is NOT NULL).
An unresolvable recipient → skip + audit (no org-less / recipient-less
automation work).

Idempotency (layered): BaseConsumer dedup (event_id) + deterministic job_key
(replay-stable: aggregate_id/event_id are immutable across redeliveries) + the
repository's UNIQUE(job_key) backstop (ID5). ``schedule_reminder`` returns the
EXISTING reminder id for a duplicate job_key (ID5, org-scoped lookup).

Org rules (I17 / E2): org-less event → skip + audit (no org-less automation
work); a pre-existing reminder for the same job_key under a DIFFERENT org
(cross-org mismatch — pathological, same event can only carry the payload org,
but the global UNIQUE(job_key) makes a second insert fail) → skip + audit
BEFORE any write.

Obsolete-reminder suppression: a reminder whose deal already advanced past the
stage (checkpoint completed ⇒ stage progress) must never fire. This is covered
by the S6 ``ReminderExecutionHandler`` (handlers.py): ``send_reminder`` on a
CANCELLED reminder raises ``InvalidLifecycleTransition`` → the handler returns
``obsolete()`` (terminal success, never retried). Cancel is CAS + idempotent
(M8: deal advanced or stale > grace) — the adapter does NOT duplicate that
logic; it only schedules.

Out-of-order events: each ``checkpoint.completed`` carries its own frozen key
(checkpoint_id from the event aggregate) — arrivals in any order each schedule
their own deterministic reminder; no clobbering.

Metrics/audit: every outcome is recorded through the ``AuditWriter`` port
(plan §11.2 — structlog event + ``audit.<event_name>`` counter when the
production writer is wired with the composition metrics).

Stdlib-only at module level (Protocol-typed ports); the production runtime
builder (``build_checkpoint_reminder_b5_adapter``) is the ONLY infrastructure
import and is lazy — unit tests inject fakes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Awaitable, Callable, Protocol, runtime_checkable
from uuid import UUID

from backend.core.integration_event import IntegrationEvent
from backend.services.automation.contracts import ReminderService
from backend.services.automation.domain.primitives import (
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    require_utc_aware,
)
from backend.services.automation.ports import AuditEntry, AuditWriter, Clock, UTCClock

#: Frozen reminder type for checkpoint completion (fits the CHECK constraint
#: ('SLA_WARNING','STAGE_ENTRY') — migration 049; semantically the stage-progress
#: nudge. STAGE_ENTRY is used because checkpoint.completed means "stage work
#: done → proceed", the stage-entry reminder family; NO new migration (057
#: forbidden — the CHECK is frozen).
CHECKPOINT_REMINDER_TYPE = "STAGE_ENTRY"

#: Frozen job_key segments (ID1): ``checkpoint:{checkpoint_id}:{occurrence}:{version}``.
#: v1 sends exactly ONE reminder per checkpoint completion.
CHECKPOINT_REMINDER_OCCURRENCE = "1"
CHECKPOINT_REMINDER_HANDLER_VERSION = "v1"

#: v1 send_at anchor: deterministic now + 24 h (documented choice — no workflow
#: deadline read in the v1 gateway; a real deadline anchor lands with the
#: WorkflowGateway deadline read).
CHECKPOINT_REMINDER_SEND_DELAY = timedelta(hours=24)

#: Inbound trigger event type this adapter reacts to (legacy registration parity).
TRIGGER_EVENT_CHECKPOINT_COMPLETED = "checkpoint.completed"

#: Notification/audit event names (plan §11.2 audit vocabulary).
AUDIT_ENQUEUED = "checkpoint_reminder_b5_enqueued"
AUDIT_SKIP_NO_ORG = "checkpoint_reminder_b5_skip_no_org"
AUDIT_SKIP_ORG_MISMATCH = "checkpoint_reminder_b5_skip_org_mismatch"
AUDIT_SKIP_NO_DEAL = "checkpoint_reminder_b5_skip_no_deal_id"
AUDIT_SKIP_NO_RECIPIENT = "checkpoint_reminder_b5_skip_no_recipient"


class CheckpointReminderB5Status(StrEnum):
    """Outcome of one checkpoint.completed event through the B5 adapter."""

    #: STAGE_ENTRY reminder scheduled (or existing) for a completed checkpoint.
    ENQUEUED = "enqueued"
    #: Org-less event — skipped + audited (I17); nothing created.
    ORG_MISSING_SKIPPED = "org_missing_skipped"
    #: A pre-existing reminder for this job_key under a different org — skipped + audited.
    ORG_MISMATCH_SKIPPED = "org_mismatch_skipped"
    #: Missing/malformed deal_id — skipped + audited (legacy parity).
    INVALID_DEAL_SKIPPED = "invalid_deal_skipped"
    #: Recipient unresolvable — skipped + audited (N3, never hardcoded).
    RECIPIENT_MISSING_SKIPPED = "recipient_missing_skipped"


@dataclass(frozen=True, slots=True)
class CheckpointReminderB5Outcome:
    """Immutable result of the adapter run for one event."""

    status: CheckpointReminderB5Status
    reminder_id: UUID | None = None
    job_key: str | None = None
    organization_id: UUID | None = None


@runtime_checkable
class RecipientResolver(Protocol):
    """Resolve the reminder recipient for a deal (N3 — never hardcoded).

    Implemented in production by a DealGateway-shaped session read
    (``deals.created_by`` — the deal creator; NOT NULL); unit tests inject
    fakes. ``None`` = unresolvable recipient (unknown deal / no creator) → the
    adapter skips + audits (no recipient-less automation work).
    """

    async def resolve_recipient(
        self, *, deal_id: UUID, organization_id: UUID
    ) -> UUID | None:
        """Return the recipient user id for ``deal_id``, or None."""
        ...


@runtime_checkable
class ReminderOrgResolver(Protocol):
    """Cross-org job_key lookup (defense-in-depth, ID5/UNIQUE(job_key) guard).

    Implemented in production by a lazy closure over the session
    (``SELECT organization_id FROM automation_reminders WHERE job_key = :key``);
    unit tests inject fakes. Optional — when absent the check is skipped and
    the repository's UNIQUE(job_key) backstop remains the last line of defense.
    """

    async def reminder_org_by_job_key(self, job_key: str) -> UUID | None:
        """Return the org of an existing reminder with ``job_key``, or None."""
        ...


class CheckpointReminderB5Adapter:
    """Pure B5 adapter: ``checkpoint.completed`` → STAGE_ENTRY reminder.

    Ports (injected, Protocol-typed): ``ReminderService`` (S3), a recipient
    resolver (N3), ``AuditWriter`` (optional), ``Clock`` (I18),
    ``ReminderOrgResolver`` (optional). No ORM, no config, no hardcoded
    identity, no workflow writes (I24 — the adapter never touches workflow
    tables; the ADVANCE_READY hint stays read-only in the WorkflowGateway).
    """

    def __init__(
        self,
        *,
        reminder_service: ReminderService,
        recipient_resolver: RecipientResolver,
        audit_writer: AuditWriter | None = None,
        clock: Clock | None = None,
        reminder_org_resolver: ReminderOrgResolver | None = None,
    ) -> None:
        self._reminders = reminder_service
        self._recipient_resolver = recipient_resolver
        self._audit = audit_writer
        self._clock = clock or UTCClock()
        self._reminder_org_resolver = reminder_org_resolver

    # ------------------------------------------------------------------ #
    # entry point                                                         #
    # ------------------------------------------------------------------ #

    async def process(self, event: IntegrationEvent) -> CheckpointReminderB5Outcome:
        """Translate one checkpoint.completed event into B5 work (Stages A/C).

        Order matters: the deal/org gates and the cross-org check happen
        BEFORE any reminder is scheduled — a cross-org mismatch must never
        create work under the wrong org, and a recipient-less event is never
        scheduled (N3).
        """
        payload = event.payload or {}

        deal_id = self._resolve_deal_id(payload.get("deal_id"))
        if deal_id is None:
            await self._audit_entry(
                AUDIT_SKIP_NO_DEAL, event, deal_id=None, organization_id=None,
                details={"reason": "payload_deal_id_missing_or_invalid"},
            )
            return CheckpointReminderB5Outcome(
                status=CheckpointReminderB5Status.INVALID_DEAL_SKIPPED
            )

        org = self._resolve_org(payload.get("organization_id"))
        if org is None:
            await self._audit_entry(
                AUDIT_SKIP_NO_ORG, event, deal_id=deal_id, organization_id=None,
                details={"reason": "payload_org_missing_or_invalid"},
            )
            return CheckpointReminderB5Outcome(
                status=CheckpointReminderB5Status.ORG_MISSING_SKIPPED
            )

        checkpoint_key = str(payload.get("checkpoint_key") or "unknown")
        stage = str(payload.get("stage") or "unknown")
        label = str(payload.get("label") or checkpoint_key)
        correlation_id = self._correlation_id(
            event, fallback_key=f"automation:checkpoint_reminder:{event.event_id}"
        )

        # ── 1. Frozen reminder key (ID1): checkpoint:{checkpoint_id}:1:v1 ──
        # checkpoint_id = the event aggregate (the checkpoint UUID, mapped by
        # EventAdapter entity_id→aggregate_id); deterministic + immutable
        # across redeliveries → replay-stable. Unparseable aggregate falls
        # back to the event id (the durable identity).
        checkpoint_id = self._resolve_checkpoint_id(event)
        reminder_key = IdempotencyKey(
            f"checkpoint:{checkpoint_id}:"
            f"{CHECKPOINT_REMINDER_OCCURRENCE}:{CHECKPOINT_REMINDER_HANDLER_VERSION}"
        )

        # ── 2. Cross-org guard: a pre-existing reminder under a different org ──
        if self._reminder_org_resolver is not None:
            existing_org = await self._reminder_org_resolver.reminder_org_by_job_key(
                reminder_key.value
            )
            if existing_org is not None and existing_org != org:
                await self._audit_entry(
                    AUDIT_SKIP_ORG_MISMATCH, event, deal_id=deal_id, organization_id=org,
                    details={"stored_org": str(existing_org)},
                )
                return CheckpointReminderB5Outcome(
                    status=CheckpointReminderB5Status.ORG_MISMATCH_SKIPPED,
                    organization_id=org,
                )

        # ── 3. Recipient resolution (N3 — never hardcoded) ──
        recipient = await self._recipient_resolver.resolve_recipient(
            deal_id=deal_id, organization_id=org
        )
        if recipient is None:
            await self._audit_entry(
                AUDIT_SKIP_NO_RECIPIENT, event, deal_id=deal_id, organization_id=org,
                details={"reason": "recipient_unresolvable", "checkpoint_key": checkpoint_key},
            )
            return CheckpointReminderB5Outcome(
                status=CheckpointReminderB5Status.RECIPIENT_MISSING_SKIPPED,
                organization_id=org,
            )

        # ── 4. Idempotent STAGE_ENTRY reminder (S3, ID5) — v1 anchor: now+offset ──
        now = require_utc_aware(self._clock.now(), what="send_at_anchor")
        send_at = now + CHECKPOINT_REMINDER_SEND_DELAY
        reminder_id = await self._reminders.schedule_reminder(
            reminder_type=CHECKPOINT_REMINDER_TYPE,
            deal_id=deal_id,
            organization_id=OrganizationId(org),
            recipient_user_id=recipient,
            send_at=send_at,
            trigger_event_type=TRIGGER_EVENT_CHECKPOINT_COMPLETED,
            trigger_event_id=event.event_id,
            correlation_id=correlation_id,
            causation_id=CausationId(event.event_id),
            job_key=reminder_key,
        )

        await self._audit_entry(
            AUDIT_ENQUEUED, event, deal_id=deal_id, organization_id=org,
            details={
                "job_key": reminder_key.value,
                "reminder_id": str(reminder_id),
                "checkpoint_key": checkpoint_key,
                "stage": stage,
                "recipient_user_id": str(recipient),
                "send_at": send_at.isoformat(),
            },
        )
        return CheckpointReminderB5Outcome(
            status=CheckpointReminderB5Status.ENQUEUED,
            reminder_id=reminder_id,
            job_key=reminder_key.value,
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

    def _resolve_checkpoint_id(self, event: IntegrationEvent) -> UUID:
        """Checkpoint identity for the frozen key (ID1).

        The event aggregate IS the checkpoint UUID (EventAdapter maps
        entity_id → aggregate_id). A malformed/missing aggregate falls back to
        the event id — both are immutable across redeliveries (replay-stable).
        """
        raw = event.aggregate_id
        if raw:
            try:
                return UUID(str(raw))
            except (ValueError, TypeError, AttributeError):
                pass
        return event.event_id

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


class _SessionBoundRecipientResolver:
    """Session-bound recipient resolver (N3 — never hardcoded).

    The frozen ``RecipientResolver`` protocol is called by the adapter as a
    METHOD (``resolver.resolve_recipient(...)``) — a bare closure would not
    expose the attribute, so the session closure is wrapped here.
    """

    def __init__(
        self, resolver: Callable[..., Awaitable[UUID | None]]
    ) -> None:
        self._resolver = resolver

    async def resolve_recipient(
        self, *, deal_id: UUID, organization_id: UUID
    ) -> UUID | None:
        return await self._resolver(deal_id=deal_id, organization_id=organization_id)


class _SessionBoundReminderOrgResolver:
    """Session-bound cross-org job_key resolver (ID5 UNIQUE(job_key) guard).

    The frozen ``ReminderOrgResolver`` protocol is called by the adapter as a
    METHOD (``resolver.reminder_org_by_job_key(...)``) — a bare closure would
    not expose the attribute, so the session closure is wrapped here.
    """

    def __init__(self, resolver: Callable[[str], Awaitable[UUID | None]]) -> None:
        self._resolver = resolver

    async def reminder_org_by_job_key(self, job_key: str) -> UUID | None:
        return await self._resolver(job_key)


def build_checkpoint_reminder_b5_adapter(
    session,
    *,
    execution_enabled: bool = False,
    claiming_enabled: bool = False,
    recovery_enabled: bool = False,
    notification_requests_enabled: bool = False,
    system_user_id: UUID | None = None,
    metrics: object | None = None,
) -> CheckpointReminderB5Adapter:
    """Build the production B5 adapter over one ``AsyncSession``.

    Wires the REAL S3 ReminderService from ``build_automation_composition``
    (production S7 NotificationGateway + outbox emitters included — the send
    path later writes the durable NotificationRequest, N1) plus the
    ``StructlogAuditWriter``, a DealGateway-shaped recipient resolver over the
    same session (deal creator = recipient, N3) and a session-bound cross-org
    job_key resolver (UNIQUE(job_key) guard, ID5). The caller (consumer) owns
    the session commit/rollback.

    GAP2a (§5): the S6 runtime flags are passed through into the composition —
    the S7 NotificationGateway is ``enabled=notification_requests_enabled``:
    with the flag OFF the gateway raises ``NotificationRequestsDisabled``
    (EXPLICIT disabled mode — never a silent notification drop). The
    composition root hands these flags from the immutable
    ``ConsumerRuntimePolicy`` (readiness.py); no env reads here.
    """
    from backend.infrastructure.automation.adapters import StructlogAuditWriter
    from backend.infrastructure.automation.composition import build_automation_composition
    from backend.models.automation_reminder import AutomationReminder
    from backend.models.deal import Deal

    composition = build_automation_composition(
        session,
        execution_enabled=execution_enabled,
        claiming_enabled=claiming_enabled,
        recovery_enabled=recovery_enabled,
        notification_requests_enabled=notification_requests_enabled,
        system_user_id=system_user_id,
    )
    audit_writer = StructlogAuditWriter(metrics=metrics or composition.metrics)

    async def _resolve_recipient(*, deal_id: UUID, organization_id: UUID) -> UUID | None:
        from sqlalchemy import select

        row = await session.execute(
            select(Deal.created_by).where(Deal.id == deal_id)
        )
        return row.scalar_one_or_none()

    async def _reminder_org_by_job_key(job_key: str) -> UUID | None:
        from sqlalchemy import select

        row = await session.execute(
            select(AutomationReminder.organization_id).where(
                AutomationReminder.job_key == job_key
            )
        )
        return row.scalar_one_or_none()

    return CheckpointReminderB5Adapter(
        reminder_service=composition.reminder_service,
        recipient_resolver=_SessionBoundRecipientResolver(_resolve_recipient),
        audit_writer=audit_writer,
        reminder_org_resolver=_SessionBoundReminderOrgResolver(_reminder_org_by_job_key),
    )


#: Type alias for the consumer's injected runtime factory (session → adapter).
CheckpointReminderB5RuntimeBuilder = Callable[[object], CheckpointReminderB5Adapter]

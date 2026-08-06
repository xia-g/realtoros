"""EscalationService — S4 application service owning ``automation_escalations``.

Stdlib-only application service (contracts.py S4). Implements the frozen
``EscalationService`` Protocol (``trigger_escalation`` / ``resolve`` /
``dismiss``) — freeze §4.3 lifecycle (TRIGGERED → RESOLVED / DISMISSED,
CAS I23), plan §5.4.

Design rules (mirroring TaskOrchestratorService / AssignmentService /
ReminderService, freeze §2/§3):

- Dependencies are PORTS (repositories.py ``AutomationEscalationRepository`` /
  ports.py ``NotificationGateway`` / ``AuditWriter`` / ``Clock``) plus the
  local ``EscalationEventEmitter`` seam (writes ``escalation.triggered`` /
  ``escalation.resolved`` into the Transactional Outbox, I10, in the SAME
  transaction). No infra/config imports; commit/rollback owned HERE
  (repositories flush only).
- One command = one transaction: escalation mutation + outbox event + audit
  (+ notification request on trigger) commit atomically; any failure rolls
  back and propagates.
- Idempotency (ID5/N4): a duplicate ``job_key`` trigger returns the EXISTING
  escalation id with no second event/request/audit; a repeated resolve/dismiss
  against the already-reached terminal state is a stable no-op (commit, no
  event, no write).
- Claim semantics (I23/S5): the frozen schema (freeze §4.3) has NO claim
  columns — the atomic CAS transition (``WHERE status='TRIGGERED'``,
  rowcount=1 = claim acquired) IS the claim. A stale/concurrent resolve or
  dismiss (row already terminal) is rejected deterministically via
  ``InvalidLifecycleTransition``; the service never releases/reacquires.
- Notification boundary (plan §14, N1–N4): ``trigger_escalation`` builds a
  ``NotificationRequest`` (ports.py) with the RESOLVED recipient
  (``escalated_to_user_id`` — never hardcoded, never re-resolved), the
  escalation as the source aggregate, deal ref, ``template_key`` derived from
  the level, a stable ``dedup_key`` (= the trigger job_key, ID1/N4) and I4
  causation/correlation — written by ``NotificationGateway.create_request``
  in the SAME transaction as the escalation INSERT. A repeated trigger
  command does NOT create a duplicate request.
- Events: ONLY the frozen contracts.py events — ``escalation.triggered`` and
  ``escalation.resolved`` (freeze §5.2). Dismiss emits
  ``escalation.resolved`` with ``resolution_type="DISMISSED"`` (plan §5.4).
- Validation: actor identity (ADR-054 §2.9 — USER actors carry users.id,
  SYSTEM_USER_ID is never an actor), org snapshot required (I17), UTC-only
  timestamps (I18 — clock.now() is UTC).

Deliberately NOT implemented in this slice (frozen target, later integration):

- ESCALATION task creation inside ``trigger_escalation`` (freeze §4 S4 row /
  plan §5.4 tx boundary: "escalation + ESCALATION task + notification request
  — одна tx"). TaskOrchestrator (S1) owns its own transaction boundary
  (commit inside ``create_task``), so composing it here would break
  one-command-one-transaction atomicity; the notification request + the
  ``escalation.triggered`` outbox event ARE the deferred integration seam
  (task creation lands with the B5.4 consumer wiring).
- No OBSOLETE / CANCELLED / FAILED escalation states and no claim fields —
  the frozen enum is exactly TRIGGERED / RESOLVED / DISMISSED (freeze §4.3);
  no events exist for them in freeze §5.2.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from backend.services.automation.contracts import (
    EVENT_ESCALATION_RESOLVED,
    EVENT_ESCALATION_TRIGGERED,
    EscalationResolvedEvent,
    EscalationTriggeredEvent,
)
from backend.services.automation.domain.enums import EscalationStatus
from backend.services.automation.domain.primitives import (
    ActorType,
    CausationId,
    CorrelationId,
    IdempotencyKey,
    OrganizationId,
    SourceIdentity,
)
from backend.services.automation.errors import (
    AutomationNotFound,
    InvalidActorIdentity,
    InvalidLifecycleTransition,
    SourceOrganizationMissing,
)
from backend.services.automation.ports import (
    AuditEntry,
    AuditWriter,
    Clock,
    NotificationGateway,
    NotificationRequest,
    UTCClock,
)
from backend.services.automation.repositories import (
    AutomationEscalationRepository,
    EscalationRecord,
)
from backend.services.automation.task_orchestrator import TransactionBoundary

#: Notification ``notification_type`` for escalation triggers (delivery
#: channels are outside Automation, B5.6+; template selection via template_key).
NOTIFICATION_TYPE_ESCALATION = "escalation"

#: ``resolution_type`` stamped on the ``escalation.resolved`` event for the
#: dismiss path (plan §5.4: dismiss + escalation.resolved(DISMISSED)).
RESOLUTION_TYPE_DISMISSED = "DISMISSED"


@runtime_checkable
class EscalationEventEmitter(Protocol):
    """Writes ``escalation.triggered`` / ``escalation.resolved`` into
    ``event_outbox`` (Transactional Outbox, I10).

    The emitter INSERTs in the caller's transaction — it never commits; the
    EscalationService owns the transaction boundary. ``causation_id`` is the
    immediate cause (trigger event id / job key) preserved in outbox metadata
    (I4).
    """

    async def emit_triggered(
        self, event: EscalationTriggeredEvent, *, causation_id: str | None = None
    ) -> None: ...

    async def emit_resolved(
        self, event: EscalationResolvedEvent, *, causation_id: str | None = None
    ) -> None: ...


def _org_uuid(organization_id: OrganizationId | UUID | None) -> UUID | None:
    """Normalize the org snapshot value object to a plain UUID."""
    if organization_id is None:
        return None
    if isinstance(organization_id, OrganizationId):
        return organization_id.value
    return organization_id


class EscalationService:
    """S4 ``EscalationService`` — application entry point for
    ``automation_escalations``.

    Implements the frozen contracts.py ``EscalationService`` Protocol. Sole
    writer of the escalation lifecycle (freeze §3 S4). One command = one
    transaction.
    """

    def __init__(
        self,
        *,
        escalation_repository: AutomationEscalationRepository,
        notification_gateway: NotificationGateway,
        event_emitter: EscalationEventEmitter,
        audit_writer: AuditWriter,
        transaction: TransactionBoundary,
        clock: Clock | None = None,
        system_user_id: UUID | None = None,
    ) -> None:
        self._escalations = escalation_repository
        self._notifications = notification_gateway
        self._emitter = event_emitter
        self._audit = audit_writer
        self._tx = transaction
        self._clock = clock or UTCClock()
        self._system_user_id = system_user_id

    # ------------------------------------------------------------------ #
    # S4 — trigger (None → TRIGGERED)                                     #
    # ------------------------------------------------------------------ #

    async def trigger_escalation(
        self,
        *,
        deal_id: UUID,
        organization_id: OrganizationId,
        level: int,
        trigger_event_id: UUID,
        correlation_id: CorrelationId,
        causation_id: CausationId,
        escalated_to_user_id: UUID | None,
        job_key: IdempotencyKey,
    ) -> UUID:
        """Create a TRIGGERED escalation (org snapshot I17; job_key UNIQUE ID5).

        Idempotent: a duplicate ``job_key`` returns the EXISTING escalation id
        with no second event / request / audit (stable duplicate result, ID5).
        In the SAME transaction: the escalation INSERT + the notification
        request (``NotificationGateway``, recipient = the RESOLVED
        ``escalated_to_user_id`` — never hardcoded, N3) + ``escalation.triggered``
        + audit.

        Raises:
            SourceOrganizationMissing: no organization snapshot (I17).
            DuplicateCommand: repository UNIQUE(job_key) backstop (ID5).
        """
        try:
            org = _org_uuid(organization_id)
            if org is None:
                raise SourceOrganizationMissing(
                    details={"reason": "trigger_escalation_without_org"}
                )

            # ID5: deterministic job_key — duplicate returns the existing escalation.
            existing = await self._escalations.find_by_job_key(org, job_key.value)
            if existing is not None and existing.id is not None:
                await self._tx.commit()
                return existing.id

            now = self._clock.now()
            record = EscalationRecord(
                organization_id=org,
                job_key=job_key.value,
                level=level,
                deal_id=deal_id,
                escalated_to_user_id=escalated_to_user_id,
                status=EscalationStatus.TRIGGERED.value,
                triggered_at=now,
            )
            created = await self._escalations.create(record)
            assert created.id is not None
            notification_request_id = await self._notifications.create_request(
                self._build_notification_request(
                    created,
                    deal_id=deal_id,
                    job_key=job_key,
                    correlation_id=correlation_id,
                    causation_id=causation_id,
                    now=now,
                )
            )
            await self._emitter.emit_triggered(
                EscalationTriggeredEvent(
                    event_type=EVENT_ESCALATION_TRIGGERED,
                    organization_id=org,
                    correlation_id=str(correlation_id),
                    occurred_at=now,
                    escalation_id=created.id,
                    deal_id=deal_id,
                    level=level,
                    escalated_to_role=None,  # no role field in v1 trigger path
                    escalated_to_user=escalated_to_user_id,
                    trigger_event_id=trigger_event_id,
                ),
                causation_id=str(causation_id),
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_ESCALATION_TRIGGERED,
                    occurred_at=now,
                    deal_id=deal_id,
                    organization_id=org,
                    trigger_event_id=trigger_event_id,
                    details={
                        "escalation_id": str(created.id),
                        "job_key": job_key.value,
                        "level": level,
                        "escalated_to_user_id": str(escalated_to_user_id)
                        if escalated_to_user_id is not None
                        else None,
                        "triggered_at": now.isoformat(),
                        "notification_request_id": str(notification_request_id),
                        "correlation_id": str(correlation_id),
                        "causation_id": str(causation_id),
                    },
                )
            )
            await self._tx.commit()
            return created.id
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # S4 — resolve (TRIGGERED → RESOLVED)                                 #
    # ------------------------------------------------------------------ #

    async def resolve(
        self,
        *,
        escalation_id: UUID,
        organization_id: OrganizationId,
        resolution_type: str,
        resolved_by: SourceIdentity,
        notes: str | None = None,
        job_key: IdempotencyKey,
    ) -> None:
        """TRIGGERED → RESOLVED (CAS ``WHERE status='TRIGGERED'``, I23; emits
        ``escalation.resolved``).

        Idempotent: an already-RESOLVED escalation is a stable no-op (no
        second event). Any other state (DISMISSED) is a frozen-invalid
        transition → ``InvalidLifecycleTransition``.

        Raises:
            AutomationNotFound: escalation not found under the org (I28).
            InvalidActorIdentity: ``resolved_by`` is not a valid identity
                (ADR-054 §2.9).
            InvalidLifecycleTransition: escalation is not TRIGGERED.
        """
        try:
            org = _org_uuid(organization_id)
            assert org is not None
            self._validate_actor(resolved_by)
            current = await self._escalations.get(org, escalation_id)
            if current is None:
                raise AutomationNotFound("automation_escalation", escalation_id)
            if current.status == EscalationStatus.RESOLVED.value:
                # Idempotent retry: repeated resolve is a stable no-op.
                await self._tx.commit()
                return
            if current.status != EscalationStatus.TRIGGERED.value:
                raise InvalidLifecycleTransition(
                    "automation_escalation",
                    current.status,
                    EscalationStatus.RESOLVED.value,
                )
            now = self._clock.now()
            updated = await self._escalations.resolve(org, escalation_id, resolved_at=now)
            resolved_by_str = (
                str(resolved_by.actor_id)
                if resolved_by.actor_id is not None
                else resolved_by.source
            )
            await self._emitter.emit_resolved(
                EscalationResolvedEvent(
                    event_type=EVENT_ESCALATION_RESOLVED,
                    organization_id=org,
                    correlation_id=str(job_key),
                    occurred_at=now,
                    escalation_id=escalation_id,
                    resolution_type=resolution_type,
                    resolved_by=resolved_by_str,
                    notes=notes,
                ),
                causation_id=str(job_key),
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_ESCALATION_RESOLVED,
                    occurred_at=now,
                    deal_id=current.deal_id,
                    organization_id=org,
                    details={
                        "escalation_id": str(escalation_id),
                        "job_key": job_key.value,
                        "resolution_type": resolution_type,
                        "resolved_by": resolved_by_str,
                        "resolved_at": updated.resolved_at.isoformat()
                        if updated.resolved_at
                        else None,
                        "notes": notes,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # S4 — dismiss (TRIGGERED → DISMISSED, override path)                 #
    # ------------------------------------------------------------------ #

    async def dismiss(
        self,
        *,
        escalation_id: UUID,
        organization_id: OrganizationId,
        dismissed_by: SourceIdentity,
        notes: str | None = None,
        job_key: IdempotencyKey,
    ) -> None:
        """TRIGGERED → DISMISSED (CAS; emits ``escalation.resolved`` with
        ``resolution_type="DISMISSED"`` — plan §5.4 override path).

        Idempotent: an already-DISMISSED escalation is a stable no-op (no
        second event). Any other state (RESOLVED) is a frozen-invalid
        transition → ``InvalidLifecycleTransition``.

        Raises:
            AutomationNotFound: escalation not found under the org (I28).
            InvalidActorIdentity: ``dismissed_by`` is not a valid identity
                (ADR-054 §2.9).
            InvalidLifecycleTransition: escalation is not TRIGGERED.
        """
        try:
            org = _org_uuid(organization_id)
            assert org is not None
            self._validate_actor(dismissed_by)
            current = await self._escalations.get(org, escalation_id)
            if current is None:
                raise AutomationNotFound("automation_escalation", escalation_id)
            if current.status == EscalationStatus.DISMISSED.value:
                # Idempotent retry: repeated dismiss is a stable no-op.
                await self._tx.commit()
                return
            if current.status != EscalationStatus.TRIGGERED.value:
                raise InvalidLifecycleTransition(
                    "automation_escalation",
                    current.status,
                    EscalationStatus.DISMISSED.value,
                )
            now = self._clock.now()
            updated = await self._escalations.dismiss(org, escalation_id, resolved_at=now)
            dismissed_by_str = (
                str(dismissed_by.actor_id)
                if dismissed_by.actor_id is not None
                else dismissed_by.source
            )
            await self._emitter.emit_resolved(
                EscalationResolvedEvent(
                    event_type=EVENT_ESCALATION_RESOLVED,
                    organization_id=org,
                    correlation_id=str(job_key),
                    occurred_at=now,
                    escalation_id=escalation_id,
                    resolution_type=RESOLUTION_TYPE_DISMISSED,
                    resolved_by=dismissed_by_str,
                    notes=notes,
                ),
                causation_id=str(job_key),
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_ESCALATION_RESOLVED,
                    occurred_at=now,
                    deal_id=current.deal_id,
                    organization_id=org,
                    details={
                        "escalation_id": str(escalation_id),
                        "job_key": job_key.value,
                        "resolution_type": RESOLUTION_TYPE_DISMISSED,
                        "dismissed_by": dismissed_by_str,
                        "resolved_at": updated.resolved_at.isoformat()
                        if updated.resolved_at
                        else None,
                        "notes": notes,
                    },
                )
            )
            await self._tx.commit()
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # helpers                                                             #
    # ------------------------------------------------------------------ #

    def _build_notification_request(
        self,
        record: EscalationRecord,
        *,
        deal_id: UUID,
        job_key: IdempotencyKey,
        correlation_id: CorrelationId,
        causation_id: CausationId,
        now: datetime,
    ) -> NotificationRequest:
        """Build the stable notification boundary DTO (plan §14, N1–N4).

        Recipient = the escalation's RESOLVED ``escalated_to_user_id`` (N3) —
        never hardcoded, never re-resolved; None when no recipient exists (no
        system-user inference). ``dedup_key`` = the trigger job_key
        (``escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}``, ID1/N4)
        so a repeated trigger command cannot produce a duplicate request.
        ``correlation_id`` / ``causation_id`` propagate from the trigger (I4).
        """
        return NotificationRequest(
            notification_type=NOTIFICATION_TYPE_ESCALATION,
            organization_id=record.organization_id,
            user_id=record.escalated_to_user_id,
            title=f"Escalation level {record.level}: deal {deal_id}",
            body=None,
            payload={
                "escalation_id": str(record.id) if record.id is not None else None,
                "deal_id": str(deal_id),
                "level": record.level,
                "triggered_at": now.isoformat(),
            },
            source_aggregate_type="escalation",
            source_aggregate_id=record.id,
            deal_id=deal_id,
            task_id=None,  # no task linkage in v1 trigger path
            workflow_id=None,  # reserved — no workflow linkage in v1 (freeze W1)
            template_key=f"escalation.level{record.level}",
            dedup_key=job_key.value,
            causation_id=str(causation_id),
            correlation_id=str(correlation_id),
            requested_at=now,
        )

    def _validate_actor(self, identity: SourceIdentity) -> None:
        """ADR-054 §2.9: USER actors carry users.id; SYSTEM_USER_ID is never an
        actor identity (no fake membership/actor rows)."""
        if identity.actor_type == ActorType.USER and identity.actor_id is None:
            raise InvalidActorIdentity(
                "USER actor requires actor_id (users.id)"
            )
        if (
            identity.actor_id is not None
            and identity.actor_id == self._system_user_id
        ):
            raise InvalidActorIdentity(
                "SYSTEM_USER_ID is never an actor identity (ADR-054 §2.9)"
            )

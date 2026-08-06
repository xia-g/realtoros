"""AssignmentService — S2 application service owning ``automation_tasks`` assignment fields.

Stdlib-only application service (contracts.py S2). Implements the frozen
``AssignmentService`` Protocol (``assign`` / ``reassign`` / ``resolve_recipient``)
plus the explicit B5 command surface (plan §5.2, freeze §3 S2):

- ``assign_explicit`` — first assign to a specific user (org-scoped task lookup,
  strict candidate validation through ``AssignmentCandidateProvider``, CAS
  ``expected_assigned_to=None`` → ``WHERE assigned_to IS NULL``).
- ``assign_role_pool`` — deterministic first candidate of the role pool
  (pool order: joined_at ASC, id ASC — stable); an empty pool is a STABLE
  no-candidate outcome: task stays unassigned + audit, NO fallback, no event.
- ``assign_deal_scoped`` — deal-scoped strategy command (plan §2 variant C v1,
  flag ``AUTOMATION_ASSIGNMENT_STRATEGY``, plan §15): eligible deal creator
  (``deals.created_by`` + active-membership validation, G0-B) → role-pool
  first candidate → stable no-candidate (task unassigned + audit, NO event,
  NO system-user fallback — I28). The explicit-assignee step of the strategy
  chain stays in ``assign_explicit`` (always membership-validated).
- ``reassign_task`` — CAS on ``expected_assignee``; ``reassigned_from`` is fixed
  to the previous assignee (previous-metadata preservation, plan §5.2).

Feature flag (plan §15 ``automation.assignment-strategy``): the strategy value
(``deal_scoped`` default, safe / ``membership`` G6-gated) is evaluated at the
application boundary — the composition root injects
``settings.AUTOMATION_ASSIGNMENT_STRATEGY`` into ``strategy``. ``deal_scoped``
= approved restricted fallback (capability-tolerant); ``membership`` = full
membership-backed chain via the OM reader, with the SYSTEM fallback mapped to
a stable unassigned outcome (SYSTEM_USER_ID is never an assignee, I28).
Rollback = revert the env value — NO schema changes.

Design rules (mirroring TaskOrchestratorService, freeze §2/§3):

- Dependencies are PORTS (repositories.py / ports.py) plus the local
  ``AssignmentEventEmitter`` seam (writes ``task.assigned`` into the
  Transactional Outbox, I10, in the SAME transaction).
- One command = one transaction: task mutation + outbox event + audit commit
  atomically; commit/rollback owned HERE (repositories flush only).
- Idempotency: the same command against the same assignee is a no-op (commit,
  no event, no audit, no write) — the repository backstops with its
  same-assignee short-circuit and the CAS guard.
- Stale CAS guards raise ``ConcurrencyConflict`` deterministically: an
  already-assigned task receiving a first-assign, or a reassign whose
  ``expected_assignee`` no longer matches the current assignee.
- Validation: actor identity (ADR-054 §2.9 — USER actors carry users.id,
  SYSTEM_USER_ID is never an actor), SYSTEM_USER_ID never an assignee (I28),
  explicit candidates validated via the provider (never inferred, G0-B).

Assignment source (EXPLICIT / ROLE_POOL) is carried in the ``task.assigned``
event payload + audit — the frozen schema has no assignment_source column.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID, uuid4

from backend.services.automation.assignment_provider import CandidateSelection
from backend.services.automation.contracts import (
    EVENT_TASK_ASSIGNED,
    TaskAssignedEvent,
)
from backend.services.automation.domain.enums import (
    AssignmentSource,
    AssignmentStrategy,
    TaskPriority,
)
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
    ConcurrencyConflict,
    InvalidActorIdentity,
    InvalidLifecycleTransition,
    MembershipCapabilityUnavailable,
    UnsupportedAssignmentStrategy,
)
from backend.services.automation.ports import (
    AssignmentCandidateProvider,
    AssignmentDecision,
    AuditEntry,
    AuditWriter,
    Clock,
    TaskAssignmentContext,
    UTCClock,
)
from backend.services.automation.repositories import AutomationTaskRepository, TaskRecord
from backend.services.automation.task_orchestrator import TransactionBoundary
from backend.services.organization.domain.models import SYSTEM_USER_ID

#: Audit-only event name for the stable no-candidate outcome (role pool empty /
#: decision without assignee): task stays unassigned, NO fallback (plan §2).
ASSIGNMENT_NO_CANDIDATE = "assignment.no_candidate"

#: system user as a UUID — never an actor identity, never an assignee (I28).
_SYSTEM_USER_UUID: UUID = UUID(SYSTEM_USER_ID)

#: default assignment strategy (plan §15 flag ``automation.assignment-strategy``):
#: the SAFE restricted fallback. The flag is evaluated at the application
#: boundary — the composition root injects ``settings.AUTOMATION_ASSIGNMENT_STRATEGY``
#: into this service; rollback = revert the env value (no schema changes).
ASSIGNMENT_STRATEGY_DEFAULT: str = AssignmentStrategy.DEAL_SCOPED.value

#: valid strategy values — anything else is a caller bug → deterministic
#: ``UnsupportedAssignmentStrategy`` at construction (never inferred).
ASSIGNMENT_STRATEGY_VALUES: frozenset[str] = frozenset(
    s.value for s in AssignmentStrategy
)


@runtime_checkable
class AssignmentEventEmitter(Protocol):
    """Writes ``task.assigned`` into ``event_outbox`` (Transactional Outbox, I10).

    The emitter INSERTs in the caller's transaction — it never commits; the
    AssignmentService owns the transaction boundary. ``causation_id`` is the
    immediate cause (trigger event id) preserved in outbox metadata (I4).
    """

    async def emit_assigned(
        self, event: TaskAssignedEvent, *, causation_id: str | None = None
    ) -> None: ...


def _org_uuid(organization_id: OrganizationId | UUID | None) -> UUID | None:
    """Normalize the org snapshot value object to a plain UUID."""
    if organization_id is None:
        return None
    if isinstance(organization_id, OrganizationId):
        return organization_id.value
    return organization_id


class AssignmentService:
    """S2 ``AssignmentService`` — application entry point for task assignment.

    Implements the frozen contracts.py ``AssignmentService`` Protocol AND the
    explicit B5 command surface. One command = one transaction.
    """

    def __init__(
        self,
        *,
        task_repository: AutomationTaskRepository,
        candidate_provider: AssignmentCandidateProvider,
        event_emitter: AssignmentEventEmitter,
        audit_writer: AuditWriter,
        transaction: TransactionBoundary,
        clock: Clock | None = None,
        system_user_id: UUID | None = None,
        strategy: str = ASSIGNMENT_STRATEGY_DEFAULT,
    ) -> None:
        self._tasks = task_repository
        self._candidates = candidate_provider
        self._emitter = event_emitter
        self._audit = audit_writer
        self._tx = transaction
        self._clock = clock or UTCClock()
        self._system_user_id = system_user_id or _SYSTEM_USER_UUID
        #: plan §15 ``automation.assignment-strategy`` — evaluated at the
        #: application boundary (composition root injects the env flag).
        if strategy not in ASSIGNMENT_STRATEGY_VALUES:
            raise UnsupportedAssignmentStrategy(strategy)
        self._strategy = strategy

    @property
    def strategy(self) -> str:
        """The active assignment strategy (``deal_scoped`` | ``membership``)."""
        return self._strategy

    # ------------------------------------------------------------------ #
    # S2 — explicit first assign                                          #
    # ------------------------------------------------------------------ #

    async def assign_explicit(
        self,
        organization_id: OrganizationId,
        task_id: UUID,
        assignee_user_id: UUID,
        *,
        request_id: str,
        actor: SourceIdentity,
        causation_id: CausationId,
        correlation_id: CorrelationId,
        role_key: str | None = None,
    ) -> TaskRecord:
        """First assign to a specific user (CAS ``assigned_to IS NULL``).

        Raises:
            AutomationNotFound: task not found under the org (I28).
            InvalidActorIdentity: ``actor`` is not a valid identity (ADR-054 §2.9).
            SystemUserNotAssignable: assignee is SYSTEM_USER_ID (I28).
            NoEligibleCandidate / InactiveMember: assignee not eligible
                (validated via AssignmentCandidateProvider — never inferred).
            MembershipCapabilityUnavailable: capability not live (G0-B) —
                propagated; the caller decides fallback + audit.
            ConcurrencyConflict: task already assigned to a DIFFERENT user.
        """
        org = _org_uuid(organization_id)
        assert org is not None
        try:
            current = await self._tasks.get(org, task_id)
            if current is None:
                raise AutomationNotFound("automation_task", task_id)
            self._validate_actor(actor)
            membership = await self._candidates.validate_explicit_candidate(
                org, assignee_user_id, role_key=role_key
            )
            # Idempotent retry: same assignee already assigned → no-op.
            if current.assigned_to == assignee_user_id:
                await self._tx.commit()
                return current
            if current.assigned_to is not None:
                raise ConcurrencyConflict(
                    "automation_task",
                    task_id,
                    details={
                        "expected_assigned_to": None,
                        "actual_assigned_to": str(current.assigned_to),
                        "request_id": request_id,
                    },
                )
            assigned_role = role_key or membership.role_key
            now = self._clock.now()
            updated = await self._tasks.update_assignment(
                org,
                task_id,
                expected_assigned_to=None,
                assigned_to=assignee_user_id,
                assigned_role=assigned_role,
                assigned_by=actor.actor_id,
                assigned_at=now,
            )
            await self._emit_assigned(
                organization_id=org,
                task_id=task_id,
                assignee_id=assignee_user_id,
                assigned_role=assigned_role,
                reassigned_from=None,
                source=AssignmentSource.EXPLICIT.value,
                actor=actor,
                correlation_id=correlation_id,
                causation_id=causation_id,
                occurred_at=now,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_TASK_ASSIGNED,
                    occurred_at=now,
                    deal_id=current.deal_id,
                    organization_id=org,
                    trigger_event_id=current.trigger_event_id,
                    details={
                        "task_id": str(task_id),
                        "request_id": request_id,
                        "assigned_to": str(assignee_user_id),
                        "assigned_role": assigned_role,
                        "assigned_by": str(actor.actor_id)
                        if actor.actor_id is not None
                        else "system",
                        "source": AssignmentSource.EXPLICIT.value,
                        "reassigned_from": None,
                        "reason": "explicit_assign",
                    },
                )
            )
            await self._tx.commit()
            return updated
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # S2 — role-pool assign                                               #
    # ------------------------------------------------------------------ #

    async def assign_role_pool(
        self,
        organization_id: OrganizationId,
        task_id: UUID,
        role_code: str,
        *,
        request_id: str,
        actor: SourceIdentity,
        causation_id: CausationId,
        correlation_id: CorrelationId,
    ) -> TaskRecord | None:
        """Assign the deterministic first candidate of the role pool.

        An EMPTY pool is a stable no-candidate outcome: the task stays
        unassigned, an ``assignment.no_candidate`` audit entry is written and
        the command commits — NO fallback (plan §2: no system-user fallback in
        the explicit command paths), no ``task.assigned`` event.

        Raises:
            AutomationNotFound: task not found under the org (I28).
            InvalidActorIdentity: ``actor`` is not a valid identity (ADR-054 §2.9).
            MissingRole: ``role_code`` is empty (no inference from global roles, I25).
            ConcurrencyConflict: task already assigned to a DIFFERENT user.
        """
        org = _org_uuid(organization_id)
        assert org is not None
        try:
            current = await self._tasks.get(org, task_id)
            if current is None:
                raise AutomationNotFound("automation_task", task_id)
            self._validate_actor(actor)
            candidates = await self._candidates.resolve_role_pool_candidates(
                org, role_code
            )
            if not candidates:
                # Stable no-candidate result — task unassigned, audit, no fallback.
                await self._audit.write(
                    AuditEntry(
                        event_name=ASSIGNMENT_NO_CANDIDATE,
                        occurred_at=self._clock.now(),
                        deal_id=current.deal_id,
                        organization_id=org,
                        trigger_event_id=current.trigger_event_id,
                        details={
                            "task_id": str(task_id),
                            "request_id": request_id,
                            "role_code": role_code,
                            "reason": "role_pool_empty",
                        },
                    )
                )
                await self._tx.commit()
                return None
            # Deterministic pick: the pool contract returns joined_at ASC, id ASC.
            pick = candidates[0]
            # Idempotent retry: the same first candidate already assigned → no-op.
            if current.assigned_to == pick.user_id:
                await self._tx.commit()
                return current
            if current.assigned_to is not None:
                raise ConcurrencyConflict(
                    "automation_task",
                    task_id,
                    details={
                        "expected_assigned_to": None,
                        "actual_assigned_to": str(current.assigned_to),
                        "request_id": request_id,
                    },
                )
            now = self._clock.now()
            updated = await self._tasks.update_assignment(
                org,
                task_id,
                expected_assigned_to=None,
                assigned_to=pick.user_id,
                assigned_role=role_code,
                assigned_by=actor.actor_id,
                assigned_at=now,
            )
            await self._emit_assigned(
                organization_id=org,
                task_id=task_id,
                assignee_id=pick.user_id,
                assigned_role=role_code,
                reassigned_from=None,
                source=AssignmentSource.ROLE_POOL.value,
                actor=actor,
                correlation_id=correlation_id,
                causation_id=causation_id,
                occurred_at=now,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_TASK_ASSIGNED,
                    occurred_at=now,
                    deal_id=current.deal_id,
                    organization_id=org,
                    trigger_event_id=current.trigger_event_id,
                    details={
                        "task_id": str(task_id),
                        "request_id": request_id,
                        "assigned_to": str(pick.user_id),
                        "assigned_role": role_code,
                        "assigned_by": str(actor.actor_id)
                        if actor.actor_id is not None
                        else "system",
                        "source": AssignmentSource.ROLE_POOL.value,
                        "reassigned_from": None,
                        "reason": "role_pool_first",
                    },
                )
            )
            await self._tx.commit()
            return updated
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # S2 — deal-scoped strategy (plan §2 variant C v1 + §15 flag)        #
    # ------------------------------------------------------------------ #

    async def assign_deal_scoped(
        self,
        organization_id: OrganizationId,
        task_id: UUID,
        deal_id: UUID,
        *,
        request_id: str,
        actor: SourceIdentity,
        causation_id: CausationId,
        correlation_id: CorrelationId,
    ) -> TaskRecord | None:
        """Deal-scoped strategy command (approved restricted fallback, plan §2).

        Strategy chain (deterministic order): the explicit-assignee step lives
        in ``assign_explicit`` (the caller invokes it when an explicit assignee
        is known — ALWAYS membership-validated); this command implements the
        deal-scoped remainder:

        1. eligible deal creator — ``deals.created_by`` resolved via the
           provider and validated as an ACTIVE member of the deal org
           (``deals.created_by`` is NOT automatic proof of membership, G0-B);
        2. role-pool first candidate — deterministic pool order
           (``assigned_role`` of the task as the pool role; skipped when the
           task carries no role → stable ``missing_role`` reason);
        3. leave unassigned — ``assignment.no_candidate`` audit with the
           stable deterministic reason (``creator_inactive`` /
           ``creator_not_a_member`` / ``deal_creator_missing`` / …), NO
           ``task.assigned`` event, NO system-user fallback (I28: the system
           user is never an assignee).

        The ``membership`` strategy (flag ``AUTOMATION_ASSIGNMENT_STRATEGY``,
        G6) runs the provider's full membership-backed chain instead
        (``select_candidate``); a SYSTEM-source decision maps to the same
        stable unassigned outcome.

        Raises:
            AutomationNotFound: task not found under the org (I28).
            InvalidActorIdentity: ``actor`` is not a valid identity (ADR-054 §2.9).
            SourceOrganizationMissing: the deal is org-less (I17) — propagated
                from the provider; never inferred.
            SourceOrganizationMismatch: deal org != task org (I17).
            ConcurrencyConflict: task already assigned to a DIFFERENT user.
        """
        org = _org_uuid(organization_id)
        assert org is not None
        try:
            current = await self._tasks.get(org, task_id)
            if current is None:
                raise AutomationNotFound("automation_task", task_id)
            self._validate_actor(actor)
            if self._strategy == AssignmentStrategy.MEMBERSHIP.value:
                selection = await self._resolve_membership_chain(org, current, deal_id)
            else:
                selection = await self._resolve_deal_scoped_chain(org, current, deal_id)
            if selection.user_id is not None:
                return await self._apply_assignment(
                    org=org,
                    current=current,
                    assignee_id=selection.user_id,
                    assigned_role=selection.matched_role or current.assigned_role,
                    source=selection.source.value,
                    reason=selection.reason or "auto_assign",
                    request_id=request_id,
                    actor=actor,
                    causation_id=causation_id,
                    correlation_id=correlation_id,
                )
            # Stable no-candidate outcome — task unassigned, audit, NO event.
            await self._audit.write(
                AuditEntry(
                    event_name=ASSIGNMENT_NO_CANDIDATE,
                    occurred_at=self._clock.now(),
                    deal_id=current.deal_id,
                    organization_id=org,
                    trigger_event_id=current.trigger_event_id,
                    details={
                        "task_id": str(task_id),
                        "request_id": request_id,
                        "deal_id": str(deal_id),
                        "strategy": self._strategy,
                        "source": selection.source.value,
                        "reason": selection.reason or "no_candidate",
                        "rejection_reason": selection.rejection_reason,
                        "capability_unavailable": selection.capability_unavailable,
                    },
                )
            )
            await self._tx.commit()
            return None
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # S2 — reassign                                                       #
    # ------------------------------------------------------------------ #

    async def reassign_task(
        self,
        organization_id: OrganizationId,
        task_id: UUID,
        new_assignee_user_id: UUID,
        expected_assignee: UUID | None,
        *,
        actor: SourceIdentity,
        correlation_id: CorrelationId,
        causation_id: CausationId,
        role_key: str | None = None,
    ) -> TaskRecord:
        """Reassign with CAS on ``expected_assignee`` (plan §5.2).

        ``reassigned_from`` is fixed to the previous assignee (previous-metadata
        preservation). The new assignee is validated like an explicit candidate.

        Raises:
            AutomationNotFound: task not found under the org (I28).
            InvalidActorIdentity: ``actor`` is not a valid identity (ADR-054 §2.9).
            SystemUserNotAssignable: new assignee is SYSTEM_USER_ID (I28).
            NoEligibleCandidate / InactiveMember: new assignee not eligible.
            ConcurrencyConflict: ``expected_assignee`` does not match the
                current assignee (stale CAS guard).
        """
        org = _org_uuid(organization_id)
        assert org is not None
        try:
            current = await self._tasks.get(org, task_id)
            if current is None:
                raise AutomationNotFound("automation_task", task_id)
            self._validate_actor(actor)
            membership = await self._candidates.validate_explicit_candidate(
                org, new_assignee_user_id, role_key=role_key
            )
            if current.assigned_to != expected_assignee:
                raise ConcurrencyConflict(
                    "automation_task",
                    task_id,
                    details={
                        "expected_assigned_to": str(expected_assignee)
                        if expected_assignee is not None
                        else None,
                        "actual_assigned_to": str(current.assigned_to)
                        if current.assigned_to is not None
                        else None,
                    },
                )
            # Idempotent retry: reassign to the same assignee → no-op.
            if current.assigned_to == new_assignee_user_id:
                await self._tx.commit()
                return current
            assigned_role = role_key or membership.role_key
            now = self._clock.now()
            updated = await self._tasks.update_assignment(
                org,
                task_id,
                expected_assigned_to=expected_assignee,
                assigned_to=new_assignee_user_id,
                assigned_role=assigned_role,
                assigned_by=actor.actor_id,
                assigned_at=now,
            )
            await self._emit_assigned(
                organization_id=org,
                task_id=task_id,
                assignee_id=new_assignee_user_id,
                assigned_role=assigned_role,
                reassigned_from=expected_assignee,
                source=AssignmentSource.EXPLICIT.value,
                actor=actor,
                correlation_id=correlation_id,
                causation_id=causation_id,
                occurred_at=now,
            )
            await self._audit.write(
                AuditEntry(
                    event_name=EVENT_TASK_ASSIGNED,
                    occurred_at=now,
                    deal_id=current.deal_id,
                    organization_id=org,
                    trigger_event_id=current.trigger_event_id,
                    details={
                        "task_id": str(task_id),
                        "assigned_to": str(new_assignee_user_id),
                        "assigned_role": assigned_role,
                        "assigned_by": str(actor.actor_id)
                        if actor.actor_id is not None
                        else "system",
                        "source": AssignmentSource.EXPLICIT.value,
                        "reassigned_from": str(expected_assignee)
                        if expected_assignee is not None
                        else None,
                        "reason": "reassign",
                    },
                )
            )
            await self._tx.commit()
            return updated
        except Exception:
            await self._tx.rollback()
            raise

    # ------------------------------------------------------------------ #
    # frozen contracts.py AssignmentService Protocol                      #
    # ------------------------------------------------------------------ #

    async def assign(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        decision: AssignmentDecision,
        actor: SourceIdentity,
        job_key: IdempotencyKey,
    ) -> None:
        """Frozen Protocol entry — delegate a resolved decision.

        A decision WITHOUT an assignee (stable no-candidate) commits an
        ``assignment.no_candidate`` audit entry and leaves the task unassigned
        (no fallback, no event). Otherwise delegates to ``assign_explicit``.
        """
        org = _org_uuid(organization_id)
        assert org is not None
        if decision.assignee_user_id is None:
            try:
                current = await self._tasks.get(org, task_id)
                if current is None:
                    raise AutomationNotFound("automation_task", task_id)
                await self._audit.write(
                    AuditEntry(
                        event_name=ASSIGNMENT_NO_CANDIDATE,
                        occurred_at=self._clock.now(),
                        deal_id=current.deal_id,
                        organization_id=org,
                        trigger_event_id=current.trigger_event_id,
                        details={
                            "task_id": str(task_id),
                            "job_key": job_key.value,
                            "reason": decision.reason or "no_candidate",
                        },
                    )
                )
                await self._tx.commit()
            except Exception:
                await self._tx.rollback()
                raise
            return
        # Correlation id is not part of the frozen Protocol — mint fresh ids;
        # the deterministic job_key is recorded in the audit trail instead.
        await self.assign_explicit(
            org,
            task_id,
            decision.assignee_user_id,
            request_id=job_key.value,
            actor=actor,
            causation_id=CausationId(uuid4()),
            correlation_id=CorrelationId(uuid4()),
        )

    async def reassign(
        self,
        *,
        task_id: UUID,
        organization_id: OrganizationId,
        new_assignee_id: UUID,
        actor: SourceIdentity,
        job_key: IdempotencyKey,
    ) -> None:
        """Frozen Protocol entry — CAS on the CURRENT assignee (read-then-CAS).

        The current assignee is read inside the transaction and used as the
        CAS ``expected_assignee``; an unassigned task cannot be reassigned
        (deterministic ``InvalidLifecycleTransition``).
        """
        org = _org_uuid(organization_id)
        assert org is not None
        # Read-then-CAS: the current assignee becomes the CAS guard. Read-only
        # phase — nothing written yet, so failures here need no rollback; the
        # delegated ``reassign_task`` owns the transaction from here on.
        current = await self._tasks.get(org, task_id)
        if current is None:
            raise AutomationNotFound("automation_task", task_id)
        if current.assigned_to is None:
            raise InvalidLifecycleTransition(
                "automation_task", "UNASSIGNED", "ASSIGNED"
            )
        await self.reassign_task(
            org,
            task_id,
            new_assignee_id,
            current.assigned_to,
            actor=actor,
            correlation_id=CorrelationId(uuid4()),
            causation_id=CausationId(uuid4()),
            role_key=current.assigned_role,
        )

    async def resolve_recipient(
        self, context: TaskAssignmentContext
    ) -> AssignmentDecision:
        """Frozen Protocol entry — delegate resolution to the candidate provider."""
        return await self._candidates.resolve(context)

    # ------------------------------------------------------------------ #
    # internals                                                           #
    # ------------------------------------------------------------------ #

    async def _resolve_deal_scoped_chain(
        self, org: UUID, current: TaskRecord, deal_id: UUID
    ) -> CandidateSelection:
        """Restricted (``deal_scoped``) resolution: creator → role pool.

        The membership capability is TOLERATED (G0-B): an unavailable reader
        yields a ``capability_unavailable`` selection, never a hard failure —
        the approved restricted fallback does not depend on OM being live.
        The role-pool step uses the task's ``assigned_role`` as the pool role
        (deterministic; skipped with a stable ``missing_role`` outcome when
        the task carries none — no role inference, I25).
        """
        selection = await self._candidates.resolve_deal_scoped_candidate(
            org, deal_id, role_key=None
        )
        if selection.user_id is not None:
            return selection
        role_code = current.assigned_role
        if role_code:
            try:
                pool = await self._candidates.resolve_role_pool_candidates(
                    org, role_code
                )
            except MembershipCapabilityUnavailable:
                return CandidateSelection(
                    None,
                    AssignmentSource.ROLE_POOL,
                    reason="role_pool_capability_unavailable",
                    capability_unavailable=True,
                )
            if pool:
                # Deterministic pick: the pool contract returns joined_at ASC,
                # id ASC (same pick as assign_role_pool).
                pick = pool[0]
                return CandidateSelection(
                    pick.user_id,
                    AssignmentSource.ROLE_POOL,
                    matched_role=pick.role_key,
                    reason="role_pool_first",
                )
        return selection

    async def _resolve_membership_chain(
        self, org: UUID, current: TaskRecord, deal_id: UUID
    ) -> CandidateSelection:
        """Membership-backed (``membership``, G6) resolution — full chain.

        Delegates to the provider's ``select_candidate`` (explicit → deal
        creator → role pool, all through the OM reader). A SYSTEM-source
        decision is mapped to a stable no-candidate selection: SYSTEM_USER_ID
        is never an assignee (I28/ADR-054 §2.9) — the system user remains the
        notification-recipient fallback only.
        """
        context = TaskAssignmentContext(
            task_type=current.task_type,
            deal_id=deal_id,
            organization_id=org,
            priority=TaskPriority(current.priority)
            if current.priority in {p.value for p in TaskPriority}
            else TaskPriority.NORMAL,
            required_role=current.assigned_role,
            trigger_event_id=current.trigger_event_id,
        )
        selection = await self._candidates.select_candidate(context)
        if selection.user_id == self._system_user_id:
            return CandidateSelection(
                None,
                AssignmentSource.SYSTEM,
                reason="system_fallback_not_assignable",
                rejection_reason="system_user_not_assignable",
                capability_unavailable=selection.capability_unavailable,
            )
        return selection

    async def _apply_assignment(
        self,
        *,
        org: UUID,
        current: TaskRecord,
        assignee_id: UUID,
        assigned_role: str | None,
        source: str,
        reason: str,
        request_id: str,
        actor: SourceIdentity,
        causation_id: CausationId,
        correlation_id: CorrelationId,
    ) -> TaskRecord:
        """CAS first-assign (``WHERE assigned_to IS NULL``) + event + audit + commit.

        Idempotent: the same assignee already assigned → no-op (commit, no
        event, no audit, no write). A DIFFERENT assignee already present →
        deterministic ``ConcurrencyConflict``. One command = one transaction.
        """
        if current.assigned_to == assignee_id:
            await self._tx.commit()
            return current
        if current.assigned_to is not None:
            raise ConcurrencyConflict(
                "automation_task",
                current.id,
                details={
                    "expected_assigned_to": None,
                    "actual_assigned_to": str(current.assigned_to),
                    "request_id": request_id,
                },
            )
        now = self._clock.now()
        updated = await self._tasks.update_assignment(
            org,
            current.id,
            expected_assigned_to=None,
            assigned_to=assignee_id,
            assigned_role=assigned_role,
            assigned_by=actor.actor_id,
            assigned_at=now,
        )
        await self._emit_assigned(
            organization_id=org,
            task_id=current.id,
            assignee_id=assignee_id,
            assigned_role=assigned_role,
            reassigned_from=None,
            source=source,
            actor=actor,
            correlation_id=correlation_id,
            causation_id=causation_id,
            occurred_at=now,
        )
        await self._audit.write(
            AuditEntry(
                event_name=EVENT_TASK_ASSIGNED,
                occurred_at=now,
                deal_id=current.deal_id,
                organization_id=org,
                trigger_event_id=current.trigger_event_id,
                details={
                    "task_id": str(current.id),
                    "request_id": request_id,
                    "assigned_to": str(assignee_id),
                    "assigned_role": assigned_role,
                    "assigned_by": str(actor.actor_id)
                    if actor.actor_id is not None
                    else "system",
                    "source": source,
                    "reassigned_from": None,
                    "reason": reason,
                },
            )
        )
        await self._tx.commit()
        return updated

    async def _emit_assigned(
        self,
        *,
        organization_id: UUID,
        task_id: UUID,
        assignee_id: UUID,
        assigned_role: str | None,
        reassigned_from: UUID | None,
        source: str,
        actor: SourceIdentity,
        correlation_id: CorrelationId,
        causation_id: CausationId,
        occurred_at: datetime,
    ) -> None:
        await self._emitter.emit_assigned(
            TaskAssignedEvent(
                event_type=EVENT_TASK_ASSIGNED,
                organization_id=organization_id,
                correlation_id=str(correlation_id),
                occurred_at=occurred_at,
                task_id=task_id,
                assignee_id=assignee_id,
                role=assigned_role,
                reassigned_from=reassigned_from,
                source=source,
                actor=str(actor.actor_id) if actor.actor_id is not None else None,
            ),
            causation_id=str(causation_id),
        )

    def _validate_actor(self, identity: SourceIdentity) -> None:
        """ADR-054 §2.9: USER actors carry users.id; SYSTEM_USER_ID is never an
        actor identity (no fake membership/actor rows)."""
        if identity.actor_type == ActorType.USER and identity.actor_id is None:
            raise InvalidActorIdentity("USER actor requires actor_id (users.id)")
        if (
            identity.actor_id is not None
            and identity.actor_id == self._system_user_id
        ):
            raise InvalidActorIdentity(
                "SYSTEM_USER_ID is never an actor identity (ADR-054 §2.9)"
            )

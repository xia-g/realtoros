"""Deal Lifecycle Service — state machine for deals.status.

The transitions are derived from the Owner-approved stage graph in
``backend.domains.deal.models.APPROVED_STAGE_TRANSITIONS``; this module adds the
checkpoint/compliance gate but no rules of its own.
All consumers and API endpoints MUST use this service — never raw attribute writes.

See: docs/adr/ADR-020-deal-lifecycle.md
Based on: ADR-042 (Deal Lifecycle State Machine)
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from backend.core.domain_events import DomainEvent, EVENT_DEAL_STATUS_CHANGED
from backend.core.exceptions import InvalidTransitionError
from backend.core.integration_event import EventAdapter
from backend.core.logging import get_logger
from backend.domains.deal.models import APPROVED_STAGE_TRANSITIONS
from backend.models.deal import DEAL_STATUS_TO_STAGE, DEAL_STAGE_TO_STATUS

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════
# Transition Enums
# ═══════════════════════════════════════════════════════════════════


class DealStatus(StrEnum):
    """Canonical deal.status values per ADR-042."""

    INITIATED = "initiated"
    VERIFICATION = "verification"
    MORTGAGE = "mortgage"
    REGISTRATION = "registration"
    CLOSING = "closing"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    ARCHIVED = "archived"


class DealLifecycleStage(StrEnum):
    """Canonical deal.lifecycle_stage values per ADR-042."""

    DEAL_CANDIDATE = "deal_candidate"
    DOCUMENT_REVIEW = "document_review"
    READY_FOR_ACCOUNTING = "ready_for_accounting"
    COMPLETED = "completed"


# ═══════════════════════════════════════════════════════════════════
# Canonical Transition Tables
# ═══════════════════════════════════════════════════════════════════

# deals.status — legal/transactional dimension (ADR-020 §2.1.1).
# Derived from the one Owner-approved stage graph (P-5,
# ``APPROVED_STAGE_TRANSITIONS``); this module no longer keeps an independent
# edge list, so no caller can drift from the canonical policy (P45-IR-02).
VALID_STATUS_TRANSITIONS: dict[str, list[str]] = {
    status: [
        DEAL_STAGE_TO_STATUS[stage]
        for stage in APPROVED_STAGE_TRANSITIONS.get(stage, ())
    ]
    for status, stage in DEAL_STATUS_TO_STAGE.items()
}

# Terminal states — statuses with no outgoing edge in the approved graph.
STATUS_TERMINAL: set[str] = {
    status for status, next_statuses in VALID_STATUS_TRANSITIONS.items() if not next_statuses
}

# deals.lifecycle_stage — product/business dimension (ADR-020 §2.1.2)
VALID_LIFECYCLE_TRANSITIONS: dict[str, list[str]] = {
    DealLifecycleStage.DEAL_CANDIDATE: [DealLifecycleStage.DOCUMENT_REVIEW],
    DealLifecycleStage.DOCUMENT_REVIEW: [DealLifecycleStage.READY_FOR_ACCOUNTING],
    DealLifecycleStage.READY_FOR_ACCOUNTING: [DealLifecycleStage.COMPLETED],
}

LIFECYCLE_TERMINAL: set[str] = {DealLifecycleStage.COMPLETED}

# Checkpoints required for each status transition (ADR-020 §2.2.1)
REQUIRED_CHECKPOINTS: dict[tuple[str, str], list[str]] = {
    (DealStatus.VERIFICATION, DealStatus.MORTGAGE): ["document_verification"],
    (DealStatus.MORTGAGE, DealStatus.REGISTRATION): ["bank_confirmation"],
    (DealStatus.REGISTRATION, DealStatus.CLOSING): ["registration_submitted"],
    (DealStatus.CLOSING, DealStatus.COMPLETED): ["funds_transferred"],
}


# ═══════════════════════════════════════════════════════════════════
# Service
# ═══════════════════════════════════════════════════════════════════


class DealLifecycleService:
    """Centralized Deal lifecycle state machine.

    Canonical source of truth for allowed transitions on deals.status
    and deals.lifecycle_stage. All mutation points must route through
    this service — never raw attribute writes on Deal.

    Optional compliance gate: pass a ComplianceService in __init__
    to enable pre-transition compliance checks (B3 Phase 4).
    When enabled, transition() calls compliance.check_transition()
    before executing the status change, raising TransitionBlocked
    if any check fails.
    """

    # Backward-compatible alias matching the task specification
    VALID_TRANSITIONS = VALID_STATUS_TRANSITIONS

    def __init__(
        self,
        session,
        compliance_service: Any | None = None,
    ):
        self.session = session
        self._compliance = compliance_service

    # ── Status (legal/transactional) ──────────────────────────────

    async def transition(
        self,
        deal,
        target: str,
        actor: str,
        reason: str = "",
    ):
        """Validate and execute a status transition.

        Args:
            deal: Deal ORM instance.
            target: Target status (must be in VALID_STATUS_TRANSITIONS[deal.status]).
            actor: Human-readable actor identifier (user_id or "system/dcr", etc.).
            reason: Optional reason for the transition (audit trail).

        Returns:
            The updated deal.

        Raises:
            InvalidTransitionError: If the transition is not allowed.
        """
        current = deal.status

        # Idempotency: same status is a no-op
        if current == target:
            logger.debug(
                "deal_transition_noop",
                deal_id=str(deal.id),
                status=current,
            )
            return deal

        # Terminal guard
        if current in STATUS_TERMINAL:
            raise InvalidTransitionError(
                message=(
                    f"Cannot transition from terminal status '{current}' "
                    f"to '{target}'"
                ),
                current=current,
                target=target,
            )

        # Validate transition
        allowed = self.VALID_TRANSITIONS.get(current, [])
        if target not in allowed:
            raise InvalidTransitionError(
                message=(
                    f"Invalid transition: '{current}' → '{target}' "
                    f"is not allowed"
                ),
                current=current,
                target=target,
            )

        # Compliance Gate (B3 Phase 4): pre-transition checks
        # Optional — only runs when compliance_service is injected.
        # If any check fails, raises TransitionBlocked with reasons.
        if self._compliance is not None:
            result = await self._compliance.check_transition(deal, target)
            if not result.is_allowed:
                from backend.core.exceptions import TransitionBlocked
                raise TransitionBlocked(
                    reasons=result.reasons,
                    current=current,
                    target=target,
                )

        # Execute transition
        old_status = current
        old_stage = deal.lifecycle_stage
        deal.status = target
        await self.session.flush()

        logger.info(
            "deal_status_transitioned",
            deal_id=str(deal.id),
            from_status=old_status,
            to_status=target,
            actor=actor,
            reason=reason,
        )

        # Emit deal.status_changed event (Phase 1.4)
        await self._emit_status_changed_event(
            deal=deal,
            old_status=old_status,
            new_status=target,
            old_stage=old_stage,
            new_stage=deal.lifecycle_stage,
            actor=actor,
            reason=reason,
        )

        # ── P2-C.1: reconcile MCP knowledge state after deal status transition.
        # Best-effort only: we are inside the caller-owned transaction, so an MCP
        # import or runtime failure must never abort a legitimate transition or
        # its outbox event. Lazy import avoids circular-import issues.
        try:
            from mcp.server.memory import reconcile_knowledge_state

            reconcile_knowledge_state(
                git_diff=None,
                db_changes={
                    "deals": "status_transitioned",
                    "old_status": old_status,
                    "new_status": target,
                },
            )
        except Exception as exc:  # noqa: BLE001 — reconciliation must stay best-effort
            # Identifier + type only: never exception text (may carry tenant data).
            logger.warning(
                "mcp_knowledge_reconcile_failed",
                deal_id=str(deal.id),
                error_type=type(exc).__name__,
            )

        return deal

    async def _emit_status_changed_event(
        self,
        *,
        deal,
        old_status: str,
        new_status: str,
        old_stage: str | None,
        new_stage: str | None,
        actor: str,
        reason: str,
    ) -> None:
        """Emit deal.status_changed via DomainEvent → EventAdapter → INSERT into
        the canonical Transactional Outbox (outbox.outbox_events, status='PENDING').

        INSERTs directly in the same async SQLAlchemy transaction as
        the deal status update, keeping the transactional outbox pattern.
        """
        from sqlalchemy import text

        new_stage_val = new_stage or None

        domain_event = DomainEvent(
            event_type=EVENT_DEAL_STATUS_CHANGED,
            entity_type="Deal",
            entity_id=deal.id if isinstance(deal.id, UUID) else UUID(str(deal.id)),
            actor_id=actor,
            payload={
                "deal_id": str(deal.id),
                "tenant_id": str(deal.tenant_id),
                "organization_id": str(deal.tenant_id),
                "old_status": old_status,
                "new_status": new_status,
                "old_stage": old_stage,
                "new_stage": new_stage_val,
                "reason": reason,
                "actor": actor,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

        integration_event = EventAdapter.to_integration(
            domain_event,
            aggregate_type="Deal",
            metadata={
                "producer": "deal-lifecycle-service",
                "actor": actor,
                "reason": reason,
            },
        )

        aggregate_id = str(integration_event.aggregate_id)
        seq = await self.session.scalar(
            text(
                """
                INSERT INTO outbox.aggregate_sequences (aggregate_id, last_seq, updated_at)
                VALUES (:aggregate_id, 1, clock_timestamp())
                ON CONFLICT (aggregate_id)
                DO UPDATE SET last_seq = outbox.aggregate_sequences.last_seq + 1,
                              updated_at = clock_timestamp()
                RETURNING last_seq
                """
            ),
            {"aggregate_id": aggregate_id},
        )

        await self.session.execute(
            text(
                """
                INSERT INTO outbox.outbox_events (
                    event_id, occurred_at, tenant_id, aggregate_type, aggregate_id,
                    aggregate_seq, event_type, event_version, event_payload,
                    causation_id, correlation_id, status, attempts, next_attempt_at
                ) VALUES (
                    :event_id, clock_timestamp(), :tenant_id, :aggregate_type,
                    :aggregate_id, :aggregate_seq, :event_type, :event_version,
                    :event_payload, :causation_id, :correlation_id, 'PENDING', 0,
                    clock_timestamp()
                )
                ON CONFLICT (event_id, occurred_at) DO NOTHING
                """
            ),
            {
                "event_id": str(integration_event.event_id),
                "tenant_id": str(deal.tenant_id),
                "aggregate_type": integration_event.aggregate_type,
                "aggregate_id": aggregate_id,
                "aggregate_seq": seq or 1,
                "event_type": integration_event.event_type,
                "event_version": getattr(integration_event, "event_version", 1) or 1,
                "event_payload": json.dumps(domain_event.payload, default=str),
                "causation_id": None,
                "correlation_id": str(domain_event.correlation_id)
                if domain_event.correlation_id
                else None,
            },
        )

        logger.debug(
            "deal_status_changed_enqueued",
            deal_id=str(deal.id),
            from_status=old_status,
            to_status=new_status,
            event_id=str(integration_event.event_id),
            correlation_id=domain_event.correlation_id,
        )

    # ── Lifecycle stage (product/business) ────────────────────────

    async def transition_lifecycle(
        self,
        deal,
        target: str,
        actor: str,
    ):
        """Validate and execute a lifecycle stage transition.

        The canonical schema has a single stage column, so a lifecycle
        transition is projected onto the status axis and executed through
        ``transition()`` (which persists ``deal_stage`` and emits the
        deal.status_changed event).

        Args:
            deal: Deal ORM instance.
            target: Target lifecycle stage.
            actor: Actor identifier.

        Returns:
            The updated deal.

        Raises:
            InvalidTransitionError: If the transition is not allowed.
        """
        current = deal.lifecycle_stage

        if current == target:
            return deal

        if current in LIFECYCLE_TERMINAL:
            raise InvalidTransitionError(
                message=(
                    f"Cannot transition from terminal lifecycle stage "
                    f"'{current}' to '{target}'"
                ),
                current=current,
                target=target,
            )

        allowed = VALID_LIFECYCLE_TRANSITIONS.get(current, [])
        if target not in allowed:
            raise InvalidTransitionError(
                message=(
                    f"Invalid lifecycle transition: '{current}' → '{target}' "
                    f"is not allowed"
                ),
                current=current,
                target=target,
            )

        from backend.models.deal import DEAL_STATUS_BY_LIFECYCLE_STAGE

        try:
            status_target = DEAL_STATUS_BY_LIFECYCLE_STAGE[target]
        except KeyError:
            raise InvalidTransitionError(
                message=(
                    f"Lifecycle stage '{target}' has no canonical status "
                    f"projection"
                ),
                current=current,
                target=target,
            ) from None

        # Already at the status this lifecycle stage projects onto — no-op.
        if deal.status == status_target:
            return deal

        # One canonical column: advance deal_stage along the status chain until
        # it projects onto the target lifecycle stage (e.g. ready_for_accounting
        # → completed passes registration → closing → completed).
        path = self._status_path(deal.status, status_target)
        if not path:
            raise InvalidTransitionError(
                message=(
                    f"Lifecycle stage '{target}' is not reachable from status "
                    f"'{deal.status}'"
                ),
                current=current,
                target=target,
            )

        logger.info(
            "deal_lifecycle_transition",
            deal_id=str(deal.id),
            from_stage=current,
            to_stage=target,
            projected_status=status_target,
            status_path=path,
            actor=actor,
        )

        for step in path:
            deal = await self.transition(
                deal, step, actor=actor, reason=f"lifecycle:{target}"
            )

        return deal

    @staticmethod
    def _status_path(start: str | None, target: str) -> list[str]:
        """Shortest status path start → target through VALID_STATUS_TRANSITIONS."""
        if start is None or start == target:
            return [target] if start != target else []
        queue: list[tuple[str, list[str]]] = [(start, [])]
        seen = {start}
        while queue:
            node, path = queue.pop(0)
            for nxt in VALID_STATUS_TRANSITIONS.get(node, []):
                if nxt == target:
                    return path + [nxt]
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, path + [nxt]))
        return []

    # ── Query helpers ─────────────────────────────────────────────

    def allowed_transitions(self, deal) -> list[str]:
        """Return list of allowed next statuses for a deal."""
        if deal.status in STATUS_TERMINAL:
            return []
        return self.VALID_TRANSITIONS.get(deal.status, [])

    def can_transition(self, deal, target: str) -> bool:
        """Check if a status transition is allowed."""
        if deal.status in STATUS_TERMINAL:
            return False
        return target in self.VALID_TRANSITIONS.get(deal.status, [])

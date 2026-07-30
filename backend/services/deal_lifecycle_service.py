"""Deal Lifecycle Service — centralized state machine for deals.status.

ADR-020 Phase 1 foundation. Single source of truth for allowed transitions.
All consumers and API endpoints MUST use this service — never raw attribute writes.

See: docs/adr/ADR-020-deal-lifecycle.md
Based on: ADR-042 (Deal Lifecycle State Machine)
"""

from __future__ import annotations

from enum import StrEnum

from backend.core.exceptions import InvalidTransitionError
from backend.core.logging import get_logger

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


class DealLifecycleStage(StrEnum):
    """Canonical deal.lifecycle_stage values per ADR-042."""

    DEAL_CANDIDATE = "deal_candidate"
    DOCUMENT_REVIEW = "document_review"
    READY_FOR_ACCOUNTING = "ready_for_accounting"
    COMPLETED = "completed"


# ═══════════════════════════════════════════════════════════════════
# Canonical Transition Tables
# ═══════════════════════════════════════════════════════════════════

# deals.status — legal/transactional dimension (ADR-020 §2.1.1)
VALID_STATUS_TRANSITIONS: dict[str, list[str]] = {
    DealStatus.INITIATED: [DealStatus.VERIFICATION],
    DealStatus.VERIFICATION: [DealStatus.MORTGAGE, DealStatus.REGISTRATION],
    DealStatus.MORTGAGE: [DealStatus.REGISTRATION],
    DealStatus.REGISTRATION: [DealStatus.CLOSING],
    DealStatus.CLOSING: [DealStatus.COMPLETED],
}

# Terminal states — no further transitions allowed
STATUS_TERMINAL: set[str] = {DealStatus.COMPLETED, DealStatus.CANCELLED}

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
    """

    # Backward-compatible alias matching the task specification
    VALID_TRANSITIONS = VALID_STATUS_TRANSITIONS

    def __init__(self, session):
        self.session = session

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

        # Execute transition
        old_status = current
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

        # TODO: emit deal.status_changed (Phase 1.4 — event emission)
        # TODO: record deal_timeline_events (Phase 1.4 — audit trail)

        return deal

    # ── Lifecycle stage (product/business) ────────────────────────

    async def transition_lifecycle(
        self,
        deal,
        target: str,
        actor: str,
    ):
        """Validate and execute a lifecycle_stage transition.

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

        old_stage = current
        deal.lifecycle_stage = target
        await self.session.flush()

        logger.info(
            "deal_lifecycle_transitioned",
            deal_id=str(deal.id),
            from_stage=old_stage,
            to_stage=target,
            actor=actor,
        )

        # TODO: emit deal.lifecycle_advanced (Phase 1.4)
        return deal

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

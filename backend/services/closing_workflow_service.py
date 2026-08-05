"""B3 Phase 5: Closing Workflow Service — payment and key transfer operations.

ClosingWorkflowService orchestrates deal closing actions:
  - activate(deal)                    → loads playbook, creates all checkpoints
  - payment_received(deal, amount)    → compliance gate + checkpoint
  - keys_transferred(deal, act)       → compliance gate + checkpoint

Never mutates Deal.status directly — all status transitions go through
DealLifecycleService.transition() (called by CheckpointService during
stage advancement).  All methods run through ComplianceService first.

Extends the Playbook, does not implement its own state machine.
"""

from __future__ import annotations

from uuid import UUID

from backend.core.logging import get_logger
from backend.models.deal import Deal
from backend.services.checkpoint_service import CheckpointService
from backend.services.compliance_service import ComplianceService
from backend.services.deal_lifecycle_service import DealLifecycleService
from backend.services.playbook_repository import PlaybookRepository

logger = get_logger(__name__)

# Checkpoint keys this workflow manages
CLOSING_CHECKPOINT_PAYMENT = "payment_received"
CLOSING_CHECKPOINT_KEYS = "keys_transferred"


class ClosingWorkflowService:
    """Orchestrates deal closing operations (payment + key transfer).

    All actions:
      1. Run compliance check via ComplianceService.
      2. Complete the relevant checkpoint via CheckpointService.
      3. Never mutate Deal.status directly.
    """

    def __init__(
        self,
        lifecycle_service: DealLifecycleService,
        checkpoint_service: CheckpointService,
        compliance_service: ComplianceService,
        playbook_repo: PlaybookRepository,
    ) -> None:
        self._lifecycle = lifecycle_service
        self._checkpoint = checkpoint_service
        self._compliance = compliance_service
        self._playbook_repo = playbook_repo

    # ── Activation ───────────────────────────────────────────────────

    async def activate(self, deal: Deal) -> list:
        """Activate closing workflow — load playbook and create all checkpoints.

        Returns:
            The list of checkpoints created (new + existing).
        """
        playbook = await self._playbook_repo.get_playbook(deal.id)
        if playbook is None:
            logger.warning(
                "closing_activate_no_playbook",
                deal_id=str(deal.id),
            )
            return []

        checkpoints = await self._checkpoint.create_checkpoints(deal, playbook)
        logger.info(
            "closing_workflow_activated",
            deal_id=str(deal.id),
            checkpoint_count=len(checkpoints),
        )
        return checkpoints

    # ── Payment received ─────────────────────────────────────────────

    async def payment_received(
        self,
        deal: Deal,
        amount: float | None = None,
        *,
        actor: str = "system",
    ) -> bool:
        """Record receipt of payment.

        Args:
            deal: The Deal instance.
            amount: Payment amount received.
            actor: Who triggered the action.

        Returns:
            True if the checkpoint was completed; False otherwise.

        Raises:
            TransitionBlocked: If compliance checks fail.
        """
        # ── Compliance gate ──────────────────────────────────────
        result = await self._compliance.check_transition(deal, "completed")
        if not result.is_allowed:
            from backend.core.exceptions import TransitionBlocked

            raise TransitionBlocked(
                reasons=result.reasons,
                current=deal.status,
                target="completed",
            )

        # Ensure deal is in closing status
        if deal.status != "closing":
            await self._lifecycle.transition(
                deal, "closing",
                actor=actor,
                reason="payment_received_closing_workflow",
            )

        # ── Complete checkpoint ───────────────────────────────────
        evidence = (
            f"Payment received: {amount:,.2f} RUB"
            if amount is not None
            else "Payment received"
        )
        checkpoint = await self._checkpoint.complete_checkpoint(
            deal,
            CLOSING_CHECKPOINT_PAYMENT,
            evidence=evidence,
            actor=actor,
        )

        if checkpoint is None:
            logger.warning(
                "closing_payment_no_checkpoint",
                deal_id=str(deal.id),
            )
            return False

        logger.info(
            "payment_received",
            deal_id=str(deal.id),
            amount=amount,
            checkpoint_key=CLOSING_CHECKPOINT_PAYMENT,
        )
        return True

    # ── Keys transferred ─────────────────────────────────────────────

    async def keys_transferred(
        self,
        deal: Deal,
        act: str = "",
        *,
        actor: str = "system",
    ) -> bool:
        """Record key/property transfer to buyer.

        Args:
            deal: The Deal instance.
            act: Transfer act identifier or description.
            actor: Who triggered the action.

        Returns:
            True if the checkpoint was completed; False otherwise.

        Raises:
            TransitionBlocked: If compliance checks fail.
        """
        # ── Compliance gate ──────────────────────────────────────
        result = await self._compliance.check_transition(deal, "completed")
        if not result.is_allowed:
            from backend.core.exceptions import TransitionBlocked

            raise TransitionBlocked(
                reasons=result.reasons,
                current=deal.status,
                target="completed",
            )

        # Ensure deal is in closing status
        if deal.status != "closing":
            await self._lifecycle.transition(
                deal, "closing",
                actor=actor,
                reason="keys_transferred_closing_workflow",
            )

        # ── Complete checkpoint ───────────────────────────────────
        evidence = f"Transfer act: {act}" if act else "Keys transferred"
        checkpoint = await self._checkpoint.complete_checkpoint(
            deal,
            CLOSING_CHECKPOINT_KEYS,
            evidence=evidence,
            actor=actor,
        )

        if checkpoint is None:
            logger.warning(
                "closing_keys_no_checkpoint",
                deal_id=str(deal.id),
            )
            return False

        logger.info(
            "keys_transferred",
            deal_id=str(deal.id),
            act=act,
            checkpoint_key=CLOSING_CHECKPOINT_KEYS,
        )
        return True

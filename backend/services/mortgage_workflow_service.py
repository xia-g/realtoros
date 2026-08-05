"""B3 Phase 5: Mortgage Workflow Service — mortgage-specific deal operations.

MortgageWorkflowService orchestrates mortgage-related actions:
  - activate(deal)          → loads playbook, creates all checkpoints
  - submit_application(deal, bank_data)   → compliance gate + checkpoint
  - bank_approved(deal, approval_doc)     → compliance gate + checkpoint
  - bank_rejected(deal, reason)           → compliance gate + checkpoint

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
MORTGAGE_CHECKPOINT_SUBMIT = "mortgage_application_submitted"
MORTGAGE_CHECKPOINT_APPROVED = "mortgage_approved"
MORTGAGE_CHECKPOINT_REJECTED = "mortgage_rejected"


class MortgageWorkflowService:
    """Orchestrates mortgage-specific deal operations.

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
        """Activate mortgage workflow — load playbook and create all checkpoints.

        Returns:
            The list of checkpoints created (new + existing).
        """
        playbook = await self._playbook_repo.get_playbook(deal.id)
        if playbook is None:
            logger.warning(
                "mortgage_activate_no_playbook",
                deal_id=str(deal.id),
            )
            return []

        checkpoints = await self._checkpoint.create_checkpoints(deal, playbook)
        logger.info(
            "mortgage_workflow_activated",
            deal_id=str(deal.id),
            checkpoint_count=len(checkpoints),
        )
        return checkpoints

    # ── Submit application ──────────────────────────────────────────

    async def submit_application(
        self,
        deal: Deal,
        bank_data: dict | None = None,
        *,
        actor: str = "system",
    ) -> bool:
        """Submit mortgage application to bank.

        Args:
            deal: The Deal instance.
            bank_data: Optional bank application data (bank name, amount, etc.).
            actor: Who triggered the action.

        Returns:
            True if the checkpoint was completed; False otherwise.

        Raises:
            TransitionBlocked: If compliance checks fail.
        """
        # ── Compliance gate ──────────────────────────────────────
        result = await self._compliance.check_transition(deal, deal.status)
        if not result.is_allowed:
            from backend.core.exceptions import TransitionBlocked

            raise TransitionBlocked(
                reasons=result.reasons,
                current=deal.status,
                target=deal.status,
            )

        # ── Complete checkpoint ───────────────────────────────────
        checkpoint = await self._checkpoint.complete_checkpoint(
            deal,
            MORTGAGE_CHECKPOINT_SUBMIT,
            evidence=_bank_data_to_evidence(bank_data),
            actor=actor,
        )

        if checkpoint is None:
            logger.warning(
                "mortgage_submit_no_checkpoint",
                deal_id=str(deal.id),
            )
            return False

        logger.info(
            "mortgage_application_submitted",
            deal_id=str(deal.id),
            checkpoint_key=MORTGAGE_CHECKPOINT_SUBMIT,
        )
        return True

    # ── Bank approved ────────────────────────────────────────────────

    async def bank_approved(
        self,
        deal: Deal,
        approval_doc: str | None = None,
        *,
        actor: str = "system",
    ) -> bool:
        """Record bank approval of the mortgage.

        Args:
            deal: The Deal instance.
            approval_doc: Optional approval document reference or number.
            actor: Who triggered the action.

        Returns:
            True if the checkpoint was completed; False otherwise.

        Raises:
            TransitionBlocked: If compliance checks fail.
        """
        # ── Compliance gate ──────────────────────────────────────
        result = await self._compliance.check_transition(deal, "registration")
        if not result.is_allowed:
            from backend.core.exceptions import TransitionBlocked

            raise TransitionBlocked(
                reasons=result.reasons,
                current=deal.status,
                target="registration",
            )

        # Check if deal is in mortgage status — if not, advance there
        if deal.status != "mortgage":
            await self._lifecycle.transition(
                deal, "mortgage",
                actor=actor,
                reason="bank_approval_mortgage_workflow",
            )

        # ── Complete checkpoint ───────────────────────────────────
        checkpoint = await self._checkpoint.complete_checkpoint(
            deal,
            MORTGAGE_CHECKPOINT_APPROVED,
            evidence=approval_doc,
            actor=actor,
        )

        if checkpoint is None:
            logger.warning(
                "mortgage_approved_no_checkpoint",
                deal_id=str(deal.id),
            )
            return False

        logger.info(
            "mortgage_bank_approved",
            deal_id=str(deal.id),
            checkpoint_key=MORTGAGE_CHECKPOINT_APPROVED,
        )
        return True

    # ── Bank rejected ────────────────────────────────────────────────

    async def bank_rejected(
        self,
        deal: Deal,
        reason: str = "",
        *,
        actor: str = "system",
    ) -> bool:
        """Record bank rejection of the mortgage.

        Args:
            deal: The Deal instance.
            reason: Human-readable rejection reason.
            actor: Who triggered the action.

        Returns:
            True if the checkpoint was completed; False otherwise.

        Raises:
            TransitionBlocked: If compliance checks fail.
        """
        # ── Compliance gate ──────────────────────────────────────
        result = await self._compliance.check_transition(deal, deal.status)
        if not result.is_allowed:
            from backend.core.exceptions import TransitionBlocked

            raise TransitionBlocked(
                reasons=result.reasons,
                current=deal.status,
                target=deal.status,
            )

        # ── Complete checkpoint ───────────────────────────────────
        checkpoint = await self._checkpoint.complete_checkpoint(
            deal,
            MORTGAGE_CHECKPOINT_REJECTED,
            evidence=f"Rejected: {reason}" if reason else "Rejected",
            actor=actor,
        )

        if checkpoint is None:
            logger.warning(
                "mortgage_rejected_no_checkpoint",
                deal_id=str(deal.id),
            )
            return False

        logger.info(
            "mortgage_bank_rejected",
            deal_id=str(deal.id),
            reason=reason,
            checkpoint_key=MORTGAGE_CHECKPOINT_REJECTED,
        )
        return True


# ── Private helpers ───────────────────────────────────────────────────


def _bank_data_to_evidence(bank_data: dict | None) -> str | None:
    """Serialize bank_data to a short evidence string."""
    if not bank_data:
        return None
    bank = bank_data.get("bank_name", "unknown")
    amount = bank_data.get("amount", "unknown")
    return f"Bank: {bank}, Amount: {amount}"

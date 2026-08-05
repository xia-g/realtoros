"""B3 Phase 5: Registration Workflow Service — Rosreestr registration operations.

RegistrationWorkflowService orchestrates registration-related actions:
  - activate(deal)                         → loads playbook, creates all checkpoints
  - submit_to_rosreestr(deal, docs)        → compliance gate + checkpoint
  - registration_completed(deal, reg_number) → compliance gate + checkpoint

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
REGISTRATION_CHECKPOINT_SUBMITTED = "rosreestr_submitted"
REGISTRATION_CHECKPOINT_COMPLETED = "registration_completed"


class RegistrationWorkflowService:
    """Orchestrates Rosreestr registration operations.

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
        """Activate registration workflow — load playbook and create all checkpoints.

        Returns:
            The list of checkpoints created (new + existing).
        """
        playbook = await self._playbook_repo.get_playbook(deal.id)
        if playbook is None:
            logger.warning(
                "registration_activate_no_playbook",
                deal_id=str(deal.id),
            )
            return []

        checkpoints = await self._checkpoint.create_checkpoints(deal, playbook)
        logger.info(
            "registration_workflow_activated",
            deal_id=str(deal.id),
            checkpoint_count=len(checkpoints),
        )
        return checkpoints

    # ── Submit to Rosreestr ──────────────────────────────────────────

    async def submit_to_rosreestr(
        self,
        deal: Deal,
        docs: list[str] | None = None,
        *,
        actor: str = "system",
    ) -> bool:
        """Submit documents to Rosreestr for registration.

        Args:
            deal: The Deal instance.
            docs: Optional list of document identifiers/names submitted.
            actor: Who triggered the action.

        Returns:
            True if the checkpoint was completed; False otherwise.

        Raises:
            TransitionBlocked: If compliance checks fail.
        """
        # ── Compliance gate ──────────────────────────────────────
        result = await self._compliance.check_transition(deal, "closing")
        if not result.is_allowed:
            from backend.core.exceptions import TransitionBlocked

            raise TransitionBlocked(
                reasons=result.reasons,
                current=deal.status,
                target="closing",
            )

        # Ensure deal is in registration status
        if deal.status != "registration":
            await self._lifecycle.transition(
                deal, "registration",
                actor=actor,
                reason="submit_to_rosreestr_workflow",
            )

        # ── Complete checkpoint ───────────────────────────────────
        evidence = _docs_to_evidence(docs)
        checkpoint = await self._checkpoint.complete_checkpoint(
            deal,
            REGISTRATION_CHECKPOINT_SUBMITTED,
            evidence=evidence,
            actor=actor,
        )

        if checkpoint is None:
            logger.warning(
                "registration_submit_no_checkpoint",
                deal_id=str(deal.id),
            )
            return False

        logger.info(
            "rosreestr_submitted",
            deal_id=str(deal.id),
            checkpoint_key=REGISTRATION_CHECKPOINT_SUBMITTED,
        )
        return True

    # ── Registration completed ───────────────────────────────────────

    async def registration_completed(
        self,
        deal: Deal,
        reg_number: str = "",
        *,
        actor: str = "system",
    ) -> bool:
        """Record completion of Rosreestr registration.

        Args:
            deal: The Deal instance.
            reg_number: Rosreestr registration number.
            actor: Who triggered the action.

        Returns:
            True if the checkpoint was completed; False otherwise.

        Raises:
            TransitionBlocked: If compliance checks fail.
        """
        # ── Compliance gate ──────────────────────────────────────
        result = await self._compliance.check_transition(deal, "closing")
        if not result.is_allowed:
            from backend.core.exceptions import TransitionBlocked

            raise TransitionBlocked(
                reasons=result.reasons,
                current=deal.status,
                target="closing",
            )

        # ── Complete checkpoint ───────────────────────────────────
        evidence = f"Registration №: {reg_number}" if reg_number else "Registration completed"
        checkpoint = await self._checkpoint.complete_checkpoint(
            deal,
            REGISTRATION_CHECKPOINT_COMPLETED,
            evidence=evidence,
            actor=actor,
        )

        if checkpoint is None:
            logger.warning(
                "registration_completed_no_checkpoint",
                deal_id=str(deal.id),
            )
            return False

        logger.info(
            "registration_completed",
            deal_id=str(deal.id),
            reg_number=reg_number,
            checkpoint_key=REGISTRATION_CHECKPOINT_COMPLETED,
        )
        return True


# ── Private helpers ───────────────────────────────────────────────────


def _docs_to_evidence(docs: list[str] | None) -> str | None:
    """Serialize document list to a short evidence string."""
    if not docs:
        return None
    return f"Submitted documents: {', '.join(docs)}"

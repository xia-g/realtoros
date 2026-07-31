"""B3 Phase 1: Playbook Service — read-only, universal, DB-backed.

PlaybookService is the facade that application code interacts with.
It delegates to PlaybookRepository for DB access and adds domain
logic like transition validation.

Read-only — never mutates Deal state. DealLifecycleService is the
sole writer.

Universal — Mortgage, Registration, Closing all use the same
Playbook mechanism. No workflow-specific logic lives here.
"""

from __future__ import annotations

from uuid import UUID

from backend.services.playbook_repository import (
    Checkpoint,
    Playbook,
    PlaybookRepository,
    SLA,
    Stage,
)


class PlaybookService:
    """Read-only service for playbook navigation.

    All methods are async.  This service does NOT write to the
    database — it only reads through PlaybookRepository.
    """

    def __init__(self, repository: PlaybookRepository):
        self._repo = repository

    # ── Playbook ───────────────────────────────────────────────────

    async def get_playbook(self, deal_id: UUID) -> Playbook | None:
        """Load the full executable playbook for a deal.

        Returns stages ordered by sequence, each with its checkpoints
        and any active SLA record.
        """
        return await self._repo.get_playbook(deal_id)

    # ── Current stage ──────────────────────────────────────────────

    async def current_stage(self, deal_id: UUID) -> Stage | None:
        """Return the current stage for a deal.

        Reads from the deal's active workflow, then resolves the
        full stage definition from the playbook.
        """
        stage_key = await self._repo.get_current_stage_key(deal_id)
        if stage_key is None:
            return None

        playbook = await self._repo.get_playbook(deal_id)
        if playbook is None:
            return None

        return playbook.stage_map.get(stage_key)

    # ── Next stages ────────────────────────────────────────────────

    async def next_stages(self, deal_id: UUID) -> list[Stage]:
        """Return all stages that come after the current one.

        Ordered by sequence.  If the deal has no workflow or the
        playbook isn't found, returns an empty list.
        """
        stage_key = await self._repo.get_current_stage_key(deal_id)
        if stage_key is None:
            return []

        playbook = await self._repo.get_playbook(deal_id)
        if playbook is None:
            return []

        return playbook.next_stages(stage_key)

    # ── Required checkpoints ───────────────────────────────────────

    async def required_checkpoints(
        self, deal_id: UUID, stage_key: str
    ) -> list[Checkpoint]:
        """Return required checkpoints for a specific stage.

        Only checkpoints with required=True are returned.
        """
        playbook = await self._repo.get_playbook(deal_id)
        if playbook is None:
            return []

        stage = playbook.stage_map.get(stage_key)
        if stage is None:
            return []

        return stage.required_checkpoints

    # ── Stage SLA ──────────────────────────────────────────────────

    async def stage_sla(
        self, deal_id: UUID, stage_key: str
    ) -> SLA | None:
        """Return the SLA definition for a stage.

        If an active SLA record exists for the deal+stage, it is
        returned.  Otherwise the playbook's sla_days is used to
        compute a projected SLA.
        """
        return await self._repo.get_stage_sla(deal_id, stage_key)

    # ── Transition validation ──────────────────────────────────────

    async def validate_transition(
        self, deal_id: UUID, target_stage_key: str
    ) -> bool:
        """Check whether transitioning to *target_stage_key* is allowed.

        A transition is valid when:
        1. The deal has an active workflow with a current stage.
        2. The target stage exists in the playbook.
        3. The target stage's sequence is exactly one more than the
           current stage's sequence (strict linear progression).
        """
        current_key = await self._repo.get_current_stage_key(deal_id)
        if current_key is None:
            return False

        playbook = await self._repo.get_playbook(deal_id)
        if playbook is None:
            return False

        current = playbook.stage_map.get(current_key)
        target = playbook.stage_map.get(target_stage_key)

        if current is None or target is None:
            return False

        # Linear forward-only: target must be exactly the next stage
        return target.sequence == current.sequence + 1

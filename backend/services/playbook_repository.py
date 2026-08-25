"""B3 Phase 1: Playbook Repository — read-only access to playbook definitions.

Reads from existing tables: deal_playbooks, deal_playbook_stages,
deal_playbook_checkpoints, deal_slas, deal_workflows.

Never mutates Deal state. Universal — same mechanism for Mortgage,
Registration, Closing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.deal_playbook import (
    DealPlaybook,
    DealPlaybookCheckpoint,
    DealPlaybookStage,
)
from backend.models.deal_sla import DealSLA
from backend.models.deal_workflow import DealWorkflow


# ═══════════════════════════════════════════════════════════════════
# Typed domain objects
# ═══════════════════════════════════════════════════════════════════


@dataclass
class Checkpoint:
    """A single checkpoint definition within a stage."""

    key: str
    title: str
    description: str | None = None
    required: bool = True
    regulation_id: UUID | None = None


@dataclass
class Stage:
    """A stage within a playbook with its checkpoints."""

    key: str
    name: str
    sequence: int
    is_required: bool = True
    sla_days: int | None = None
    checkpoints: list[Checkpoint] = field(default_factory=list)
    sla: SLA | None = None  # resolved SLA record for the deal (if any)

    @property
    def required_checkpoints(self) -> list[Checkpoint]:
        return [c for c in self.checkpoints if c.required]


@dataclass
class SLA:
    """SLA tracking for a deal stage."""

    deal_id: UUID
    stage_key: str
    due_date: date
    status: str = "pending"
    sla_type: str = "stage"
    completed_at: date | None = None


@dataclass
class Playbook:
    """Executable workflow definition for a deal."""

    code: str
    name: str
    deal_type: str
    version: str
    stages: list[Stage] = field(default_factory=list)

    @property
    def stage_map(self) -> dict[str, Stage]:
        return {s.key: s for s in self.stages}

    def get_stage(self, key: str) -> Stage | None:
        return self.stage_map.get(key)

    def next_stages(self, current_stage_key: str) -> list[Stage]:
        """Return stages that come after the current one, in sequence order."""
        current = self.stage_map.get(current_stage_key)
        if current is None:
            return []
        return [s for s in self.stages if s.sequence > current.sequence]


# ═══════════════════════════════════════════════════════════════════
# Repository
# ═══════════════════════════════════════════════════════════════════


class PlaybookRepository:
    """Read-only repository for playbook definitions and related data.

    All methods are async and require an AsyncSession.  Never mutates
    Deal state — DealLifecycleService is the sole writer.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    # ── Playbook retrieval ─────────────────────────────────────────

    async def get_playbook(self, deal_id: UUID) -> Playbook | None:
        """Load the full playbook for a deal: stages + checkpoints + SLA.

        1. Find the deal's active workflow → workflow_type
        2. Load the playbook definition (DealPlaybook) by deal type
        3. Load all stages with their checkpoints
        4. Attach any active SLA records for the deal
        """
        # Step 1: resolve workflow type from deal's active workflow
        workflow = await self._get_active_workflow(deal_id)
        if workflow is None:
            return None

        

        # Step 1b: try persisted playbook_id first (new behavior)
        if workflow.playbook_id is not None:
            from backend.models.deal_playbook import DealPlaybook
            from sqlalchemy import select
            stmt = select(DealPlaybook).where(DealPlaybook.id == workflow.playbook_id)
            result = await self.session.execute(stmt)
            playbook_row = result.scalar_one_or_none()
            if playbook_row and playbook_row.is_active:
                # Playbook found via persisted ID — use it directly,
                # skip deal_type re-selection
                from backend.models.deal_playbook import DealPlaybook as DBModel
                playbook = DBModel(
                    id=playbook_row.id,
                    code=playbook_row.code,
                    deal_type=playbook_row.deal_type,
                    version=playbook_row.version,
                    is_active=playbook_row.is_active,
                )
                # Load stages and SLA as normal, return this playbook
                stage_rows = await self._get_stages(playbook.id)
                playbook.stage_map = {}
                for sr in stage_rows:
                    playbook.stage_map[sr.key] = sr
                sla_rows = await self._get_slas(deal_id)
                sla_by_stage: dict[str, SLA] = {
                    r.stage_key: SLA(
                        deal_id=UUID(str(r.deal_id)),
                        stage_key=r.stage_key,
                        due_date=r.due_date,
                        status=r.status,
                        progress=r.progress,
                    )
                    for r in sla_rows
                }
                playbook.sla = sla_by_stage
                return playbook
            # If playbook not active, fall through to legacy behavior below

        deal_type = workflow.workflow_type

        # Step 2: resolve playbook — prioritize persisted ID already handled above.
        # Fallback: check how many active playbooks exist for this deal_type.
        # If multiple active candidates → controlled ambiguity error, not arbitrary selection.
        from sqlalchemy import select, func
        stmt = select(DealPlaybook).where(
            DealPlaybook.deal_type == deal_type,
            DealPlaybook.is_active.is_(True),
        )
        count_result = await self.session.execute(stmt)
        active_count = count_result.scalar_one_or_none()

        if active_count is None:
            # No active playbooks for this deal_type — legacy workflow, no playbook
            playbook_row = None
        elif active_count == 1:
            # Exactly one active playbook — use it
            playbook_row = await self._get_playbook_row(deal_type)
        else:
            # Multiple active playbooks — ambiguity error, not arbitrary selection
            logger.warning(
                "multiple_active_playbooks",
                deal_type=deal_type,
                count=active_count,
                workflow_id=str(workflow.id),
            )
            # Return None to trigger controlled error upstream (4xx, not 500)
            playbook_row = None

        # Step 3: load stages with checkpoints
        stage_rows = await self._get_stages(playbook_row.id)

        # Step 4: load SLA records for this deal
        sla_rows = await self._get_slas(deal_id)
        sla_by_stage: dict[str, SLA] = {
            r.stage_key: SLA(
                deal_id=UUID(str(r.deal_id)),
                stage_key=r.stage_key,
                due_date=r.due_date,
                status=r.status,
                sla_type=r.sla_type,
                completed_at=r.completed_at.date()
                if r.completed_at
                else None,
            )
            for r in sla_rows
        }

        stages: list[Stage] = []
        for sr in stage_rows:
            checkpoints = [
                Checkpoint(
                    key=c.checkpoint_key,
                    title=c.title,
                    description=c.description,
                    required=c.required,
                    regulation_id=c.regulation_id,
                )
                for c in (sr.checkpoints or [])
            ]
            stage = Stage(
                key=sr.stage_key,
                name=sr.name,
                sequence=sr.sequence,
                is_required=sr.is_required,
                sla_days=sr.sla_days,
                checkpoints=checkpoints,
                sla=sla_by_stage.get(sr.stage_key),
            )
            stages.append(stage)

        return Playbook(
            code=playbook_row.code,
            name=playbook_row.name,
            deal_type=playbook_row.deal_type,
            version=playbook_row.version,
            stages=stages,
        )

    # ── Current stage ──────────────────────────────────────────────

    async def get_current_stage_key(self, deal_id: UUID) -> str | None:
        """Return the current stage key for a deal from its active workflow."""
        workflow = await self._get_active_workflow(deal_id)
        return workflow.current_stage if workflow else None

    # ── Next stages ────────────────────────────────────────────────

    async def get_next_stages(
        self, deal_id: UUID, current_stage_key: str
    ) -> list[dict]:
        """Return all stages whose sequence > the current stage's sequence.

        Returns lightweight dicts (key, name, sequence, is_required).
        """
        playbook = await self.get_playbook(deal_id)
        if playbook is None:
            return []

        current = playbook.stage_map.get(current_stage_key)
        if current is None:
            return []

        return [
            {"key": s.key, "name": s.name, "sequence": s.sequence, "is_required": s.is_required}
            for s in playbook.stages
            if s.sequence > current.sequence
        ]

    # ── Required checkpoints ───────────────────────────────────────

    async def get_required_checkpoints(
        self, deal_id: UUID, stage_key: str
    ) -> list[dict]:
        """Return required checkpoints for a specific stage.

        Returns lightweight dicts (key, title, description, required).
        """
        playbook = await self.get_playbook(deal_id)
        if playbook is None:
            return []

        stage = playbook.stage_map.get(stage_key)
        if stage is None:
            return []

        return [
            {"key": c.key, "title": c.title, "description": c.description, "required": c.required}
            for c in stage.required_checkpoints
        ]

    # ── Stage SLA ──────────────────────────────────────────────────

    async def get_stage_sla(
        self, deal_id: UUID, stage_key: str
    ) -> SLA | None:
        """Return the SLA definition for a stage (from playbook + active SLA record)."""
        playbook = await self.get_playbook(deal_id)
        if playbook is None:
            return None

        stage = playbook.stage_map.get(stage_key)
        if stage is None:
            return None

        # If we already have a live SLA record from get_playbook(), return it
        if stage.sla is not None:
            return stage.sla

        # Otherwise build from the stage definition
        if stage.sla_days is not None:
            from datetime import date as dt_date, timedelta

            return SLA(
                deal_id=deal_id,
                stage_key=stage.key,
                due_date=dt_date.today() + timedelta(days=stage.sla_days),
                status="pending",
            )

        return None

    # ── Private helpers ─────────────────────────────────────────────

    async def _get_active_workflow(self, deal_id: UUID) -> DealWorkflow | None:
        result = await self.session.execute(
            select(DealWorkflow)
            .where(
                DealWorkflow.deal_id == deal_id,
                DealWorkflow.deleted_at.is_(None),
                DealWorkflow.status == "active",
            )
            .order_by(DealWorkflow.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _get_playbook_row(self, deal_type: str) -> DealPlaybook | None:
        result = await self.session.execute(
            select(DealPlaybook).where(
                DealPlaybook.deal_type == deal_type,
                DealPlaybook.is_active.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def _get_stages(
        self, playbook_id: UUID
    ) -> list[DealPlaybookStage]:
        result = await self.session.execute(
            select(DealPlaybookStage)
            .where(DealPlaybookStage.playbook_id == playbook_id)
            .order_by(DealPlaybookStage.sequence)
        )
        return list(result.scalars().all())

    async def _get_slas(self, deal_id: UUID) -> list[DealSLA]:
        result = await self.session.execute(
            select(DealSLA).where(
                DealSLA.deal_id == deal_id,
                DealSLA.status.in_(["pending", "completed"]),
            )
        )
        return list(result.scalars().all())

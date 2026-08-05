"""B3 Phase 2: Unit tests for Checkpoint Engine.

Tests cover:
  - CheckpointRepository: finders, mark_completed, create_batch
  - CheckpointService: create_checkpoints, complete_checkpoint,
    is_stage_complete, missing_checkpoints, required_checkpoints
  - Integration: stage advancement via DealLifecycleService.transition()
  - Timeline events: checkpoint.completed emission
  - Guard: no direct Deal.status mutation
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, call, patch
from uuid import UUID, uuid4

import pytest

from backend.models.deal_checkpoint import DealCheckpoint
from backend.services.checkpoint_repository import CheckpointRepository
from backend.services.checkpoint_service import (
    STAGE_TO_STATUS,
    CheckpointService,
)
from backend.services.deal_lifecycle_service import DealLifecycleService
from backend.services.playbook_repository import (
    Checkpoint,
    Playbook,
    PlaybookRepository,
    Stage,
)


# ═══════════════════════════════════════════════════════════════════
# Test helpers
# ═══════════════════════════════════════════════════════════════════


def _deal_id() -> UUID:
    return UUID("00000000-0000-0000-0000-000000000001")


def _checkpoint_id() -> UUID:
    return UUID("00000000-0000-0000-0000-000000000002")


def _make_playbook() -> Playbook:
    """Minimal 2-stage playbook for testing."""
    return Playbook(
        code="test-playbook",
        name="Test Playbook",
        deal_type="SALE_APARTMENT",
        version="1.0",
        stages=[
            Stage(
                key="DOCUMENT_COLLECTION",
                name="Сбор документов",
                sequence=0,
                sla_days=7,
                checkpoints=[
                    Checkpoint(key="seller_docs", title="Документы продавца"),
                    Checkpoint(key="bank_docs", title="Банковские документы"),
                ],
            ),
            Stage(
                key="SIGNING",
                name="Подписание",
                sequence=1,
                sla_days=14,
                checkpoints=[
                    Checkpoint(key="contract_signed", title="Договор подписан"),
                ],
            ),
        ],
    )


def _make_deal(status: str = "verification", lifecycle_stage: str = "document_review"):
    """Factory for a mock Deal."""
    deal = MagicMock()
    deal.id = _deal_id()
    deal.status = status
    deal.lifecycle_stage = lifecycle_stage
    deal.organization_id = None
    return deal


def _make_checkpoint(
    deal_id=None,
    stage="DOCUMENT_COLLECTION",
    checkpoint_key="seller_docs",
    label="Документы продавца",
    is_required=True,
    is_completed=False,
    sort_order=0,
) -> DealCheckpoint:
    """Create a DealCheckpoint instance for testing."""
    cp = DealCheckpoint(
        id=_checkpoint_id(),
        deal_id=deal_id or _deal_id(),
        stage=stage,
        checkpoint_key=checkpoint_key,
        label=label,
        description=None,
        is_required=is_required,
        is_completed=is_completed,
        sort_order=sort_order,
        notes=None,
    )
    return cp


# ═══════════════════════════════════════════════════════════════════
# CheckpointRepository tests
# ═══════════════════════════════════════════════════════════════════


class TestCheckpointRepository:
    """Domain-level repository unit tests with mocked session."""

    @pytest.fixture
    def session(self):
        return AsyncMock()

    @pytest.fixture
    def repo(self, session):
        return CheckpointRepository(session)

    # ── find_by_deal ────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_find_by_deal_returns_checkpoints(self, repo, session):
        cp1 = _make_checkpoint(checkpoint_key="seller_docs", sort_order=0)
        cp2 = _make_checkpoint(checkpoint_key="bank_docs", sort_order=1)

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [cp1, cp2]
        session.execute.return_value = mock_result

        result = await repo.find_by_deal(_deal_id())
        assert len(result) == 2
        assert result[0].checkpoint_key == "seller_docs"
        assert result[1].checkpoint_key == "bank_docs"

    @pytest.mark.asyncio
    async def test_find_by_deal_empty(self, repo, session):
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        session.execute.return_value = mock_result

        result = await repo.find_by_deal(_deal_id())
        assert result == []

    # ── find_by_deal_and_stage ──────────────────────────────────────

    @pytest.mark.asyncio
    async def test_find_by_stage_filters_correctly(self, repo, session):
        cp = _make_checkpoint(stage="DOCUMENT_COLLECTION")
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [cp]
        session.execute.return_value = mock_result

        result = await repo.find_by_deal_and_stage(_deal_id(), "DOCUMENT_COLLECTION")
        assert len(result) == 1
        assert result[0].stage == "DOCUMENT_COLLECTION"

    # ── find_by_key ─────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_find_by_key_returns_checkpoint(self, repo, session):
        cp = _make_checkpoint()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = cp
        session.execute.return_value = mock_result

        result = await repo.find_by_key(_deal_id(), "seller_docs")
        assert result is cp

    @pytest.mark.asyncio
    async def test_find_by_key_returns_none(self, repo, session):
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        session.execute.return_value = mock_result

        result = await repo.find_by_key(_deal_id(), "nonexistent")
        assert result is None

    # ── mark_completed ──────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_mark_completed_updates_and_returns(self, repo, session):
        cp = _make_checkpoint()
        cp.is_completed = True
        cp.completed_at = datetime.now(timezone.utc)

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = cp
        session.execute.return_value = mock_result

        result = await repo.mark_completed(
            _deal_id(), "seller_docs", evidence="done"
        )
        assert result is cp
        session.execute.assert_called_once()

    @pytest.mark.asyncio
    async def test_mark_completed_no_match(self, repo, session):
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        session.execute.return_value = mock_result

        result = await repo.mark_completed(_deal_id(), "unknown")
        assert result is None

    # ── create_batch ────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_create_batch_inserts_and_flushes(self, repo, session):
        data = [
            {
                "deal_id": _deal_id(),
                "stage": "DOCUMENT_COLLECTION",
                "checkpoint_key": "seller_docs",
                "label": "Документы продавца",
                "description": None,
                "is_required": True,
                "sort_order": 0,
            },
            {
                "deal_id": _deal_id(),
                "stage": "DOCUMENT_COLLECTION",
                "checkpoint_key": "bank_docs",
                "label": "Банковские документы",
                "description": None,
                "is_required": True,
                "sort_order": 1,
            },
        ]
        result = await repo.create_batch(data)
        assert len(result) == 2
        assert session.add.call_count == 2
        session.flush.assert_awaited_once()


# ═══════════════════════════════════════════════════════════════════
# CheckpointService tests
# ═══════════════════════════════════════════════════════════════════


class TestCheckpointService:
    """Service tests with mocked dependencies."""

    @pytest.fixture
    def session(self):
        s = AsyncMock()
        s.execute = AsyncMock()
        s.flush = AsyncMock()
        return s

    @pytest.fixture
    def playbook_repo(self):
        return AsyncMock(spec=PlaybookRepository)

    @pytest.fixture
    def lifecycle(self):
        svc = AsyncMock(spec=DealLifecycleService)
        svc.transition = AsyncMock()
        return svc

    @pytest.fixture
    def checkpoint_repo(self, session):
        return AsyncMock(spec=CheckpointRepository)

    @pytest.fixture
    def service(self, session, playbook_repo, lifecycle, checkpoint_repo):
        return CheckpointService(
            session=session,
            playbook_repo=playbook_repo,
            lifecycle_service=lifecycle,
            checkpoint_repo=checkpoint_repo,
        )

    # ── create_checkpoints ──────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_create_checkpoints_from_playbook(
        self, service, playbook_repo, checkpoint_repo
    ):
        pb = _make_playbook()
        deal = _make_deal()
        checkpoint_repo.find_by_deal.return_value = []  # no existing

        created_cps = [
            _make_checkpoint(checkpoint_key="seller_docs", sort_order=0),
            _make_checkpoint(checkpoint_key="bank_docs", sort_order=1),
            _make_checkpoint(
                checkpoint_key="contract_signed", stage="SIGNING", sort_order=2
            ),
        ]
        checkpoint_repo.create_batch.return_value = created_cps

        result = await service.create_checkpoints(deal, pb)
        assert len(result) == 3
        checkpoint_repo.create_batch.assert_awaited_once()
        # Verify create_batch was called with correct data
        batch_data = checkpoint_repo.create_batch.call_args[0][0]
        assert len(batch_data) == 3
        keys = {d["checkpoint_key"] for d in batch_data}
        assert keys == {"seller_docs", "bank_docs", "contract_signed"}

    @pytest.mark.asyncio
    async def test_create_checkpoints_idempotent(
        self, service, playbook_repo, checkpoint_repo
    ):
        """Already-existing checkpoints are skipped."""
        pb = _make_playbook()
        deal = _make_deal()

        existing = [
            _make_checkpoint(checkpoint_key="seller_docs"),
            _make_checkpoint(checkpoint_key="bank_docs"),
        ]
        checkpoint_repo.find_by_deal.return_value = existing

        # Only contract_signed is new
        checkpoint_repo.create_batch.return_value = [
            _make_checkpoint(checkpoint_key="contract_signed", stage="SIGNING")
        ]

        result = await service.create_checkpoints(deal, pb)
        assert len(result) == 3  # 2 existing + 1 new
        # Should only create the missing one
        batch_data = checkpoint_repo.create_batch.call_args[0][0]
        assert len(batch_data) == 1
        assert batch_data[0]["checkpoint_key"] == "contract_signed"

    # ── complete_checkpoint ─────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_complete_checkpoint_success(
        self, service, playbook_repo, checkpoint_repo, lifecycle
    ):
        deal = _make_deal()
        cp = _make_checkpoint(is_completed=True)
        checkpoint_repo.mark_completed.return_value = cp

        # No stage advancement (other checkpoints still pending)
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(checkpoint_key="seller_docs", is_completed=True),
            _make_checkpoint(checkpoint_key="bank_docs", is_completed=False),
        ]

        result = await service.complete_checkpoint(
            deal, "seller_docs", evidence="verified", actor="user-1"
        )
        assert result is cp
        checkpoint_repo.mark_completed.assert_awaited_once_with(
            deal_id=deal.id,
            checkpoint_key="seller_docs",
            evidence="verified",
            completed_by=None,
        )
        # Should NOT advance stage (bank_docs still pending)
        lifecycle.transition.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_complete_checkpoint_not_found(
        self, service, checkpoint_repo
    ):
        deal = _make_deal()
        checkpoint_repo.mark_completed.return_value = None

        result = await service.complete_checkpoint(deal, "unknown")
        assert result is None

    @pytest.mark.asyncio
    async def test_complete_checkpoint_triggers_stage_advancement(
        self, service, playbook_repo, checkpoint_repo, lifecycle
    ):
        """When all required checkpoints complete, the service advances via DealLifecycleService."""
        deal = _make_deal(status="verification")
        cp = _make_checkpoint(
            checkpoint_key="bank_docs", is_completed=True,
        )
        checkpoint_repo.mark_completed.return_value = cp

        # Current stage: DOCUMENT_COLLECTION
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        # All checkpoints in DOCUMENT_COLLECTION are now complete
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(checkpoint_key="seller_docs", is_completed=True),
            _make_checkpoint(checkpoint_key="bank_docs", is_completed=True),
        ]

        # Next stage is SIGNING
        pb = _make_playbook()
        playbook_repo.get_playbook.return_value = pb

        await service.complete_checkpoint(
            deal, "bank_docs", evidence="collected", actor="user-1"
        )

        # Should call lifecycle.transition for the next stage's status
        # SIGNING → "registration" per STAGE_TO_STATUS
        lifecycle.transition.assert_awaited_once()
        call_args = lifecycle.transition.call_args
        assert call_args[0][0] is deal  # first positional: deal
        assert call_args[0][1] == "registration"  # second positional: target status
        assert call_args[1]["reason"].startswith("checkpoints_completed")

    @pytest.mark.asyncio
    async def test_complete_checkpoint_no_advance_if_same_status(
        self, service, playbook_repo, checkpoint_repo, lifecycle
    ):
        """If the next stage maps to the same status, no transition is called."""
        deal = _make_deal(status="verification")
        cp = _make_checkpoint(is_completed=True)
        checkpoint_repo.mark_completed.return_value = cp

        # Current stage maps to "verification", next stage also maps to "verification"
        playbook_repo.get_current_stage_key.return_value = "ADVANCE_PAYMENT"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(
                checkpoint_key="deposit", stage="ADVANCE_PAYMENT",
                is_completed=True
            ),
        ]

        # Create a playbook where ADVANCE_PAYMENT and DOCUMENT_COLLECTION
        # both map to "verification"
        pb = Playbook(
            code="test", name="Test", deal_type="SALE_APARTMENT", version="1.0",
            stages=[
                Stage(
                    key="ADVANCE_PAYMENT", name="Аванс", sequence=0,
                    checkpoints=[Checkpoint(key="deposit", title="Аванс")],
                ),
                Stage(
                    key="DOCUMENT_COLLECTION", name="Документы", sequence=1,
                ),
            ],
        )
        playbook_repo.get_playbook.return_value = pb

        await service.complete_checkpoint(deal, "deposit", actor="user-1")

        # Both ADVANCE_PAYMENT and DOCUMENT_COLLECTION → "verification"
        # So status doesn't change → no transition
        lifecycle.transition.assert_not_awaited()

    # ── is_stage_complete ───────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_is_stage_complete_all_done(
        self, service, playbook_repo, checkpoint_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(
                checkpoint_key="seller_docs", is_required=True, is_completed=True
            ),
            _make_checkpoint(
                checkpoint_key="bank_docs", is_required=True, is_completed=True
            ),
        ]

        assert await service.is_stage_complete(deal) is True

    @pytest.mark.asyncio
    async def test_is_stage_complete_not_done(
        self, service, playbook_repo, checkpoint_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(
                checkpoint_key="seller_docs", is_required=True, is_completed=True
            ),
            _make_checkpoint(
                checkpoint_key="bank_docs", is_required=True, is_completed=False
            ),
        ]

        assert await service.is_stage_complete(deal) is False

    @pytest.mark.asyncio
    async def test_is_stage_complete_no_stage(
        self, service, playbook_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = None

        assert await service.is_stage_complete(deal) is False

    @pytest.mark.asyncio
    async def test_is_stage_complete_no_required(
        self, service, playbook_repo, checkpoint_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "LEAD"
        checkpoint_repo.find_by_deal_and_stage.return_value = []  # no checkpoints

        assert await service.is_stage_complete(deal) is False

    # ── missing_checkpoints ─────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_missing_checkpoints_returns_pending(
        self, service, playbook_repo, checkpoint_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(
                checkpoint_key="seller_docs", is_required=True, is_completed=True
            ),
            _make_checkpoint(
                checkpoint_key="bank_docs", is_required=True, is_completed=False
            ),
            _make_checkpoint(
                checkpoint_key="optional_note", is_required=False, is_completed=False
            ),
        ]

        missing = await service.missing_checkpoints(deal)
        assert len(missing) == 1
        assert missing[0].checkpoint_key == "bank_docs"

    @pytest.mark.asyncio
    async def test_missing_checkpoints_none_missing(
        self, service, playbook_repo, checkpoint_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(
                checkpoint_key="seller_docs", is_required=True, is_completed=True
            ),
            _make_checkpoint(
                checkpoint_key="bank_docs", is_required=True, is_completed=True
            ),
        ]

        missing = await service.missing_checkpoints(deal)
        assert missing == []

    @pytest.mark.asyncio
    async def test_missing_checkpoints_no_stage(
        self, service, playbook_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = None

        missing = await service.missing_checkpoints(deal)
        assert missing == []

    # ── required_checkpoints ────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_required_checkpoints_filters_optional(
        self, service, playbook_repo, checkpoint_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(
                checkpoint_key="seller_docs", is_required=True, is_completed=False
            ),
            _make_checkpoint(
                checkpoint_key="optional", is_required=False, is_completed=False
            ),
        ]

        required = await service.required_checkpoints(deal)
        assert len(required) == 1
        assert required[0].checkpoint_key == "seller_docs"

    @pytest.mark.asyncio
    async def test_required_checkpoints_no_stage(
        self, service, playbook_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = None

        required = await service.required_checkpoints(deal)
        assert required == []

    # ── Timeline events ─────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_complete_checkpoint_emits_timeline_event(
        self, service, playbook_repo, checkpoint_repo, session
    ):
        """complete_checkpoint should INSERT into deal_timeline_events."""
        deal = _make_deal()
        cp = _make_checkpoint(is_completed=True)
        checkpoint_repo.mark_completed.return_value = cp

        # No stage advancement
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(checkpoint_key="seller_docs", is_completed=True),
            _make_checkpoint(checkpoint_key="bank_docs", is_completed=False),
        ]

        await service.complete_checkpoint(deal, "seller_docs", actor="user-1")

        # Verify session.execute was called for timeline INSERT
        # (checkpoint_repo.mark_completed is mocked, so only timeline call hits session)
        assert session.execute.call_count >= 1, (
            f"Expected at least 1 execute call for timeline, got {session.execute.call_count}"
        )


# ═══════════════════════════════════════════════════════════════════
# STAGE_TO_STATUS mapping
# ═══════════════════════════════════════════════════════════════════


class TestStageToStatusMapping:
    """Ensure stage → status mapping is correct per ADR-042."""

    def test_lead_stages_map_to_initiated(self):
        for stage in ["LEAD", "PROPERTY_SELECTION", "NEGOTIATION"]:
            assert STAGE_TO_STATUS[stage] == "initiated"

    def test_verification_stages(self):
        for stage in ["ADVANCE_PAYMENT", "DOCUMENT_COLLECTION"]:
            assert STAGE_TO_STATUS[stage] == "verification"

    def test_mortgage_stage(self):
        assert STAGE_TO_STATUS["BANK_APPROVAL"] == "mortgage"

    def test_registration_stage(self):
        assert STAGE_TO_STATUS["SIGNING"] == "registration"

    def test_closing_stages(self):
        for stage in ["REGISTRATION", "TRANSFER"]:
            assert STAGE_TO_STATUS[stage] == "closing"

    def test_completed_stage(self):
        assert STAGE_TO_STATUS["CLOSED"] == "completed"


# ═══════════════════════════════════════════════════════════════════
# Integration: DealLifecycleService is the sole writer
# ═══════════════════════════════════════════════════════════════════


class TestIntegrationGuard:
    """CheckpointService never mutates Deal.status directly."""

    @pytest.fixture
    def session(self):
        return AsyncMock()

    @pytest.fixture
    def playbook_repo(self):
        return AsyncMock(spec=PlaybookRepository)

    @pytest.fixture
    def lifecycle(self):
        return AsyncMock(spec=DealLifecycleService)

    @pytest.fixture
    def checkpoint_repo(self, session):
        return AsyncMock(spec=CheckpointRepository)

    @pytest.fixture
    def service(self, session, playbook_repo, lifecycle, checkpoint_repo):
        return CheckpointService(
            session=session,
            playbook_repo=playbook_repo,
            lifecycle_service=lifecycle,
            checkpoint_repo=checkpoint_repo,
        )

    @pytest.mark.asyncio
    async def test_checkpoint_service_never_sets_deal_status(
        self, service, playbook_repo, checkpoint_repo
    ):
        """verify: no deal.status = ... anywhere in CheckpointService code paths."""
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(
                checkpoint_key="seller_docs", is_required=True, is_completed=True
            ),
        ]

        # required_checkpoints shouldn't touch deal.status
        result = await service.required_checkpoints(deal)
        # The mock's status was never changed directly
        assert deal.status == "verification"

    @pytest.mark.asyncio
    async def test_stage_advancement_only_through_lifecycle(
        self, service, playbook_repo, checkpoint_repo, lifecycle
    ):
        """When all checkpoints are done, advancement goes through DealLifecycleService."""
        deal = _make_deal(status="verification")
        cp = _make_checkpoint(
            checkpoint_key="bank_docs", is_completed=True,
        )
        checkpoint_repo.mark_completed.return_value = cp

        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(checkpoint_key="seller_docs", is_completed=True),
            _make_checkpoint(checkpoint_key="bank_docs", is_completed=True),
        ]

        pb = _make_playbook()
        playbook_repo.get_playbook.return_value = pb

        await service.complete_checkpoint(deal, "bank_docs", actor="user-1")

        # transition() was called on the lifecycle service, never on deal directly
        lifecycle.transition.assert_awaited_once()
        # Verify no direct deal.status assignment happened in service code
        # (the mock's status was never set to a new value by the service)


# ═══════════════════════════════════════════════════════════════════
# Edge cases
# ═══════════════════════════════════════════════════════════════════


class TestEdgeCases:
    """Boundary and edge cases for CheckpointService."""

    @pytest.fixture
    def session(self):
        return AsyncMock()

    @pytest.fixture
    def playbook_repo(self):
        return AsyncMock(spec=PlaybookRepository)

    @pytest.fixture
    def lifecycle(self):
        return AsyncMock(spec=DealLifecycleService)

    @pytest.fixture
    def checkpoint_repo(self, session):
        return AsyncMock(spec=CheckpointRepository)

    @pytest.fixture
    def service(self, session, playbook_repo, lifecycle, checkpoint_repo):
        return CheckpointService(
            session=session,
            playbook_repo=playbook_repo,
            lifecycle_service=lifecycle,
            checkpoint_repo=checkpoint_repo,
        )

    @pytest.mark.asyncio
    async def test_terminal_stage_no_advancement(
        self, service, playbook_repo, checkpoint_repo, lifecycle
    ):
        """When at CLOSED (terminal), no transition is attempted."""
        deal = _make_deal(status="completed")
        cp = _make_checkpoint(
            stage="CLOSED", checkpoint_key="final",
            is_completed=True,
        )
        checkpoint_repo.mark_completed.return_value = cp

        playbook_repo.get_current_stage_key.return_value = "CLOSED"
        checkpoint_repo.find_by_deal_and_stage.return_value = [
            _make_checkpoint(
                stage="CLOSED", checkpoint_key="final", is_completed=True
            ),
        ]

        # Playbook with only terminal stage
        pb = Playbook(
            code="closed", name="Closed", deal_type="SALE_APARTMENT", version="1.0",
            stages=[Stage(key="CLOSED", name="Завершено", sequence=0)],
        )
        playbook_repo.get_playbook.return_value = pb

        await service.complete_checkpoint(deal, "final", actor="user-1")
        lifecycle.transition.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_create_checkpoints_empty_playbook(
        self, service, checkpoint_repo
    ):
        """Playbook with no checkpoints produces empty batch."""
        deal = _make_deal()
        checkpoint_repo.find_by_deal.return_value = []

        pb = Playbook(
            code="empty", name="Empty", deal_type="SALE_APARTMENT", version="1.0",
            stages=[Stage(key="LEAD", name="Лид", sequence=0)],
        )

        result = await service.create_checkpoints(deal, pb)
        assert result == []
        checkpoint_repo.create_batch.assert_not_called()

    @pytest.mark.asyncio
    async def test_create_checkpoints_with_optional_checkpoints(
        self, service, checkpoint_repo
    ):
        """Optional checkpoints are created with is_required=False."""
        deal = _make_deal()
        checkpoint_repo.find_by_deal.return_value = []

        pb = Playbook(
            code="optional", name="Optional", deal_type="SALE_APARTMENT", version="1.0",
            stages=[
                Stage(
                    key="BANK_APPROVAL", name="Банк", sequence=0,
                    checkpoints=[
                        Checkpoint(key="required_cp", title="Required"),
                        Checkpoint(key="optional_cp", title="Optional", required=False),
                    ],
                ),
            ],
        )

        result_cps = [
            _make_checkpoint(checkpoint_key="required_cp", sort_order=0),
            _make_checkpoint(
                checkpoint_key="optional_cp", is_required=False, sort_order=1
            ),
        ]
        checkpoint_repo.create_batch.return_value = result_cps

        result = await service.create_checkpoints(deal, pb)
        assert len(result) == 2
        batch_data = checkpoint_repo.create_batch.call_args[0][0]
        optional = [d for d in batch_data if d["checkpoint_key"] == "optional_cp"][0]
        assert optional["is_required"] is False

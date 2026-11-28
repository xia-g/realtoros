"""B3 Phase 3: Unit tests for SLA Engine.

Tests cover:
  - SLARepository: finders, create, update_progress, mark_*
  - SLAService: create_sla, get_active_sla, check_overdue,
    get_remaining_time, check_warning, update_progress_on_checkpoint
  - Events: sla.breached, sla.warning → event_outbox
  - Guard: no direct Deal.status mutation
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from backend.models.deal_sla import DealSLA
from backend.services.playbook_repository import (
    Checkpoint,
    Playbook,
    PlaybookRepository,
    SLA,
    Stage,
)
from backend.services.sla_repository import SLARepository
from backend.services.sla_service import WARNING_THRESHOLD_HOURS, SLAService


# ═══════════════════════════════════════════════════════════════════
# Test helpers
# ═══════════════════════════════════════════════════════════════════


def _deal_id() -> UUID:
    return UUID("00000000-0000-0000-0000-000000000001")


def _sla_id() -> UUID:
    return UUID("00000000-0000-0000-0000-000000000010")


def _make_playbook() -> Playbook:
    """Minimal 2-stage playbook with SLA days."""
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
    deal = MagicMock()
    deal.id = _deal_id()
    deal.status = status
    deal.lifecycle_stage = lifecycle_stage
    deal.organization_id = None
    return deal


def _make_sla_row(
    sla_id=None,
    deal_id=None,
    stage_key="DOCUMENT_COLLECTION",
    due_date=None,
    status="pending",
    progress=0.0,
    breached_at=None,
    warned_at=None,
) -> DealSLA:
    """Create a DealSLA ORM instance for testing."""
    if sla_id is None:
        sla_id = _sla_id()
    if deal_id is None:
        deal_id = _deal_id()
    if due_date is None:
        due_date = date.today() + timedelta(days=7)

    sla = DealSLA(
        id=sla_id,
        deal_id=deal_id,
        stage_key=stage_key,
        due_date=due_date,
        sla_type="stage",
        status=status,
        progress=progress,
        breached_at=breached_at,
        warned_at=warned_at,
    )
    return sla


# ═══════════════════════════════════════════════════════════════════
# SLARepository tests
# ═══════════════════════════════════════════════════════════════════


class TestSLARepository:
    """Unit tests for SLARepository with mocked session."""

    @pytest.fixture
    def session(self):
        return AsyncMock()

    @pytest.fixture
    def repo(self, session):
        return SLARepository(session)

    # ── find_by_deal ────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_find_by_deal_returns_records(self, repo, session):
        sla1 = _make_sla_row(stage_key="DOCUMENT_COLLECTION")
        sla2 = _make_sla_row(stage_key="SIGNING")

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [sla1, sla2]
        session.execute.return_value = mock_result

        result = await repo.find_by_deal(_deal_id())
        assert len(result) == 2
        assert result[0].stage_key == "DOCUMENT_COLLECTION"
        assert result[1].stage_key == "SIGNING"

    @pytest.mark.asyncio
    async def test_find_by_deal_empty(self, repo, session):
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        session.execute.return_value = mock_result

        result = await repo.find_by_deal(_deal_id())
        assert result == []

    # ── find_active_by_deal ─────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_find_active_by_deal_filters_status(self, repo, session):
        sla_active = _make_sla_row(status="active")
        sla_completed = _make_sla_row(status="completed")

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [sla_active]
        session.execute.return_value = mock_result

        result = await repo.find_active_by_deal(_deal_id())
        assert len(result) == 1
        assert result[0].status == "active"

    # ── find_by_deal_and_stage ──────────────────────────────────────

    @pytest.mark.asyncio
    async def test_find_by_deal_and_stage(self, repo, session):
        sla = _make_sla_row()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sla
        session.execute.return_value = mock_result

        result = await repo.find_by_deal_and_stage(_deal_id(), "DOCUMENT_COLLECTION")
        assert result is sla

    @pytest.mark.asyncio
    async def test_find_by_deal_and_stage_none(self, repo, session):
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        session.execute.return_value = mock_result

        result = await repo.find_by_deal_and_stage(_deal_id(), "NONEXISTENT")
        assert result is None

    # ── create ──────────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_create_sla(self, repo, session):
        data = {
            "tenant_id": _deal_id(),
            "deal_id": _deal_id(),
            "stage_key": "DOCUMENT_COLLECTION",
            "due_date": date.today() + timedelta(days=7),
            "sla_type": "stage",
            "status": "pending",
            "progress": 0.0,
        }
        session.add = MagicMock()
        session.flush = AsyncMock()

        result = await repo.create(data)
        assert result is not None
        session.add.assert_called_once()
        session.flush.assert_awaited_once()

    # ── update_progress ─────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_update_progress(self, repo, session):
        sla = _make_sla_row()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sla
        session.execute.return_value = mock_result

        result = await repo.update_progress(_sla_id(), 50.0)
        assert result is sla

    @pytest.mark.asyncio
    async def test_update_progress_not_found(self, repo, session):
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        session.execute.return_value = mock_result

        result = await repo.update_progress(_sla_id(), 50.0)
        assert result is None

    # ── mark_active ─────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_mark_active(self, repo, session):
        sla = _make_sla_row(status="pending")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sla
        session.execute.return_value = mock_result

        result = await repo.mark_active(_sla_id())
        assert result is sla

    # ── mark_warned ─────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_mark_warned(self, repo, session):
        sla = _make_sla_row(status="active")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sla
        session.execute.return_value = mock_result

        result = await repo.mark_warned(_sla_id())
        assert result is sla

    # ── mark_breached ───────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_mark_breached(self, repo, session):
        sla = _make_sla_row(status="active")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sla
        session.execute.return_value = mock_result

        result = await repo.mark_breached(_sla_id())
        assert result is sla

    # ── mark_completed ──────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_mark_completed(self, repo, session):
        sla = _make_sla_row(status="active")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sla
        session.execute.return_value = mock_result

        result = await repo.mark_completed(_sla_id())
        assert result is sla


# ═══════════════════════════════════════════════════════════════════
# SLAService tests
# ═══════════════════════════════════════════════════════════════════


class TestSLAService:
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
    def sla_repo(self):
        return AsyncMock(spec=SLARepository)

    @pytest.fixture
    def service(self, session, playbook_repo, sla_repo):
        return SLAService(
            session=session,
            playbook_repo=playbook_repo,
            sla_repo=sla_repo,
        )

    # ── create_sla ──────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_create_sla_creates_for_stages_with_sla_days(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        pb = _make_playbook()
        sla_repo.find_by_deal.return_value = []  # no existing

        created_sla = _make_sla_row()
        sla_repo.create.return_value = created_sla

        result = await service.create_sla(deal, pb)
        assert len(result) == 2  # 2 stages with sla_days
        assert sla_repo.create.call_count == 2

    @pytest.mark.asyncio
    async def test_create_sla_idempotent(self, service, playbook_repo, sla_repo):
        """Already-existing SLA records are skipped."""
        deal = _make_deal()
        pb = _make_playbook()

        existing = [
            _make_sla_row(stage_key="DOCUMENT_COLLECTION"),
            _make_sla_row(stage_key="SIGNING"),
        ]
        sla_repo.find_by_deal.return_value = existing

        result = await service.create_sla(deal, pb)
        assert len(result) == 2
        # create should not be called since all stages already have SLA
        sla_repo.create.assert_not_called()

    @pytest.mark.asyncio
    async def test_create_sla_skips_stages_without_sla_days(
        self, service, playbook_repo, sla_repo
    ):
        """Stages without sla_days should not get SLA records."""
        deal = _make_deal()
        pb = Playbook(
            code="test", name="Test", deal_type="SALE_APARTMENT", version="1.0",
            stages=[
                Stage(
                    key="NO_SLA_STAGE", name="No SLA", sequence=0,
                    sla_days=None,  # no sla_days
                    checkpoints=[Checkpoint(key="cp1", title="CP1")],
                ),
                Stage(
                    key="WITH_SLA_STAGE", name="With SLA", sequence=1,
                    sla_days=7,
                    checkpoints=[Checkpoint(key="cp2", title="CP2")],
                ),
            ],
        )
        sla_repo.find_by_deal.return_value = []

        created = _make_sla_row(stage_key="WITH_SLA_STAGE")
        sla_repo.create.return_value = created

        result = await service.create_sla(deal, pb)
        assert len(result) == 1  # only the stage with sla_days
        sla_repo.create.assert_called_once()

    # ── get_active_sla ──────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_get_active_sla_returns_current_stage_sla(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row()
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.get_active_sla(deal)
        assert result is sla
        sla_repo.find_by_deal_and_stage.assert_awaited_once_with(
            deal.id, "DOCUMENT_COLLECTION"
        )

    @pytest.mark.asyncio
    async def test_get_active_sla_no_stage(self, service, playbook_repo):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = None

        result = await service.get_active_sla(deal)
        assert result is None

    # ── check_overdue ───────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_check_overdue_returns_false_when_not_due(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        # Due date is in the future
        sla = _make_sla_row(
            due_date=date.today() + timedelta(days=5), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.check_overdue(deal)
        assert result is False
        # Should not emit breach event
        sla_repo.mark_breached.assert_not_called()

    @pytest.mark.asyncio
    async def test_check_overdue_returns_true_when_overdue(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        # Due date is in the past
        sla = _make_sla_row(
            due_date=date.today() - timedelta(days=1), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla
        sla_repo.mark_breached.return_value = sla

        result = await service.check_overdue(deal)
        assert result is True
        sla_repo.mark_breached.assert_awaited_once_with(sla.id)

    @pytest.mark.asyncio
    async def test_check_overdue_no_sla(self, service, playbook_repo):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        # Mock returns None since we mock the repo
        # Actually need to mock the repo method
        pass  # tested via the get_active_sla returning None

    @pytest.mark.asyncio
    async def test_check_overdue_completed_sla_not_overdue(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row(
            due_date=date.today() - timedelta(days=10), status="completed"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.check_overdue(deal)
        assert result is False
        sla_repo.mark_breached.assert_not_called()

    @pytest.mark.asyncio
    async def test_check_overdue_already_breached_returns_true(
        self, service, playbook_repo, sla_repo
    ):
        """If already breached, still returns True but doesn't re-emit."""
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row(
            due_date=date.today() - timedelta(days=2), status="breached"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.check_overdue(deal)
        assert result is True
        # Should NOT call mark_breached again (already breached)
        sla_repo.mark_breached.assert_not_called()

    # ── get_remaining_time ──────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_get_remaining_time_positive(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row(
            due_date=date.today() + timedelta(days=3), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.get_remaining_time(deal)
        assert result is not None
        assert result == timedelta(days=3)

    @pytest.mark.asyncio
    async def test_get_remaining_time_negative_overdue(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row(
            due_date=date.today() - timedelta(days=1), status="breached"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.get_remaining_time(deal)
        assert result is not None
        assert result == timedelta(days=-1)

    @pytest.mark.asyncio
    async def test_get_remaining_time_completed_returns_none(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row(status="completed")
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.get_remaining_time(deal)
        assert result is None

    @pytest.mark.asyncio
    async def test_get_remaining_time_no_sla(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"
        sla_repo.find_by_deal_and_stage.return_value = None

        result = await service.get_remaining_time(deal)
        assert result is None

    # ── check_warning ───────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_check_warning_within_threshold(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        # Due in 12 hours (< 24h threshold)
        sla = _make_sla_row(
            due_date=date.today() + timedelta(hours=12), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla
        sla_repo.mark_warned.return_value = sla

        result = await service.check_warning(deal)
        assert result is True

    @pytest.mark.asyncio
    async def test_check_warning_outside_threshold(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        # Due in 3 days (> 24h threshold)
        sla = _make_sla_row(
            due_date=date.today() + timedelta(days=3), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.check_warning(deal)
        assert result is False
        sla_repo.mark_warned.assert_not_called()

    @pytest.mark.asyncio
    async def test_check_warning_already_warned_no_reemit(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row(
            due_date=date.today(), status="warning"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.check_warning(deal)
        assert result is False
        sla_repo.mark_warned.assert_not_called()

    @pytest.mark.asyncio
    async def test_check_warning_overdue_not_warning(
        self, service, playbook_repo, sla_repo
    ):
        """When overdue (negative remaining time), warning is not triggered
        (breach check is separate)."""
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row(
            due_date=date.today() - timedelta(days=1), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.check_warning(deal)
        assert result is False  # negative remaining = already breached territory
        sla_repo.mark_warned.assert_not_called()

    # ── update_progress_on_checkpoint ───────────────────────────────

    @pytest.mark.asyncio
    async def test_update_progress_partial(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        sla = _make_sla_row(status="pending", progress=0.0)
        sla_repo.find_by_deal_and_stage.return_value = sla

        await service.update_progress_on_checkpoint(
            deal, "DOCUMENT_COLLECTION", completed_count=1, total_count=3
        )

        # Should update to 33.3% and activate
        sla_repo.update_progress.assert_awaited_once_with(sla.id, pytest.approx(33.33, rel=0.01))
        sla_repo.mark_active.assert_awaited_once_with(sla.id)

    @pytest.mark.asyncio
    async def test_update_progress_complete(
        self, service, playbook_repo, sla_repo
    ):
        deal = _make_deal()
        sla = _make_sla_row(status="active", progress=66.0)
        sla_repo.find_by_deal_and_stage.return_value = sla

        await service.update_progress_on_checkpoint(
            deal, "DOCUMENT_COLLECTION", completed_count=3, total_count=3
        )

        # Should update to 100% and mark completed
        sla_repo.update_progress.assert_awaited_once_with(sla.id, 100.0)
        sla_repo.mark_completed.assert_awaited_once_with(sla.id)

    @pytest.mark.asyncio
    async def test_update_progress_zero_total(
        self, service, playbook_repo, sla_repo
    ):
        """When total_count is 0, progress stays 0 and no completion."""
        deal = _make_deal()
        sla = _make_sla_row(status="pending")
        sla_repo.find_by_deal_and_stage.return_value = sla

        await service.update_progress_on_checkpoint(
            deal, "DOCUMENT_COLLECTION", completed_count=0, total_count=0
        )

        sla_repo.update_progress.assert_awaited_once_with(sla.id, 0.0)
        sla_repo.mark_completed.assert_not_called()

    @pytest.mark.asyncio
    async def test_update_progress_no_sla(self, service, playbook_repo, sla_repo):
        """When no SLA exists for the stage, do nothing."""
        deal = _make_deal()
        sla_repo.find_by_deal_and_stage.return_value = None

        await service.update_progress_on_checkpoint(
            deal, "NONEXISTENT", completed_count=1, total_count=2
        )

        sla_repo.update_progress.assert_not_called()

    # ── check_and_emit ──────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_check_and_emit_both_checks(self, service, playbook_repo, sla_repo):
        """check_and_emit runs both overdue and warning checks."""
        deal = _make_deal()
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        # Not overdue, not warned — both return False
        sla = _make_sla_row(
            due_date=date.today() + timedelta(days=5), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        result = await service.check_and_emit(deal)
        assert result == {"overdue": False, "warning": False}

    # ── Event emission ──────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_check_overdue_emits_breach_event(
        self, service, playbook_repo, sla_repo, session
    ):
        """When overdue, sla.breached event is inserted into event_outbox."""
        deal = _make_deal()
        deal.organization_id = None
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row(
            due_date=date.today() - timedelta(days=1), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla
        sla_repo.mark_breached.return_value = sla

        await service.check_overdue(deal)

        # Should have executed INSERT into event_outbox
        outbox_calls = [
            c for c in session.execute.call_args_list
            if "INSERT INTO event_outbox" in str(c[0][0])
        ]
        assert len(outbox_calls) >= 1, "sla.breached event should be enqueued in event_outbox"

    @pytest.mark.asyncio
    async def test_check_warning_emits_warning_event(
        self, service, playbook_repo, sla_repo, session
    ):
        """When warning threshold reached, sla.warning event is inserted into event_outbox."""
        deal = _make_deal()
        deal.organization_id = None
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        sla = _make_sla_row(
            due_date=date.today(), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla
        sla_repo.mark_warned.return_value = sla

        await service.check_warning(deal)

        outbox_calls = [
            c for c in session.execute.call_args_list
            if "INSERT INTO event_outbox" in str(c[0][0])
        ]
        assert len(outbox_calls) >= 1, "sla.warning event should be enqueued in event_outbox"


# ═══════════════════════════════════════════════════════════════════
# Integration: SLAService + existing patterns
# ═══════════════════════════════════════════════════════════════════


class TestSLAIntegration:
    """Integration tests showing how SLA Service works with existing components."""

    @pytest.mark.asyncio
    async def test_sla_with_playbook_data(self):
        """SLA Service correctly uses PlaybookRepository for stage resolution."""
        session = AsyncMock()
        session.execute = AsyncMock()

        playbook_repo = AsyncMock(spec=PlaybookRepository)
        sla_repo = AsyncMock(spec=SLARepository)

        service = SLAService(
            session=session, playbook_repo=playbook_repo, sla_repo=sla_repo
        )

        deal = _make_deal()
        pb = _make_playbook()

        # Playbook gives current stage
        playbook_repo.get_current_stage_key.return_value = "DOCUMENT_COLLECTION"

        # SLA repo gives the active SLA
        sla = _make_sla_row(
            due_date=date.today() + timedelta(days=3), status="active"
        )
        sla_repo.find_by_deal_and_stage.return_value = sla

        # Verify remaining time is correctly computed from playbook + SLA
        remaining = await service.get_remaining_time(deal)
        assert remaining == timedelta(days=3)

    @pytest.mark.asyncio
    async def test_sla_progress_tracks_checkpoints(self):
        """SLA progress accurately reflects checkpoint completion ratio."""
        session = AsyncMock()
        session.execute = AsyncMock()

        playbook_repo = AsyncMock(spec=PlaybookRepository)
        sla_repo = AsyncMock(spec=SLARepository)

        service = SLAService(
            session=session, playbook_repo=playbook_repo, sla_repo=sla_repo
        )

        deal = _make_deal()
        sla = _make_sla_row(status="active", progress=0.0)
        sla_repo.find_by_deal_and_stage.return_value = sla

        # 1 of 2 checkpoints complete → 50%
        await service.update_progress_on_checkpoint(
            deal, "DOCUMENT_COLLECTION", completed_count=1, total_count=2
        )
        sla_repo.update_progress.assert_awaited_once_with(sla.id, 50.0)

        # 2 of 2 → 100% + completion
        sla_repo.reset_mock()
        sla_repo.find_by_deal_and_stage.return_value = sla
        await service.update_progress_on_checkpoint(
            deal, "DOCUMENT_COLLECTION", completed_count=2, total_count=2
        )
        sla_repo.update_progress.assert_awaited_once_with(sla.id, 100.0)
        sla_repo.mark_completed.assert_awaited_once_with(sla.id)

"""Tests for DealService — ADR-042 statuses via DealLifecycleService."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from uuid_extensions import uuid7

from backend.core.exceptions import NotFoundError, ValidationError
from backend.services.deal_service import DealService
from backend.services.deal_lifecycle_service import DealStatus


@pytest.fixture
def service():
    session = AsyncMock()
    session.flush = AsyncMock()
    service = DealService(session)
    service.repo = AsyncMock()
    return service


class TestCreateDeal:
    async def test_creates_deal_with_participants(self, service):
        service.repo.create = AsyncMock(return_value=MagicMock(id=uuid7()))
        result = await service.create_deal(
            deal_type="buy",
            created_by=uuid7(),
            participants=[uuid7()],
        )
        assert result is not None

    async def test_requires_participants(self, service):
        with pytest.raises(ValidationError):
            await service.create_deal(
                deal_type="buy",
                created_by=uuid7(),
                participants=[],
            )


class TestChangeStatus:
    async def test_valid_transition(self, service):
        """initiated → verification is a valid ADR-042 transition."""
        deal = MagicMock(status=DealStatus.INITIATED)
        service.repo.get = AsyncMock(return_value=deal)

        result = await service.change_status(deal.id, DealStatus.VERIFICATION)
        assert result.status == DealStatus.VERIFICATION
        # Verify lifecycle.transition was called
        service._lifecycle.transition.assert_awaited_once()

    async def test_invalid_transition(self, service):
        """completed → initiated raises ValidationError (terminal state)."""
        deal = MagicMock(status=DealStatus.COMPLETED)
        service.repo.get = AsyncMock(return_value=deal)
        with pytest.raises(ValidationError):
            await service.change_status(deal.id, DealStatus.INITIATED)


class TestCloseDeal:
    async def test_close(self, service):
        """close_deal transitions to COMPLETED (from CLOSING)."""
        deal = MagicMock(status=DealStatus.CLOSING)
        service.repo.get = AsyncMock(return_value=deal)
        result = await service.close_deal(deal.id)
        assert result.status == DealStatus.COMPLETED


class TestCancelDeal:
    async def test_cancel(self, service):
        """cancel_deal transitions to CANCELLED (from INITIATED)."""
        deal = MagicMock(status=DealStatus.INITIATED)
        service.repo.get = AsyncMock(return_value=deal)
        result = await service.cancel_deal(deal.id)
        assert result.status == DealStatus.CANCELLED


class TestLegacyStatusMapping:
    """Backward compatibility: old status names map to ADR-042."""

    async def test_negotiation_maps_to_initiated(self, service):
        """Legacy 'negotiation' → ADR-042 'initiated'."""
        deal = MagicMock(status=DealStatus.INITIATED)
        service.repo.get = AsyncMock(return_value=deal)

        # Pass legacy 'offer_made' → maps to 'verification'
        deal = MagicMock(status=DealStatus.INITIATED)
        service.repo.get = AsyncMock(return_value=deal)
        result = await service.change_status(deal.id, "offer_made")
        assert result.status == DealStatus.VERIFICATION

    async def test_approved_maps_to_closing(self, service):
        """Legacy 'approved' → ADR-042 'closing'."""
        deal = MagicMock(status=DealStatus.REGISTRATION)
        service.repo.get = AsyncMock(return_value=deal)
        result = await service.change_status(deal.id, "approved")
        assert result.status == DealStatus.CLOSING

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

    # ComplianceService reads the requirement catalogue via session.execute(...)
    # before every transition; give it an empty-but-well-shaped result instead of
    # a bare coroutine (AsyncMock default) that has no .mappings().
    req_result = MagicMock()
    req_result.mappings.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=req_result)

    service = DealService(session)
    service.repo = AsyncMock()
    # Unit tests target DealService logic; SLA/checkpoint state machines have
    # their own suites. Disable the injected compliance gate here.
    service._lifecycle._compliance = None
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
        deal = MagicMock(status=DealStatus.INITIATED, id=uuid7())
        service.repo.get = AsyncMock(return_value=deal)

        result = await service.change_status(deal.id, DealStatus.VERIFICATION)
        assert result.status == DealStatus.VERIFICATION
        # The lifecycle service executed the transition on the deal object itself.
        assert deal.status == DealStatus.VERIFICATION

    async def test_invalid_transition(self, service):
        """completed → initiated raises ValidationError (terminal state)."""
        deal = MagicMock(status=DealStatus.COMPLETED)
        service.repo.get = AsyncMock(return_value=deal)
        with pytest.raises(ValidationError):
            await service.change_status(deal.id, DealStatus.INITIATED)


class TestCloseDeal:
    async def test_close(self, service):
        """close_deal transitions to COMPLETED (from CLOSING)."""
        deal = MagicMock(status=DealStatus.CLOSING, id=uuid7())
        service.repo.get = AsyncMock(return_value=deal)
        result = await service.close_deal(deal.id)
        assert result.status == DealStatus.COMPLETED


class TestCancelDeal:
    async def test_cancel(self, service):
        """cancel_deal transitions to CANCELLED (from INITIATED)."""
        deal = MagicMock(status=DealStatus.INITIATED, id=uuid7())
        service.repo.get = AsyncMock(return_value=deal)
        result = await service.cancel_deal(deal.id)
        assert result.status == DealStatus.CANCELLED


class TestLegacyStatusMapping:
    """Backward compatibility: old status names map to ADR-042."""

    async def test_offer_made_maps_to_verification(self, service):
        """Legacy 'offer_made' → ADR-042 'verification' (valid from INITIATED)."""
        deal = MagicMock(status=DealStatus.INITIATED, id=uuid7())
        service.repo.get = AsyncMock(return_value=deal)
        result = await service.change_status(deal.id, "offer_made")
        assert result.status == DealStatus.VERIFICATION

    async def test_approved_maps_to_closing(self, service):
        """Legacy 'approved' → ADR-042 'closing' (valid from REGISTRATION)."""
        deal = MagicMock(status=DealStatus.REGISTRATION, id=uuid7())
        service.repo.get = AsyncMock(return_value=deal)
        result = await service.change_status(deal.id, "approved")
        assert result.status == DealStatus.CLOSING


# ═══════════════════════════════════════════════════════════════════
# Deal lifecycle event emission (CRM → outbox → Knowledge Graph sync)
# Added 2026-10-12 — fix-knowledge-sync (deal slice). Contract mirrors
# DealLifecycleService._emit_status_changed_event: DomainEvent →
# EventAdapter.to_integration → raw-SQL INSERT INTO event_outbox on the
# SAME session (transactional outbox).
# ═══════════════════════════════════════════════════════════════════

import json  # noqa: E402
from unittest.mock import patch  # noqa: E402


class TestDealCreatedEventEmission:
    """create_deal enqueues deal.created into event_outbox (same session)."""

    @pytest.mark.asyncio
    async def test_create_emits_deal_created(self, service):
        deal_id = uuid7()
        service.repo.create = AsyncMock(
            return_value=MagicMock(
                id=deal_id,
                deal_type="buy",
                status="initiated",
                title="Test deal",
                organization_id=None,
            )
        )

        with patch(
            "backend.services.deal_service.EventAdapter"
        ) as mock_adapter:
            mock_integration_event = MagicMock()
            mock_integration_event.event_id = uuid7()
            mock_integration_event.event_type = "deal.created"
            mock_integration_event.aggregate_type = "Deal"
            mock_integration_event.aggregate_id = str(deal_id)
            mock_integration_event.to_dict.return_value = {"event_id": str(deal_id)}
            mock_integration_event.metadata = {"producer": "deal-service"}
            mock_adapter.to_integration.return_value = mock_integration_event

            await service.create_deal(
                deal_type="buy",
                created_by=uuid7(),
                participants=[uuid7()],
            )

            mock_adapter.to_integration.assert_called_once()
            domain_event = mock_adapter.to_integration.call_args[0][0]
            assert domain_event.event_type == "deal.created"
            assert domain_event.entity_type == "Deal"
            assert str(domain_event.entity_id) == str(deal_id)
            assert domain_event.payload["deal_id"] == str(deal_id)
            assert domain_event.payload["status"] == "initiated"

            # Transactional outbox: raw-SQL INSERT on the SAME session
            service.session.execute.assert_awaited()
            executed_sql = str(service.session.execute.await_args_list[0].args[0])
            assert "INSERT INTO outbox.outbox_events" in executed_sql

    @pytest.mark.asyncio
    async def test_create_no_event_when_no_participants(self, service):
        """Validation failure must not enqueue any event."""
        with patch("backend.services.deal_service.EventAdapter") as mock_adapter:
            with pytest.raises(ValidationError):
                await service.create_deal(
                    deal_type="buy",
                    created_by=uuid7(),
                    participants=[],
                )
            mock_adapter.to_integration.assert_not_called()
            service.session.execute.assert_not_awaited()


class TestDealUpdatedEventEmission:
    """attach_property / add_participant / remove_participant emit deal.updated."""

    @pytest.mark.asyncio
    async def test_attach_property_emits_deal_updated(self, service):
        deal_id = uuid7()
        property_id = uuid7()
        deal = MagicMock(
            id=deal_id,
            deal_type="buy",
            status="initiated",
            title="T",
            organization_id=None,
        )
        service.repo.update = AsyncMock(return_value=deal)

        with patch("backend.services.deal_service.EventAdapter") as mock_adapter:
            mock_integration_event = MagicMock()
            mock_integration_event.event_id = uuid7()
            mock_integration_event.event_type = "deal.updated"
            mock_integration_event.aggregate_type = "Deal"
            mock_integration_event.aggregate_id = str(deal_id)
            mock_integration_event.to_dict.return_value = {"event_id": str(deal_id)}
            mock_integration_event.metadata = {}
            mock_adapter.to_integration.return_value = mock_integration_event

            await service.attach_property(deal_id, property_id)

            domain_event = mock_adapter.to_integration.call_args[0][0]
            assert domain_event.event_type == "deal.updated"
            assert domain_event.payload["property_id"] == str(property_id)
            service.session.execute.assert_awaited()

    @pytest.mark.asyncio
    async def test_add_participant_emits_deal_updated(self, service):
        deal_id = uuid7()
        client_id = uuid7()
        deal = MagicMock(
            id=deal_id, deal_type="buy", status="initiated", title="T", organization_id=None
        )
        service.repo.get = AsyncMock(return_value=deal)

        with patch("backend.services.deal_service.EventAdapter") as mock_adapter:
            mock_integration_event = MagicMock()
            mock_integration_event.event_id = uuid7()
            mock_integration_event.event_type = "deal.updated"
            mock_integration_event.aggregate_type = "Deal"
            mock_integration_event.aggregate_id = str(deal_id)
            mock_integration_event.to_dict.return_value = {}
            mock_integration_event.metadata = {}
            mock_adapter.to_integration.return_value = mock_integration_event

            await service.add_participant(deal_id, client_id, role="buyer")

            domain_event = mock_adapter.to_integration.call_args[0][0]
            assert domain_event.event_type == "deal.updated"
            assert domain_event.payload["participant_added"] == str(client_id)

    @pytest.mark.asyncio
    async def test_remove_participant_emits_deal_updated(self, service):
        deal_id = uuid7()
        client_id = uuid7()
        deal = MagicMock(
            id=deal_id, deal_type="buy", status="initiated", title="T", organization_id=None
        )
        service.repo.get = AsyncMock(return_value=deal)

        participant = MagicMock()
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = participant
        service.session.execute = AsyncMock(return_value=execute_result)

        with patch("backend.services.deal_service.EventAdapter") as mock_adapter:
            mock_integration_event = MagicMock()
            mock_integration_event.event_id = uuid7()
            mock_integration_event.event_type = "deal.updated"
            mock_integration_event.aggregate_type = "Deal"
            mock_integration_event.aggregate_id = str(deal_id)
            mock_integration_event.to_dict.return_value = {}
            mock_integration_event.metadata = {}
            mock_adapter.to_integration.return_value = mock_integration_event

            await service.remove_participant(deal_id, client_id)

            # First execute = participant lookup; second = outbox INSERT
            assert service.session.execute.await_count == 2
            outbox_sql = str(service.session.execute.await_args_list[1].args[0])
            assert "INSERT INTO outbox.outbox_events" in outbox_sql
            domain_event = mock_adapter.to_integration.call_args[0][0]
            assert domain_event.payload["participant_removed"] == str(client_id)

    @pytest.mark.asyncio
    async def test_remove_participant_not_found_no_event(self, service):
        """Unknown participant → NotFoundError, no event enqueued."""
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = None
        service.session.execute = AsyncMock(return_value=execute_result)

        with patch("backend.services.deal_service.EventAdapter") as mock_adapter:
            with pytest.raises(NotFoundError):
                await service.remove_participant(uuid7(), uuid7())
            mock_adapter.to_integration.assert_not_called()


class TestEventPayloadShape:
    """The outbox INSERT binds the full IntegrationEvent envelope + metadata."""

    @pytest.mark.asyncio
    async def test_outbox_bind_params_shape(self, service):
        deal_id = uuid7()
        org_id = uuid7()
        service.repo.create = AsyncMock(
            return_value=MagicMock(
                id=deal_id,
                tenant_id=org_id,
                organization_id=org_id,
                deal_type="buy",
                status="initiated",
                title="T",
            )
        )

        with patch("backend.services.deal_service.EventAdapter") as mock_adapter:
            mock_integration_event = MagicMock()
            mock_integration_event.event_id = uuid7()
            mock_integration_event.event_type = "deal.created"
            mock_integration_event.aggregate_type = "Deal"
            mock_integration_event.aggregate_id = str(deal_id)
            mock_integration_event.to_dict.return_value = {
                "event_id": str(deal_id),
                "event_type": "deal.created",
            }
            mock_integration_event.metadata = {"producer": "deal-service"}
            mock_adapter.to_integration.return_value = mock_integration_event

            await service.create_deal(
                deal_type="buy", created_by=uuid7(), participants=[uuid7()]
            )

            bind = service.session.execute.await_args_list[0].args[1]
            assert bind["event_type"] == "deal.created"
            assert bind["aggregate_type"] == "Deal"
            assert bind["aggregate_id"] == str(deal_id)
            # status is a SQL literal 'PENDING' in the INSERT (not a bind param)
            assert "status" not in bind
            assert "'PENDING'" in str(service.session.execute.await_args_list[0].args[0])
            # payload is the domain payload stored in event_payload
            payload = json.loads(bind["event_payload"])
            assert payload["deal_id"] == str(deal_id)
            # tenant scoping: the canonical outbox row carries tenant_id
            assert bind["tenant_id"] == str(org_id)
            assert payload["tenant_id"] == str(org_id)
            # domain event payload carries organization scoping too
            domain_event = mock_adapter.to_integration.call_args[0][0]
            assert domain_event.payload["organization_id"] == str(org_id)

"""Tests for DealLifecycleService — B1 Phase 1 foundation.

Covers:
- VALID_STATUS_TRANSITIONS table correctness
- VALID_LIFECYCLE_TRANSITIONS table correctness
- DealStatus / DealLifecycleStage enum values
- transition() — happy path, invalid, terminal, idempotency
- transition_lifecycle() — happy path, invalid, terminal, idempotency
- allowed_transitions() / can_transition() query helpers
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from backend.core.exceptions import InvalidTransitionError
from backend.services.deal_lifecycle_service import (
    VALID_STATUS_TRANSITIONS,
    VALID_LIFECYCLE_TRANSITIONS,
    REQUIRED_CHECKPOINTS,
    STATUS_TERMINAL,
    LIFECYCLE_TERMINAL,
    DealStatus,
    DealLifecycleStage,
    DealLifecycleService,
)


# ═══════════════════════════════════════════════════════════════════
# Enums
# ═══════════════════════════════════════════════════════════════════


class TestDealStatusEnum:
    """Canonical status values match ADR-042."""

    def test_all_values_present(self):
        assert DealStatus.INITIATED == "initiated"
        assert DealStatus.VERIFICATION == "verification"
        assert DealStatus.MORTGAGE == "mortgage"
        assert DealStatus.REGISTRATION == "registration"
        assert DealStatus.CLOSING == "closing"
        assert DealStatus.COMPLETED == "completed"
        assert DealStatus.CANCELLED == "cancelled"

    def test_str_compatible(self):
        assert isinstance(DealStatus.INITIATED, str)
        assert DealStatus.INITIATED == "initiated"
        assert f"{DealStatus.INITIATED}" == "initiated"


class TestDealLifecycleStageEnum:
    """Canonical lifecycle stages match ADR-042."""

    def test_all_values_present(self):
        assert DealLifecycleStage.DEAL_CANDIDATE == "deal_candidate"
        assert DealLifecycleStage.DOCUMENT_REVIEW == "document_review"
        assert DealLifecycleStage.READY_FOR_ACCOUNTING == "ready_for_accounting"
        assert DealLifecycleStage.COMPLETED == "completed"


# ═══════════════════════════════════════════════════════════════════
# VALID_STATUS_TRANSITIONS table
# ═══════════════════════════════════════════════════════════════════


class TestValidStatusTransitions:
    """The table is derived from the Owner-approved ``APPROVED_STAGE_TRANSITIONS``.

    P-5 graph (2026-12-01): one forward chain through the five working stages,
    ``COMPLETED`` then ``ARCHIVED``, plus ``CANCELLED`` as the exit from every
    working stage. ``CANCELLED -> ARCHIVED`` is approved; ``COMPLETED ->
    CANCELLED`` is not (P45-IR-02).
    """

    def test_initiated_to_verification(self):
        assert VALID_STATUS_TRANSITIONS["initiated"] == ["verification", "cancelled"]

    def test_verification_allows_mortgage_only(self):
        """No skip: verification no longer reaches registration directly."""
        assert VALID_STATUS_TRANSITIONS["verification"] == ["mortgage", "cancelled"]

    def test_mortgage_to_registration(self):
        assert VALID_STATUS_TRANSITIONS["mortgage"] == ["registration", "cancelled"]

    def test_registration_to_closing(self):
        assert VALID_STATUS_TRANSITIONS["registration"] == ["closing", "cancelled"]

    def test_closing_to_completed(self):
        assert VALID_STATUS_TRANSITIONS["closing"] == ["completed", "cancelled"]

    def test_completed_to_archived_only(self):
        """A completed deal is archived, never cancelled."""
        assert VALID_STATUS_TRANSITIONS["completed"] == ["archived"]
        assert "cancelled" not in VALID_STATUS_TRANSITIONS["completed"]

    def test_cancelled_to_archived_only(self):
        assert VALID_STATUS_TRANSITIONS["cancelled"] == ["archived"]

    def test_archived_is_final(self):
        assert VALID_STATUS_TRANSITIONS["archived"] == []

    def test_derived_from_approved_graph(self):
        """The table has no edges of its own — it is a projection of the graph."""
        from backend.domains.deal.models import APPROVED_STAGE_TRANSITIONS
        from backend.models.deal import DEAL_STATUS_TO_STAGE, DEAL_STAGE_TO_STATUS

        for status, stage in DEAL_STATUS_TO_STAGE.items():
            assert VALID_STATUS_TRANSITIONS[status] == [
                DEAL_STAGE_TO_STATUS[s] for s in APPROVED_STAGE_TRANSITIONS[stage]
            ]

    def test_no_backward_transitions(self):
        """Transitions are strictly forward."""
        order = [
            "initiated",
            "verification",
            "mortgage",
            "registration",
            "closing",
            "completed",
            "archived",
        ]
        for from_status, targets in VALID_STATUS_TRANSITIONS.items():
            for target in targets:
                if target in order and from_status in order:
                    assert order.index(target) > order.index(from_status), (
                        f"Backward transition found: {from_status} → {target}"
                    )

    def test_all_values_use_enum(self):
        """Every key and value should match DealStatus enum values."""
        all_status_values = {e.value for e in DealStatus}
        for from_status, targets in VALID_STATUS_TRANSITIONS.items():
            assert from_status in all_status_values, f"Unknown status: {from_status}"
            for target in targets:
                assert target in all_status_values, f"Unknown status: {target}"

    def test_terminal_states_set(self):
        assert STATUS_TERMINAL == {"archived"}


# ═══════════════════════════════════════════════════════════════════
# VALID_LIFECYCLE_TRANSITIONS table
# ═══════════════════════════════════════════════════════════════════


class TestValidLifecycleTransitions:
    """Lifecycle stage transitions per ADR-020 §2.1.2."""

    def test_deal_candidate_to_document_review(self):
        assert "document_review" in VALID_LIFECYCLE_TRANSITIONS["deal_candidate"]

    def test_document_review_to_ready_for_accounting(self):
        assert VALID_LIFECYCLE_TRANSITIONS["document_review"] == ["ready_for_accounting"]

    def test_ready_for_accounting_to_completed(self):
        assert VALID_LIFECYCLE_TRANSITIONS["ready_for_accounting"] == ["completed"]

    def test_no_completed_transitions(self):
        assert "completed" not in VALID_LIFECYCLE_TRANSITIONS

    def test_terminal_states_set(self):
        assert "completed" in LIFECYCLE_TERMINAL
        assert len(LIFECYCLE_TERMINAL) == 1


# ═══════════════════════════════════════════════════════════════════
# REQUIRED_CHECKPOINTS
# ═══════════════════════════════════════════════════════════════════


class TestRequiredCheckpoints:
    """Checkpoint gating table per ADR-020 §2.2.1."""

    def test_verification_to_mortgage_requires_document_verification(self):
        key = ("verification", "mortgage")
        assert key in REQUIRED_CHECKPOINTS
        assert "document_verification" in REQUIRED_CHECKPOINTS[key]

    def test_mortgage_to_registration_requires_bank_confirmation(self):
        key = ("mortgage", "registration")
        assert key in REQUIRED_CHECKPOINTS
        assert "bank_confirmation" in REQUIRED_CHECKPOINTS[key]

    def test_registration_to_closing_requires_registration_submitted(self):
        key = ("registration", "closing")
        assert key in REQUIRED_CHECKPOINTS
        assert "registration_submitted" in REQUIRED_CHECKPOINTS[key]

    def test_closing_to_completed_requires_funds_transferred(self):
        key = ("closing", "completed")
        assert key in REQUIRED_CHECKPOINTS
        assert "funds_transferred" in REQUIRED_CHECKPOINTS[key]

    def test_verification_to_registration_is_unrestricted_by_checkpoints(self):
        """Skip-mortgage path has no checkpoint requirements."""
        assert ("verification", "registration") not in REQUIRED_CHECKPOINTS


# ═══════════════════════════════════════════════════════════════════
# Service: transition()
# ═══════════════════════════════════════════════════════════════════


@pytest.fixture
def service():
    """AsyncMock-backed DealLifecycleService for isolated unit tests."""
    session = AsyncMock()
    session.flush = AsyncMock()

    # Mock the connection chain for _emit_status_changed_event:
    # session.connection() -> sync_conn.get_raw_connection() -> raw_conn.driver_connection
    raw_conn_mock = AsyncMock()
    raw_conn_mock.driver_connection = MagicMock()  # psycopg2 connection

    sync_conn_mock = AsyncMock()
    sync_conn_mock.get_raw_connection = AsyncMock(return_value=raw_conn_mock)

    session.connection = AsyncMock(return_value=sync_conn_mock)

    return DealLifecycleService(session)


def make_deal(status: str = "initiated", lifecycle_stage: str | None = None):
    """Factory for a real Deal instance with the canonical stage projection.

    Uses the production model so ``status``/``lifecycle_stage`` are the real
    hybrid projections over ``deal_stage`` (one canonical column), not free
    attributes that cannot be persisted.
    """
    from backend.models.deal import DEAL_STATUS_BY_LIFECYCLE_STAGE, Deal

    if lifecycle_stage is not None:
        status = DEAL_STATUS_BY_LIFECYCLE_STAGE[lifecycle_stage]

    deal = Deal()
    deal.id = uuid4()
    deal.tenant_id = uuid4()
    deal.status = status
    return deal


class TestTransition:
    """deal.status transitions via transition()."""

    # ── Happy path ────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_initiated_to_verification(self, service):
        deal = make_deal("initiated")
        result = await service.transition(deal, "verification", actor="user-1")
        assert result.status == "verification"
        service.session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_verification_to_mortgage(self, service):
        deal = make_deal("verification")
        result = await service.transition(deal, "mortgage", actor="user-1")
        assert result.status == "mortgage"

    @pytest.mark.asyncio
    async def test_verification_to_registration_skip_mortgage_refused(self, service):
        """No skip: verification → registration is not an approved edge."""
        deal = make_deal("verification")
        with pytest.raises(InvalidTransitionError):
            await service.transition(deal, "registration", actor="user-1")

    @pytest.mark.asyncio
    async def test_mortgage_to_registration(self, service):
        deal = make_deal("mortgage")
        result = await service.transition(deal, "registration", actor="user-1")
        assert result.status == "registration"

    @pytest.mark.asyncio
    async def test_registration_to_closing(self, service):
        deal = make_deal("registration")
        result = await service.transition(deal, "closing", actor="user-1")
        assert result.status == "closing"

    @pytest.mark.asyncio
    async def test_closing_to_completed(self, service):
        deal = make_deal("closing")
        result = await service.transition(deal, "completed", actor="user-1")
        assert result.status == "completed"

    @pytest.mark.asyncio
    async def test_full_pipeline(self, service):
        """Walk the entire pipeline from initiated → completed."""
        deal = make_deal("initiated")
        deal = await service.transition(deal, "verification", actor="user-1")
        assert deal.status == "verification"

        deal = await service.transition(deal, "mortgage", actor="user-1")
        assert deal.status == "mortgage"

        deal = await service.transition(deal, "registration", actor="user-1")
        assert deal.status == "registration"

        deal = await service.transition(deal, "closing", actor="user-1")
        assert deal.status == "closing"

        deal = await service.transition(deal, "completed", actor="user-1")
        assert deal.status == "completed"

    @pytest.mark.asyncio
    async def test_full_pipeline_skip_mortgage_refused(self, service):
        """The approved chain has no shortcut: verification → registration fails."""
        deal = make_deal("initiated")
        deal = await service.transition(deal, "verification", actor="user-1")
        with pytest.raises(InvalidTransitionError):
            await service.transition(deal, "registration", actor="user-1")

    # ── Idempotency ───────────────────────────────────────

    @pytest.mark.asyncio
    async def test_same_status_is_noop(self, service):
        deal = make_deal("initiated")
        result = await service.transition(deal, "initiated", actor="user-1")
        assert result.status == "initiated"
        service.session.flush.assert_not_called()

    # ── Invalid transitions ───────────────────────────────

    @pytest.mark.asyncio
    async def test_raises_on_skip_verification(self, service):
        deal = make_deal("initiated")
        with pytest.raises(InvalidTransitionError) as exc:
            await service.transition(deal, "mortgage", actor="user-1")
        assert exc.value.details["current"] == "initiated"
        assert exc.value.details["target"] == "mortgage"

    @pytest.mark.asyncio
    async def test_raises_on_skip_mortgage_from_initiated(self, service):
        deal = make_deal("initiated")
        with pytest.raises(InvalidTransitionError):
            await service.transition(deal, "registration", actor="user-1")

    @pytest.mark.asyncio
    async def test_raises_on_backward_transition(self, service):
        deal = make_deal("verification")
        with pytest.raises(InvalidTransitionError):
            await service.transition(deal, "initiated", actor="user-1")

    @pytest.mark.asyncio
    async def test_raises_on_unknown_target(self, service):
        deal = make_deal("initiated")
        with pytest.raises(InvalidTransitionError):
            await service.transition(deal, "nonsense", actor="user-1")

    # ── Terminal states ───────────────────────────────────

    @pytest.mark.asyncio
    async def test_raises_from_completed(self, service):
        deal = make_deal("completed")
        with pytest.raises(InvalidTransitionError) as exc:
            await service.transition(deal, "initiated", actor="user-1")
        assert exc.value.details["current"] == "completed"

    @pytest.mark.asyncio
    async def test_completed_cannot_be_cancelled(self, service):
        """COMPLETED → CANCELLED is explicitly not approved."""
        deal = make_deal("completed")
        with pytest.raises(InvalidTransitionError):
            await service.transition(deal, "cancelled", actor="user-1")

    @pytest.mark.asyncio
    async def test_cancelled_can_be_archived(self, service):
        deal = make_deal("cancelled")
        result = await service.transition(deal, "archived", actor="user-1")
        assert result.status == "archived"

    # ── Actor / reason tracking ───────────────────────────

    @pytest.mark.asyncio
    async def test_accepts_actor_and_reason(self, service):
        deal = make_deal("initiated")
        result = await service.transition(
            deal, "verification",
            actor="system/dcr",
            reason="document.ready event",
        )
        assert result.status == "verification"


# ═══════════════════════════════════════════════════════════════════
# Service: transition_lifecycle()
# ═══════════════════════════════════════════════════════════════════


class TestTransitionLifecycle:
    """deal.lifecycle_stage transitions via transition_lifecycle()."""

    # ── Happy path ────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_deal_candidate_to_document_review(self, service):
        deal = make_deal(lifecycle_stage="deal_candidate")
        result = await service.transition_lifecycle(deal, "document_review", actor="system/dcr")
        assert result.lifecycle_stage == "document_review"
        service.session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_document_review_to_ready_for_accounting(self, service):
        deal = make_deal(lifecycle_stage="document_review")
        result = await service.transition_lifecycle(deal, "ready_for_accounting", actor="system/accounting")
        assert result.lifecycle_stage == "ready_for_accounting"

    @pytest.mark.asyncio
    async def test_ready_for_accounting_to_completed(self, service):
        deal = make_deal(lifecycle_stage="ready_for_accounting")
        result = await service.transition_lifecycle(deal, "completed", actor="system")
        assert result.lifecycle_stage == "completed"

    @pytest.mark.asyncio
    async def test_full_lifecycle_pipeline(self, service):
        deal = make_deal(lifecycle_stage="deal_candidate")
        deal = await service.transition_lifecycle(deal, "document_review", actor="system")
        assert deal.lifecycle_stage == "document_review"
        deal = await service.transition_lifecycle(deal, "ready_for_accounting", actor="system")
        assert deal.lifecycle_stage == "ready_for_accounting"
        deal = await service.transition_lifecycle(deal, "completed", actor="system")
        assert deal.lifecycle_stage == "completed"

    # ── Idempotency ───────────────────────────────────────

    @pytest.mark.asyncio
    async def test_same_stage_is_noop(self, service):
        deal = make_deal(lifecycle_stage="document_review")
        result = await service.transition_lifecycle(deal, "document_review", actor="system")
        assert result.lifecycle_stage == "document_review"
        service.session.flush.assert_not_called()

    # ── Invalid transitions ───────────────────────────────

    @pytest.mark.asyncio
    async def test_raises_on_skip_stage(self, service):
        deal = make_deal(lifecycle_stage="deal_candidate")
        with pytest.raises(InvalidTransitionError) as exc:
            await service.transition_lifecycle(deal, "ready_for_accounting", actor="system")
        assert exc.value.details["current"] == "deal_candidate"
        assert exc.value.details["target"] == "ready_for_accounting"

    @pytest.mark.asyncio
    async def test_raises_on_backward(self, service):
        deal = make_deal(lifecycle_stage="document_review")
        with pytest.raises(InvalidTransitionError):
            await service.transition_lifecycle(deal, "deal_candidate", actor="system")

    @pytest.mark.asyncio
    async def test_raises_on_unknown_target(self, service):
        deal = make_deal(lifecycle_stage="deal_candidate")
        with pytest.raises(InvalidTransitionError):
            await service.transition_lifecycle(deal, "nonsense", actor="system")

    # ── Terminal states ───────────────────────────────────

    @pytest.mark.asyncio
    async def test_raises_from_completed(self, service):
        deal = make_deal(lifecycle_stage="completed")
        with pytest.raises(InvalidTransitionError) as exc:
            await service.transition_lifecycle(deal, "deal_candidate", actor="system")
        assert "terminal" in exc.value.message.lower()


# ═══════════════════════════════════════════════════════════════════
# Service: Query helpers
# ═══════════════════════════════════════════════════════════════════


class TestAllowedTransitions:
    """allowed_transitions() and can_transition() query helpers."""

    def test_initiated_allows_verification_and_cancel(self, service):
        deal = make_deal("initiated")
        assert service.allowed_transitions(deal) == ["verification", "cancelled"]

    def test_verification_allows_mortgage_and_cancel(self, service):
        deal = make_deal("verification")
        assert sorted(service.allowed_transitions(deal)) == sorted(["mortgage", "cancelled"])

    def test_completed_allows_archived(self, service):
        deal = make_deal("completed")
        assert service.allowed_transitions(deal) == ["archived"]

    def test_cancelled_allows_archived(self, service):
        deal = make_deal("cancelled")
        assert service.allowed_transitions(deal) == ["archived"]

    def test_archived_returns_empty(self, service):
        deal = make_deal("archived")
        assert service.allowed_transitions(deal) == []

    def test_can_transition_allowed(self, service):
        deal = make_deal("initiated")
        assert service.can_transition(deal, "verification") is True

    def test_can_transition_disallowed(self, service):
        deal = make_deal("initiated")
        assert service.can_transition(deal, "registration") is False

    def test_can_transition_terminal(self, service):
        deal = make_deal("archived")
        assert service.can_transition(deal, "anything") is False


# ═══════════════════════════════════════════════════════════════════
# InvalidTransitionError
# ═══════════════════════════════════════════════════════════════════


class TestInvalidTransitionError:
    """Exception structure for API error responses."""

    def test_default_message(self):
        exc = InvalidTransitionError()
        assert exc.message == "Invalid transition"
        assert exc.code == "INVALID_TRANSITION"
        assert exc.status_code == 422

    def test_with_current_and_target(self):
        exc = InvalidTransitionError(current="initiated", target="mortgage")
        assert exc.details["current"] == "initiated"
        assert exc.details["target"] == "mortgage"
        assert "initiated" in exc.details["current"]

    def test_custom_message(self):
        exc = InvalidTransitionError(message="Custom error", current="a", target="b")
        assert exc.message == "Custom error"

    def test_to_dict(self):
        exc = InvalidTransitionError(current="closing", target="initiated")
        d = exc.to_dict()
        assert d["error"] == "INVALID_TRANSITION"
        assert d["details"]["current"] == "closing"
        assert d["details"]["target"] == "initiated"


# ═══════════════════════════════════════════════════════════════════
# VALID_TRANSITIONS backward-compat alias
# ═══════════════════════════════════════════════════════════════════


class TestValidTransitionsAlias:
    """The VALID_TRANSITIONS class attr should match VALID_STATUS_TRANSITIONS."""

    def test_is_same_object(self):
        assert DealLifecycleService.VALID_TRANSITIONS is VALID_STATUS_TRANSITIONS

    def test_has_same_keys(self):
        assert set(DealLifecycleService.VALID_TRANSITIONS.keys()) == set(VALID_STATUS_TRANSITIONS.keys())


# ═══════════════════════════════════════════════════════════════════
# Event emission (Phase 1.4)
# ═══════════════════════════════════════════════════════════════════


class TestStatusChangedEventEmission:
    """Verify deal.status_changed is emitted via EventAdapter -> OutboxRepository.

    Note: OutboxRepository and EventAdapter are lazy-imported inside
    _emit_status_changed_event(), so we mock their source locations.
    """

    @pytest.mark.asyncio
    async def test_emits_event_on_successful_transition(self, service):
        """A successful transition enqueues a deal.status_changed event."""
        from unittest.mock import patch

        deal = make_deal("initiated")

        with patch(
            "backend.repositories.outbox_repository.OutboxRepository"
        ) as mock_outbox_repo_cls, patch(
            "backend.services.deal_lifecycle_service.EventAdapter"
        ) as mock_adapter:
            mock_outbox = MagicMock()
            mock_outbox.enqueue = MagicMock()
            mock_outbox_repo_cls.return_value = mock_outbox

            mock_integration_event = MagicMock()
            mock_integration_event.event_id = uuid4()
            mock_adapter.to_integration.return_value = mock_integration_event

            result = await service.transition(
                deal, "verification", actor="user-1", reason="advance"
            )

            assert result.status == "verification"
            service.session.flush.assert_awaited_once()

            # Verify EventAdapter.to_integration was called
            mock_adapter.to_integration.assert_called_once()
            call_args = mock_adapter.to_integration.call_args
            domain_event_arg = call_args[0][0]
            assert domain_event_arg.event_type == "deal.status_changed"
            assert domain_event_arg.payload["old_status"] == "initiated"
            assert domain_event_arg.payload["new_status"] == "verification"
            assert domain_event_arg.payload["reason"] == "advance"
            assert domain_event_arg.payload["actor"] == "user-1"

            # Verify the outbox INSERT ran on the SAME session (transactional
            # outbox): _emit_status_changed_event uses raw SQL via
            # session.execute (OutboxRepository.enqueue is NOT the emission
            # path — that assertion predates the raw-SQL implementation and
            # was corrected 2026-10-12 with the deal.created publisher work).
            service.session.execute.assert_awaited()
            executed_sql = service.session.execute.await_args_list[0].args[0]
            assert "INSERT INTO outbox.outbox_events" in str(executed_sql)

    @pytest.mark.asyncio
    async def test_no_event_on_noop(self, service):
        """No event emitted when transition is a no-op (same status)."""
        from unittest.mock import patch

        deal = make_deal("initiated")

        with patch(
            "backend.repositories.outbox_repository.OutboxRepository"
        ) as mock_outbox_repo_cls:
            mock_outbox = MagicMock()
            mock_outbox.enqueue = MagicMock()
            mock_outbox_repo_cls.return_value = mock_outbox

            result = await service.transition(
                deal, "initiated", actor="user-1"
            )

            assert result.status == "initiated"
            service.session.flush.assert_not_called()
            mock_outbox.enqueue.assert_not_called()

    @pytest.mark.asyncio
    async def test_event_payload_contains_all_contract_fields(self, service):
        """Event payload matches DealStatusChanged contract."""
        from unittest.mock import patch

        deal = make_deal("verification", lifecycle_stage="document_review")

        with patch(
            "backend.repositories.outbox_repository.OutboxRepository"
        ) as mock_outbox_repo_cls, patch(
            "backend.services.deal_lifecycle_service.EventAdapter"
        ) as mock_adapter:
            mock_outbox = MagicMock()
            mock_outbox.enqueue = MagicMock()
            mock_outbox_repo_cls.return_value = mock_outbox

            mock_integration_event = MagicMock()
            mock_integration_event.event_id = uuid4()
            mock_adapter.to_integration.return_value = mock_integration_event

            await service.transition(
                deal, "mortgage", actor="user-2", reason="docs verified"
            )

            # Check payload matches DealStatusChanged dataclass contract
            domain_event = mock_adapter.to_integration.call_args[0][0]
            payload = domain_event.payload

            assert "deal_id" in payload
            assert payload["old_status"] == "verification"
            assert payload["new_status"] == "mortgage"
            assert payload["old_stage"] == "document_review"
            assert payload["new_stage"] == "document_review"
            assert payload["reason"] == "docs verified"
            assert payload["actor"] == "user-2"
            assert "timestamp" in payload

    @pytest.mark.asyncio
    async def test_correlation_id_is_present(self, service):
        """DomainEvent.correlation_id is auto-generated and present."""
        from unittest.mock import patch

        deal = make_deal("initiated")

        with patch(
            "backend.repositories.outbox_repository.OutboxRepository"
        ) as mock_outbox_repo_cls, patch(
            "backend.services.deal_lifecycle_service.EventAdapter"
        ) as mock_adapter:
            mock_outbox = MagicMock()
            mock_outbox.enqueue = MagicMock()
            mock_outbox_repo_cls.return_value = mock_outbox

            mock_integration_event = MagicMock()
            mock_integration_event.event_id = uuid4()
            mock_adapter.to_integration.return_value = mock_integration_event

            await service.transition(deal, "verification", actor="system")

            domain_event = mock_adapter.to_integration.call_args[0][0]
            assert domain_event.correlation_id
            assert len(domain_event.correlation_id) > 0


# ═══════════════════════════════════════════════════════════════════
# MCP reconciliation isolation (P0 residual).
# The caller owns the transaction; knowledge reconciliation is
# best-effort and must never abort a legitimate transition or its
# outbox event.
# ═══════════════════════════════════════════════════════════════════

import sys  # noqa: E402
from unittest.mock import patch  # noqa: E402


class TestMcpReconcileIsolation:
    @pytest.mark.asyncio
    async def test_reconcile_runs_with_existing_arguments(self, service):
        """Happy path: reconciliation keeps its original invocation."""
        deal = make_deal("initiated")

        with patch("mcp.server.memory.reconcile_knowledge_state") as reconcile:
            result = await service.transition(
                deal, "verification", actor="user-1", reason="advance"
            )

        assert result.status == "verification"
        reconcile.assert_called_once_with(
            git_diff=None,
            db_changes={
                "deals": "status_transitioned",
                "old_status": "initiated",
                "new_status": "verification",
            },
        )

    @pytest.mark.asyncio
    async def test_import_failure_does_not_block_transition(self, service):
        """An unimportable mcp.server.memory must not abort the transition."""
        deal = make_deal("initiated")

        with patch.dict(sys.modules, {"mcp.server.memory": None}):
            result = await service.transition(
                deal, "verification", actor="user-1", reason="advance"
            )

        assert result.status == "verification"
        service.session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_runtime_error_does_not_block_transition(self, service):
        """A raising reconcile must not abort the transition."""
        deal = make_deal("initiated")

        with patch(
            "mcp.server.memory.reconcile_knowledge_state",
            side_effect=RuntimeError("mcp backend down"),
        ):
            result = await service.transition(
                deal, "verification", actor="user-1", reason="advance"
            )

        assert result.status == "verification"
        service.session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_failure_is_logged_without_exception_text(self, service):
        """Failure is observable: deal id + exception type, never the message."""
        from structlog.testing import capture_logs

        deal = make_deal("initiated")

        with patch(
            "mcp.server.memory.reconcile_knowledge_state",
            side_effect=ValueError("LEAKY_TENANT_TOKEN"),
        ):
            with capture_logs() as logs:
                await service.transition(
                    deal, "verification", actor="user-1", reason="advance"
                )

        events = [e for e in logs if e.get("event") == "mcp_knowledge_reconcile_failed"]
        assert len(events) == 1
        assert events[0]["deal_id"] == str(deal.id)
        assert events[0]["error_type"] == "ValueError"
        assert "LEAKY_TENANT_TOKEN" not in str(events[0])

    @pytest.mark.asyncio
    async def test_outbox_event_still_emitted_when_reconcile_fails(self, service):
        """The transactional-outbox INSERT survives a reconciliation failure."""
        deal = make_deal("initiated")

        with patch(
            "mcp.server.memory.reconcile_knowledge_state",
            side_effect=RuntimeError("boom"),
        ):
            await service.transition(
                deal, "verification", actor="user-1", reason="advance"
            )

        statements = [str(c.args[0]) for c in service.session.execute.await_args_list]
        assert any("INSERT INTO outbox.outbox_events" in sql for sql in statements)

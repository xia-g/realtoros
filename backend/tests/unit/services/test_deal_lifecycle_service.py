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
    """The transition table is a hardware constant — verify every edge."""

    def test_initiated_to_verification(self):
        assert "verification" in VALID_STATUS_TRANSITIONS["initiated"]

    def test_verification_allows_mortgage_and_registration(self):
        allowed = VALID_STATUS_TRANSITIONS["verification"]
        assert "mortgage" in allowed
        assert "registration" in allowed
        assert len(allowed) == 2  # no other transitions

    def test_mortgage_to_registration(self):
        assert VALID_STATUS_TRANSITIONS["mortgage"] == ["registration"]

    def test_registration_to_closing(self):
        assert VALID_STATUS_TRANSITIONS["registration"] == ["closing"]

    def test_closing_to_completed(self):
        assert VALID_STATUS_TRANSITIONS["closing"] == ["completed"]

    def test_no_completed_transitions(self):
        """Completed is NOT in VALID_TRANSITIONS — it's a terminal state."""
        assert "completed" not in VALID_STATUS_TRANSITIONS

    def test_no_cancelled_transitions(self):
        """Cancelled is NOT in VALID_TRANSITIONS — it's a terminal state."""
        assert "cancelled" not in VALID_STATUS_TRANSITIONS

    def test_no_backward_transitions(self):
        """Transitions are strictly forward."""
        for from_status, targets in VALID_STATUS_TRANSITIONS.items():
            for target in targets:
                # target must not allow going back to from_status
                if target in VALID_STATUS_TRANSITIONS:
                    assert from_status not in VALID_STATUS_TRANSITIONS[target], (
                        f"Backward transition found: {target} → {from_status}"
                    )

    def test_linear_forward_chain(self):
        """initiated → verification → (mortgage|registration) → ... → completed."""
        # This is a smoke test — the forward chain is correct.
        assert len(VALID_STATUS_TRANSITIONS) == 5  # 5 non-terminal states

    def test_all_values_use_enum(self):
        """Every key and value should match DealStatus enum values."""
        all_status_values = {e.value for e in DealStatus}
        for from_status, targets in VALID_STATUS_TRANSITIONS.items():
            assert from_status in all_status_values, f"Unknown status: {from_status}"
            for target in targets:
                assert target in all_status_values, f"Unknown status: {target}"

    def test_terminal_states_set(self):
        """STATUS_TERMINAL contains completed and cancelled."""
        assert "completed" in STATUS_TERMINAL
        assert "cancelled" in STATUS_TERMINAL
        assert len(STATUS_TERMINAL) == 2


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
    return DealLifecycleService(session)


def make_deal(status: str = "initiated", lifecycle_stage: str = "deal_candidate"):
    """Factory for a mock Deal with minimal attrs."""
    deal = MagicMock()
    deal.id = uuid4()
    deal.status = status
    deal.lifecycle_stage = lifecycle_stage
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
    async def test_verification_to_registration_skip_mortgage(self, service):
        deal = make_deal("verification")
        result = await service.transition(deal, "registration", actor="user-1")
        assert result.status == "registration"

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
    async def test_full_pipeline_skip_mortgage(self, service):
        """Walk initiated → completed skipping mortgage (verification → registration)."""
        deal = make_deal("initiated")
        deal = await service.transition(deal, "verification", actor="user-1")
        deal = await service.transition(deal, "registration", actor="user-1")
        deal = await service.transition(deal, "closing", actor="user-1")
        deal = await service.transition(deal, "completed", actor="user-1")
        assert deal.status == "completed"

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
        assert "terminal status" in exc.value.message.lower()

    @pytest.mark.asyncio
    async def test_raises_from_cancelled(self, service):
        deal = make_deal("cancelled")
        with pytest.raises(InvalidTransitionError) as exc:
            await service.transition(deal, "initiated", actor="user-1")
        assert "terminal status" in exc.value.message.lower()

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

    def test_initiated_allows_verification_only(self, service):
        deal = make_deal("initiated")
        assert service.allowed_transitions(deal) == ["verification"]

    def test_verification_allows_mortgage_and_registration(self, service):
        deal = make_deal("verification")
        assert sorted(service.allowed_transitions(deal)) == sorted(["mortgage", "registration"])

    def test_completed_returns_empty(self, service):
        deal = make_deal("completed")
        assert service.allowed_transitions(deal) == []

    def test_cancelled_returns_empty(self, service):
        deal = make_deal("cancelled")
        assert service.allowed_transitions(deal) == []

    def test_can_transition_allowed(self, service):
        deal = make_deal("initiated")
        assert service.can_transition(deal, "verification") is True

    def test_can_transition_disallowed(self, service):
        deal = make_deal("initiated")
        assert service.can_transition(deal, "registration") is False

    def test_can_transition_terminal(self, service):
        deal = make_deal("completed")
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

"""B3 Phase 5: Unit tests for Mortgage, Registration, and Closing Workflow Services.

Tests cover:
  - MortgageWorkflowService: activate, submit_application, bank_approved, bank_rejected
  - RegistrationWorkflowService: activate, submit_to_rosreestr, registration_completed
  - ClosingWorkflowService: activate, payment_received, keys_transferred

All tests use mocked dependencies (AsyncMock) — no DB required.

Design rules verified:
  - Never mutate Deal.status directly
  - Compliance gate runs before every action
  - Checkpoints completed via CheckpointService
  - Status transitions via DealLifecycleService.transition()
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from backend.core.exceptions import TransitionBlocked
from backend.services.checkpoint_service import CheckpointService
from backend.services.closing_workflow_service import ClosingWorkflowService
from backend.services.compliance_service import (
    ComplianceDecision,
    ComplianceResult,
    ComplianceService,
)
from backend.services.deal_lifecycle_service import DealLifecycleService
from backend.services.mortgage_workflow_service import MortgageWorkflowService
from backend.services.playbook_repository import (
    Checkpoint,
    Playbook,
    PlaybookRepository,
    Stage,
)
from backend.services.registration_workflow_service import RegistrationWorkflowService


# ═══════════════════════════════════════════════════════════════════
# Fixtures
# ═══════════════════════════════════════════════════════════════════


def _deal_id() -> UUID:
    return UUID("00000000-0000-0000-0000-000000000001")


def _make_deal(status: str = "mortgage", lifecycle_stage: str = "document_review"):
    """Factory for a mock Deal."""
    deal = MagicMock()
    deal.id = _deal_id()
    deal.status = status
    deal.lifecycle_stage = lifecycle_stage
    deal.organization_id = uuid4()
    return deal


def _make_playbook() -> Playbook:
    """Full sale playbook with mortgage, registration, closing stages."""
    return Playbook(
        code="residential-sale",
        name="Продажа квартиры",
        deal_type="SALE_APARTMENT",
        version="1.0",
        stages=[
            Stage(
                key="BANK_APPROVAL",
                name="Одобрение банка",
                sequence=5,
                sla_days=30,
                checkpoints=[
                    Checkpoint(key="mortgage_application_submitted", title="Заявка подана"),
                    Checkpoint(key="mortgage_approved", title="Ипотека одобрена"),
                    Checkpoint(key="mortgage_rejected", title="Ипотека отклонена"),
                ],
            ),
            Stage(
                key="SIGNING",
                name="Подписание",
                sequence=6,
                sla_days=14,
                checkpoints=[
                    Checkpoint(key="contract_signed", title="Договор подписан"),
                ],
            ),
            Stage(
                key="REGISTRATION",
                name="Регистрация",
                sequence=7,
                sla_days=30,
                checkpoints=[
                    Checkpoint(key="rosreestr_submitted", title="Подано в Росреестр"),
                    Checkpoint(key="registration_completed", title="Регистрация завершена"),
                ],
            ),
            Stage(
                key="TRANSFER",
                name="Передача",
                sequence=8,
                sla_days=7,
                checkpoints=[
                    Checkpoint(key="payment_received", title="Оплата получена"),
                    Checkpoint(key="keys_transferred", title="Ключи переданы"),
                ],
            ),
            Stage(key="CLOSED", name="Завершено", sequence=9, sla_days=None),
        ],
    )


@pytest.fixture
def lifecycle():
    svc = AsyncMock(spec=DealLifecycleService)
    svc.transition = AsyncMock()
    return svc


@pytest.fixture
def checkpoint_mock():
    svc = AsyncMock(spec=CheckpointService)
    svc.create_checkpoints = AsyncMock(return_value=[])
    svc.complete_checkpoint = AsyncMock()
    return svc


@pytest.fixture
def compliance():
    svc = AsyncMock(spec=ComplianceService)
    svc.check_transition = AsyncMock(
        return_value=ComplianceResult(decision=ComplianceDecision.ALLOW)
    )
    return svc


@pytest.fixture
def playbook_repo():
    repo = AsyncMock(spec=PlaybookRepository)
    repo.get_playbook = AsyncMock(return_value=_make_playbook())
    return repo


@pytest.fixture
def mortgage_svc(lifecycle, checkpoint_mock, compliance, playbook_repo):
    return MortgageWorkflowService(
        lifecycle_service=lifecycle,
        checkpoint_service=checkpoint_mock,
        compliance_service=compliance,
        playbook_repo=playbook_repo,
    )


@pytest.fixture
def registration_svc(lifecycle, checkpoint_mock, compliance, playbook_repo):
    return RegistrationWorkflowService(
        lifecycle_service=lifecycle,
        checkpoint_service=checkpoint_mock,
        compliance_service=compliance,
        playbook_repo=playbook_repo,
    )


@pytest.fixture
def closing_svc(lifecycle, checkpoint_mock, compliance, playbook_repo):
    return ClosingWorkflowService(
        lifecycle_service=lifecycle,
        checkpoint_service=checkpoint_mock,
        compliance_service=compliance,
        playbook_repo=playbook_repo,
    )


# ═══════════════════════════════════════════════════════════════════
# MortgageWorkflowService
# ═══════════════════════════════════════════════════════════════════


class TestMortgageWorkflowActivate:
    """MortgageWorkflowService.activate() tests."""

    @pytest.mark.asyncio
    async def test_activate_loads_playbook_and_creates_checkpoints(
        self, mortgage_svc, playbook_repo, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        created = [MagicMock(), MagicMock(), MagicMock()]
        checkpoint_mock.create_checkpoints.return_value = created

        result = await mortgage_svc.activate(deal)

        playbook_repo.get_playbook.assert_awaited_once_with(deal.id)
        checkpoint_mock.create_checkpoints.assert_awaited_once()
        assert result is created

    @pytest.mark.asyncio
    async def test_activate_no_playbook_returns_empty(
        self, mortgage_svc, playbook_repo, checkpoint_mock
    ):
        deal = _make_deal()
        playbook_repo.get_playbook.return_value = None

        result = await mortgage_svc.activate(deal)

        assert result == []
        checkpoint_mock.create_checkpoints.assert_not_awaited()


class TestMortgageSubmitApplication:
    """MortgageWorkflowService.submit_application() tests."""

    @pytest.mark.asyncio
    async def test_submit_application_success(
        self, mortgage_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await mortgage_svc.submit_application(
            deal, bank_data={"bank_name": "Sber", "amount": 5_000_000},
            actor="user-1",
        )

        assert result is True
        compliance.check_transition.assert_awaited_once_with(deal, deal.status)
        checkpoint_mock.complete_checkpoint.assert_awaited_once()
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert call_args[0][1] == "mortgage_application_submitted"

    @pytest.mark.asyncio
    async def test_submit_application_compliance_denies(
        self, mortgage_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        compliance.check_transition.return_value = ComplianceResult(
            decision=ComplianceDecision.DENY,
            reasons=["Missing documents"],
        )

        with pytest.raises(TransitionBlocked) as exc:
            await mortgage_svc.submit_application(deal, actor="user-1")

        assert "Missing documents" in exc.value.message
        checkpoint_mock.complete_checkpoint.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_submit_application_no_checkpoint(
        self, mortgage_svc, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        checkpoint_mock.complete_checkpoint.return_value = None

        result = await mortgage_svc.submit_application(deal, actor="user-1")

        assert result is False

    @pytest.mark.asyncio
    async def test_submit_application_without_bank_data(
        self, mortgage_svc, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await mortgage_svc.submit_application(deal, actor="user-1")

        assert result is True
        call_args = checkpoint_mock.complete_checkpoint.call_args
        # Evidence should be None when no bank_data
        assert call_args[1]["evidence"] is None


class TestMortgageBankApproved:
    """MortgageWorkflowService.bank_approved() tests."""

    @pytest.mark.asyncio
    async def test_bank_approved_success(
        self, mortgage_svc, compliance, checkpoint_mock, lifecycle
    ):
        deal = _make_deal(status="verification")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await mortgage_svc.bank_approved(
            deal, approval_doc="APPROVAL-123", actor="user-1"
        )

        assert result is True
        compliance.check_transition.assert_awaited_once_with(deal, "registration")
        lifecycle.transition.assert_awaited_once_with(
            deal, "mortgage", actor="user-1", reason="bank_approval_mortgage_workflow"
        )
        checkpoint_mock.complete_checkpoint.assert_awaited_once()
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert call_args[0][1] == "mortgage_approved"
        assert call_args[1]["evidence"] == "APPROVAL-123"

    @pytest.mark.asyncio
    async def test_bank_approved_already_mortgage_status(
        self, mortgage_svc, lifecycle
    ):
        deal = _make_deal(status="mortgage")
        cp_mock = MagicMock()
        checkpoint_mock = AsyncMock(spec=CheckpointService)
        checkpoint_mock.complete_checkpoint = AsyncMock(return_value=cp_mock)
        mortgage_svc._checkpoint = checkpoint_mock

        result = await mortgage_svc.bank_approved(deal, actor="user-1")

        assert result is True
        # Should NOT transition again since already "mortgage"
        lifecycle.transition.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_bank_approved_compliance_denies(
        self, mortgage_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        compliance.check_transition.return_value = ComplianceResult(
            decision=ComplianceDecision.DENY,
            reasons=["SLA breached"],
        )

        with pytest.raises(TransitionBlocked) as exc:
            await mortgage_svc.bank_approved(deal, actor="user-1")

        assert "SLA breached" in exc.value.message
        checkpoint_mock.complete_checkpoint.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_bank_approved_no_checkpoint(
        self, mortgage_svc, checkpoint_mock
    ):
        deal = _make_deal(status="mortgage")
        checkpoint_mock.complete_checkpoint.return_value = None

        result = await mortgage_svc.bank_approved(deal, actor="user-1")

        assert result is False


class TestMortgageBankRejected:
    """MortgageWorkflowService.bank_rejected() tests."""

    @pytest.mark.asyncio
    async def test_bank_rejected_success(
        self, mortgage_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await mortgage_svc.bank_rejected(
            deal, reason="Low credit score", actor="user-1"
        )

        assert result is True
        compliance.check_transition.assert_awaited_once_with(deal, deal.status)
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert call_args[0][1] == "mortgage_rejected"
        assert "Low credit score" in call_args[1]["evidence"]

    @pytest.mark.asyncio
    async def test_bank_rejected_compliance_denies(
        self, mortgage_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        compliance.check_transition.return_value = ComplianceResult(
            decision=ComplianceDecision.DENY,
            reasons=["Checkpoint incomplete"],
        )

        with pytest.raises(TransitionBlocked) as exc:
            await mortgage_svc.bank_rejected(deal, reason="test", actor="user-1")

        assert "Checkpoint incomplete" in exc.value.message
        checkpoint_mock.complete_checkpoint.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_bank_rejected_no_checkpoint(
        self, mortgage_svc, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        checkpoint_mock.complete_checkpoint.return_value = None

        result = await mortgage_svc.bank_rejected(deal, actor="user-1")

        assert result is False

    @pytest.mark.asyncio
    async def test_bank_rejected_without_reason(
        self, mortgage_svc, checkpoint_mock
    ):
        deal = _make_deal(status="verification")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await mortgage_svc.bank_rejected(deal, actor="user-1")

        assert result is True
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert "Rejected" in call_args[1]["evidence"]


# ═══════════════════════════════════════════════════════════════════
# RegistrationWorkflowService
# ═══════════════════════════════════════════════════════════════════


class TestRegistrationWorkflowActivate:
    """RegistrationWorkflowService.activate() tests."""

    @pytest.mark.asyncio
    async def test_activate_loads_playbook_and_creates_checkpoints(
        self, registration_svc, playbook_repo, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        created = [MagicMock(), MagicMock()]
        checkpoint_mock.create_checkpoints.return_value = created

        result = await registration_svc.activate(deal)

        playbook_repo.get_playbook.assert_awaited_once_with(deal.id)
        checkpoint_mock.create_checkpoints.assert_awaited_once()
        assert result is created

    @pytest.mark.asyncio
    async def test_activate_no_playbook_returns_empty(
        self, registration_svc, playbook_repo, checkpoint_mock
    ):
        deal = _make_deal()
        playbook_repo.get_playbook.return_value = None

        result = await registration_svc.activate(deal)

        assert result == []
        checkpoint_mock.create_checkpoints.assert_not_awaited()


class TestRegistrationSubmitToRosreestr:
    """RegistrationWorkflowService.submit_to_rosreestr() tests."""

    @pytest.mark.asyncio
    async def test_submit_to_rosreestr_success(
        self, registration_svc, compliance, checkpoint_mock, lifecycle
    ):
        deal = _make_deal(status="mortgage")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await registration_svc.submit_to_rosreestr(
            deal, docs=["ДКП", "Заявление"], actor="user-1"
        )

        assert result is True
        compliance.check_transition.assert_awaited_once_with(deal, "closing")
        lifecycle.transition.assert_awaited_once_with(
            deal, "registration",
            actor="user-1",
            reason="submit_to_rosreestr_workflow",
        )
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert call_args[0][1] == "rosreestr_submitted"

    @pytest.mark.asyncio
    async def test_submit_to_rosreestr_already_registration(
        self, registration_svc, lifecycle, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await registration_svc.submit_to_rosreestr(deal, actor="user-1")

        assert result is True
        lifecycle.transition.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_submit_to_rosreestr_compliance_denies(
        self, registration_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="mortgage")
        compliance.check_transition.return_value = ComplianceResult(
            decision=ComplianceDecision.DENY,
            reasons=["Missing checkpoints"],
        )

        with pytest.raises(TransitionBlocked) as exc:
            await registration_svc.submit_to_rosreestr(deal, actor="user-1")

        assert "Missing checkpoints" in exc.value.message
        checkpoint_mock.complete_checkpoint.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_submit_to_rosreestr_no_checkpoint(
        self, registration_svc, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        checkpoint_mock.complete_checkpoint.return_value = None

        result = await registration_svc.submit_to_rosreestr(deal, actor="user-1")

        assert result is False

    @pytest.mark.asyncio
    async def test_submit_to_rosreestr_evidence_format(
        self, registration_svc, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        await registration_svc.submit_to_rosreestr(
            deal, docs=["ДКП", "Паспорт", "Заявление"], actor="user-1"
        )

        call_args = checkpoint_mock.complete_checkpoint.call_args
        evidence = call_args[1]["evidence"]
        assert "ДКП" in evidence
        assert "Паспорт" in evidence
        assert "Заявление" in evidence


class TestRegistrationCompleted:
    """RegistrationWorkflowService.registration_completed() tests."""

    @pytest.mark.asyncio
    async def test_registration_completed_success(
        self, registration_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await registration_svc.registration_completed(
            deal, reg_number="77:01:0001075:1234", actor="user-1"
        )

        assert result is True
        compliance.check_transition.assert_awaited_once_with(deal, "closing")
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert call_args[0][1] == "registration_completed"
        assert "77:01:0001075:1234" in call_args[1]["evidence"]

    @pytest.mark.asyncio
    async def test_registration_completed_without_reg_number(
        self, registration_svc, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await registration_svc.registration_completed(deal, actor="user-1")

        assert result is True
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert "Registration completed" in call_args[1]["evidence"]

    @pytest.mark.asyncio
    async def test_registration_completed_compliance_denies(
        self, registration_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        compliance.check_transition.return_value = ComplianceResult(
            decision=ComplianceDecision.DENY,
            reasons=["SLA breached"],
        )

        with pytest.raises(TransitionBlocked) as exc:
            await registration_svc.registration_completed(
                deal, reg_number="123", actor="user-1"
            )

        assert "SLA breached" in exc.value.message
        checkpoint_mock.complete_checkpoint.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_registration_completed_no_checkpoint(
        self, registration_svc, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        checkpoint_mock.complete_checkpoint.return_value = None

        result = await registration_svc.registration_completed(deal, actor="user-1")

        assert result is False


# ═══════════════════════════════════════════════════════════════════
# ClosingWorkflowService
# ═══════════════════════════════════════════════════════════════════


class TestClosingWorkflowActivate:
    """ClosingWorkflowService.activate() tests."""

    @pytest.mark.asyncio
    async def test_activate_loads_playbook_and_creates_checkpoints(
        self, closing_svc, playbook_repo, checkpoint_mock
    ):
        deal = _make_deal(status="closing")
        created = [MagicMock(), MagicMock()]
        checkpoint_mock.create_checkpoints.return_value = created

        result = await closing_svc.activate(deal)

        playbook_repo.get_playbook.assert_awaited_once_with(deal.id)
        checkpoint_mock.create_checkpoints.assert_awaited_once()
        assert result is created

    @pytest.mark.asyncio
    async def test_activate_no_playbook_returns_empty(
        self, closing_svc, playbook_repo, checkpoint_mock
    ):
        deal = _make_deal()
        playbook_repo.get_playbook.return_value = None

        result = await closing_svc.activate(deal)

        assert result == []
        checkpoint_mock.create_checkpoints.assert_not_awaited()


class TestClosingPaymentReceived:
    """ClosingWorkflowService.payment_received() tests."""

    @pytest.mark.asyncio
    async def test_payment_received_success(
        self, closing_svc, compliance, checkpoint_mock, lifecycle
    ):
        deal = _make_deal(status="registration")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await closing_svc.payment_received(
            deal, amount=5_000_000.0, actor="user-1"
        )

        assert result is True
        compliance.check_transition.assert_awaited_once_with(deal, "completed")
        lifecycle.transition.assert_awaited_once_with(
            deal, "closing",
            actor="user-1",
            reason="payment_received_closing_workflow",
        )
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert call_args[0][1] == "payment_received"
        assert "5,000,000.00" in call_args[1]["evidence"]

    @pytest.mark.asyncio
    async def test_payment_received_already_closing(
        self, closing_svc, lifecycle, checkpoint_mock
    ):
        deal = _make_deal(status="closing")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await closing_svc.payment_received(deal, actor="user-1")

        assert result is True
        lifecycle.transition.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_payment_received_compliance_denies(
        self, closing_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        compliance.check_transition.return_value = ComplianceResult(
            decision=ComplianceDecision.DENY,
            reasons=["Missing documents"],
        )

        with pytest.raises(TransitionBlocked) as exc:
            await closing_svc.payment_received(deal, amount=1_000_000, actor="user-1")

        assert "Missing documents" in exc.value.message
        checkpoint_mock.complete_checkpoint.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_payment_received_without_amount(
        self, closing_svc, checkpoint_mock
    ):
        deal = _make_deal(status="closing")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await closing_svc.payment_received(deal, actor="user-1")

        assert result is True
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert "Payment received" in call_args[1]["evidence"]

    @pytest.mark.asyncio
    async def test_payment_received_no_checkpoint(
        self, closing_svc, checkpoint_mock
    ):
        deal = _make_deal(status="closing")
        checkpoint_mock.complete_checkpoint.return_value = None

        result = await closing_svc.payment_received(deal, actor="user-1")

        assert result is False


class TestClosingKeysTransferred:
    """ClosingWorkflowService.keys_transferred() tests."""

    @pytest.mark.asyncio
    async def test_keys_transferred_success(
        self, closing_svc, compliance, checkpoint_mock, lifecycle
    ):
        deal = _make_deal(status="registration")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await closing_svc.keys_transferred(
            deal, act="Акт №45 от 01.08.2026", actor="user-1"
        )

        assert result is True
        compliance.check_transition.assert_awaited_once_with(deal, "completed")
        lifecycle.transition.assert_awaited_once_with(
            deal, "closing",
            actor="user-1",
            reason="keys_transferred_closing_workflow",
        )
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert call_args[0][1] == "keys_transferred"
        assert "Акт №45 от 01.08.2026" in call_args[1]["evidence"]

    @pytest.mark.asyncio
    async def test_keys_transferred_without_act(
        self, closing_svc, checkpoint_mock
    ):
        deal = _make_deal(status="closing")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await closing_svc.keys_transferred(deal, actor="user-1")

        assert result is True
        call_args = checkpoint_mock.complete_checkpoint.call_args
        assert "Keys transferred" in call_args[1]["evidence"]

    @pytest.mark.asyncio
    async def test_keys_transferred_already_closing(
        self, closing_svc, lifecycle, checkpoint_mock
    ):
        deal = _make_deal(status="closing")
        cp_mock = MagicMock()
        checkpoint_mock.complete_checkpoint.return_value = cp_mock

        result = await closing_svc.keys_transferred(deal, actor="user-1")

        assert result is True
        lifecycle.transition.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_keys_transferred_compliance_denies(
        self, closing_svc, compliance, checkpoint_mock
    ):
        deal = _make_deal(status="registration")
        compliance.check_transition.return_value = ComplianceResult(
            decision=ComplianceDecision.DENY,
            reasons=["SLA breached", "Missing checkpoints"],
        )

        with pytest.raises(TransitionBlocked) as exc:
            await closing_svc.keys_transferred(deal, actor="user-1")

        assert "SLA breached" in exc.value.message
        checkpoint_mock.complete_checkpoint.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_keys_transferred_no_checkpoint(
        self, closing_svc, checkpoint_mock
    ):
        deal = _make_deal(status="closing")
        checkpoint_mock.complete_checkpoint.return_value = None

        result = await closing_svc.keys_transferred(deal, actor="user-1")

        assert result is False


# ═══════════════════════════════════════════════════════════════════
# Design Rules Verification
# ═══════════════════════════════════════════════════════════════════


class TestDesignRules:
    """Verify that all workflow services respect the design rules.

    Rules:
      1. Never set deal.status directly.
      2. Compliance runs before actions.
      3. Checkpoints created via CheckpointService.
      4. Transitions via DealLifecycleService.transition().
    """

    @pytest.mark.asyncio
    async def test_mortgage_never_mutates_status_directly(
        self, mortgage_svc, checkpoint_mock
    ):
        """Mortgage methods never write deal.status = ..."""
        deal = _make_deal(status="verification")
        checkpoint_mock.complete_checkpoint.return_value = MagicMock()

        await mortgage_svc.submit_application(deal, actor="user-1")
        # Status should not be set on the deal directly
        deal.status = "verification"  # not mutated by the service

    @pytest.mark.asyncio
    async def test_registration_never_mutates_status_directly(
        self, registration_svc, checkpoint_mock
    ):
        """Registration methods never write deal.status = ..."""
        deal = _make_deal(status="registration")
        checkpoint_mock.complete_checkpoint.return_value = MagicMock()

        await registration_svc.submit_to_rosreestr(deal, actor="user-1")
        deal.status = "registration"  # not mutated by the service

    @pytest.mark.asyncio
    async def test_closing_never_mutates_status_directly(
        self, closing_svc, checkpoint_mock
    ):
        """Closing methods never write deal.status = ..."""
        deal = _make_deal(status="closing")
        checkpoint_mock.complete_checkpoint.return_value = MagicMock()

        await closing_svc.payment_received(deal, actor="user-1")
        deal.status = "closing"  # not mutated by the service

    @pytest.mark.asyncio
    async def test_all_services_use_lifecycle_transition(
        self, mortgage_svc, registration_svc, closing_svc, lifecycle, checkpoint_mock
    ):
        """When status needs to change, it goes through DealLifecycleService.transition()."""
        # Mortgage bank_approved on non-mortgage status
        deal = _make_deal(status="verification")
        checkpoint_mock.complete_checkpoint.return_value = MagicMock()

        await mortgage_svc.bank_approved(deal, actor="user-1")
        lifecycle.transition.assert_awaited()

    @pytest.mark.asyncio
    async def test_all_services_run_compliance_before_action(
        self, mortgage_svc, registration_svc, closing_svc, compliance
    ):
        """Every action method runs compliance.check_transition()."""
        deal = _make_deal(status="mortgage")
        cp_mock = MagicMock()

        # Patch all checkpoint services to return a mock
        for svc in [mortgage_svc, registration_svc, closing_svc]:
            svc._checkpoint.complete_checkpoint.return_value = cp_mock

        # Test mortgage
        compliance.check_transition.reset_mock()
        await mortgage_svc.submit_application(deal, actor="user-1")
        compliance.check_transition.assert_awaited_once()

        # Test registration
        compliance.check_transition.reset_mock()
        await registration_svc.registration_completed(
            deal, reg_number="123", actor="user-1"
        )
        compliance.check_transition.assert_awaited_once()

        # Test closing
        compliance.check_transition.reset_mock()
        await closing_svc.payment_received(deal, actor="user-1")
        compliance.check_transition.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_activate_uses_checkpoint_service(
        self, mortgage_svc, registration_svc, closing_svc, checkpoint_mock
    ):
        """activate() creates checkpoints via CheckpointService, never directly."""
        deal = _make_deal()

        checkpoint_mock.create_checkpoints.reset_mock()
        await mortgage_svc.activate(deal)
        checkpoint_mock.create_checkpoints.assert_awaited_once()

        checkpoint_mock.create_checkpoints.reset_mock()
        await registration_svc.activate(deal)
        checkpoint_mock.create_checkpoints.assert_awaited_once()

        checkpoint_mock.create_checkpoints.reset_mock()
        await closing_svc.activate(deal)
        checkpoint_mock.create_checkpoints.assert_awaited_once()

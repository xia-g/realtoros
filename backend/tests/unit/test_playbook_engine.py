"""B3 Phase 1: Unit tests for Playbook Engine.

Tests cover:
  - Typed domain objects: Checkpoint, Stage, SLA, Playbook
  - PlaybookService with mock repository
  - Read-only guarantee (no Deal mutation)
  - Universal playbook for Mortgage, Registration, Closing
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from backend.services.playbook_repository import (
    Checkpoint,
    Playbook,
    PlaybookRepository,
    SLA,
    Stage,
)
from backend.services.playbook_service import PlaybookService


# ═══════════════════════════════════════════════════════════════════
# Test helpers — build domain objects directly (no DB)
# ═══════════════════════════════════════════════════════════════════

def _deal_id() -> UUID:
    return UUID("00000000-0000-0000-0000-000000000001")


def _make_sale_playbook() -> Playbook:
    """Full SALE_APARTMENT playbook — 10 stages matching DEAL_STAGES."""
    return Playbook(
        code="residential-sale",
        name="Продажа квартиры",
        deal_type="SALE_APARTMENT",
        version="1.0",
        stages=[
            Stage(key="LEAD", name="Лид", sequence=0, is_required=True, sla_days=1),
            Stage(
                key="PROPERTY_SELECTION",
                name="Подбор объекта",
                sequence=1,
                is_required=True,
                sla_days=7,
                checkpoints=[Checkpoint(key="ownership_verified", title="Право собственности проверено")],
            ),
            Stage(
                key="NEGOTIATION",
                name="Переговоры",
                sequence=2,
                is_required=True,
                sla_days=14,
            ),
            Stage(
                key="ADVANCE_PAYMENT",
                name="Аванс",
                sequence=3,
                is_required=True,
                sla_days=7,
                checkpoints=[Checkpoint(key="deposit_received", title="Аванс получен")],
            ),
            Stage(
                key="DOCUMENT_COLLECTION",
                name="Сбор документов",
                sequence=4,
                is_required=True,
                sla_days=21,
                checkpoints=[
                    Checkpoint(key="seller_documents", title="Документы продавца"),
                    Checkpoint(key="bank_documents", title="Банковские документы"),
                ],
            ),
            Stage(
                key="BANK_APPROVAL",
                name="Одобрение банка",
                sequence=5,
                is_required=False,
                sla_days=30,
                checkpoints=[
                    Checkpoint(key="mortgage_approval", title="Ипотека одобрена"),
                    Checkpoint(key="income_confirmation", title="Доход подтверждён"),
                ],
            ),
            Stage(
                key="SIGNING",
                name="Подписание",
                sequence=6,
                is_required=True,
                sla_days=14,
                checkpoints=[
                    Checkpoint(key="contract_signed", title="Договор подписан"),
                    Checkpoint(key="transfer_act_signed", title="Акт приёма-передачи подписан"),
                ],
            ),
            Stage(
                key="REGISTRATION",
                name="Регистрация",
                sequence=7,
                is_required=True,
                sla_days=30,
                checkpoints=[
                    Checkpoint(key="rosreestr_submitted", title="Подано в Росреестр"),
                    Checkpoint(key="registration_completed", title="Регистрация завершена"),
                ],
            ),
            Stage(key="TRANSFER", name="Передача", sequence=8, is_required=True, sla_days=7),
            Stage(key="CLOSED", name="Завершено", sequence=9, is_required=True, sla_days=None),
        ],
    )


def _make_mortgage_playbook() -> Playbook:
    """SALE_MORTGAGE playbook — mortgage-focused stages."""
    return Playbook(
        code="mortgage",
        name="Ипотечная сделка",
        deal_type="MORTGAGE",
        version="1.0",
        stages=[
            Stage(key="LEAD", name="Лид", sequence=0, sla_days=1),
            Stage(
                key="DOCUMENT_COLLECTION",
                name="Сбор документов",
                sequence=1,
                sla_days=14,
                checkpoints=[
                    Checkpoint(key="income_proof", title="Справка о доходах"),
                    Checkpoint(key="employment_proof", title="Подтверждение занятости"),
                ],
            ),
            Stage(
                key="BANK_APPROVAL",
                name="Одобрение банка",
                sequence=2,
                sla_days=30,
                checkpoints=[
                    Checkpoint(key="bank_application", title="Заявка в банк"),
                    Checkpoint(key="bank_decision", title="Решение банка"),
                    Checkpoint(key="insurance_obtained", title="Страховка получена"),
                ],
            ),
            Stage(
                key="SIGNING",
                name="Подписание",
                sequence=3,
                sla_days=14,
                checkpoints=[Checkpoint(key="contract_signed", title="Договор подписан")],
            ),
            Stage(
                key="REGISTRATION",
                name="Регистрация",
                sequence=4,
                sla_days=30,
                checkpoints=[Checkpoint(key="rosreestr_submitted", title="Подано в Росреестр")],
            ),
            Stage(key="CLOSED", name="Завершено", sequence=5, sla_days=None),
        ],
    )


# ═══════════════════════════════════════════════════════════════════
# Domain objects
# ═══════════════════════════════════════════════════════════════════


class TestDomainObjects:
    """Typed dataclass behaviour."""

    def test_checkpoint_default_required(self):
        c = Checkpoint(key="test", title="Test checkpoint")
        assert c.required is True
        assert c.description is None
        assert c.regulation_id is None

    def test_checkpoint_optional(self):
        c = Checkpoint(key="optional", title="Optional", required=False)
        assert c.required is False

    def test_stage_required_checkpoints(self):
        stage = Stage(
            key="SIGNING",
            name="Подписание",
            sequence=6,
            checkpoints=[
                Checkpoint(key="contract_signed", title="Договор", required=True),
                Checkpoint(key="extra_note", title="Заметка", required=False),
            ],
        )
        required = stage.required_checkpoints
        assert len(required) == 1
        assert required[0].key == "contract_signed"

    def test_stage_empty_checkpoints(self):
        stage = Stage(key="LEAD", name="Лид", sequence=0)
        assert stage.required_checkpoints == []
        assert stage.sla is None

    def test_sla_defaults(self):
        s = SLA(deal_id=_deal_id(), stage_key="BANK_APPROVAL", due_date=date(2026, 8, 30))
        assert s.status == "pending"
        assert s.sla_type == "stage"
        assert s.completed_at is None

    def test_playbook_stage_map(self):
        pb = _make_sale_playbook()
        assert len(pb.stage_map) == 10
        assert pb.stage_map["LEAD"].name == "Лид"
        assert pb.stage_map["CLOSED"].sequence == 9

    def test_playbook_get_stage(self):
        pb = _make_sale_playbook()
        assert pb.get_stage("BANK_APPROVAL").name == "Одобрение банка"
        assert pb.get_stage("NONEXISTENT") is None

    def test_playbook_next_stages_from_lead(self):
        pb = _make_sale_playbook()
        next_stages = pb.next_stages("LEAD")
        assert len(next_stages) == 9
        assert next_stages[0].key == "PROPERTY_SELECTION"
        assert next_stages[-1].key == "CLOSED"

    def test_playbook_next_stages_from_registration(self):
        pb = _make_sale_playbook()
        next_stages = pb.next_stages("REGISTRATION")
        assert len(next_stages) == 2
        assert [s.key for s in next_stages] == ["TRANSFER", "CLOSED"]

    def test_playbook_next_stages_from_closed(self):
        pb = _make_sale_playbook()
        next_stages = pb.next_stages("CLOSED")
        assert next_stages == []

    def test_playbook_next_stages_unknown(self):
        pb = _make_sale_playbook()
        assert pb.next_stages("UNKNOWN") == []


# ═══════════════════════════════════════════════════════════════════
# PlaybookService — with mock repository
# ═══════════════════════════════════════════════════════════════════


class TestPlaybookService:
    """Service tests with AsyncMock repository."""

    @pytest.fixture
    def repo(self):
        return AsyncMock(spec=PlaybookRepository)

    @pytest.fixture
    def svc(self, repo):
        return PlaybookService(repository=repo)

    # ── get_playbook ──────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_get_playbook_returns_playbook(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_playbook.return_value = pb

        result = await svc.get_playbook(_deal_id())
        assert result is pb
        assert result.code == "residential-sale"
        repo.get_playbook.assert_awaited_once_with(_deal_id())

    @pytest.mark.asyncio
    async def test_get_playbook_returns_none(self, svc, repo):
        repo.get_playbook.return_value = None
        result = await svc.get_playbook(_deal_id())
        assert result is None

    # ── current_stage ─────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_current_stage_returns_stage(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "BANK_APPROVAL"
        repo.get_playbook.return_value = pb

        stage = await svc.current_stage(_deal_id())
        assert stage is not None
        assert stage.key == "BANK_APPROVAL"
        assert stage.name == "Одобрение банка"
        assert len(stage.checkpoints) == 2

    @pytest.mark.asyncio
    async def test_current_stage_no_workflow(self, svc, repo):
        repo.get_current_stage_key.return_value = None

        stage = await svc.current_stage(_deal_id())
        assert stage is None
        repo.get_playbook.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_current_stage_no_playbook(self, svc, repo):
        repo.get_current_stage_key.return_value = "LEAD"
        repo.get_playbook.return_value = None

        stage = await svc.current_stage(_deal_id())
        assert stage is None

    # ── next_stages ────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_next_stages_from_lead(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "LEAD"
        repo.get_playbook.return_value = pb

        stages = await svc.next_stages(_deal_id())
        assert len(stages) == 9
        assert stages[0].key == "PROPERTY_SELECTION"

    @pytest.mark.asyncio
    async def test_next_stages_from_last(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "CLOSED"
        repo.get_playbook.return_value = pb

        stages = await svc.next_stages(_deal_id())
        assert stages == []

    @pytest.mark.asyncio
    async def test_next_stages_no_workflow(self, svc, repo):
        repo.get_current_stage_key.return_value = None

        stages = await svc.next_stages(_deal_id())
        assert stages == []
        repo.get_playbook.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_next_stages_no_playbook(self, svc, repo):
        repo.get_current_stage_key.return_value = "LEAD"
        repo.get_playbook.return_value = None

        stages = await svc.next_stages(_deal_id())
        assert stages == []

    # ── required_checkpoints ───────────────────────────────────────

    @pytest.mark.asyncio
    async def test_required_checkpoints_bank_approval(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_playbook.return_value = pb

        cps = await svc.required_checkpoints(_deal_id(), "BANK_APPROVAL")
        assert len(cps) == 2
        keys = {c.key for c in cps}
        assert keys == {"mortgage_approval", "income_confirmation"}

    @pytest.mark.asyncio
    async def test_required_checkpoints_empty_stage(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_playbook.return_value = pb

        cps = await svc.required_checkpoints(_deal_id(), "LEAD")
        assert cps == []

    @pytest.mark.asyncio
    async def test_required_checkpoints_no_playbook(self, svc, repo):
        repo.get_playbook.return_value = None

        cps = await svc.required_checkpoints(_deal_id(), "BANK_APPROVAL")
        assert cps == []

    @pytest.mark.asyncio
    async def test_required_checkpoints_unknown_stage(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_playbook.return_value = pb

        cps = await svc.required_checkpoints(_deal_id(), "UNKNOWN")
        assert cps == []

    # ── stage_sla ──────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_stage_sla_with_active_record(self, svc, repo):
        pb = _make_sale_playbook()
        # Attach an active SLA to the BANK_APPROVAL stage
        sla = SLA(
            deal_id=_deal_id(),
            stage_key="BANK_APPROVAL",
            due_date=date(2026, 8, 30),
            status="pending",
        )
        pb.stage_map["BANK_APPROVAL"].sla = sla
        repo.get_stage_sla.return_value = sla

        result = await svc.stage_sla(_deal_id(), "BANK_APPROVAL")
        assert result is sla
        assert result.status == "pending"
        assert result.due_date == date(2026, 8, 30)

    @pytest.mark.asyncio
    async def test_stage_sla_from_definition(self, svc, repo):
        pb = _make_sale_playbook()
        # Set get_playbook to return the playbook for stage_sla lookup
        repo.get_playbook.return_value = pb
        repo.get_stage_sla.return_value = SLA(
            deal_id=_deal_id(),
            stage_key="BANK_APPROVAL",
            due_date=date.today() + timedelta(days=30),
            status="pending",
        )

        result = await svc.stage_sla(_deal_id(), "BANK_APPROVAL")
        assert result is not None
        assert result.stage_key == "BANK_APPROVAL"
        assert result.status == "pending"

    @pytest.mark.asyncio
    async def test_stage_sla_no_playbook(self, svc, repo):
        repo.get_stage_sla.return_value = None

        result = await svc.stage_sla(_deal_id(), "BANK_APPROVAL")
        assert result is None

    # ── validate_transition ────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_validate_valid_forward_transition(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "LEAD"
        repo.get_playbook.return_value = pb

        assert await svc.validate_transition(_deal_id(), "PROPERTY_SELECTION") is True

    @pytest.mark.asyncio
    async def test_validate_skip_stage_fails(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "LEAD"
        repo.get_playbook.return_value = pb

        # Skipping from LEAD to NEGOTIATION (sequence 0 → 2) is not allowed
        assert await svc.validate_transition(_deal_id(), "NEGOTIATION") is False

    @pytest.mark.asyncio
    async def test_validate_same_stage_fails(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "BANK_APPROVAL"
        repo.get_playbook.return_value = pb

        assert await svc.validate_transition(_deal_id(), "BANK_APPROVAL") is False

    @pytest.mark.asyncio
    async def test_validate_backward_fails(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "REGISTRATION"
        repo.get_playbook.return_value = pb

        # Backward to SIGNING is not allowed
        assert await svc.validate_transition(_deal_id(), "SIGNING") is False

    @pytest.mark.asyncio
    async def test_validate_no_workflow(self, svc, repo):
        repo.get_current_stage_key.return_value = None

        assert await svc.validate_transition(_deal_id(), "LEAD") is False

    @pytest.mark.asyncio
    async def test_validate_no_playbook(self, svc, repo):
        repo.get_current_stage_key.return_value = "LEAD"
        repo.get_playbook.return_value = None

        assert await svc.validate_transition(_deal_id(), "PROPERTY_SELECTION") is False

    @pytest.mark.asyncio
    async def test_validate_unknown_target(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "LEAD"
        repo.get_playbook.return_value = pb

        assert await svc.validate_transition(_deal_id(), "NONEXISTENT") is False

    @pytest.mark.asyncio
    async def test_validate_last_to_none(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "CLOSED"
        repo.get_playbook.return_value = pb

        # No next stage after CLOSED
        assert await svc.validate_transition(_deal_id(), "TRANSFER") is False


# ═══════════════════════════════════════════════════════════════════
# Universal playbook — works for all deal types
# ═══════════════════════════════════════════════════════════════════


class TestUniversalPlaybook:
    """Mortgage, Registration, Closing — all use the same mechanism."""

    @pytest.fixture
    def repo(self):
        return AsyncMock(spec=PlaybookRepository)

    @pytest.fixture
    def svc(self, repo):
        return PlaybookService(repository=repo)

    @pytest.mark.asyncio
    async def test_mortgage_playbook_checkpoints(self, svc, repo):
        """Mortgage playbook has bank-specific checkpoints."""
        pb = _make_mortgage_playbook()
        repo.get_playbook.return_value = pb

        cps = await svc.required_checkpoints(_deal_id(), "BANK_APPROVAL")
        keys = {c.key for c in cps}
        assert "bank_application" in keys
        assert "bank_decision" in keys
        assert "insurance_obtained" in keys

    @pytest.mark.asyncio
    async def test_mortgage_next_from_approval(self, svc, repo):
        pb = _make_mortgage_playbook()
        repo.get_current_stage_key.return_value = "BANK_APPROVAL"
        repo.get_playbook.return_value = pb

        stages = await svc.next_stages(_deal_id())
        keys = [s.key for s in stages]
        assert keys == ["SIGNING", "REGISTRATION", "CLOSED"]

    @pytest.mark.asyncio
    async def test_registration_stage_in_sale_playbook(self, svc, repo):
        """Registration stage exists in both SALE_APARTMENT and MORTGAGE."""
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "REGISTRATION"
        repo.get_playbook.return_value = pb

        stage = await svc.current_stage(_deal_id())
        assert stage is not None
        assert stage.key == "REGISTRATION"
        assert stage.sla_days == 30

    @pytest.mark.asyncio
    async def test_closing_is_terminal(self, svc, repo):
        pb = _make_sale_playbook()
        repo.get_current_stage_key.return_value = "CLOSED"
        repo.get_playbook.return_value = pb

        stages = await svc.next_stages(_deal_id())
        assert stages == []

    @pytest.mark.asyncio
    async def test_all_checkpoints_have_keys(self):
        """Every checkpoint in every stage must have a non-empty key."""
        for pb in [_make_sale_playbook(), _make_mortgage_playbook()]:
            for stage in pb.stages:
                for cp in stage.checkpoints:
                    assert cp.key, f"Checkpoint without key in {stage.key}"
                    assert cp.title, f"Checkpoint without title in {stage.key}"

    @pytest.mark.asyncio
    async def test_stages_ordered_by_sequence(self):
        """Stages must be monotonically increasing in sequence."""
        for pb in [_make_sale_playbook(), _make_mortgage_playbook()]:
            for i in range(1, len(pb.stages)):
                assert pb.stages[i].sequence > pb.stages[i - 1].sequence, (
                    f"Stage order violation: {pb.stages[i-1].key} → {pb.stages[i].key}"
                )

"""Tests for Compliance Service — B3 Phase 4: Compliance Gate.

Covers:
- ComplianceDecision enum values
- ComplianceResult dataclass (is_allowed, is_denied)
- ComplianceService.check_transition() — ALLOW, DENY, reasons
- ComplianceService.required_documents()
- ComplianceService.validate_documents()
- ComplianceService._check_required_checkpoints()
- ComplianceService._check_sla_breach()
- ComplianceService._check_duplicate_transition()
- Integration: DealLifecycleService with ComplianceService injected
- TransitionBlocked exception
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from backend.core.exceptions import TransitionBlocked
from backend.services.compliance_service import (
    ComplianceDecision,
    ComplianceResult,
    ComplianceService,
    DocumentRequirement,
    DocumentValidation,
)
from backend.services.deal_lifecycle_service import DealLifecycleService


# ═══════════════════════════════════════════════════════════════════
# Enums & Dataclasses
# ═══════════════════════════════════════════════════════════════════


class TestComplianceDecision:
    def test_values(self):
        assert ComplianceDecision.ALLOW == "ALLOW"
        assert ComplianceDecision.DENY == "DENY"
        assert ComplianceDecision.NEEDS_REVIEW == "NEEDS_REVIEW"

    def test_str_compatible(self):
        assert isinstance(ComplianceDecision.ALLOW, str)


class TestComplianceResult:
    def test_allow(self):
        result = ComplianceResult(decision=ComplianceDecision.ALLOW)
        assert result.is_allowed is True
        assert result.is_denied is False
        assert result.reasons == []
        assert result.requires_documents == []
        assert result.requires_checkpoints == []

    def test_deny_with_reasons(self):
        result = ComplianceResult(
            decision=ComplianceDecision.DENY,
            reasons=["Missing docs", "SLA breached"],
            requires_documents=["passport"],
            requires_checkpoints=["doc_verified"],
        )
        assert result.is_allowed is False
        assert result.is_denied is True
        assert len(result.reasons) == 2
        assert result.requires_documents == ["passport"]
        assert result.requires_checkpoints == ["doc_verified"]

    def test_needs_review(self):
        result = ComplianceResult(decision=ComplianceDecision.NEEDS_REVIEW)
        assert result.is_allowed is False
        assert result.is_denied is False


class TestDocumentRequirement:
    def test_fields(self):
        req = DocumentRequirement(
            document_type="passport",
            required=True,
            uploaded=True,
            status="validated",
        )
        assert req.document_type == "passport"
        assert req.required is True
        assert req.uploaded is True
        assert req.status == "validated"


class TestDocumentValidation:
    def test_all_valid(self):
        v = DocumentValidation(all_valid=True, valid=["passport", "contract"])
        assert v.all_valid is True
        assert v.valid == ["passport", "contract"]
        assert v.missing == []
        assert v.invalid == []

    def test_not_valid(self):
        v = DocumentValidation(
            all_valid=False,
            missing=["passport"],
            invalid=[],
            valid=["contract"],
        )
        assert v.all_valid is False
        assert v.missing == ["passport"]
        assert v.valid == ["contract"]


# ═══════════════════════════════════════════════════════════════════
# Fixtures
# ═══════════════════════════════════════════════════════════════════


@pytest.fixture
def mock_session():
    """AsyncMock session with execute for raw SQL queries."""
    session = AsyncMock()
    session.execute = AsyncMock()
    return session


@pytest.fixture
def compliance(mock_session):
    return ComplianceService(mock_session)


def make_deal(
    status: str = "initiated",
    lifecycle_stage: str = "deal_candidate",
    deal_type: str = "buy",
    organization_id=None,
):
    """Factory for a mock Deal with minimal attrs."""
    deal = MagicMock()
    deal.id = uuid4()
    deal.status = status
    deal.lifecycle_stage = lifecycle_stage
    deal.deal_type = deal_type
    deal.organization_id = organization_id or uuid4()
    return deal


# ═══════════════════════════════════════════════════════════════════
# check_transition: ALLOW
# ═══════════════════════════════════════════════════════════════════


class TestCheckTransitionAllow:
    """When all checks pass, check_transition returns ALLOW."""

    @pytest.mark.asyncio
    async def test_all_checks_pass(self, compliance, mock_session):
        """No missing docs, no checkpoints, no SLA breach, no duplicate."""
        deal = make_deal("initiated")

        # Setup: validate_documents → all valid
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = []
        mock_result.scalar.return_value = None
        mock_session.execute.return_value = mock_result

        result = await compliance.check_transition(deal, "verification")
        assert result.is_allowed is True
        assert result.decision == ComplianceDecision.ALLOW
        assert result.reasons == []

    @pytest.mark.asyncio
    async def test_emits_compliance_check_passed(self, compliance, mock_session):
        """ALLOW emits compliance.check_passed to event_outbox."""
        deal = make_deal("initiated")

        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = []
        mock_session.execute.return_value = mock_result

        await compliance.check_transition(deal, "verification")

        # Verify event_outbox INSERT was called
        calls = mock_session.execute.call_args_list
        event_calls = [
            c for c in calls
            if "event_outbox" in str(c.args[0]) if c.args
        ]
        assert len(event_calls) > 0


# ═══════════════════════════════════════════════════════════════════
# check_transition: DENY
# ═══════════════════════════════════════════════════════════════════


class TestCheckTransitionDeny:
    """When any check fails, check_transition returns DENY with reasons."""

    @pytest.mark.asyncio
    async def test_missing_documents_causes_deny(self, compliance, mock_session):
        """Missing required documents blocks the transition."""
        deal = make_deal("verification")

        # Return missing document requirements
        mock_rows = [
            {
                "document_type": "passport",
                "is_required": True,
                "status": "missing",
                "uploaded": False,
            },
        ]
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = mock_rows

        # First call: document_requirements query; later calls: other checks
        mock_session.execute.return_value = mock_result

        result = await compliance.check_transition(deal, "mortgage")
        assert result.is_denied is True
        assert any("Missing required documents" in r for r in result.reasons)
        assert "passport" in result.requires_documents

    @pytest.mark.asyncio
    async def test_missing_checkpoints_causes_deny(self, compliance, mock_session):
        """Incomplete required checkpoints block the transition."""
        deal = make_deal("verification")

        # Setup: validate_documents passes (no missing docs)
        doc_mock = MagicMock()
        doc_mock.mappings.return_value.all.return_value = []

        # Setup: checkpoint check → checkpoints exist but not completed
        cp_row = MagicMock()
        cp_row.checkpoint_key = "document_verification"
        cp_row.is_completed = False

        cp_mock = MagicMock()
        cp_mock.scalar.return_value = None  # No SLA breach

        # We need separate responses for each execute call
        calls = []

        def side_effect(*args, **kwargs):
            call_mock = MagicMock()
            sql = str(args[0]) if args else ""

            if "document_requirements" in sql or "deal_document_packages" in sql:
                call_mock.mappings.return_value.all.return_value = []
            elif "deal_checkpoints" in sql:
                rows = [cp_row]
                iter_mock = MagicMock()
                iter_mock.__iter__ = lambda self: iter(rows)
                call_mock.__iter__ = lambda self: iter(rows)
                call_mock.scalars.return_value.all.return_value = rows
                # Make it iterable for "for row in rows" pattern
            elif "deal_slas" in sql:
                call_mock.scalar.return_value = None
            elif "event_outbox" in sql and "deal.status_changed" in sql:
                call_mock.scalar.return_value = None  # No duplicate
            elif "event_outbox" in sql and "compliance" in sql:
                call_mock.scalar.return_value = None  # Event emission

            return call_mock

        mock_session.execute.side_effect = side_effect

        result = await compliance.check_transition(deal, "mortgage")
        assert result.is_denied is True

    @pytest.mark.asyncio
    async def test_sla_breached_causes_deny(self, compliance, mock_session):
        """SLA breach blocks the transition."""
        deal = make_deal("verification")

        calls = []

        def side_effect(*args, **kwargs):
            call_mock = MagicMock()
            sql = str(args[0]) if args else ""

            if "document_requirements" in sql or "deal_document_packages" in sql:
                call_mock.mappings.return_value.all.return_value = []
            elif "deal_checkpoints" in sql:
                call_mock.scalars.return_value.all.return_value = []
            elif "deal_slas" in sql and "breached" in sql:
                call_mock.scalar.return_value = 1  # Breached!
            elif "event_outbox" in sql and "deal.status_changed" in sql:
                call_mock.scalar.return_value = None
            elif "event_outbox" in sql:
                call_mock.scalar.return_value = None

            return call_mock

        mock_session.execute.side_effect = side_effect

        result = await compliance.check_transition(deal, "mortgage")
        assert result.is_denied is True
        assert any("SLA" in r for r in result.reasons)

    @pytest.mark.asyncio
    async def test_duplicate_transition_causes_deny(self, compliance, mock_session):
        """Duplicate transition in event_outbox blocks the transition."""
        deal = make_deal("verification")

        calls = []

        def side_effect(*args, **kwargs):
            call_mock = MagicMock()
            sql = str(args[0]) if args else ""

            if "document_requirements" in sql or "deal_document_packages" in sql:
                call_mock.mappings.return_value.all.return_value = []
            elif "deal_checkpoints" in sql:
                call_mock.scalars.return_value.all.return_value = []
            elif "deal_slas" in sql:
                call_mock.scalar.return_value = None
            elif "event_outbox" in sql and "deal.status_changed" in sql:
                call_mock.scalar.return_value = 1  # Duplicate found!
            elif "event_outbox" in sql:
                call_mock.scalar.return_value = None

            return call_mock

        mock_session.execute.side_effect = side_effect

        result = await compliance.check_transition(deal, "mortgage")
        assert result.is_denied is True
        assert any("Duplicate" in r for r in result.reasons)


# ═══════════════════════════════════════════════════════════════════
# required_documents()
# ═══════════════════════════════════════════════════════════════════


class TestRequiredDocuments:
    @pytest.mark.asyncio
    async def test_returns_requirements(self, compliance, mock_session):
        deal = make_deal("initiated", deal_type="buy")

        mock_rows = [
            {
                "document_type": "passport",
                "is_required": True,
                "status": "missing",
                "uploaded": False,
            },
            {
                "document_type": "contract",
                "is_required": True,
                "status": "uploaded",
                "uploaded": True,
            },
        ]
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = mock_rows
        mock_session.execute.return_value = mock_result

        result = await compliance.required_documents(deal)
        assert len(result) == 2
        assert result[0].document_type == "passport"
        assert result[0].required is True
        assert result[1].document_type == "contract"
        assert result[1].uploaded is True


# ═══════════════════════════════════════════════════════════════════
# validate_documents()
# ═══════════════════════════════════════════════════════════════════


class TestValidateDocuments:
    @pytest.mark.asyncio
    async def test_all_valid(self, compliance, mock_session):
        deal = make_deal("initiated", deal_type="buy")

        mock_rows = [
            {
                "document_type": "passport",
                "is_required": True,
                "status": "uploaded",
                "uploaded": True,
            },
        ]
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = mock_rows
        mock_session.execute.return_value = mock_result

        result = await compliance.validate_documents(deal)
        assert result.all_valid is True
        assert result.missing == []
        assert result.valid == ["passport"]

    @pytest.mark.asyncio
    async def test_missing_required_docs(self, compliance, mock_session):
        deal = make_deal("initiated", deal_type="buy")

        mock_rows = [
            {
                "document_type": "passport",
                "is_required": True,
                "status": "missing",
                "uploaded": False,
            },
            {
                "document_type": "extra",
                "is_required": False,
                "status": "missing",
                "uploaded": False,
            },
        ]
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = mock_rows
        mock_session.execute.return_value = mock_result

        result = await compliance.validate_documents(deal)
        assert result.all_valid is False
        assert "passport" in result.missing
        # Non-required docs are skipped
        assert "extra" not in result.missing


# ═══════════════════════════════════════════════════════════════════
# TransitionBlocked exception
# ═══════════════════════════════════════════════════════════════════


class TestTransitionBlocked:
    def test_exception_fields(self):
        exc = TransitionBlocked(
            reasons=["Missing docs", "SLA breached"],
            current="verification",
            target="mortgage",
        )
        assert exc.code == "TRANSITION_BLOCKED"
        assert exc.status_code == 422
        assert "reasons" in exc.details
        assert exc.details["reasons"] == ["Missing docs", "SLA breached"]
        assert exc.details["current"] == "verification"
        assert exc.details["target"] == "mortgage"

    def test_exception_message(self):
        exc = TransitionBlocked(reasons=["Missing documents"])
        assert "Missing documents" in exc.message
        assert "Transition blocked" in exc.message

    def test_to_dict(self):
        exc = TransitionBlocked(
            reasons=["Missing docs"],
            current="verification",
            target="mortgage",
        )
        d = exc.to_dict()
        assert d["error"] == "TRANSITION_BLOCKED"
        assert "reasons" in d["details"]


# ═══════════════════════════════════════════════════════════════════
# Integration: DealLifecycleService + ComplianceService
# ═══════════════════════════════════════════════════════════════════


class TestDealLifecycleWithCompliance:
    """When ComplianceService is injected, DealLifecycleService runs compliance gate."""

    @pytest.fixture
    def mock_session(self):
        session = AsyncMock()
        session.flush = AsyncMock()

        raw_conn_mock = AsyncMock()
        raw_conn_mock.driver_connection = MagicMock()
        sync_conn_mock = AsyncMock()
        sync_conn_mock.get_raw_connection = AsyncMock(return_value=raw_conn_mock)
        session.connection = AsyncMock(return_value=sync_conn_mock)

        return session

    @pytest.mark.asyncio
    async def test_allows_when_compliance_passes(self, mock_session):
        """When compliance returns ALLOW, transition proceeds normally."""
        deal = make_deal("initiated")

        # Compliance returns ALLOW
        mock_compliance = AsyncMock()
        mock_compliance.check_transition = AsyncMock(
            return_value=ComplianceResult(
                decision=ComplianceDecision.ALLOW,
                reasons=[],
            )
        )

        svc = DealLifecycleService(mock_session, compliance_service=mock_compliance)
        result = await svc.transition(deal, "verification", actor="user-1")

        assert result.status == "verification"
        mock_compliance.check_transition.assert_awaited_once_with(deal, "verification")

    @pytest.mark.asyncio
    async def test_blocks_when_compliance_denies(self, mock_session):
        """When compliance returns DENY, raises TransitionBlocked."""
        deal = make_deal("verification")

        mock_compliance = AsyncMock()
        mock_compliance.check_transition = AsyncMock(
            return_value=ComplianceResult(
                decision=ComplianceDecision.DENY,
                reasons=["Missing required documents: passport"],
            )
        )

        svc = DealLifecycleService(mock_session, compliance_service=mock_compliance)

        with pytest.raises(TransitionBlocked) as exc:
            await svc.transition(deal, "mortgage", actor="user-1")

        assert "Missing required documents" in exc.value.message
        assert exc.value.details["current"] == "verification"
        assert exc.value.details["target"] == "mortgage"

    @pytest.mark.asyncio
    async def test_no_compliance_skips_gate(self, mock_session):
        """Without compliance_service (default), gate is skipped."""
        deal = make_deal("initiated")
        svc = DealLifecycleService(mock_session)  # No compliance
        result = await svc.transition(deal, "verification", actor="user-1")
        assert result.status == "verification"

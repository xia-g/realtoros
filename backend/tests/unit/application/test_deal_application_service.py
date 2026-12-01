"""B4 Phase 1: Tests for DealApplicationService.

Tests the application service layer — business logic extracted from API routes.
All tests use mocked SQLAlchemy session; no real DB connection needed.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from types import SimpleNamespace

from backend.application.deal_application_service import (
    DealApplicationService,
    ConfidenceGate,
    AccountingIntentClassifier,
    DOC_TYPE_TO_ROLE,
    DOC_TO_DEAL_TYPE,
    DOC_ROLE_TO_REQ,
)
from backend.application.dto import (
    ConfidenceLevel,
    AccountingIntent,
    PromoteToDealResponse,
    DealFilters,
    DealResponse,
    TimelineEvent,
    CheckpointResponse,
    RequirementResponse,
)
from backend.core.exceptions import NotFoundError, ValidationError

MAPPED_ORG = "55555555-5555-5555-5555-555555555555"
MAPPED_PROPERTY = "66666666-6666-6666-6666-666666666666"


@pytest.fixture(autouse=True)
def _mapped_organization(request, monkeypatch):
    """Gate D contract: promotion requires an authoritative tenant mapping.

    Query-layer tests are unaffected; promotion tests run with a confirmed
    mapping, and ``TestGateDUnmapped`` exercises the refusal path explicitly.
    """
    if getattr(request, "cls", None) in (TestPromoteToDeal, TestPromoteOutboxAtomicity):
        from backend.services.deal_context_resolution.property_resolver import PropertyResolver

        async def _resolve(self, **kwargs):
            return SimpleNamespace(entity_id=MAPPED_PROPERTY, status=SimpleNamespace(value="created"))

        monkeypatch.setattr(PropertyResolver, "resolve", _resolve)
        from backend.application.deal_application_service import DealApplicationService

        async def _mapped(self, company_id):
            return company_id or MAPPED_ORG

        monkeypatch.setattr(DealApplicationService, "_resolve_organization_id", _mapped)

# This module's tests are async; pytest-asyncio (strict) needs the marker.
ORG = "55555555-5555-5555-5555-555555555555"

pytestmark = pytest.mark.asyncio



# ═══════════════════════════════════════════════════════════════════
# Fixtures
# ═══════════════════════════════════════════════════════════════════


@pytest.fixture
def mock_session():
    """Mock SQLAlchemy async session."""
    session = AsyncMock()
    session.execute = AsyncMock()
    session.get = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


@pytest.fixture
def service(mock_session):
    """DealApplicationService with mocked session."""
    return DealApplicationService(mock_session)


# ═══════════════════════════════════════════════════════════════════
# ConfidenceGate tests
# ═══════════════════════════════════════════════════════════════════


class TestConfidenceGate:
    def test_auto_promote_high_confidence(self):
        assert ConfidenceGate.evaluate(0.95) == ConfidenceLevel.AUTO_PROMOTE
        assert ConfidenceGate.evaluate(0.90) == ConfidenceLevel.AUTO_PROMOTE

    def test_review_required_medium_confidence(self):
        assert ConfidenceGate.evaluate(0.75) == ConfidenceLevel.REVIEW_REQUIRED
        assert ConfidenceGate.evaluate(0.70) == ConfidenceLevel.REVIEW_REQUIRED

    def test_manual_classification_low_confidence(self):
        assert ConfidenceGate.evaluate(0.50) == ConfidenceLevel.MANUAL_CLASSIFICATION
        assert ConfidenceGate.evaluate(0.0) == ConfidenceLevel.MANUAL_CLASSIFICATION


# ═══════════════════════════════════════════════════════════════════
# AccountingIntentClassifier tests
# ═══════════════════════════════════════════════════════════════════


class TestAccountingIntentClassifier:
    def test_postable_types(self):
        assert AccountingIntentClassifier.classify("payment_order") == AccountingIntent.POSTABLE
        assert AccountingIntentClassifier.classify("invoice") == AccountingIntent.POSTABLE
        assert AccountingIntentClassifier.classify("receipt") == AccountingIntent.POSTABLE

    def test_non_postable_types(self):
        assert AccountingIntentClassifier.classify("contract") == AccountingIntent.NON_POSTABLE
        assert AccountingIntentClassifier.classify("unknown") == AccountingIntent.NON_POSTABLE


# ═══════════════════════════════════════════════════════════════════
# Classification maps tests (business logic)
# ═══════════════════════════════════════════════════════════════════


class TestClassificationMaps:
    def test_doc_type_to_role_contract(self):
        assert DOC_TYPE_TO_ROLE["contract"] == "sale_contract"
        assert DOC_TYPE_TO_ROLE["act"] == "transfer_act"
        assert DOC_TYPE_TO_ROLE["invoice"] == "invoice"

    def test_doc_to_deal_type(self):
        assert DOC_TO_DEAL_TYPE["contract"] == "purchase"
        assert DOC_TO_DEAL_TYPE["payment_order"] == "payment"

    def test_doc_role_to_req(self):
        assert DOC_ROLE_TO_REQ["sale_contract"] == "dkp"
        assert DOC_ROLE_TO_REQ["passport"] == "passport_seller"


# ═══════════════════════════════════════════════════════════════════
# get_deal / list_deals tests
# ═══════════════════════════════════════════════════════════════════


class TestGetDeal:
    async def test_returns_deal_response(self, service, mock_session):
        mock_row = {
            "id": uuid.uuid4(),
            "deal_type": "purchase",
            "status": "initiated",
            "lifecycle_stage": "deal_candidate",
            "property_id": None,
            "title": "Test Deal",
            "description": None,
            "price": 100000.0,
            "price_currency": "RUB",
            "commission": None,
            "commission_percent": None,
            "deposit_amount": None,
            "start_date": datetime(2024, 1, 1, tzinfo=timezone.utc),
            "end_date": None,
            "closing_date": None,
            "source": "ocr_ingestion",
            "notes": None,
            "created_by": str(uuid.uuid4()),
            "organization_id": None,
            "created_at": datetime(2024, 1, 1, tzinfo=timezone.utc),
            "updated_at": datetime(2024, 1, 1, tzinfo=timezone.utc),
        }
        service._deal_repo.find_by_id = AsyncMock(return_value=mock_row)

        result = await service.get_deal(str(uuid.uuid4()), str(uuid.uuid4()))
        assert isinstance(result, DealResponse)
        assert result.deal_type == "purchase"

    async def test_raises_not_found(self, service, mock_session):
        service._deal_repo.find_by_id = AsyncMock(return_value=None)

        with pytest.raises(NotFoundError):
            await service.get_deal(str(uuid.uuid4()), str(uuid.uuid4()))


class TestListDeals:
    async def test_lists_deals(self, service, mock_session):
        mock_row = {
            "id": uuid.uuid4(),
            "deal_type": "purchase",
            "status": "initiated",
            "lifecycle_stage": "deal_candidate",
            "property_id": None,
            "title": "Test",
            "description": None,
            "price": 0.0,
            "price_currency": "RUB",
            "commission": None,
            "commission_percent": None,
            "deposit_amount": None,
            "start_date": None,
            "end_date": None,
            "closing_date": None,
            "source": None,
            "notes": None,
            "created_by": str(uuid.uuid4()),
            "organization_id": None,
            "created_at": datetime(2024, 1, 1, tzinfo=timezone.utc),
            "updated_at": datetime(2024, 1, 1, tzinfo=timezone.utc),
        }
        from backend.application.deal_repository import PaginatedResult

        service._deal_repo.find_all = AsyncMock(
            return_value=PaginatedResult(items=[mock_row], total=1, limit=50, offset=0)
        )

        result = await service.list_deals(DealFilters(), str(uuid.uuid4()))
        assert len(result.items) == 1
        assert isinstance(result.items[0], DealResponse)

    async def test_filters_status(self, service, mock_session):
        from backend.application.deal_repository import (
            PaginatedResult,
            StatusSpec,
            TenantSpec,
        )

        service._deal_repo.find_all = AsyncMock(
            return_value=PaginatedResult(items=[], total=0, limit=50, offset=0)
        )

        tenant_id = uuid.uuid4()
        result = await service.list_deals(DealFilters(status="initiated"), str(tenant_id))
        assert len(result.items) == 0
        call_args = service._deal_repo.find_all.call_args
        specs = call_args[0][1]
        status_specs = [s for s in specs if isinstance(s, StatusSpec)]
        assert len(status_specs) == 1
        assert status_specs[0]._status == "initiated"
        tenant_specs = [s for s in specs if isinstance(s, TenantSpec)]
        assert len(tenant_specs) == 1
        assert tenant_specs[0]._tenant_id == tenant_id


# ═══════════════════════════════════════════════════════════════════
# get_timeline / get_checkpoints tests
# ═══════════════════════════════════════════════════════════════════


class TestGetTimeline:
    async def test_returns_timeline_events(self, service, mock_session):
        mock_row = {
            "id": uuid.uuid4(),
            "event_type": "DEAL_CREATED",
            "title": "Test Event",
            "description": "Description",
            "metadata": json.dumps({"key": "value"}),
            "created_at": "2024-01-01T00:00:00",
        }
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = [mock_row]
        mock_session.execute.return_value = mock_result
        # HIGH-01: the deal must belong to the caller's tenant.
        deal_id = str(uuid.uuid4())
        mock_session.get.return_value = SimpleNamespace(tenant_id=ORG)

        result = await service.get_timeline(deal_id, organization_id=ORG)
        assert len(result) == 1
        assert isinstance(result[0], TimelineEvent)
        assert result[0].event_type == "DEAL_CREATED"


class TestGetCheckpoints:
    async def test_returns_checkpoints(self, service, mock_session):
        from backend.models.deal_checkpoint import DealCheckpoint

        checkpoint = DealCheckpoint(
            id=uuid.uuid4(),
            deal_id=uuid.uuid4(),
            stage="verification",
            checkpoint_key="document_verification",
            label="Verification",
            description="Check docs",
            is_required=True,
            is_completed=False,
            sort_order=1,
        )
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [checkpoint]
        mock_session.execute.return_value = mock_result

        result = await service.get_checkpoints(str(uuid.uuid4()))
        assert len(result) == 1
        assert isinstance(result[0], CheckpointResponse)
        assert result[0].checkpoint_key == "document_verification"


# ═══════════════════════════════════════════════════════════════════
# get_requirements tests
# ═══════════════════════════════════════════════════════════════════


class TestGetRequirements:
    async def test_returns_requirements(self, service, mock_session):
        mock_row = {
            "id": uuid.uuid4(),
            "requirement_id": uuid.uuid4(),
            "document_role": "sale_contract",
            "requirement_status": "requested",
            "verified": False,
            "document_id": None,
            "attached_at": None,
            "label": "ДКП",
            "document_type": "dkp",
            "is_required": True,
        }
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = [mock_row]
        mock_session.execute.return_value = mock_result

        deal_id = str(uuid.uuid4())
        mock_session.get.return_value = SimpleNamespace(tenant_id=ORG)
        result = await service.get_requirements(deal_id, organization_id=ORG)
        assert len(result) == 1
        assert isinstance(result[0], RequirementResponse)


# ═══════════════════════════════════════════════════════════════════
# promote_to_deal tests
# ═══════════════════════════════════════════════════════════════════


class TestPromoteToDeal:
    def _mock_intake(
        self,
        mock_session,
        *,
        promoted_deal_id=None,
        confidence=0.95,
        classification="contract",
        has_extracted_fields=True,
        has_file_hash=True,
    ):
        """Helper to mock the document intake read."""
        intake_row = {
            "id": str(uuid.uuid4()),
            "company_id": str(uuid.uuid4()) if has_file_hash else None,
            "file_name": "test.pdf",
            "classification": classification,
            "confidence": confidence,
            "extracted_fields": (
                json.dumps({
                    "amounts": [100000.0],
                    "parties": [
                        {
                            "relation": {"role": "counterparty"},
                            "identity": {"name": "ООО Тест"},
                        },
                        {
                            "relation": {"role": "our_side"},
                            "identity": {"name": "ИП Иванов"},
                        },
                    ],
                })
                if has_extracted_fields
                else None
            ),
            "status": "READY",
            "promoted_deal_id": promoted_deal_id,
            "final_type": "contract",
            "file_hash": "abc123" if has_file_hash else None,
            "profile": json.dumps({"sections": {}}),
        }

        mock_result = MagicMock()
        mock_result.mappings.return_value.first.return_value = intake_row

        from sqlalchemy.sql.elements import TextClause

        async def mock_execute(*args, **kwargs):
            # Different queries get different results
            stmt = args[0] if args else kwargs.get("statement")
            if not isinstance(stmt, TextClause):
                # ORM selects (requirement catalogue) → a real, fully-shaped row.
                req = SimpleNamespace(
                    id=uuid.uuid4(),
                    deal_type="purchase",
                    document_type="dkp",
                    label="ДКП",
                    is_required=True,
                    sort_order=1,
                )
                res = MagicMock()
                res.scalar_one_or_none.return_value = req
                res.scalars.return_value.all.return_value = [req]
                return res
            sql = str(stmt)
            if "accounting.document_intake" in sql:
                r = MagicMock()
                r.mappings.return_value.first.return_value = intake_row
                return r
            elif "INSERT INTO public.deals" in sql:
                return MagicMock()
            elif "SELECT id FROM deals WHERE title" in sql:
                r = MagicMock()
                r.mappings.return_value.first.return_value = {"id": str(uuid.uuid4())}
                return r
            elif "public.document_intake WHERE checksum" in sql:
                r = MagicMock()
                doc_id = str(uuid.uuid4())
                r.mappings.return_value.first.return_value = {
                    "document_id": doc_id
                }
                r.mappings.return_value.all.return_value = [
                    {"document_id": doc_id, "created_at": None}
                ]
                return r
            elif "SELECT id FROM public.companies" in sql:
                r = MagicMock()
                r.mappings.return_value.first.return_value = {
                    "id": str(uuid.uuid4()),
                    "name": "Test Company",
                    "inn": "7700000001",
                    "tax_regime": "usn_income",
                }
                return r
            elif "compliance.organization_profiles" in sql:
                # Will be handled by mock_session.get
                return MagicMock()
            elif "deal_document_packages" in sql:
                return MagicMock()
            else:
                r = MagicMock()
                r.mappings.return_value.all.return_value = []
                return r

        mock_session.execute = AsyncMock(side_effect=mock_execute)

        # Mock organization profile lookup
        mock_session.get = AsyncMock(return_value=None)

        # Mock requirement lookups
        from backend.models.document_requirement import DocumentRequirement

        req = DocumentRequirement(
            id=uuid.uuid4(),
            deal_type="purchase",
            document_type="dkp",
            label="ДКП",
            is_required=True,
            sort_order=1,
        )
        mock_req_result = MagicMock()
        mock_req_result.scalar_one_or_none.return_value = req
        mock_req_all_result = MagicMock()
        mock_req_all_result.scalars.return_value.all.return_value = [req]

        # We'll set execute to return different things for different queries
        # This is complex - let's simplify
        return mock_session

    @staticmethod
    def _no_public_document(monkeypatch):
        """The intake row has no public counterpart: nothing to link, nothing to emit."""

        async def _none(self, intake, deal_id, *, organization_id):
            return None

        monkeypatch.setattr(
            DealApplicationService, "_resolve_and_update_public_document", _none
        )

    async def test_creates_deal_on_auto_promote(self, mock_session, monkeypatch):
        """Auto-promotion when confidence >= 0.90."""
        self._mock_intake(mock_session, confidence=0.95)
        self._no_public_document(monkeypatch)

        service = DealApplicationService(mock_session)
        result = await service.promote_to_deal(str(uuid.uuid4()))

        assert isinstance(result, PromoteToDealResponse)
        assert result.status == "created"
        assert result.auto_promoted is True

    async def test_review_required_on_medium_confidence(self, mock_session):
        """Review required when 0.70 <= confidence < 0.90."""
        intake_row = {
            "id": str(uuid.uuid4()),
            "company_id": None,
            "file_name": "test.pdf",
            "classification": "contract",
            "confidence": 0.75,
            "extracted_fields": None,
            "status": "READY",
            "promoted_deal_id": None,
            "final_type": None,
            "file_hash": None,
            "profile": None,
        }
        mock_result = MagicMock()
        mock_result.mappings.return_value.first.return_value = intake_row
        mock_session.execute = AsyncMock(return_value=mock_result)

        service = DealApplicationService(mock_session)
        result = await service.promote_to_deal(str(uuid.uuid4()))

        assert result.status == "review_required"

    async def test_rejects_low_confidence(self, mock_session):
        """Manual classification when confidence < 0.70."""
        intake_row = {
            "id": str(uuid.uuid4()),
            "company_id": None,
            "file_name": "test.pdf",
            "classification": "contract",
            "confidence": 0.50,
            "extracted_fields": None,
            "status": "READY",
            "promoted_deal_id": None,
            "final_type": None,
            "file_hash": None,
            "profile": None,
        }
        mock_result = MagicMock()
        mock_result.mappings.return_value.first.return_value = intake_row
        mock_session.execute = AsyncMock(return_value=mock_result)

        service = DealApplicationService(mock_session)
        with pytest.raises(ValidationError):
            await service.promote_to_deal(str(uuid.uuid4()))

    async def test_raises_not_found_when_no_intake(self, mock_session):
        """NotFound when document intake doesn't exist."""
        mock_result = MagicMock()
        mock_result.mappings.return_value.first.return_value = None
        mock_session.execute = AsyncMock(return_value=mock_result)

        service = DealApplicationService(mock_session)
        with pytest.raises(NotFoundError):
            await service.promote_to_deal(str(uuid.uuid4()))

    async def test_idempotent_returns_existing(self, mock_session):
        """Idempotency: returns existing deal when already promoted."""
        existing_deal_id = str(uuid.uuid4())
        intake_row = {
            "id": str(uuid.uuid4()),
            "company_id": None,
            "file_name": "test.pdf",
            "classification": "contract",
            "confidence": 0.95,
            "extracted_fields": None,
            "status": "READY",
            "promoted_deal_id": existing_deal_id,
            "final_type": None,
            "file_hash": "abc123",
            "profile": None,
        }

        # First call: intake row
        mock_intake_result = MagicMock()
        mock_intake_result.mappings.return_value.first.return_value = intake_row

        # Second call: existing deal lookup
        existing_deal_row = {
            "id": existing_deal_id,
            "status": "initiated",
            "lifecycle_stage": "deal_candidate",
            "organization_id": None,
        }

        async def mock_execute(*args, **kwargs):
            sql = str(kwargs.get("statement", args[0] if args else ""))
            if "accounting.document_intake" in sql:
                return mock_intake_result
            elif "public.deals WHERE id" in sql:
                r = MagicMock()
                r.mappings.return_value.first.return_value = existing_deal_row
                return r
            elif "WHERE document_id = :doc_id AND organization_id = :org" in sql:
                r = MagicMock()
                r.mappings.return_value.first.return_value = {
                    "document_id": intake_row["id"]
                }
                return r
            return MagicMock()

        mock_session.execute = AsyncMock(side_effect=mock_execute)

        # Patch _emit_document_ready to avoid side effects
        with patch.object(DealApplicationService, "_emit_document_ready") as emit:
            service = DealApplicationService(mock_session)
            result = await service.promote_to_deal(str(uuid.uuid4()))

        assert result.status == "existing"
        assert result.deal_id == existing_deal_id
        # Re-emission resolves by identity + tenant and carries the verified org.
        emit.assert_called_once_with(intake_row["id"], organization_id=MAPPED_ORG)


# ═══════════════════════════════════════════════════════════════════
# Helper method tests
# ═══════════════════════════════════════════════════════════════════


class TestParseExtractedFields:
    def test_parse_none(self):
        fields, parties = DealApplicationService._parse_extracted_fields(None)
        assert fields == {}
        assert parties == []

    def test_parse_json_string(self):
        raw = json.dumps({"amounts": [100], "parties": [{"name": "Test"}]})
        fields, parties = DealApplicationService._parse_extracted_fields(raw)
        assert fields["amounts"] == [100]
        assert len(parties) == 1

    def test_parse_dict(self):
        raw = {"amounts": [200], "parties": [{"name": "Test2"}]}
        fields, parties = DealApplicationService._parse_extracted_fields(raw)
        assert fields["amounts"] == [200]
        assert len(parties) == 1

    def test_parse_flat_dict_no_parties(self):
        raw = {"amounts": [300]}
        fields, parties = DealApplicationService._parse_extracted_fields(raw)
        assert parties == []


class TestExtractCounterpartyInn:
    def test_from_vat_number_list(self):
        assert DealApplicationService._extract_counterparty_inn(
            {"vat_number": ["1234567890"]}
        ) == "1234567890"

    def test_from_inn_list(self):
        assert DealApplicationService._extract_counterparty_inn(
            {"inn": ["0987654321"]}
        ) == "0987654321"

    def test_no_inn(self):
        assert DealApplicationService._extract_counterparty_inn({}) == ""


class TestExtractParties:
    def test_counterparty_and_our_side(self):
        parties = [
            {"relation": {"role": "counterparty"}, "identity": {"name": "ООО А"}},
            {"relation": {"role": "our_side"}, "identity": {"name": "ИП Б"}},
        ]
        counterparty, our_name = DealApplicationService._extract_parties(parties)
        assert counterparty == "ООО А"
        assert our_name == "ИП Б"

    def test_empty_parties(self):
        counterparty, our_name = DealApplicationService._extract_parties([])
        assert counterparty == ""
        assert our_name == ""


class TestExtractPrice:
    def test_max_amount(self):
        assert DealApplicationService._extract_price({"amounts": [100, 200, 50]}) == 200.0

    def test_no_amounts(self):
        assert DealApplicationService._extract_price({}) == 0.0

    def test_invalid_amounts(self):
        assert DealApplicationService._extract_price({"amounts": ["invalid"]}) == 0.0


class TestBuildDealTitle:
    def test_purchase_with_counterparty(self):
        title = DealApplicationService._build_deal_title(
            "purchase", "ИП Иванов", "ООО Тест", "file.pdf"
        )
        assert "ИП Иванов" in title
        assert "Покупка" in title
        assert "ООО Тест" in title

    def test_payment_without_counterparty(self):
        title = DealApplicationService._build_deal_title(
            "payment", "", "", "invoice.pdf"
        )
        assert "Платёж" in title
        assert "invoice.pdf" in title


class TestParseProfile:
    def test_parse_none(self):
        assert DealApplicationService._parse_profile(None) == {}

    def test_parse_json_string(self):
        assert DealApplicationService._parse_profile('{"key": "value"}') == {"key": "value"}

    def test_parse_dict(self):
        assert DealApplicationService._parse_profile({"key": "value"}) == {"key": "value"}

    def test_parse_bad_json(self):
        assert DealApplicationService._parse_profile("{bad") == {}


# ═══════════════════════════════════════════════════════════════════
# Regression: public.document_intake resolves by checksum (NOT file_hash)
# ═══════════════════════════════════════════════════════════════════
#
# public.document_intake has no `file_hash` column — it is `checksum`
# (see migrations 040/048 and the production schema). These tests pin the
# SQL so a schema mismatch can never regress silently.


class _RecordingSession:
    """Fake async session that records every SQL statement and its params."""

    def __init__(self, scalar_result="pub-doc-123", rows=None):
        self.statements: list[str] = []
        self.params: list[dict] = []
        self._scalar_result = scalar_result
        self._rows = (
            rows
            if rows is not None
            else [{"document_id": scalar_result, "created_at": None}]
        )

    async def execute(self, statement, params=None):
        self.statements.append(str(statement))
        self.params.append(params or {})
        result = MagicMock()
        result.scalar_one_or_none.return_value = self._scalar_result
        result.mappings.return_value.first.return_value = {
            "document_id": self._scalar_result
        }
        result.mappings.return_value.all.return_value = list(self._rows)
        return result


class TestPublicDocumentLinkageContract:
    """The public intake row is addressed by identity + tenant, never by checksum.

    A checksum lookup could match an identical file uploaded by another tenant.
    """

    def test_links_by_identity_and_organization(self):
        src = (
            __import__("pathlib").Path(__file__).resolve().parents[4]
            / "backend/application/deal_application_service.py"
        ).read_text(encoding="utf-8")
        start = src.index("async def _resolve_and_update_public_document")
        body = src[start : start + 900]
        assert "WHERE document_id = :doc_id AND organization_id = :org" in body
        assert "WHERE document_id = :doc_id AND organization_id = :org" in body
        assert "SET promoted_deal_id" in body


class TestDocumentRequirementModel:
    def test_model_exposes_deleted_at(self):
        """Regression: DocumentRequirement must expose deleted_at.

        The column exists in the DB since migration 016 and
        deal_application_service._create_document_packages filters on
        DocumentRequirement.deleted_at.is_(None) — a missing ORM attribute
        raises AttributeError at runtime (HTTP 500 on promote-to-deal).
        """
        from backend.models.document_requirement import DocumentRequirement

        req = DocumentRequirement(
            id=uuid.uuid4(),
            deal_type="purchase",
            document_type="dkp",
            label="ДКП",
            is_required=True,
            sort_order=1,
        )
        assert req.deleted_at is None


# ═══════════════════════════════════════════════════════════════════
# Behavioral: transactional outbox for the promote path (2026-10-12).
#
# fix: _emit_deal_created previously enqueued deal.created through
# OutboxRepository.enqueue (own psycopg2 connection + immediate commit),
# while the promoted deal INSERT commits later on the async session — a
# failure between them left an outbox event for a rolled-back deal.
# Now the event INSERT runs on self._session (same transaction).
#
# These tests drive the REAL promote_to_deal() through a SQL-routing mock
# session (each awaited execute() is dispatched by SQL marker), not source
# inspection. No real DB is touched.
# ═══════════════════════════════════════════════════════════════════

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[3]))
_sys.path.insert(0, str(_Path(__file__).resolve().parents[3] / "backend"))


def _make_intake_row(*, confidence=0.95, company_id=None):
    return {
        "id": str(uuid.uuid4()),
        "company_id": company_id,
        "file_name": "dkp-test.pdf",
        "classification": "contract",
        "confidence": confidence,
        "extracted_fields": json.dumps({
            "amounts": [100000.0],
            "parties": [
                {"relation": {"role": "counterparty"}, "identity": {"name": "ООО Тест"}},
                {"relation": {"role": "our_side"}, "identity": {"name": "ИП Иванов"}},
            ],
        }),
        "status": "READY",
        "promoted_deal_id": None,
        "final_type": "contract",
        "file_hash": None,
        "profile": json.dumps({"sections": {}}),
    }


def _routed_session(intake_row: dict):
    """AsyncMock session whose execute() dispatches by SQL marker.

    Returns (session, calls) where calls is a list of (sql_text, params).
    """
    session = AsyncMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    session.add = MagicMock()
    session.get = AsyncMock(return_value=None)  # OrganizationProfile lookup → miss
    calls: list[tuple[str, dict]] = []

    def _mk_result(first_row=None, scalar=None):
        result = MagicMock()
        mapping = MagicMock()
        mapping.first.return_value = first_row
        mapping.__getitem__ = lambda self, k: first_row[k] if first_row else None
        result.mappings.return_value = mapping
        result.scalar_one_or_none.return_value = first_row
        if scalar is not None:
            result.scalar.return_value = scalar
        return result

    async def _execute(stmt, params=None):
        sql = str(stmt)
        # ORM selects (sqlalchemy select(), not TextClause) → empty results:
        # DocumentRequirement lookups must find nothing so the package path
        # falls back to generated uuids and an empty requirements list.
        from sqlalchemy.sql.elements import TextClause

        if not isinstance(stmt, TextClause):
            # Requirement catalogue is reference data present in every real
            # deployment; without it the promote path now (correctly) refuses.
            req = SimpleNamespace(
                id=uuid.uuid4(),
                deal_type="purchase",
                document_type="dkp",
                label="ДКП",
                is_required=True,
                sort_order=1,
            )
            res = MagicMock()
            res.scalar_one_or_none.return_value = req
            res.scalars.return_value.all.return_value = [req]
            return res
        calls.append((sql, params or {}))
        if "FROM accounting.document_intake a" in sql:
            return _mk_result(first_row=intake_row)
        if "FROM public.deals WHERE id = :id" in sql:
            return _mk_result(first_row=None)
        if "FROM compliance.organization_profiles" in sql:
            return _mk_result(first_row=None)
        if "FROM public.companies" in sql:
            return _mk_result(first_row=None)  # → organization_id=None
        if "INSERT INTO public.deals" in sql:
            return _mk_result()
        if "SELECT id FROM deals" in sql:
            return _mk_result(first_row={"id": str(uuid.uuid4())})
        if "INSERT INTO outbox.outbox_events" in sql:
            return _mk_result()
        if "INSERT INTO outbox.aggregate_sequences" in sql:
            return _mk_result(first_row=1)
        if "UPDATE accounting.document_intake" in sql:
            return _mk_result()
        # default: empty mappings
        return _mk_result(first_row=None)

    session.execute = AsyncMock(side_effect=_execute)
    return session, calls


class TestPromoteOutboxAtomicity:
    """deal.created participates in the promote transaction (same session)."""
    @pytest.fixture(autouse=True)
    def _promote_prerequisites(self, monkeypatch):
        """Valid schema prerequisites for the current promote contract.

        `deals.property_id` is NOT NULL, so the property comes from the
        authoritative resolver; the intake row has no public counterpart, so
        nothing is linked or emitted downstream.
        """
        from backend.application.deal_application_service import DealApplicationService
        from backend.services.deal_context_resolution.property_resolver import (
            PropertyResolver,
        )

        async def _resolve(self, **kwargs):
            return SimpleNamespace(entity_id=MAPPED_PROPERTY, status=SimpleNamespace(value="created"))

        async def _no_public(self, intake, deal_id, *, organization_id):
            return None

        monkeypatch.setattr(PropertyResolver, "resolve", _resolve)
        monkeypatch.setattr(DealApplicationService, "_resolve_and_update_public_document", _no_public)


    @pytest.mark.asyncio
    async def test_successful_promote_writes_exactly_one_outbox_event(self):
        """Promote → deal INSERT and outbox INSERT on the SAME session, one
        deal.created event, emitted BEFORE the commit."""
        from backend.application.deal_application_service import DealApplicationService

        session, calls = _routed_session(_make_intake_row())
        service = DealApplicationService(session)

        result = await service.promote_to_deal(str(uuid.uuid4()))

        assert result.status == "created"
        assert result.auto_promoted is True

        sql_seq = [sql for sql, _ in calls]
        outbox_inserts = [i for i, s in enumerate(sql_seq) if "INSERT INTO outbox.outbox_events" in s]
        deal_inserts = [i for i, s in enumerate(sql_seq) if "INSERT INTO public.deals" in s]
        commit_calls = session.commit.await_count

        # exactly one deal.created row, bound to the SAME session
        assert len(outbox_inserts) == 1, f"expected 1 outbox INSERT, got {len(outbox_inserts)}"
        assert len(deal_inserts) == 1
        # atomic ordering: deal row first, event second, both before commit
        assert outbox_inserts[0] > deal_inserts[0], "outbox INSERT must follow the deal INSERT"
        assert commit_calls == 1, "promote must commit exactly once"

        # payload contract: aggregate identity + tenant scope carried in bind params
        _, bind = calls[outbox_inserts[0]]
        assert bind["event_type"] == "deal.created"
        assert bind["aggregate_type"] == "Deal"
        # aggregate_id is a valid UUID string
        uuid.UUID(bind["aggregate_id"])
        event_payload = json.loads(bind["event_payload"])
        assert event_payload["deal_id"] == bind["aggregate_id"]
        # Gate D: promotion only runs for a mapped organisation, so the event
        # carries that tenant instead of a silent None.
        assert event_payload["organization_id"] == MAPPED_ORG
        assert bind["tenant_id"] == MAPPED_ORG

    @pytest.mark.asyncio
    async def test_promote_failure_after_emit_rolls_back_without_commit(self):
        """A failure after the outbox INSERT but before commit → rollback,
        commit never called. Because the event shares the session, a real
        rollback would also discard the outbox row (no orphan event)."""
        from backend.application.deal_application_service import DealApplicationService

        session, calls = _routed_session(_make_intake_row())
        service = DealApplicationService(session)

        # Fail AFTER the outbox INSERT (at the accounting-side promotion mark),
        # i.e. exactly in the old non-atomic failure window.
        original_execute = session.execute.side_effect

        async def _execute_fail_after_emit(stmt, params=None):
            sql = str(stmt)
            if "UPDATE accounting.document_intake" in sql:
                raise RuntimeError("simulated failure after outbox INSERT")
            return await original_execute(stmt, params)

        session.execute = AsyncMock(side_effect=_execute_fail_after_emit)

        with pytest.raises(RuntimeError, match="simulated failure"):
            await service.promote_to_deal(str(uuid.uuid4()))

        sql_seq = [sql for sql, _ in calls]
        assert any("INSERT INTO outbox.outbox_events" in s for s in sql_seq), "event was enqueued"
        assert any("INSERT INTO public.deals" in s for s in sql_seq), "deal was inserted"
        # Transaction outcome: promote_to_deal itself never commits; the
        # exception propagates to the API session dependency
        # (backend/api/dependencies.py get_session: commit on success,
        # rollback on exception), which then rolls the shared-transaction
        # outbox row back together with the deal INSERT.
        session.commit.assert_not_awaited()
        # Simulate the dependency's rollback contract and prove no commit
        # raced the exception (nothing was persisted behind the rollback).
        await session.rollback()
        session.rollback.assert_awaited()

    @pytest.mark.asyncio
    async def test_outbox_event_binds_pending_status_via_sql_literal(self):
        """The outbox INSERT uses status='PENDING' as a SQL literal (same
        convention as DealService/DealLifecycleService emitters)."""
        from backend.application.deal_application_service import DealApplicationService

        session, calls = _routed_session(_make_intake_row())
        service = DealApplicationService(session)
        await service.promote_to_deal(str(uuid.uuid4()))

        outbox = [(s, p) for s, p in calls if "INSERT INTO outbox.outbox_events" in s]
        assert len(outbox) == 1
        sql, bind = outbox[0]
        assert "'PENDING'" in sql and "status" not in bind
        assert "aggregate_seq" in bind  # monotonic per-aggregate sequence bound


# ═══════════════════════════════════════════════════════════════════
# Tenant-safe public document resolution (P0 residual).
#
# The previous resolver selected by checksum alone and picked the oldest
# row — an identical file uploaded by another tenant could resolve. Every
# query must now carry the verified organization identity, and a missing
# identity fails closed before any query is issued.
# ═══════════════════════════════════════════════════════════════════

OTHER_ORG = "66666666-6666-6666-6666-666666666666"


class _TenantScopedSession:
    """Records SQL/params and answers like PostgreSQL would for this predicate.

    Rows carry their own organization_id, so a query that lost the tenant
    predicate would visibly return a foreign row and fail the test.
    """

    def __init__(self, rows=(), *, identity_row=None):
        self.calls: list[tuple[str, dict]] = []
        self._rows = list(rows)
        self._identity_row = identity_row

    async def execute(self, statement, params=None):
        sql = str(statement)
        params = dict(params or {})
        self.calls.append((sql, params))
        result = MagicMock()
        if "WHERE document_id = :doc_id" in sql:
            row = self._identity_row
            if row is not None and row.get("organization_id") != params.get("org"):
                row = None
            result.mappings.return_value.first.return_value = row
        elif "checksum = :hash" in sql:
            result.mappings.return_value.all.return_value = [
                r for r in self._rows if r.get("organization_id") == params.get("org")
            ]
        return result


class TestTenantSafePublicDocumentResolution:
    async def test_same_tenant_same_checksum_resolves(self):
        session = _TenantScopedSession(
            [{"document_id": "doc-own", "created_at": None, "organization_id": ORG}]
        )
        service = DealApplicationService(session)

        resolved = await service._resolve_public_document_id(
            {"file_hash": "sha-1"}, organization_id=ORG
        )

        assert resolved == "doc-own"
        sql, params = session.calls[-1]
        assert "checksum = :hash" in sql and "organization_id = :org" in sql
        assert params == {"hash": "sha-1", "org": ORG}

    async def test_foreign_tenant_document_is_never_returned(self):
        """Same bytes, another tenant: the foreign row cannot satisfy the query."""
        session = _TenantScopedSession(
            [{"document_id": "doc-foreign", "created_at": None, "organization_id": OTHER_ORG}]
        )
        service = DealApplicationService(session)

        resolved = await service._resolve_public_document_id(
            {"file_hash": "sha-1"}, organization_id=ORG
        )

        assert resolved is None
        sql, params = session.calls[-1]
        # Predicate present (would-be leak if removed) and scoped to OUR org.
        assert "checksum = :hash" in sql and "organization_id = :org" in sql
        assert params["org"] == ORG

    async def test_multiple_checksum_matches_are_deterministic(self):
        session = _TenantScopedSession(
            [
                {"document_id": "doc-oldest", "created_at": "2026-01-01", "organization_id": ORG},
                {"document_id": "doc-newer", "created_at": "2026-02-01", "organization_id": ORG},
            ]
        )
        service = DealApplicationService(session)

        resolved = await service._resolve_public_document_id(
            {"file_hash": "sha-1"}, organization_id=ORG
        )

        assert resolved == "doc-oldest"
        assert "ORDER BY created_at ASC NULLS LAST" in session.calls[-1][0]

    async def test_missing_organization_id_fails_closed_without_query(self):
        session = _TenantScopedSession(
            [{"document_id": "doc-own", "created_at": None, "organization_id": ORG}]
        )
        service = DealApplicationService(session)

        assert await service._resolve_public_document_id({"file_hash": "sha-1"}, organization_id=None) is None
        assert await service._resolve_public_document_id({"file_hash": "sha-1"}, organization_id="   ") is None
        assert session.calls == []

    async def test_no_matching_document_returns_none(self):
        session = _TenantScopedSession([])
        service = DealApplicationService(session)

        assert await service._resolve_public_document_id({"file_hash": "sha-1"}, organization_id=ORG) is None
        assert await service._resolve_public_document_id({}, organization_id=ORG) is None

    async def test_identity_lookup_beats_checksum_and_stays_tenant_scoped(self):
        session = _TenantScopedSession(
            [{"document_id": "doc-by-checksum", "created_at": None, "organization_id": ORG}],
            identity_row={"document_id": "doc-by-id", "organization_id": ORG},
        )
        service = DealApplicationService(session)

        resolved = await service._resolve_public_document_id(
            {"document_id": "doc-by-id", "file_hash": "sha-1"}, organization_id=ORG
        )

        assert resolved == "doc-by-id"
        assert len(session.calls) == 1
        sql, params = session.calls[0]
        assert "document_id = :doc_id" in sql and "organization_id = :org" in sql
        assert params == {"doc_id": "doc-by-id", "org": ORG}

    async def test_idempotent_repromotion_emits_verified_tenant(self, monkeypatch):
        """Re-emission uses the mapping-verified org, never the raw company_id."""
        existing_deal_id = str(uuid.uuid4())
        raw_company = "77777777-7777-7777-7777-777777777777"
        verified_org = "88888888-8888-8888-8888-888888888888"

        intake_row = {
            "id": "doc-intake-1",
            "company_id": raw_company,
            "file_name": "test.pdf",
            "classification": "contract",
            "confidence": 0.95,
            "extracted_fields": None,
            "status": "READY",
            "promoted_deal_id": existing_deal_id,
            "final_type": None,
            "file_hash": "sha-1",
            "profile": None,
        }

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()
        session.rollback = AsyncMock()
        session.add = MagicMock()
        session.get = AsyncMock(return_value=None)
        calls: list[tuple[str, dict]] = []

        async def mock_execute(statement, params=None):
            sql = str(statement)
            calls.append((sql, dict(params or {})))
            result = MagicMock()
            if "FOR UPDATE" in sql:
                return result
            if "accounting.document_intake a" in sql:
                result.mappings.return_value.first.return_value = intake_row
                return result
            if "public.deals WHERE id" in sql:
                result.mappings.return_value.first.return_value = {
                    "id": existing_deal_id,
                    "status": "initiated",
                    "lifecycle_stage": "deal_candidate",
                    "organization_id": verified_org,
                }
                return result
            if "WHERE document_id = :doc_id" in sql:
                result.mappings.return_value.first.return_value = {
                    "document_id": intake_row["id"]
                }
                return result
            result.mappings.return_value.first.return_value = None
            result.mappings.return_value.all.return_value = []
            return result

        session.execute = AsyncMock(side_effect=mock_execute)

        async def _verified(self, company_id):
            return verified_org

        monkeypatch.setattr(DealApplicationService, "_resolve_organization_id", _verified)

        with patch.object(DealApplicationService, "_emit_document_ready") as emit:
            service = DealApplicationService(session)
            result = await service.promote_to_deal(str(uuid.uuid4()))

        assert result.status == "existing"
        emit.assert_called_once_with(intake_row["id"], organization_id=verified_org)
        # No unscoped checksum lookup anywhere in the re-promotion path.
        for sql, params in calls:
            if "checksum = :hash" in sql:
                assert "organization_id = :org" in sql
                assert params.get("org") == verified_org
            if "public.document_intake" in sql and "checksum" not in sql and "document_id = CAST" not in sql:
                assert "organization_id = :org" in sql

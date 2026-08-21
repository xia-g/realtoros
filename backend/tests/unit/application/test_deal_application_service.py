"""B4 Phase 1: Tests for DealApplicationService.

Tests the application service layer — business logic extracted from API routes.
All tests use mocked SQLAlchemy session; no real DB connection needed.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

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
            "start_date": "2024-01-01",
            "end_date": None,
            "closing_date": None,
            "source": "ocr_ingestion",
            "notes": None,
            "created_by": str(uuid.uuid4()),
            "organization_id": None,
            "created_at": "2024-01-01T00:00:00",
            "updated_at": "2024-01-01T00:00:00",
        }
        mock_result = MagicMock()
        mock_result.mappings.return_value.first.return_value = mock_row
        mock_session.execute.return_value = mock_result

        result = await service.get_deal(str(uuid.uuid4()))
        assert isinstance(result, DealResponse)
        assert result.deal_type == "purchase"

    async def test_raises_not_found(self, service, mock_session):
        mock_result = MagicMock()
        mock_result.mappings.return_value.first.return_value = None
        mock_session.execute.return_value = mock_result

        with pytest.raises(NotFoundError):
            await service.get_deal(str(uuid.uuid4()))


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
            "start_date": "2024-01-01",
            "end_date": None,
            "closing_date": None,
            "source": None,
            "notes": None,
            "created_by": str(uuid.uuid4()),
            "organization_id": None,
            "created_at": "2024-01-01T00:00:00",
            "updated_at": "2024-01-01T00:00:00",
        }
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = [mock_row]
        mock_session.execute.return_value = mock_result

        result = await service.list_deals(DealFilters())
        assert len(result) == 1
        assert isinstance(result[0], DealResponse)

    async def test_filters_status(self, service, mock_session):
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = []
        mock_session.execute.return_value = mock_result

        result = await service.list_deals(DealFilters(status="initiated"))
        assert len(result) == 0
        # Verify the SQL includes the status filter
        call_args = mock_session.execute.call_args[0][0]
        assert "d.status" in str(call_args)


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

        result = await service.get_timeline(str(uuid.uuid4()))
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

        result = await service.get_requirements(str(uuid.uuid4()))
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

        async def mock_execute(*args, **kwargs):
            # Different queries get different results
            sql = str(kwargs.get("statement", args[0] if args else ""))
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
            elif "SELECT document_id FROM public.document_intake WHERE checksum" in sql:
                r = MagicMock()
                r.mappings.return_value.first.return_value = {
                    "document_id": str(uuid.uuid4())
                }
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

    async def test_creates_deal_on_auto_promote(self, mock_session):
        """Auto-promotion when confidence >= 0.90."""
        self._mock_intake(mock_session, confidence=0.95)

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
            elif "SELECT document_id FROM public.document_intake WHERE checksum" in sql:
                r = MagicMock()
                r.mappings.return_value.first.return_value = {
                    "document_id": str(uuid.uuid4())
                }
                return r
            return MagicMock()

        mock_session.execute = AsyncMock(side_effect=mock_execute)

        # Patch _emit_document_ready to avoid side effects
        with patch.object(DealApplicationService, "_emit_document_ready"):
            service = DealApplicationService(mock_session)
            result = await service.promote_to_deal(str(uuid.uuid4()))

        assert result.status == "existing"
        assert result.deal_id == existing_deal_id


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

    def __init__(self, scalar_result="pub-doc-123"):
        self.statements: list[str] = []
        self.params: list[dict] = []
        self._scalar_result = scalar_result

    async def execute(self, statement, params=None):
        self.statements.append(str(statement))
        self.params.append(params or {})
        result = MagicMock()
        result.scalar_one_or_none.return_value = self._scalar_result
        result.mappings.return_value.first.return_value = {
            "document_id": self._scalar_result
        }
        return result


class TestPublicDocumentResolutionUsesChecksum:
    def test_resolve_public_document_id_queries_checksum_not_file_hash(self):
        """_resolve_public_document_id must SELECT ... WHERE checksum."""
        session = _RecordingSession()
        service = DealApplicationService(session)  # type: ignore[arg-type]

        result = asyncio.run(
            service._resolve_public_document_id({"file_hash": "abc123"})
        )

        assert result == "pub-doc-123"
        assert len(session.statements) == 1
        sql = session.statements[0]
        assert "public.document_intake" in sql
        assert "checksum" in sql
        assert "file_hash" not in sql
        assert sql == (
            "SELECT document_id FROM public.document_intake WHERE checksum = :hash"
        )
        assert session.params[0] == {"hash": "abc123"}

    def test_resolve_and_update_public_document_queries_checksum_not_file_hash(
        self,
    ):
        """_resolve_and_update_public_document must SELECT by checksum and
        UPDATE public.document_intake with the resolved document_id."""
        session = _RecordingSession()
        service = DealApplicationService(session)  # type: ignore[arg-type]
        deal_id = str(uuid.uuid4())

        public_doc_id = asyncio.run(
            service._resolve_and_update_public_document(
                {"file_hash": "abc123"}, deal_id
            )
        )

        assert public_doc_id == "pub-doc-123"
        assert len(session.statements) == 2
        select_sql, update_sql = session.statements
        assert "public.document_intake" in select_sql
        assert "checksum" in select_sql
        assert "file_hash" not in select_sql
        assert select_sql == (
            "SELECT document_id FROM public.document_intake WHERE checksum = :hash"
        )
        assert session.params[0] == {"hash": "abc123"}
        assert update_sql.startswith("UPDATE public.document_intake")
        assert session.params[1] == {"deal_id": deal_id, "doc_id": "pub-doc-123"}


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

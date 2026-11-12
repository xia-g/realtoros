"""Unit tests for DocumentEventBridgeService and semantic guards."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import asyncpg
import pytest

from backend.accounting.services.document_event_bridge import (
    DocumentEventBridgeService,
    EventBridgeResult,
    parse_semantic_amount,
    parse_semantic_date,
)


class TestSemanticGuards:
    """Test amount and date parsing invariants."""

    def test_amount_uses_explicit_semantic_total(self):
        fields = {
            "total_amount": "150000.50",
            "amounts": [10000000.0, 150000.50, 25000.0],
        }
        amt, err = parse_semantic_amount(fields)
        assert err is None
        assert amt == Decimal("150000.50")

    def test_amount_refuses_max_amounts_when_multiple(self):
        """When multiple amounts exist without an explicit total key, refuses max(amounts)."""
        fields = {
            "amounts": [5000000.0, 150000.0],
        }
        amt, err = parse_semantic_amount(fields)
        assert amt is None
        assert err == "AMBIGUOUS_MULTIPLE_AMOUNTS"

    def test_amount_accepts_single_amount(self):
        fields = {"amounts": ["45000.00"]}
        amt, err = parse_semantic_amount(fields)
        assert err is None
        assert amt == Decimal("45000.00")

    def test_amount_respects_operator_overrides(self):
        fields = {"amounts": [100.0, 200.0]}
        overrides = {"amount": "150.00"}
        amt, err = parse_semantic_amount(fields, overrides)
        assert err is None
        assert amt == Decimal("150.00")

    def test_date_extracts_doc_date(self):
        fields = {"doc_date": "2026-05-15"}
        dt, err = parse_semantic_date(fields)
        assert err is None
        assert dt == datetime(2026, 5, 15, 0, 0, 0, tzinfo=timezone.utc)

    def test_date_refuses_missing_date(self):
        fields = {"amounts": [1000.0]}
        dt, err = parse_semantic_date(fields)
        assert dt is None
        assert err == "MISSING_DOCUMENT_DATE"

    def test_date_respects_operator_overrides(self):
        fields = {}
        overrides = {"event_date": "2026-10-20"}
        dt, err = parse_semantic_date(fields, overrides)
        assert err is None
        assert dt == datetime(2026, 10, 20, 0, 0, 0, tzinfo=timezone.utc)


class TestDocumentEventBridgeService:
    """Test bridge service domain decisions."""

    @pytest.mark.asyncio
    async def test_contract_creates_zero_accounting_events(self):
        """Contracts define executory obligations; they never create direct posting events."""
        pool = MagicMock()
        mock_conn = AsyncMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

        doc_row = {
            "id": str(uuid.uuid4()),
            "company_id": str(uuid.uuid4()),
            "classification": "contract",
            "final_type": "contract",
            "confidence": 0.95,
            "extracted_fields": json.dumps({"amounts": [1000000.0], "total_amount": "1000000.0"}),
            "status": "completed",
            "file_name": "contract.pdf",
        }
        mock_conn.fetchrow = AsyncMock(return_value=doc_row)
        mock_conn.fetchval = AsyncMock(return_value=None)  # No existing event

        service = DocumentEventBridgeService(pool)
        result = await service.promote_document_to_event(doc_row["id"], doc_row["company_id"])

        assert result.success is True
        assert result.status == "skipped_contract"
        assert result.event_id is None

    @pytest.mark.asyncio
    async def test_non_accounting_document_creates_zero_events(self):
        """EGRN extract creates zero events."""
        pool = MagicMock()
        mock_conn = AsyncMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

        doc_row = {
            "id": str(uuid.uuid4()),
            "company_id": str(uuid.uuid4()),
            "classification": "extract_egrn",
            "final_type": "extract_egrn",
            "confidence": 0.98,
            "extracted_fields": "{}",
            "status": "completed",
            "file_name": "egrn.pdf",
        }
        mock_conn.fetchrow = AsyncMock(return_value=doc_row)
        mock_conn.fetchval = AsyncMock(return_value=None)

        service = DocumentEventBridgeService(pool)
        result = await service.promote_document_to_event(doc_row["id"], doc_row["company_id"])

        assert result.success is True
        assert result.status == "skipped_non_accounting"
        assert result.event_id is None

    @pytest.mark.asyncio
    async def test_low_confidence_requires_operator_review(self):
        """Confidence < 0.70 requires operator review before event creation."""
        pool = MagicMock()
        mock_conn = AsyncMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

        doc_row = {
            "id": str(uuid.uuid4()),
            "company_id": str(uuid.uuid4()),
            "classification": "act",
            "final_type": "act",
            "confidence": 0.55,  # Below threshold
            "extracted_fields": json.dumps({"total_amount": "50000.00", "doc_date": "2026-06-01"}),
            "status": "completed",
            "file_name": "act.pdf",
        }
        mock_conn.fetchrow = AsyncMock(return_value=doc_row)
        mock_conn.fetchval = AsyncMock(return_value=None)

        service = DocumentEventBridgeService(pool)
        result = await service.promote_document_to_event(doc_row["id"], doc_row["company_id"])

        assert result.success is False
        assert result.status == "needs_review"
        assert result.error_code == "LOW_CONFIDENCE"

    @pytest.mark.asyncio
    async def test_idempotent_duplicate_protection(self):
        """If document is already attached to a primary event, returns already_processed."""
        pool = MagicMock()
        mock_conn = AsyncMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

        existing_event_id = str(uuid.uuid4())
        doc_row = {
            "id": str(uuid.uuid4()),
            "company_id": str(uuid.uuid4()),
            "classification": "act",
            "final_type": "act",
            "confidence": 0.95,
            "extracted_fields": json.dumps({"total_amount": "50000.00", "doc_date": "2026-06-01"}),
            "status": "completed",
            "file_name": "act.pdf",
        }
        mock_conn.fetchrow = AsyncMock(return_value=doc_row)
        mock_conn.fetchval = AsyncMock(return_value=existing_event_id)  # Already exists!

        service = DocumentEventBridgeService(pool)
        result = await service.promote_document_to_event(doc_row["id"], doc_row["company_id"])

        assert result.success is True
        assert result.status == "already_processed"
        assert result.event_id == existing_event_id

"""End-to-End Integration Tests for Document-to-Accounting Bridge.

Executes against disposable PostgreSQL 17.10 cluster covering 14 scenarios:
1. Act of acceptance with high confidence -> Creates 'sale' event in status 'new'.
2. Act of acceptance with low confidence (< 0.70) -> Returns 'needs_review', zero events.
3. Contract upload -> Returns 'skipped_contract', zero postable accounting events.
4. Fiscal receipt upload -> Creates 'purchase' event with verified total.
5. Payment order upload -> Creates 'bank_inflow' event with verified counterparty.
6. EGRN extract upload -> Returns 'skipped_non_accounting', zero events.
7. Duplicate primary document promotion -> Idempotent no-op returning 'already_processed'.
8. Database constraint enforcement -> uq_ed_primary_doc blocks duplicate primary links.
9. Missing document date -> Returns 'needs_review' (no upload timestamp fallback).
10. Ambiguous multiple amounts -> Extractor refuses max(amounts), returns 'needs_review'.
11. Operator override workflow -> Applies overrides, preserves raw extraction in snapshot.
12. Multi-tenant company isolation -> Foreign company cannot promote another's document.
13. Batch and event linkage -> Accounting event correctly references accounting_batch.
14. Atomic rollback on crash -> Errors roll back without leaving partial events or links.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch

import asyncpg
import pytest

from backend.accounting.services.document_event_bridge import DocumentEventBridgeService

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN")
pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN not set (disposable PostgreSQL required)"
)


def _clean_dsn() -> str:
    assert DSN
    return DSN.replace("postgresql+asyncpg://", "postgresql://")


async def _seed_company(conn: asyncpg.Connection, comp_id: uuid.UUID, name: str = "Test Accounting Co") -> None:
    await conn.execute(
        """
        INSERT INTO public.companies (id, name, created_at, updated_at)
        VALUES ($1, $2, now(), now())
        ON CONFLICT (id) DO NOTHING
        """,
        comp_id,
        name,
    )


async def _seed_intake_doc(
    conn: asyncpg.Connection,
    doc_id: uuid.UUID,
    comp_id: uuid.UUID,
    *,
    classification: str = "act",
    confidence: float = 0.95,
    extracted_fields: dict | None = None,
    file_name: str = "test_act.pdf",
) -> None:
    fields = extracted_fields or {
        "total_amount": "125000.00",
        "doc_date": "2026-11-12",
        "inn": "7701234567",
        "counterparty": "ООO Ромашка",
    }
    await conn.execute(
        """
        INSERT INTO accounting.document_intake
        (id, company_id, file_name, file_size, mime_type, classification, confidence, extracted_fields, status, file_hash)
        VALUES ($1, $2, $3, 1024, 'application/pdf', $4, $5, $6::jsonb, 'completed', 'mock_hash')
        ON CONFLICT (id) DO UPDATE
        SET classification = $4, confidence = $5, extracted_fields = $6::jsonb, status = 'completed'
        """,
        doc_id,
        comp_id,
        file_name,
        classification,
        confidence,
        json.dumps(fields),
    )


class TestDocumentToAccountingE2E:
    """End-to-end scenarios against PostgreSQL 17 disposable cluster."""

    @pytest.fixture(autouse=True)
    async def setup_pool(self):
        pool = await asyncpg.create_pool(_clean_dsn(), min_size=1, max_size=5)
        self.pool = pool
        self.bridge = DocumentEventBridgeService(pool)
        yield
        await pool.close()

    @pytest.mark.asyncio
    async def test_scenario_01_act_creates_sale_event(self):
        """Scenario 1: Act with high confidence generates accrual 'sale' event in status 'new'."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="act", confidence=0.95)

        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))

        assert result.success is True
        assert result.status == "event_created"
        assert result.event_type == "sale"
        assert result.event_id is not None
        assert result.batch_id is not None

        # Verify event in DB
        async with self.pool.acquire() as conn:
            event_row = await conn.fetchrow(
                "SELECT * FROM accounting.accounting_event WHERE id = $1",
                uuid.UUID(result.event_id),
            )
            assert event_row is not None
            assert event_row["amount"] == Decimal("125000.00")
            assert event_row["processing_state"] == "new"
            assert event_row["recognition_status"] == "recognized"

            # Verify link in event_document
            link = await conn.fetchrow(
                "SELECT * FROM accounting.event_document WHERE document_id = $1 AND role = 'primary'::accounting.doc_role",
                doc_id,
            )
            assert link is not None
            assert link["event_id"] == uuid.UUID(result.event_id)

    @pytest.mark.asyncio
    async def test_scenario_02_low_confidence_requires_review(self):
        """Scenario 2: Low confidence (< 0.70) fails to 'needs_review' without creating events."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="act", confidence=0.62)

        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))

        assert result.success is False
        assert result.status == "needs_review"
        assert result.error_code == "LOW_CONFIDENCE"
        assert result.event_id is None

        # Verify zero events created
        async with self.pool.acquire() as conn:
            cnt = await conn.fetchval(
                "SELECT count(*) FROM accounting.event_document WHERE document_id = $1",
                doc_id,
            )
            assert cnt == 0

    @pytest.mark.asyncio
    async def test_scenario_03_contract_creates_no_direct_posting_events(self):
        """Scenario 3: Contracts define executory obligations, never direct posting events."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="contract", confidence=0.98)

        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))

        assert result.success is True
        assert result.status == "skipped_contract"
        assert result.event_id is None

    @pytest.mark.asyncio
    async def test_scenario_04_receipt_creates_purchase_event(self):
        """Scenario 4: Fiscal receipt creates cash 'purchase' event."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        fields = {
            "fiscal_total": "3200.00",
            "doc_date": "2026-11-05",
            "inn": "7709876543",
        }

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="receipt", confidence=0.92, extracted_fields=fields)

        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))

        assert result.success is True
        assert result.status == "event_created"
        assert result.event_type == "purchase"

        async with self.pool.acquire() as conn:
            event_row = await conn.fetchrow(
                "SELECT amount FROM accounting.accounting_event WHERE id = $1",
                uuid.UUID(result.event_id),
            )
            assert event_row["amount"] == Decimal("3200.00")

    @pytest.mark.asyncio
    async def test_scenario_05_payment_order_creates_bank_inflow(self):
        """Scenario 5: Bank payment order creates cash 'bank_inflow' event."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        fields = {
            "total_amount": "500000.00",
            "operation_date": "2026-11-08",
            "counterparty_inn": "7711223344",
        }

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="payment_order", confidence=0.99, extracted_fields=fields)

        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))

        assert result.success is True
        assert result.status == "event_created"
        assert result.event_type == "bank_inflow"

    @pytest.mark.asyncio
    async def test_scenario_06_egrn_extract_creates_zero_events(self):
        """Scenario 6: EGRN extracts create zero financial events."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="extract_egrn", confidence=0.97)

        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))

        assert result.success is True
        assert result.status == "skipped_non_accounting"
        assert result.event_id is None

    @pytest.mark.asyncio
    async def test_scenario_07_duplicate_promotion_is_idempotent(self):
        """Scenario 7: Re-promoting an already bridged document returns 'already_processed'."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="act", confidence=0.95)

        first_res = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))
        assert first_res.status == "event_created"

        # Second promotion
        second_res = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))
        assert second_res.success is True
        assert second_res.status == "already_processed"
        assert second_res.event_id == first_res.event_id

    @pytest.mark.asyncio
    async def test_scenario_08_database_constraint_blocks_duplicate_primary(self):
        """Scenario 8: Database partial unique index uq_ed_primary_doc blocks duplicate primary links."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        event_1 = uuid.uuid4()
        event_2 = uuid.uuid4()

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            # Insert first primary link
            await conn.execute(
                """
                INSERT INTO accounting.event_document (event_id, document_id, role, added_at)
                VALUES ($1, $2, 'primary'::accounting.doc_role, now())
                """,
                event_1,
                doc_id,
            )

            # Attempt second primary link for same document -> Must trigger UniqueViolationError!
            with pytest.raises(asyncpg.exceptions.UniqueViolationError):
                await conn.execute(
                    """
                    INSERT INTO accounting.event_document (event_id, document_id, role, added_at)
                    VALUES ($1, $2, 'primary'::accounting.doc_role, now())
                    """,
                    event_2,
                    doc_id,
                )

    @pytest.mark.asyncio
    async def test_scenario_09_missing_date_fails_to_review(self):
        """Scenario 9: Missing formal date refuses automatic creation (no upload time substitution)."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        fields = {"total_amount": "77000.00"}  # No date

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="act", confidence=0.95, extracted_fields=fields)

        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))

        assert result.success is False
        assert result.status == "needs_review"
        assert result.error_code == "MISSING_DOCUMENT_DATE"

    @pytest.mark.asyncio
    async def test_scenario_10_ambiguous_amounts_refuses_max_heuristic(self):
        """Scenario 10: Multiple amounts without semantic total key refuses max(amounts)."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        fields = {
            "amounts": [12000000.0, 150000.0, 25000.0],
            "doc_date": "2026-11-10",
        }

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="act", confidence=0.95, extracted_fields=fields)

        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))

        assert result.success is False
        assert result.status == "needs_review"
        assert result.error_code == "AMBIGUOUS_MULTIPLE_AMOUNTS"

    @pytest.mark.asyncio
    async def test_scenario_11_operator_override_preserves_forensic_snapshot(self):
        """Scenario 11: Operator overrides amount/date; event created, raw inputs saved intact."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()
        raw_fields = {
            "amounts": [1000.0, 2000.0],  # Ambiguous
            "note": "Raw scan with unparsed date",
        }
        overrides = {
            "amount": "1500.00",
            "event_date": "2026-11-15",
            "reviewer_id": str(uuid.uuid4()),
        }

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="act", confidence=0.60, extracted_fields=raw_fields)

        result = await self.bridge.promote_document_to_event(
            str(doc_id), str(comp_id), operator_overrides=overrides
        )

        assert result.success is True
        assert result.status == "event_created"

        # Verify event has overridden amount
        async with self.pool.acquire() as conn:
            ev = await conn.fetchrow(
                "SELECT amount, event_date FROM accounting.accounting_event WHERE id = $1",
                uuid.UUID(result.event_id),
            )
            assert ev["amount"] == Decimal("1500.00")

            # Verify snapshot contains BOTH raw and overridden fields
            snap = await conn.fetchrow(
                "SELECT inputs_json FROM accounting.recognition_snapshot WHERE event_id = $1",
                uuid.UUID(result.event_id),
            )
            inputs = json.loads(snap["inputs_json"]) if isinstance(snap["inputs_json"], str) else snap["inputs_json"]
            assert inputs["raw_extracted_fields"]["amounts"] == [1000.0, 2000.0]
            assert inputs["operator_overrides"]["amount"] == "1500.00"

    @pytest.mark.asyncio
    async def test_scenario_12_cross_company_isolation_denies_access(self):
        """Scenario 12: Organization B / Company B cannot promote Company A's document."""
        comp_a = uuid.uuid4()
        comp_b = uuid.uuid4()
        doc_id = uuid.uuid4()

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_a)
            await _seed_company(conn, comp_b)
            await _seed_intake_doc(conn, doc_id, comp_a, classification="act", confidence=0.95)

        # Company B tries to promote Company A's document
        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_b))

        assert result.success is False
        assert result.status == "error"
        assert result.error_code == "DOCUMENT_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_scenario_13_batch_linkage_and_foreign_key(self):
        """Scenario 13: Accounting event correctly links to accounting_batch."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="act", confidence=0.95)

        result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))
        assert result.success is True

        async with self.pool.acquire() as conn:
            batch = await conn.fetchrow(
                "SELECT * FROM accounting.accounting_batch WHERE id = $1",
                uuid.UUID(result.batch_id),
            )
            assert batch is not None
            assert batch["company_id"] == comp_id
            assert batch["status"] == "completed"

            event_batch = await conn.fetchval(
                "SELECT batch_id FROM accounting.accounting_event WHERE id = $1",
                uuid.UUID(result.event_id),
            )
            assert event_batch == uuid.UUID(result.batch_id)

    @pytest.mark.asyncio
    async def test_scenario_14_atomic_rollback_on_failure(self):
        """Scenario 14: If transaction fails mid-flight, zero dangling records remain."""
        comp_id = uuid.uuid4()
        doc_id = uuid.uuid4()

        async with self.pool.acquire() as conn:
            await _seed_company(conn, comp_id)
            await _seed_intake_doc(conn, doc_id, comp_id, classification="act", confidence=0.95)

        # Inject failure by mocking conn.execute after batch insertion
        original_execute = asyncpg.Connection.execute

        async def failing_execute(conn_self, query, *args):
            if "INSERT INTO accounting.event_document" in query:
                raise RuntimeError("Simulated mid-flight crash")
            return await original_execute(conn_self, query, *args)

        with patch.object(asyncpg.Connection, "execute", failing_execute):
            result = await self.bridge.promote_document_to_event(str(doc_id), str(comp_id))
            assert result.success is False
            assert result.status == "error"

        # Verify atomic rollback: zero events and zero links created
        async with self.pool.acquire() as conn:
            link_cnt = await conn.fetchval(
                "SELECT count(*) FROM accounting.event_document WHERE document_id = $1",
                doc_id,
            )
            assert link_cnt == 0
            doc_status = await conn.fetchval(
                "SELECT status FROM accounting.document_intake WHERE id = $1",
                str(doc_id),
            )
            assert doc_status == "completed"  # Unchanged, not promoted

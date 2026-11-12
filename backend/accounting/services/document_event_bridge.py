"""Document-to-AccountingEvent Bridge Service.

Translates document intake records into formal Accounting Core v5 events:
1. Implements domain-accurate classification matrix:
   - Contracts: create planned obligations, NOT direct posting events.
   - Acts & UPD: create accrual 'sale' / 'purchase' events.
   - Receipts & Payment Orders: create cash events ('purchase', 'bank_inflow').
   - EGRN extracts & cadastral: non-accounting, create zero events.
2. Enforces semantic field extraction guards:
   - Refuses max(amounts) heuristic; requires explicit semantic totals.
   - Refuses upload timestamp; requires verified document date.
   - Enforces minimum OCR confidence threshold (0.70) unless human approved.
3. Database-enforced idempotency:
   - Anchored by unique constraint uq_ed_primary_doc on accounting.event_document.
   - Forensic immutability: stores raw inputs in recognition_snapshot while
     capturing operator overrides.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import asyncpg

logger = logging.getLogger(__name__)

#: Minimum OCR confidence required for automatic event creation
MIN_AUTO_CONFIDENCE = 0.70

#: Non-accounting documents that produce zero accounting events
NON_ACCOUNTING_CLASSES = {
    "extract_egrn",
    "cadastral_passport",
    "power_of_attorney",
    "identity_doc",
    "passport",
}

#: Executory agreements that create obligations but never direct posting events
CONTRACT_CLASSES = {
    "contract",
    "municipal_contract",
    "agreement",
}

#: Fulfillment documents (accrual)
FULFILLMENT_CLASSES = {
    "act": "sale",
    "act_of_transfer": "sale",
    "upd": "sale",
    "torb12": "purchase",
    "waybill": "purchase",
}

#: Cash movement documents
CASH_CLASSES = {
    "receipt": "purchase",
    "cash_voucher": "purchase",
    "payment_order": "bank_inflow",
    "bank_statement": "client_payment",
}


@dataclass(frozen=True)
class EventBridgeResult:
    """Outcome of bridging a document into the accounting event stream."""

    success: bool
    status: str  # 'event_created', 'already_processed', 'skipped_contract', 'skipped_non_accounting', 'needs_review', 'error'
    event_id: str | None = None
    event_type: str | None = None
    batch_id: str | None = None
    message: str = ""
    error_code: str | None = None


def parse_semantic_amount(fields: dict[str, Any], overrides: dict[str, Any] | None = None) -> tuple[Decimal | None, str | None]:
    """Extract total amount using semantic labels, strictly avoiding max(amounts)."""
    if overrides and "amount" in overrides:
        try:
            amt = Decimal(str(overrides["amount"]))
            if amt > 0:
                return amt, None
        except (InvalidOperation, TypeError, ValueError):
            return None, "INVALID_OVERRIDE_AMOUNT"

    # 1. Semantic total keys in priority order
    for key in ("total_amount", "act_sum", "fiscal_total", "amount_with_vat", "total", "sum"):
        val = fields.get(key)
        if val is not None:
            try:
                cleaned = str(val).replace(" ", "").replace(",", ".")
                amt = Decimal(cleaned)
                if amt > 0:
                    return amt, None
            except (InvalidOperation, ValueError):
                continue

    # 2. Check entities list
    amounts_list = fields.get("amounts") or fields.get("amount") or []
    if isinstance(amounts_list, (int, float, str, Decimal)):
        amounts_list = [amounts_list]

    if len(amounts_list) == 1:
        try:
            cleaned = str(amounts_list[0]).replace(" ", "").replace(",", ".")
            amt = Decimal(cleaned)
            if amt > 0:
                return amt, None
        except (InvalidOperation, ValueError):
            return None, "INVALID_AMOUNT_FORMAT"

    if len(amounts_list) > 1:
        # Multiple amounts without an explicit semantic total label: Ambiguous!
        # DO NOT take max(amounts) as it could be property price in an agency commission document.
        return None, "AMBIGUOUS_MULTIPLE_AMOUNTS"

    return None, "AMOUNT_NOT_FOUND"


def parse_semantic_date(fields: dict[str, Any], overrides: dict[str, Any] | None = None) -> tuple[datetime | None, str | None]:
    """Extract document date, strictly avoiding upload timestamps."""
    if overrides and "event_date" in overrides:
        raw = overrides["event_date"]
        if isinstance(raw, datetime):
            return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc), None
        if isinstance(raw, date):
            return datetime.combine(raw, datetime.min.time(), tzinfo=timezone.utc), None
        if isinstance(raw, str):
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc), None
            except ValueError:
                return None, "INVALID_OVERRIDE_DATE"

    # Search semantic date keys
    for key in ("doc_date", "act_date", "operation_date", "issue_date", "date"):
        val = fields.get(key)
        if not val:
            continue
        if isinstance(val, datetime):
            return val if val.tzinfo else val.replace(tzinfo=timezone.utc), None
        if isinstance(val, date):
            return datetime.combine(val, datetime.min.time(), tzinfo=timezone.utc), None
        if isinstance(val, str):
            # Try ISO format
            try:
                dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc), None
            except ValueError:
                pass
            # Try Russian date format DD.MM.YYYY
            parts = val.strip().split(".")
            if len(parts) == 3 and len(parts[2]) == 4:
                try:
                    d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
                    return datetime(y, m, d, 0, 0, 0, tzinfo=timezone.utc), None
                except ValueError:
                    pass

    # Dates list
    dates_list = fields.get("dates") or []
    if isinstance(dates_list, str):
        dates_list = [dates_list]
    if len(dates_list) == 1:
        parts = str(dates_list[0]).strip().split(".")
        if len(parts) == 3 and len(parts[2]) == 4:
            try:
                d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
                return datetime(y, m, d, 0, 0, 0, tzinfo=timezone.utc), None
            except ValueError:
                pass

    return None, "MISSING_DOCUMENT_DATE"


class DocumentEventBridgeService:
    """Bridge service connecting document intake to Accounting Core v5."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def promote_document_to_event(
        self,
        document_id: str,
        company_id: str,
        *,
        operator_overrides: dict[str, Any] | None = None,
    ) -> EventBridgeResult:
        """Promote an intake document into a formal accounting event."""
        # 1. Fetch document from accounting.document_intake
        async with self._pool.acquire() as conn:
            doc = await conn.fetchrow(
                """
                SELECT id, company_id, file_name, file_size, mime_type,
                       classification, final_type, confidence, extracted_fields,
                       status, created_at
                  FROM accounting.document_intake
                 WHERE id = $1 AND company_id = $2
                """,
                document_id,
                company_id,
            )

        if not doc:
            return EventBridgeResult(
                success=False,
                status="error",
                message=f"Document {document_id} not found for company {company_id}",
                error_code="DOCUMENT_NOT_FOUND",
            )

        classification = (doc["classification"] or doc["final_type"] or "unknown").lower()
        confidence = float(doc["confidence"] or 0.0)

        raw_fields = doc["extracted_fields"]
        if isinstance(raw_fields, str):
            try:
                fields = json.loads(raw_fields)
            except json.JSONDecodeError:
                fields = {}
        elif isinstance(raw_fields, dict):
            fields = raw_fields
        else:
            fields = {}

        # 2. Check if this document already has a primary event attached
        async with self._pool.acquire() as conn:
            existing = await conn.fetchval(
                """
                SELECT event_id::text
                  FROM accounting.event_document
                 WHERE document_id = $1 AND role = 'primary'::accounting.doc_role
                """,
                uuid.UUID(document_id),
            )
        if existing:
            return EventBridgeResult(
                success=True,
                status="already_processed",
                event_id=existing,
                message="Document is already attached to an accounting event",
            )

        # 3. Classification matrix evaluation
        if classification in NON_ACCOUNTING_CLASSES:
            return EventBridgeResult(
                success=True,
                status="skipped_non_accounting",
                message=f"Document type '{classification}' is asset/identity evidence; generates zero events",
            )

        if classification in CONTRACT_CLASSES:
            return EventBridgeResult(
                success=True,
                status="skipped_contract",
                message=f"Contract '{classification}' defines executory obligations; does not generate direct posting events",
            )

        event_type = FULFILLMENT_CLASSES.get(classification) or CASH_CLASSES.get(classification)
        if not event_type:
            return EventBridgeResult(
                success=False,
                status="needs_review",
                message=f"Unrecognized document type '{classification}' requires operator review",
                error_code="UNRECOGNIZED_DOCUMENT_TYPE",
            )

        # 4. Confidence gating
        if confidence < MIN_AUTO_CONFIDENCE and not operator_overrides:
            return EventBridgeResult(
                success=False,
                status="needs_review",
                message=f"Low OCR confidence ({confidence:.2f} < {MIN_AUTO_CONFIDENCE:.2f}) requires human review",
                error_code="LOW_CONFIDENCE",
            )

        # 5. Extract amount and date with semantic guards
        amount, amt_error = parse_semantic_amount(fields, operator_overrides)
        if amt_error or amount is None:
            return EventBridgeResult(
                success=False,
                status="needs_review",
                message=f"Cannot determine transaction amount: {amt_error}",
                error_code=amt_error,
            )

        event_date, date_error = parse_semantic_date(fields, operator_overrides)
        if date_error or event_date is None:
            return EventBridgeResult(
                success=False,
                status="needs_review",
                message=f"Cannot determine formal document date: {date_error}",
                error_code=date_error,
            )

        # 6. Extract counterparty info
        inn = fields.get("inn") or fields.get("counterparty_inn") or ""
        counterparty_name = fields.get("counterparty") or fields.get("counterparty_name") or ""
        if operator_overrides:
            inn = operator_overrides.get("inn") or operator_overrides.get("counterparty_inn") or inn
            counterparty_name = operator_overrides.get("counterparty_name") or counterparty_name

        # 7. Atomic transaction inserting batch, event, snapshot, and document link
        event_id = uuid.uuid4()
        batch_id = uuid.uuid4()
        comp_uuid = uuid.UUID(company_id)
        doc_uuid = uuid.UUID(document_id)

        # Compute deterministic fingerprint for the event
        fingerprint_raw = f"{company_id}:{event_type}:{amount}:{event_date.isoformat()}:{document_id}"
        event_fingerprint = hashlib.sha256(fingerprint_raw.encode("utf-8")).hexdigest()

        snapshot_payload = {
            "document_id": document_id,
            "classification": classification,
            "confidence": confidence,
            "raw_extracted_fields": fields,
            "operator_overrides": operator_overrides or {},
            "counterparty_inn": str(inn),
            "counterparty_name": str(counterparty_name),
            "bridged_at": datetime.now(timezone.utc).isoformat(),
        }

        async with self._pool.acquire() as conn:
            try:
                async with conn.transaction():
                    # A. Create Batch
                    await conn.execute(
                        """
                        INSERT INTO accounting.accounting_batch
                        (id, company_id, source, external_batch_key, status, created_at, started_at, completed_at)
                        VALUES ($1, $2, 'document_intake', $3, 'completed'::accounting.batch_status, now(), now(), now())
                        """,
                        batch_id,
                        comp_uuid,
                        f"doc_intake_{document_id}",
                    )

                    # B. Insert Accounting Event
                    await conn.execute(
                        """
                        INSERT INTO accounting.accounting_event
                        (id, company_id, batch_id, event_type, event_date, amount, currency,
                         source_system, source_type, source_id, event_fingerprint,
                         recognition_status, is_tax_relevant, requires_review, description,
                         version, is_current, decision_state, processing_state, created_at, updated_at)
                        VALUES
                        ($1, $2, $3, $4::accounting.event_type, $5, $6, 'RUB',
                         'document_intake', $7, $8, $9,
                         'recognized'::accounting.recognition_status, true, false, $10,
                         1, true, 'pending'::accounting.decision_state, 'new'::accounting.processing_state, now(), now())
                        """,
                        event_id,
                        comp_uuid,
                        batch_id,
                        event_type,
                        event_date,
                        amount,
                        classification,
                        document_id,
                        event_fingerprint,
                        f"Bridged from {classification} doc {doc.get('file_name', '')}".strip(),
                    )

                    # C. Insert Recognition Snapshot
                    await conn.execute(
                        """
                        INSERT INTO accounting.recognition_snapshot
                        (id, event_id, snapshot_version, inputs_json, created_at)
                        VALUES ($1, $2, 1, $3::jsonb, now())
                        """,
                        uuid.uuid4(),
                        event_id,
                        json.dumps(snapshot_payload),
                    )

                    # D. Attach Document Link with role 'primary' (Enforces uq_ed_primary_doc!)
                    await conn.execute(
                        """
                        INSERT INTO accounting.event_document
                        (event_id, document_id, role, added_at)
                        VALUES ($1, $2, 'primary'::accounting.doc_role, now())
                        """,
                        event_id,
                        doc_uuid,
                    )

                    # E. Update document status
                    await conn.execute(
                        """
                        UPDATE accounting.document_intake
                           SET status = 'promoted', events_created = events_created + 1
                         WHERE id = $1 AND company_id = $2
                        """,
                        doc_uuid,
                        comp_uuid,
                    )

                    await conn.execute(
                        """
                        UPDATE public.document_intake
                           SET pipeline_stage = 'accounting_event_created', updated_at = now()
                         WHERE document_id = $1
                        """,
                        document_id,
                    )

                logger.info(
                    "Document %s bridged to event %s (type=%s amount=%s)",
                    document_id[:8],
                    str(event_id)[:8],
                    event_type,
                    amount,
                )
                return EventBridgeResult(
                    success=True,
                    status="event_created",
                    event_id=str(event_id),
                    event_type=event_type,
                    batch_id=str(batch_id),
                    message=f"Event {event_id} created for document {document_id}",
                )

            except asyncpg.exceptions.UniqueViolationError:
                # Concurrent worker attached primary link first
                return EventBridgeResult(
                    success=True,
                    status="already_processed",
                    message="Document was concurrently attached to an accounting event",
                )
            except Exception as exc:
                logger.error("Failed to bridge document %s to accounting: %s", document_id, exc)
                return EventBridgeResult(
                    success=False,
                    status="error",
                    message=str(exc),
                    error_code="DB_ERROR",
                )

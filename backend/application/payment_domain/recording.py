"""PaymentRecordingService — атомарное проведение платежа и переклассификация.

Не классифицирует экономический смысл (это ``classify_payment``) и не считает
отчёты (это ``TaxProjection``): только запись слоёв 1–4 и идемпотентность.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.payment_domain.classification import (
    AssessmentDecision,
    classify_payment,
)
from backend.application.payment_domain.vattreatment import VATTreatmentService
from backend.platform.errors.base import DomainInvariantError

State = Literal["imported", "classified", "posted"]

_OUT_TYPES = {"expense", "supplier_payment", "refund"}
_OUTGOING_CREDIT_ACCOUNT = {"expense": "51", "supplier_payment": "51", "refund": "51"}
_INCOMING_CREDIT_ACCOUNT = {
    "commission_income": "90.01",
    "deposit_offset": "90.01",
    "principal_transit": "76",
    "supplier_payment": "76",
    "client_deposit": "76",
    "refund": "90.01",
    "expense": "76",
    "other": "76",
}
_INCOMING_DEBIT_ACCOUNT = "51"
_OUTGOING_DEBIT_ACCOUNT = {"expense": "26", "supplier_payment": "76", "refund": "76"}


@dataclass
class AllocationInput:
    amount: Decimal
    deal_id: UUID | None = None
    allocation_type: str | None = None
    contract_ref: str | None = None
    note: str | None = None


@dataclass
class PaymentInput:
    tenant_id: UUID
    actor_id: UUID
    amount: Decimal
    paid_at: date
    direction: str
    method: str
    payment_type: str
    source_type: str = "manual"
    source_line_id: str | None = None
    source_document_id: str | None = None
    contract_id: str | None = None
    counterparty_id: UUID | None = None
    related_payment_id: UUID | None = None
    description: str = ""
    allocations: list[AllocationInput] = field(default_factory=list)
    kkt_document_ref: str | None = None
    kkt_required: bool | None = None
    document_ref: str | None = None
    approved_treatment: str | None = None
    approved_tax_date: date | None = None
    approved_tax_basis: str | None = None
    debit_account: str | None = None
    credit_account: str | None = None
    vat_operation: str | None = None
    vat_acts_in_own_name: bool = False
    vat_counterparty_is_government_lessor: bool = False


@dataclass
class RecordingResult:
    payment_id: UUID
    state: State
    assessment_ids: list[UUID]
    ledger_entry_id: UUID | None
    duplicate: bool = False


class PaymentRecordingService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, payload: PaymentInput) -> RecordingResult:
        if payload.amount <= 0:
            raise DomainInvariantError("Сумма платежа должна быть положительной")
        allocations = payload.allocations or [
            AllocationInput(amount=payload.amount, allocation_type=payload.payment_type,
                            contract_ref=payload.contract_id)
        ]
        total = sum((Decimal(str(a.amount)) for a in allocations), Decimal("0"))
        if total != Decimal(str(payload.amount)):  # INV-1
            raise DomainInvariantError(
                f"INV-1: сумма аллокаций {total} != сумме платежа {payload.amount}"
            )
        for alloc in allocations:
            a_type = alloc.allocation_type or payload.payment_type
            expected_dir = "out" if a_type in _OUT_TYPES else "in"
            if payload.direction != expected_dir:  # INV-2
                raise DomainInvariantError(
                    f"INV-2: направление платежа {payload.direction} не соответствует типу {a_type}"
                )

        async with self._session.begin_nested():
            if payload.source_line_id is not None:
                existing = await self._session.execute(
                    text(
                        """
                        SELECT payment_id, recording_state FROM app.deal_payments
                         WHERE tenant_id = CAST(:tenant_id AS uuid)
                           AND source_document_id IS NOT DISTINCT FROM :doc
                           AND source_line_id = :line
                        """
                    ),
                    {"tenant_id": str(payload.tenant_id), "doc": payload.source_document_id,
                     "line": payload.source_line_id},
                )
                row = existing.mappings().first()
                if row is not None:  # INV-3 idempotent re-import
                    return RecordingResult(
                        payment_id=row["payment_id"], state=row["recording_state"],
                        assessment_ids=[], ledger_entry_id=None, duplicate=True,
                    )

            if payload.payment_type == "refund" or any(
                (a.allocation_type == "refund") for a in allocations
            ):
                await self._validate_refund(payload, allocations)

            payment_id = uuid4()
            await self._session.execute(
                text(
                    """
                    INSERT INTO app.deal_payments
                        (payment_id, tenant_id, amount, paid_at, direction, method, payment_type,
                         source_type, source_line_id, source_document_id, contract_id,
                         counterparty_id, related_payment_id, description, recording_state, created_by)
                    VALUES
                        (:payment_id, :tenant_id, :amount, :paid_at, :direction, :method, :payment_type,
                         :source_type, :source_line_id, :source_document_id, :contract_id,
                         :counterparty_id, :related_payment_id, :description, 'classified', :created_by)
                    """
                ),
                {
                    "payment_id": str(payment_id), "tenant_id": str(payload.tenant_id),
                    "amount": payload.amount, "paid_at": payload.paid_at,
                    "direction": payload.direction, "method": payload.method,
                    "payment_type": payload.payment_type, "source_type": payload.source_type,
                    "source_line_id": payload.source_line_id,
                    "source_document_id": payload.source_document_id,
                    "contract_id": payload.contract_id,
                    "counterparty_id": str(payload.counterparty_id) if payload.counterparty_id else None,
                    "related_payment_id": str(payload.related_payment_id) if payload.related_payment_id else None,
                    "description": payload.description, "created_by": str(payload.actor_id),
                },
            )

            assessment_ids: list[UUID] = []
            decisions: list[tuple[str, str, AssessmentDecision, Decimal]] = []
            for alloc in allocations:
                alloc_id = uuid4()
                a_type = alloc.allocation_type or payload.payment_type
                await self._session.execute(
                    text(
                        """
                        INSERT INTO app.payment_allocations
                            (allocation_id, tenant_id, payment_id, deal_id, allocation_type,
                             amount, contract_ref, note)
                        VALUES
                            (:allocation_id, :tenant_id, :payment_id, :deal_id, :allocation_type,
                             :amount, :contract_ref, :note)
                        """
                    ),
                    {
                        "allocation_id": str(alloc_id), "tenant_id": str(payload.tenant_id),
                        "payment_id": str(payment_id),
                        "deal_id": str(alloc.deal_id) if alloc.deal_id else None,
                        "allocation_type": a_type, "amount": alloc.amount,
                        "contract_ref": alloc.contract_ref or payload.contract_id,
                        "note": alloc.note,
                    },
                )
                contract_id = alloc.contract_ref or payload.contract_id
                decision = classify_payment(
                    payment_type=a_type, method=payload.method, paid_at=payload.paid_at,
                    contract_id=contract_id, kkt_document_ref=payload.kkt_document_ref,
                    kkt_required=payload.kkt_required, document_ref=payload.document_ref,
                )
                if payload.vat_operation:
                    vat = VATTreatmentService.classify(
                        operation=payload.vat_operation,
                        is_agent=bool(contract_id),
                        acts_in_own_name=payload.vat_acts_in_own_name,
                        counterparty_is_government_lessor=payload.vat_counterparty_is_government_lessor,
                        contract_basis=contract_id,
                    )
                    if vat.kind == "agent_161":
                        decision = AssessmentDecision("agent_vat_161", payload.paid_at, vat.basis)
                if payload.approved_treatment:
                    decision = AssessmentDecision(
                        payload.approved_treatment,
                        payload.approved_tax_date or payload.paid_at,
                        payload.approved_tax_basis or "Утверждено бухгалтером",
                    )
                assessment_id = uuid4()
                await self._insert_assessment(
                    assessment_id, payload.tenant_id, payment_id, alloc_id, decision,
                    payload.actor_id, payload.kkt_document_ref,
                )
                assessment_ids.append(assessment_id)
                decisions.append((str(alloc_id), a_type, decision, Decimal(str(alloc.amount))))

            pending = any(d.tax_treatment == "pending_confirmation" for _, _, d, _ in decisions)
            if pending:
                return RecordingResult(
                    payment_id=payment_id, state="classified",
                    assessment_ids=assessment_ids, ledger_entry_id=None,
                )

            entry_id = await self._post_entry(
                payload=payload, payment_id=payment_id, decisions=decisions,
                assessment_id=assessment_ids[0],
            )
            await self._session.execute(
                text("UPDATE app.deal_payments SET recording_state = 'posted', updated_at = clock_timestamp() WHERE payment_id = CAST(:id AS uuid)"),
                {"id": str(payment_id)},
            )
            return RecordingResult(
                payment_id=payment_id, state="posted",
                assessment_ids=assessment_ids, ledger_entry_id=entry_id,
            )

    async def _insert_assessment(
        self, assessment_id: UUID, tenant_id: UUID, payment_id: UUID,
        allocation_id: UUID | None, decision: AssessmentDecision, assessed_by: UUID,
        kkt_document_ref: str | None, replaces: UUID | None = None,
    ) -> None:
        await self._session.execute(
            text(
                """
                INSERT INTO app.payment_tax_assessments
                    (assessment_id, tenant_id, payment_id, allocation_id, tax_treatment,
                     tax_recognition_date, tax_basis, kkt_document_ref, status,
                     assessed_by, replaces_assessment_id)
                VALUES
                    (:assessment_id, :tenant_id, :payment_id, :allocation_id, :tax_treatment,
                     :tax_date, :tax_basis, :kkt, 'active', :assessed_by, :replaces)
                """
            ),
            {
                "assessment_id": str(assessment_id), "tenant_id": str(tenant_id),
                "payment_id": str(payment_id),
                "allocation_id": str(allocation_id) if allocation_id else None,
                "tax_treatment": decision.tax_treatment,
                "tax_date": decision.tax_recognition_date,
                "tax_basis": decision.tax_basis,
                "kkt": kkt_document_ref,
                "assessed_by": str(assessed_by),
                "replaces": str(replaces) if replaces else None,
            },
        )

    async def _validate_refund(
        self, payload: PaymentInput, allocations: list[AllocationInput]
    ) -> None:
        if not payload.related_payment_id:
            raise DomainInvariantError("INV-15: возврат без связи с исходным платежом")
        row = await self._session.execute(
            text(
                "SELECT amount, tenant_id FROM app.deal_payments WHERE payment_id = CAST(:id AS uuid)"
            ),
            {"id": str(payload.related_payment_id)},
        )
        original = row.mappings().first()
        if original is None or str(original["tenant_id"]) != str(payload.tenant_id):
            raise DomainInvariantError("INV-15: исходный платёж возврата не найден")
        returned = await self._session.execute(
            text(
                """
                SELECT COALESCE(SUM(amount), 0) AS total FROM app.deal_payments
                 WHERE related_payment_id = CAST(:id AS uuid) AND payment_type = 'refund'
                """
            ),
            {"id": str(payload.related_payment_id)},
        )
        already = Decimal(str(returned.scalar() or 0))
        if already + Decimal(str(payload.amount)) > Decimal(str(original["amount"])):  # INV-16
            raise DomainInvariantError("INV-16: сумма возвратов превышает исходный платёж")

    async def _post_entry(
        self, *, payload: PaymentInput, payment_id: UUID,
        decisions: list[tuple[str, str, AssessmentDecision, Decimal]],
        assessment_id: UUID, is_reversal: bool = False,
        reverses_entry_id: UUID | None = None,
    ) -> UUID:
        entry_id = uuid4()
        entry_date = payload.paid_at
        if isinstance(entry_date, date) and not isinstance(entry_date, datetime):
            entry_date = datetime.combine(entry_date, time.min, tzinfo=timezone.utc)
        if is_reversal:
            await self._session.execute(
                text(
                    """
                    INSERT INTO app.ledger_entries
                        (ledger_entry_id, tenant_id, entry_number, entry_date, description,
                         posted_by, is_reversal, reverses_entry_id, payment_id, tax_assessment_id)
                    VALUES
                        (:id, :tenant_id, :number, :entry_date, :description, :posted_by,
                         true, CAST(:reverses AS uuid), CAST(:payment_id AS uuid), CAST(:assessment_id AS uuid))
                    """
                ),
                {
                    "id": str(entry_id), "tenant_id": str(payload.tenant_id),
                    "number": f"PAY-REV-{payment_id.hex[:12].upper()}",
                    "entry_date": entry_date, "description": payload.description or "Сторно платежа",
                    "posted_by": str(payload.actor_id),
                    "reverses": str(reverses_entry_id),
                    "payment_id": str(payment_id), "assessment_id": str(assessment_id),
                },
            )
            await self._session.execute(
                text(
                    """
                    INSERT INTO app.posting_legs
                        (leg_id, ledger_entry_id, tenant_id, account_code, direction, amount)
                    SELECT gen_random_uuid(), CAST(:new_entry AS uuid), tenant_id, account_code,
                           CASE WHEN direction = 'DEBIT' THEN 'CREDIT' ELSE 'DEBIT' END,
                           amount
                      FROM app.posting_legs
                     WHERE ledger_entry_id = CAST(:old_entry AS uuid)
                    """
                ),
                {"new_entry": str(entry_id), "old_entry": str(reverses_entry_id)},
            )
            return entry_id

        await self._session.execute(
            text(
                """
                INSERT INTO app.ledger_entries
                    (ledger_entry_id, tenant_id, entry_number, entry_date, description,
                     posted_by, payment_id, tax_assessment_id)
                VALUES
                    (:id, :tenant_id, :number, :entry_date, :description, :posted_by,
                     CAST(:payment_id AS uuid), CAST(:assessment_id AS uuid))
                """
            ),
            {
                "id": str(entry_id), "tenant_id": str(payload.tenant_id),
                "number": f"PAY-{payment_id.hex[:12].upper()}",
                "entry_date": entry_date, "description": payload.description or payload.payment_type,
                "posted_by": str(payload.actor_id),
                "payment_id": str(payment_id), "assessment_id": str(assessment_id),
            },
        )
        legs: list[tuple[str, str, Decimal]] = []
        if payload.debit_account and payload.credit_account and len(decisions) == 1:
            total = sum((d[3] for d in decisions), Decimal("0"))
            if payload.direction == "out":
                legs = [
                    (payload.debit_account, "DEBIT", total),
                    (payload.credit_account, "CREDIT", total),
                ]
            else:
                legs = [
                    (payload.debit_account, "DEBIT", total),
                    (payload.credit_account, "CREDIT", total),
                ]
        for _alloc_id, a_type, _decision, amount in ([] if legs else decisions):
            if a_type in _OUT_TYPES:
                legs.append((_OUTGOING_DEBIT_ACCOUNT.get(a_type, "76"), "DEBIT", amount))
                legs.append((_OUTGOING_CREDIT_ACCOUNT.get(a_type, "51"), "CREDIT", amount))
            else:
                legs.append((_INCOMING_DEBIT_ACCOUNT, "DEBIT", amount))
                legs.append((_INCOMING_CREDIT_ACCOUNT.get(a_type, "76"), "CREDIT", amount))
        for account_code, direction, amount in legs:
            await self._session.execute(
                text(
                    """
                    INSERT INTO app.posting_legs
                        (leg_id, ledger_entry_id, tenant_id, account_code, direction, amount)
                    VALUES
                        (gen_random_uuid(), CAST(:entry_id AS uuid), CAST(:tenant_id AS uuid),
                         :account_code, :direction, :amount)
                    """
                ),
                {
                    "entry_id": str(entry_id), "tenant_id": str(payload.tenant_id),
                    "account_code": account_code, "direction": direction, "amount": amount,
                },
            )
        return entry_id

    async def close_commission(self, *, tenant_id: UUID, deal_id: UUID, actor_id: UUID) -> dict[str, Any]:
        """Закрытие комиссии сделки: повторное закрытие уже закрытой сделки запрещено (A7)."""
        async with self._session.begin_nested():
            row = await self._session.execute(
                text(
                    "SELECT deal_stage FROM app.deals "
                    "WHERE deal_id = CAST(:id AS uuid) AND tenant_id = CAST(:tenant_id AS uuid) "
                    "AND deleted_at IS NULL FOR UPDATE"
                ),
                {"id": str(deal_id), "tenant_id": str(tenant_id)},
            )
            stage = row.scalar()
            if stage is None:
                raise DomainInvariantError("Сделка не найдена")
            if stage == "COMPLETED":
                raise DomainInvariantError("A7: повторное закрытие комиссии по закрытой сделке запрещено")
            await self._session.execute(
                text(
                    "UPDATE app.deals SET deal_stage = 'COMPLETED', updated_at = clock_timestamp(), "
                    "updated_by = CAST(:actor AS uuid) "
                    "WHERE deal_id = CAST(:id AS uuid) AND tenant_id = CAST(:tenant_id AS uuid)"
                ),
                {"id": str(deal_id), "tenant_id": str(tenant_id), "actor": str(actor_id)},
            )
            return {"deal_id": deal_id, "deal_stage": "COMPLETED", "closed_by": actor_id}

    async def reclassify(
        self, *, tenant_id: UUID, payment_id: UUID, new_treatment: str,
        recognition_date: date, basis: str, decided_by: UUID, reason: str,
        kkt_document_ref: str | None = None,
    ) -> dict[str, Any]:
        """Переклассификация: старая квалификация → superseded, новая + событие + сторно."""
        if not reason or not basis:
            raise DomainInvariantError("Переклассификация требует причины и основания")
        async with self._session.begin_nested():
            row = await self._session.execute(
                text(
                    """
                    SELECT payment_id, amount, paid_at, direction, method, payment_type,
                           contract_id, counterparty_id, related_payment_id, description,
                           recording_state, created_by
                      FROM app.deal_payments
                     WHERE payment_id = CAST(:id AS uuid) AND tenant_id = CAST(:tenant_id AS uuid)
                    """
                ),
                {"id": str(payment_id), "tenant_id": str(tenant_id)},
            )
            payment = row.mappings().first()
            if payment is None:
                raise DomainInvariantError("Платёж не найден")
            old_row = await self._session.execute(
                text(
                    """
                    SELECT assessment_id, tax_treatment FROM app.payment_tax_assessments
                     WHERE payment_id = CAST(:id AS uuid) AND status = 'active'
                     ORDER BY assessed_at DESC LIMIT 1
                    """
                ),
                {"id": str(payment_id)},
            )
            old = old_row.mappings().first()
            old_id = old["assessment_id"] if old else None
            if old_id is not None:
                await self._session.execute(
                    text("UPDATE app.payment_tax_assessments SET status = 'superseded' WHERE assessment_id = CAST(:id AS uuid)"),
                    {"id": str(old_id)},
                )
            decision = AssessmentDecision(new_treatment, recognition_date, basis)
            new_id = uuid4()
            await self._insert_assessment(
                new_id, tenant_id, payment_id, None, decision, decided_by,
                kkt_document_ref, replaces=old_id,
            )
            correct: list[UUID] = []
            if payment["recording_state"] == "posted" and old is not None and old["tax_treatment"] != new_treatment:
                old_entries = await self._session.execute(
                    text(
                        """
                        SELECT ledger_entry_id FROM app.ledger_entries
                         WHERE payment_id = CAST(:id AS uuid)
                           AND is_reversal = false
                           AND NOT EXISTS (
                               SELECT 1 FROM app.ledger_entries r
                                WHERE r.reverses_entry_id = app.ledger_entries.ledger_entry_id)
                         ORDER BY created_at DESC LIMIT 1
                        """
                    ),
                    {"id": str(payment_id)},
                )
                old_entry = old_entries.scalar()
                if old_entry is not None:
                    payload = PaymentInput(
                        tenant_id=tenant_id, actor_id=decided_by, amount=Decimal(str(payment["amount"])),
                        paid_at=payment["paid_at"], direction=payment["direction"],
                        method=payment["method"], payment_type=payment["payment_type"],
                        description=f"Сторно: {reason}",
                    )
                    rev_id = await self._post_entry(
                        payload=payload, payment_id=payment_id,
                        decisions=[("", payment["payment_type"], decision, Decimal(str(payment["amount"])))],
                        assessment_id=new_id, is_reversal=True,
                        reverses_entry_id=old_entry,
                    )
                    correct.append(rev_id)
                    if new_treatment != "pending_confirmation":
                        new_entry = await self._post_entry(
                            payload=payload, payment_id=payment_id,
                            decisions=[("", payment["payment_type"], decision, Decimal(str(payment["amount"])))],
                            assessment_id=new_id,
                        )
                        correct.append(new_entry)
            event_id = uuid4()
            await self._session.execute(
                text(
                    """
                    INSERT INTO app.payment_reclassification_events
                        (event_id, tenant_id, payment_id, old_assessment_id, new_assessment_id,
                         reason, decided_by, corrected_entry_ids)
                    VALUES
                        (:event_id, :tenant_id, :payment_id, :old_id, :new_id,
                         :reason, :decided_by, :corrected)
                    """
                ),
                {
                    "event_id": str(event_id), "tenant_id": str(tenant_id),
                    "payment_id": str(payment_id),
                    "old_id": str(old_id) if old_id else None,
                    "new_id": str(new_id), "reason": reason,
                    "decided_by": str(decided_by),
                    "corrected": [str(e) for e in correct],
                },
            )
            if new_treatment != "pending_confirmation" and payment["recording_state"] == "classified":
                await self._session.execute(
                    text("UPDATE app.deal_payments SET recording_state = 'posted' WHERE payment_id = CAST(:id AS uuid)"),
                    {"id": str(payment_id)},
                )
            return {
                "event_id": event_id,
                "old_assessment_id": old_id,
                "new_assessment_id": new_id,
                "corrected_entry_ids": correct,
            }

    async def deposit_balance(
        self, tenant_id: UUID, deal_id: UUID, *, strict: bool = True
    ) -> Decimal:
        """INV-12: производный остаток задатка по сделке (поступления − возвраты − зачёты)."""
        row = await self._session.execute(
            text(
                """
                SELECT COALESCE(SUM(
                    CASE
                      WHEN a.allocation_type = 'client_deposit' AND p.direction = 'in' THEN a.amount
                      WHEN a.allocation_type IN ('deposit_offset', 'refund')
                           AND (a.allocation_type <> 'refund' OR p.related_payment_id IS NOT NULL)
                        THEN -a.amount
                      ELSE 0
                    END), 0) AS balance
                  FROM app.payment_allocations a
                  JOIN app.deal_payments p ON p.payment_id = a.payment_id
                 WHERE a.tenant_id = CAST(:tenant_id AS uuid)
                   AND a.deal_id = CAST(:deal_id AS uuid)
                """
            ),
            {"tenant_id": str(tenant_id), "deal_id": str(deal_id)},
        )
        balance = Decimal(str(row.scalar() or 0))
        if strict and balance < 0:
            raise DomainInvariantError(f"INV-13: отрицательный остаток задатка {balance}")
        return balance

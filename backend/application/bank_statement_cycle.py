"""Bank statement cycle: lines → transactions → ledger postings + deals.

Pipeline position::

    upload → OCR → classification (bank_document) → **statement cycle** → ledger + deal

The statement is parsed into operations; every operation is posted to
``app.ledger_entries`` / ``app.posting_legs`` with the accounts of the tenant's
chart (51 «Расчетные счета», 60 «Расчеты с поставщиками», 62 «Расчеты с
покупателями», 76 «Расчеты с разными дебиторами и кредиторами»). Incoming money
is linked to the deal named in the payment purpose; when no deal matches, a
draft deal (``deal_stage = 'DRAFT'``, no property) is created so the payment is
not lost. Posting numbers are derived from the intake id, so polling the job
again posts nothing twice.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.operation_review import OperationReviewService
from backend.application.payment_domain.recording import (
    AllocationInput,
    PaymentInput,
    PaymentRecordingService,
)
from backend.domains.accounting.models import LedgerEntry
from backend.infrastructure.accounting.ledger_repository import PostgresLedgerEntryRepository

logger = logging.getLogger(__name__)

CASH = "51"
SUPPLIERS = "60"
CUSTOMERS = "62"
OTHER = "76"

_DATE = r"(\d{2}\.\d{2}\.\d{4})"
_ROW = re.compile(
    r"^\s*" + _DATE + r"\s+(?P<body>.+?)\s+Дебет\s+(?P<debit>[\d\s.,]+)\s+Кредит\s+(?P<credit>[\d\s.,]+)\s*$"
)
_ACCOUNT = re.compile(r"сч[её]т[ае]?\s*№\s*(\d{5,})", re.IGNORECASE)
_PERIOD = re.compile(
    r"за\s+период\s+" + _DATE + r"\s*[-–—]\s*" + _DATE, re.IGNORECASE
)
_OPENING = re.compile(r"входящий\s+остаток[^:]*:\s*([\d \xa0.,]+)", re.IGNORECASE)
_CLOSING = re.compile(r"исходящий\s+остаток[^:]*:\s*([\d \xa0.,]+)", re.IGNORECASE)
_DOC_NUMBER = re.compile(r"поручение\s*№\s*([\w\-/]+)", re.IGNORECASE)
_COUNTERPARTY = re.compile(r"(ООО|АО|ПАО|ЗАО|ИП)\s*«([^»]+)»")
_CONTRACT = re.compile(r"договор\w*\s*№\s*([\w\-/]+)", re.IGNORECASE)


@dataclass(frozen=True)
class StatementTransaction:
    number: int
    operation_date: date
    document_number: str
    purpose: str
    counterparty: str
    contract_number: str
    debit: Decimal
    credit: Decimal

    @property
    def is_incoming(self) -> bool:
        return self.credit > 0

    @property
    def amount(self) -> Decimal:
        return self.credit if self.is_incoming else self.debit


@dataclass
class ParsedStatement:
    account_number: str = ""
    period_from: date | None = None
    period_to: date | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    transactions: list[StatementTransaction] = field(default_factory=list)


def parse_statement(text: str) -> ParsedStatement:
    """Parse a Russian bank statement with «Дебет … Кредит …» rows.

    Only the shapes the pipeline actually sees are handled: header lines
    («Выписка … счёт №», «Входящий/Исходящий остаток», «за период») and one
    operation per line ending with the debit and credit amounts. Lines that do
    not match are ignored instead of failing the whole document.
    """
    parsed = ParsedStatement()
    if m := _ACCOUNT.search(text):
        parsed.account_number = m.group(1)
    if m := _PERIOD.search(text):
        parsed.period_from = _date(m.group(1))
        parsed.period_to = _date(m.group(2))
    if m := _OPENING.search(text):
        parsed.opening_balance = _amount(m.group(1))
    if m := _CLOSING.search(text):
        parsed.closing_balance = _amount(m.group(1))

    for raw in text.splitlines():
        m = _ROW.match(raw)
        if not m:
            continue
        op_date = _date(m.group(1))
        if op_date is None:
            continue
        body = m.group("body").strip()
        debit = _amount(m.group("debit"))
        credit = _amount(m.group("credit"))
        if debit == 0 and credit == 0:
            continue
        counterparty = ""
        if c := _COUNTERPARTY.search(body):
            counterparty = c.group(2)
        contract = ""
        if c := _CONTRACT.search(body):
            contract = c.group(1)
        doc_number = ""
        if d := _DOC_NUMBER.search(body):
            doc_number = d.group(1)
        parsed.transactions.append(
            StatementTransaction(
                number=len(parsed.transactions) + 1,
                operation_date=op_date,
                document_number=doc_number,
                purpose=body,
                counterparty=counterparty,
                contract_number=contract,
                debit=debit,
                credit=credit,
            )
        )
    return parsed


def statement_to_dict(statement: ParsedStatement) -> dict[str, Any]:
    """Serialisable view of a parsed statement (for preview and manual edits)."""
    return {
        "account_number": statement.account_number,
        "period": [
            str(statement.period_from) if statement.period_from else None,
            str(statement.period_to) if statement.period_to else None,
        ],
        "opening_balance": str(statement.opening_balance) if statement.opening_balance is not None else None,
        "closing_balance": str(statement.closing_balance) if statement.closing_balance is not None else None,
        "rows": [
            {
                "number": tx.number,
                "operation_date": str(tx.operation_date),
                "document_number": tx.document_number,
                "purpose": tx.purpose,
                "counterparty": tx.counterparty,
                "contract_number": tx.contract_number,
                "debit": str(tx.debit),
                "credit": str(tx.credit),
            }
            for tx in statement.transactions
        ],
    }


def transactions_from_dicts(rows: list[dict[str, Any]]) -> list[StatementTransaction]:
    """Build transactions from operator-edited rows; raises ValueError on bad input."""
    result: list[StatementTransaction] = []
    for index, row in enumerate(rows, start=1):
        op_date = row.get("operation_date") or row.get("date")
        if not op_date:
            raise ValueError(f"row {index}: operation_date is required")
        parsed_date = _date(str(op_date))
        if parsed_date is None:
            try:
                parsed_date = date.fromisoformat(str(op_date)[:10])
            except ValueError as exc:
                raise ValueError(f"row {index}: bad operation_date {op_date!r}") from exc
        debit = _amount(str(row.get("debit") or "0"))
        credit = _amount(str(row.get("credit") or "0"))
        if (debit == 0) == (credit == 0):
            raise ValueError(f"row {index}: exactly one of debit/credit must be positive")
        result.append(
            StatementTransaction(
                number=int(row.get("number") or index),
                operation_date=parsed_date,
                document_number=str(row.get("document_number") or ""),
                purpose=str(row.get("purpose") or ""),
                counterparty=str(row.get("counterparty") or ""),
                contract_number=str(row.get("contract_number") or ""),
                debit=debit,
                credit=credit,
            )
        )
    return result


def posting_accounts(tx: StatementTransaction) -> tuple[str, str]:
    """(debit account, credit account) for one operation of the statement."""
    purpose = tx.purpose.lower()
    if tx.is_incoming:
        if tx.contract_number or tx.counterparty:
            return CASH, CUSTOMERS
        return CASH, OTHER
    if "поставщик" in purpose or "оплата по счет" in purpose or "по счёту" in purpose or "по счету" in purpose:
        return SUPPLIERS, CASH
    return OTHER, CASH


def payment_type_for(tx: StatementTransaction) -> str:
    """Экономическая сущность строки выписки для слоя deal_payments (fail-closed)."""
    purpose = tx.purpose.lower()
    if tx.is_incoming:
        if "комисс" in purpose or "вознагражд" in purpose:
            return "commission_income"
        return "principal_transit"
    if "поставщик" in purpose or "оплата по счет" in purpose or "по счёту" in purpose or "по счету" in purpose:
        return "supplier_payment"
    return "expense"


class BankStatementService:
    """Post a parsed statement to the ledger and link the deals it pays for."""

    def __init__(self, session: AsyncSession, *, actor_id: str | UUID | None = None) -> None:
        self._session = session
        self._actor_id = str(actor_id) if actor_id else None
        self._ledger = PostgresLedgerEntryRepository(
            session, actor_id=UUID(str(actor_id)) if actor_id else None
        )

    async def process(
        self,
        *,
        document_id: str,
        tenant_id: str | UUID,
        text: str = "",
        create_drafts: bool = True,
        dry_run: bool = False,
        rows: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        statement = parse_statement(text) if text else ParsedStatement()
        if rows is not None:
            statement.transactions = transactions_from_dicts(rows)
        summary: dict[str, Any] = {
            "account_number": statement.account_number,
            "period": [str(statement.period_from), str(statement.period_to)],
            "opening_balance": str(statement.opening_balance) if statement.opening_balance is not None else None,
            "closing_balance": str(statement.closing_balance) if statement.closing_balance is not None else None,
            "transactions": len(statement.transactions),
            "posted": 0,
            "pending": 0,
            "skipped": 0,
            "deals_linked": 0,
            "drafts_created": 0,
            "entries": [],
            "errors": [],
            "preview": statement_to_dict(statement),
        }
        if dry_run:
            summary["preview"]["plan"] = [
                {
                    "number": tx.number,
                    "date": str(tx.operation_date),
                    "direction": "IN" if tx.is_incoming else "OUT",
                    "amount": str(tx.amount),
                    "debit": posting_accounts(tx)[0],
                    "credit": posting_accounts(tx)[1],
                    "counterparty": tx.counterparty,
                    "contract_number": tx.contract_number,
                }
                for tx in statement.transactions
            ]
            return summary
        if not self._actor_id:
            raise ValueError("actor_id is required to record statement payments")
        for tx in statement.transactions:
            entry_number = _entry_number(document_id, tx.number)
            if await self._entry_exists(tenant_id, entry_number):
                summary["skipped"] += 1
                continue
            try:
                async with self._session.begin_nested():
                    deal_id, draft_created = await self._deal_for(tx, tenant_id, create_drafts)
                    debit_account, credit_account = posting_accounts(tx)
                    payment_type = payment_type_for(tx)
                    payload = PaymentInput(
                        tenant_id=UUID(str(tenant_id)),
                        actor_id=UUID(str(self._actor_id)),
                        amount=Decimal(tx.credit) if tx.is_incoming else Decimal(tx.debit),
                        paid_at=tx.operation_date,
                        direction="in" if tx.is_incoming else "out",
                        method="bank_transfer",
                        payment_type=payment_type,
                        source_type="bank_statement",
                        source_line_id=str(tx.number),
                        source_document_id=str(document_id),
                        contract_id=tx.contract_number,
                        description=tx.purpose[:500],
                        allocations=[
                            AllocationInput(
                                amount=Decimal(tx.credit) if tx.is_incoming else Decimal(tx.debit),
                                deal_id=UUID(deal_id) if deal_id else None,
                                allocation_type=payment_type,
                                contract_ref=tx.contract_number,
                            )
                        ],
                        debit_account=debit_account,
                        credit_account=credit_account,
                    )
                    result = await PaymentRecordingService(self._session).record(payload)
                    await OperationReviewService(self._session).record_operation(
                        tenant_id=tenant_id,
                        source_type="bank_statement",
                        source_document_id=str(document_id),
                        line_number=tx.number,
                        operation_date=tx.operation_date,
                        direction="in" if tx.is_incoming else "out",
                        amount=tx.amount,
                        counterparty=tx.counterparty,
                        purpose=tx.purpose,
                        contract_number=tx.contract_number,
                        payment_type=payment_type,
                        deal_id=deal_id,
                        actor_id=self._actor_id,
                    )
                    if result.state == "posted":
                        if tx.is_incoming:
                            await self._apply_payment(deal_id, tx, tenant_id, entry_number)
                            summary["deals_linked"] += 1
                        if draft_created:
                            summary["drafts_created"] += 1
                        summary["posted"] += 1
                        summary["entries"].append(
                            {
                                "entry_number": entry_number,
                                "date": str(tx.operation_date),
                                "amount": str(tx.amount),
                                "direction": "IN" if tx.is_incoming else "OUT",
                                "debit": debit_account,
                                "credit": credit_account,
                                "deal_id": deal_id,
                                "counterparty": tx.counterparty,
                                "payment_id": str(result.payment_id),
                                "payment_type": payment_type,
                            }
                        )
                    elif result.state == "classified":
                        summary["pending"] += 1
                        summary["entries"].append(
                            {
                                "entry_number": entry_number,
                                "date": str(tx.operation_date),
                                "amount": str(tx.amount),
                                "direction": "IN" if tx.is_incoming else "OUT",
                                "deal_id": deal_id,
                                "counterparty": tx.counterparty,
                                "payment_id": str(result.payment_id),
                                "payment_type": payment_type,
                                "state": "pending_confirmation",
                            }
                        )
            except Exception as exc:  # noqa: BLE001 — one bad row must not stop the statement
                logger.warning("bank statement row %s/%s failed: %s", document_id, tx.number, exc)
                summary["errors"].append({"row": tx.number, "error": f"{type(exc).__name__}: {exc}"})
        return summary

    async def _entry_exists(self, tenant_id: str | UUID, entry_number: str) -> bool:
        row = await self._session.execute(
            text(
                "SELECT 1 FROM app.ledger_entries "
                "WHERE tenant_id = CAST(:tenant_id AS uuid) AND entry_number = :entry_number"
            ),
            {"tenant_id": str(tenant_id), "entry_number": entry_number},
        )
        return row.first() is not None

    async def _deal_for(
        self, tx: StatementTransaction, tenant_id: str | UUID, create_drafts: bool
    ) -> tuple[str | None, bool]:
        if tx.contract_number:
            row = await self._session.execute(
                text(
                    "SELECT deal_id::text FROM app.deals "
                    "WHERE tenant_id = CAST(:tenant_id AS uuid) AND deal_number = :number "
                    "AND deleted_at IS NULL"
                ),
                {"tenant_id": str(tenant_id), "number": tx.contract_number},
            )
            found = row.first()
            if found:
                return str(found[0]), False
        if not tx.is_incoming or not create_drafts:
            return None, False
        return await self._create_draft(tx, tenant_id)

    async def _create_draft(
        self, tx: StatementTransaction, tenant_id: str | UUID
    ) -> tuple[str, bool]:
        number = tx.contract_number or _draft_number(tx)
        row = await self._session.execute(
            text(
                "SELECT deal_id::text FROM app.deals "
                "WHERE tenant_id = CAST(:tenant_id AS uuid) AND deal_number = :number"
            ),
            {"tenant_id": str(tenant_id), "number": number},
        )
        found = row.first()
        if found:
            return str(found[0]), False
        deal_id = str(uuid4())
        await self._session.execute(
            text(
                """
                INSERT INTO app.deals (
                    deal_id, tenant_id, deal_number, deal_stage, property_id,
                    lead_agent_id, transaction_price, deposit_amount, version,
                    created_by, updated_by
                ) VALUES (
                    CAST(:deal_id AS uuid), CAST(:tenant_id AS uuid), :number, 'DRAFT', NULL,
                    CAST(:user AS uuid), :price, :deposit, 1,
                    CAST(:user AS uuid), CAST(:user AS uuid)
                )
                ON CONFLICT (tenant_id, deal_number) WHERE deleted_at IS NULL DO NOTHING
                """
            ),
            {
                "deal_id": deal_id,
                "tenant_id": str(tenant_id),
                "number": number[:64],
                "price": Decimal(tx.credit),
                "deposit": Decimal(tx.credit),
                "user": self._actor_id or str(tenant_id),
            },
        )
        row = await self._session.execute(
            text(
                "SELECT deal_id::text FROM app.deals "
                "WHERE tenant_id = CAST(:tenant_id AS uuid) AND deal_number = :number"
            ),
            {"tenant_id": str(tenant_id), "number": number},
        )
        found = row.first()
        return (str(found[0]) if found else deal_id), True

    async def _apply_payment(
        self,
        deal_id: str | None,
        tx: StatementTransaction,
        tenant_id: str | UUID,
        entry_number: str,
    ) -> None:
        if not deal_id:
            return
        await self._session.execute(
            text(
                "UPDATE app.deals SET deposit_amount = COALESCE(deposit_amount, 0) + :amount, "
                "updated_at = now(), updated_by = CAST(:user AS uuid) "
                "WHERE deal_id = CAST(:deal_id AS uuid) AND tenant_id = CAST(:tenant_id AS uuid)"
            ),
            {
                "amount": Decimal(tx.credit),
                "deal_id": deal_id,
                "tenant_id": str(tenant_id),
                "user": self._actor_id or str(tenant_id),
            },
        )
        await self._session.execute(
            text(
                """
                INSERT INTO app.deal_timeline_events (
                    id, tenant_id, deal_id, event_type, source_component,
                    actor_id, title, description, metadata
                ) VALUES (
                    CAST(:id AS uuid), CAST(:tenant_id AS uuid), CAST(:deal_id AS uuid),
                    'PAYMENT_RECEIVED', 'bank_statement', CAST(:actor AS uuid),
                    :title, :description, CAST(:meta AS jsonb)
                )
                """
            ),
            {
                "id": str(uuid4()),
                "tenant_id": str(tenant_id),
                "deal_id": deal_id,
                "actor": self._actor_id or str(tenant_id),
                "title": f"Поступление по выписке ({tx.operation_date:%d.%m.%Y})",
                "description": tx.purpose[:500],
                "meta": f'{{"entry_number": "{entry_number}", "amount": "{tx.credit}"}}',
            },
        )


def _entry_number(document_id: str, index: int) -> str:
    compact = str(document_id).replace("-", "")[:8].upper()
    return f"STMT-{compact}-{index:03d}"


def _draft_number(tx: StatementTransaction) -> str:
    return f"DRAFT-{tx.operation_date:%Y%m%d}-{tx.number:03d}"


def _date(value: str) -> date | None:
    try:
        return datetime.strptime(value, "%d.%m.%Y").date()
    except (ValueError, TypeError):
        return None


def _amount(value: str) -> Decimal:
    raw = (value or "").replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        return Decimal(raw)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")

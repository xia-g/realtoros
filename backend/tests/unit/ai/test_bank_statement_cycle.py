"""Bank statement cycle: parser, posting rules, posting ids."""

from __future__ import annotations

from decimal import Decimal

from backend.application.bank_statement_cycle import (
    StatementTransaction,
    _entry_number,
    parse_statement,
    posting_accounts,
)

STATEMENT = """АО «Тест-Банк», БИК 044525225
Выписка по операциям на счете № 40702810400000001234 за период 01.01.2026 - 31.03.2026
Владелец счета: ООО «Пример-Недвижимость», ИНН 7701234567
Входящий остаток на 01.01.2026: 1 250 000,00

05.01.2026  Платежное поручение № 1   Аренда офиса за январь, ООО «Арендодатель»   Дебет 85 000,00  Кредит 0,00
09.01.2026  Поступление от покупателя ООО «Ромашка» по договору № 12-КП   Дебет 0,00  Кредит 2 400 000,00
15.01.2026  Платежное поручение № 2   Комиссия банка за январь   Дебет 1 200,00  Кредит 0,00
19.02.2026  Платежное поручение № 5   Оплата поставщику ООО «Мебель Плюс» по счету № 78   Дебет 320 000,00  Кредит 0,00

Исходящий остаток на 31.03.2026: 5 523 200,00
"""


def test_header_is_parsed() -> None:
    parsed = parse_statement(STATEMENT)
    assert parsed.account_number == "40702810400000001234"
    assert str(parsed.period_from) == "2026-01-01"
    assert str(parsed.period_to) == "2026-03-31"
    assert parsed.opening_balance == Decimal("1250000.00")
    assert parsed.closing_balance == Decimal("5523200.00")


def test_operations_are_parsed() -> None:
    parsed = parse_statement(STATEMENT)
    assert len(parsed.transactions) == 4
    first = parsed.transactions[0]
    assert str(first.operation_date) == "2026-01-05"
    assert first.debit == Decimal("85000.00")
    assert first.credit == Decimal("0")
    assert first.is_incoming is False
    assert first.document_number == "1"
    incoming = parsed.transactions[1]
    assert incoming.is_incoming is True
    assert incoming.contract_number == "12-КП"
    assert incoming.counterparty == "Ромашка"


def test_unmatched_lines_are_ignored() -> None:
    parsed = parse_statement("Входящий остаток: 0,00\nмусор\nИсходящий остаток: 0,00")
    assert parsed.transactions == []


def _tx(purpose: str, debit: str = "0", credit: str = "0") -> StatementTransaction:
    return StatementTransaction(
        number=1,
        operation_date=parse_statement(STATEMENT).period_from,
        document_number="",
        purpose=purpose,
        counterparty="",
        contract_number="",
        debit=Decimal(debit),
        credit=Decimal(credit),
    )


def test_incoming_payment_goes_to_customers() -> None:
    tx = _tx("Поступление по договору № 15-КП", credit="1000")
    tx = StatementTransaction(**{**tx.__dict__, "contract_number": "15-КП"})
    assert posting_accounts(tx) == ("51", "62")


def test_supplier_payment_goes_to_suppliers() -> None:
    assert posting_accounts(_tx("Оплата поставщику ООО «Мебель Плюс» по счету", debit="500")) == ("60", "51")


def test_other_payment_goes_to_other_settlements() -> None:
    assert posting_accounts(_tx("Аренда офиса за январь", debit="500")) == ("76", "51")


def test_posting_numbers_are_stable() -> None:
    assert _entry_number("ecf27084-aadb-47a8-8408-b903fabab0b6", 3) == "STMT-ECF27084-003"
    assert _entry_number("ecf27084-aadb-47a8-8408-b903fabab0b6", 3) == _entry_number(
        "ecf27084-aadb-47a8-8408-b903fabab0b6", 3
    )


def test_manual_rows_parse_and_validate() -> None:
    from backend.application.bank_statement_cycle import transactions_from_dicts

    rows = transactions_from_dicts(
        [
            {
                "number": 7,
                "operation_date": "15.01.2026",
                "purpose": "Оплата поставщику по счёту № 5",
                "debit": "1200.50",
                "credit": "0",
            }
        ]
    )
    assert len(rows) == 1
    assert rows[0].operation_date.isoformat() == "2026-01-15"
    assert rows[0].debit == Decimal("1200.50")
    assert rows[0].is_incoming is False

    import pytest

    with pytest.raises(ValueError):
        transactions_from_dicts([{"operation_date": "2026-01-15", "debit": "0", "credit": "0"}])
    with pytest.raises(ValueError):
        transactions_from_dicts([{"operation_date": "bad-date", "debit": "1", "credit": "0"}])


def test_dry_run_previews_without_session() -> None:
    import asyncio

    from backend.application.bank_statement_cycle import BankStatementService

    service = BankStatementService(None)  # no DB access is allowed on preview
    summary = asyncio.run(
        service.process(
            document_id="doc-1",
            tenant_id="tenant-1",
            text=STATEMENT,
            dry_run=True,
        )
    )
    assert summary["posted"] == 0
    assert summary["transactions"] == 4
    assert len(summary["preview"]["rows"]) == 4
    assert len(summary["preview"]["plan"]) == 4
    assert summary["preview"]["plan"][1]["direction"] == "IN"
    assert summary["preview"]["plan"][1]["debit"] == "51"
    assert summary["preview"]["plan"][1]["credit"] == "62"

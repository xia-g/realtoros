"""Разбор платёжного поручения: реквизиты, направление, тип платежа."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from backend.application.payment_order_cycle import (
    looks_like_payment_order,
    parse_payment_order,
)

ORDER_TEXT = """ПЛАТЕЖНОЕ ПОРУЧЕНИЕ № 171788
от 15.12.2026
Сумма 2 450 000,00
Плательщик ООО "Ромашка"
Получатель ООО "Квадрат"
Назначение платежа: Оплата по договору № 2182-НП/И от 01.12.2026 за нежилое помещение
"""


def test_parse_payment_order_extracts_requisites():
    data, errors = parse_payment_order(
        ORDER_TEXT,
        {
            "document_type": "bank_document",
            "our_participation": {"side": "BUYER", "participants": []},
        },
    )
    assert errors == []
    assert data is not None
    assert data.number == "171788"
    assert data.paid_at == date(2026, 12, 15)
    assert data.amount == Decimal("2450000.00")
    assert data.payer == 'ООО "Ромашка"'
    assert data.recipient == 'ООО "Квадрат"'
    assert data.contract_number == "2182-НП/И"
    assert data.direction == "out"
    assert data.payment_type == "expense"


def test_parse_payment_order_requires_amount_and_date():
    data, errors = parse_payment_order("Платежное поручение без реквизитов", {})
    assert data is None
    assert "PAYMENT_ORDER_AMOUNT_NOT_FOUND" in errors
    assert "PAYMENT_ORDER_DATE_NOT_FOUND" in errors


def test_looks_like_payment_order_separates_statement():
    assert looks_like_payment_order(ORDER_TEXT) is True
    assert looks_like_payment_order("Выписка по счёту за декабрь 2026") is False

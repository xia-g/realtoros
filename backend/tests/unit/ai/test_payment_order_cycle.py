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


BLANK_OCR_TEXT = """0401060
 
22.06.2026
Поступ. в банк плат.
22.06.2026
Списано со сч. плат.
 171788
ПЛАТЕЖНОЕ ПОРУЧЕНИЕ №
22.06.2026
Дата
электронно
Вид платежа
24
Сумма 
прописью
Тринадцать миллионов восемьдесят две тысячи двести рублей 00 копеек
ИНН
780527855675
КПП
Сумма
13082200‑00
Шульгина Ирина Юрьевна
// 187330, РОССИЯ, обл Ленинградская
//
Сч.N
40817810790009684727
Плательщик
Филиал № 7806 Банка ВТБ
БИК
044030707
Сч.N
30101810240300000707
Банк плательщика
УФК по г.Санкт‑Петербургу
БИК
014030106
Сч.N
40102810945370000005
Банк получателя
ИНН
7840066803
КПП
784201001
Сч.N
03100643000000017200
СПБ ГКУ "Имущество Санкт‑Петербурга"
Вид оп.
01
Срок. плат.
Назн. пл.
Очер. плат.
5
Получатель
Код
0
Рез. поле
83011402023020000410
40391000
0
0
01;4015486003
0
0
Оплата по договору №2182‑НП/И от 26.05.2026.Адрес г.СПБ,наб.Петроградская д.18,корп.3,лит.В,пом.20‑
Н.Плательщик Шульгина Ирина Юрьевна,без НДС
Назначение платежа
 
Подписи
Отметки банка
"""


def test_parse_payment_order_ocr_blank_layout():
    """OCR бланка 0401060: метки идут после значений, дата — из поля «Дата»."""
    data, errors = parse_payment_order(BLANK_OCR_TEXT, {"date": "2026-05-26"})
    assert errors == []
    assert data is not None
    assert data.number == "171788"
    assert data.paid_at == date(2026, 6, 22)
    assert data.amount == Decimal("13082200.00")
    assert data.payer == "Шульгина Ирина Юрьевна"
    assert data.recipient == 'СПБ ГКУ "Имущество Санкт‑Петербурга"'
    assert data.contract_number == "2182-НП/И"
    assert "Оплата по договору" in data.purpose
    assert data.direction == "out"


def test_looks_like_payment_order_separates_statement():
    assert looks_like_payment_order(ORDER_TEXT) is True
    assert looks_like_payment_order("Выписка по счёту за декабрь 2026") is False

"""Разбор выписки по счёту в формате обмена 1С."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from backend.core.one_c_statement import looks_like_1c_exchange, parse_1c_exchange

SAMPLE = """1CClientBankExchange
ВерсияФормата=1.03
Кодировка=Windows
ДатаНачала=01.01.2026
ДатаКонца=31.01.2026
РасчСчет=40802810326320002685
НачальныйОстаток=577018.98
КонечныйОстаток=727018.98
СекцияДокумент=Платежное поручение входящее
Номер=123
Дата=05.01.2026
Сумма=150000.00
Плательщик=ООО "Ромашка"
ПлательщикСчет=40702810100000000001
Получатель=ИП Шульгина И.Ю.
ПолучательСчет=40802810326320002685
НазначениеПлатежа=Оплата по договору № 5 от 01.01.2026 за помещение
КонецДокумента
СекцияДокумент=Платежное поручение исходящее
Номер=124
Дата=07.01.2026
Сумма=2000,50
Плательщик=ИП Шульгина И.Ю.
ПлательщикСчет=40802810326320002685
Получатель=АО "Водоканал"
ПолучательСчет=40702810900000000099
НазначениеПлатежа=Оплата по договору № 77-В за воду
КонецДокумента
КонецФайла
"""


def test_marker_is_recognised() -> None:
    assert looks_like_1c_exchange(SAMPLE) is True
    assert looks_like_1c_exchange("ВЫПИСКА ИЗ ЕГРН\nКадастровый номер: 1") is False
    assert looks_like_1c_exchange("") is False


def test_header_gives_account_period_and_balances() -> None:
    parsed = parse_1c_exchange(SAMPLE)
    assert parsed.account_number == "40802810326320002685"
    assert parsed.period_from == date(2026, 1, 1)
    assert parsed.period_to == date(2026, 1, 31)
    assert parsed.opening_balance == Decimal("577018.98")
    assert parsed.closing_balance == Decimal("727018.98")


def test_incoming_payment_is_a_credit() -> None:
    parsed = parse_1c_exchange(SAMPLE)
    incoming = parsed.transactions[0]
    assert incoming.operation_date == date(2026, 1, 5)
    assert incoming.document_number == "123"
    assert incoming.credit == Decimal("150000.00")
    assert incoming.debit == Decimal("0")
    assert incoming.is_incoming is True
    assert incoming.counterparty == 'ООО "Ромашка"'
    assert incoming.contract_number == "5"


def test_outgoing_payment_is_a_debit_and_comma_amount_is_read() -> None:
    parsed = parse_1c_exchange(SAMPLE)
    outgoing = parsed.transactions[1]
    assert outgoing.debit == Decimal("2000.50")
    assert outgoing.credit == Decimal("0")
    assert outgoing.is_incoming is False
    assert outgoing.counterparty == 'АО "Водоканал"'
    assert outgoing.contract_number == "77-В"


def test_empty_and_broken_files_do_not_raise() -> None:
    assert parse_1c_exchange("").transactions == []
    broken = "1CClientBankExchange\nСекцияДокумент=Платежное поручение\nДата=кривая\nСумма=0\nКонецФайла\n"
    assert parse_1c_exchange(broken).transactions == []


def test_sections_without_our_account_fall_back_to_operation_kind() -> None:
    text = (
        "1CClientBankExchange\n"
        "СекцияДокумент=Платежное поручение входящее\n"
        "Номер=9\nДата=02.02.2026\nСумма=10.00\nПлательщик=ООО \"Тест\"\n"
        "НазначениеПлатежа=Оплата\nКонецДокумента\nКонецФайла\n"
    )
    parsed = parse_1c_exchange(text)
    assert len(parsed.transactions) == 1
    assert parsed.transactions[0].is_incoming is True
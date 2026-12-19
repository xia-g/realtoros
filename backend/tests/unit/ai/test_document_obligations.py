"""Obligations and key dates: what a contract states, and what reaches the calendar."""

from datetime import date
from decimal import Decimal

import pytest

from backend.ai.document_analysis.obligations import extract_key_dates, extract_obligations
from backend.application.document_obligations import build_entries, mark_execution_outcome

DKP_TEXT = """ДОГОВОР КУПЛИ-ПРОДАЖИ НЕЖИЛОГО ПОМЕЩЕНИЯ № 2182-НШИ
Санкт-Петербург 26 мая 2026 г.
Продавец: ИП Шульгина Ирина Юрьевна, ИНН 780612345678, ОГРНИП 323780000012345.
Покупатель: Соколова Анна Сергеевна, паспорт 3204 416140, выдан 12.03.2004.
1.1. Цена Объекта составляет 27 000 000 (Двадцать семь миллионов) рублей.
2.1. Покупатель вносит задаток в размере 270 000 рублей в течение 5 (пяти) календарных дней с момента подписания Договора.
2.2. Окончательный расчет производится до 20.07.2026.
3.1. Продавец обязуется передать Объект по передаточному акту в течение 10 (десяти) дней с момента государственной регистрации перехода права.
3.2. Стороны обязуются зарегистрировать переход права собственности в срок до 20.06.2026.
3.3. На момент подписания Договора в Объекте зарегистрированы: Широкова Мария Ивановна, которую Продавец обязуется снять с регистрационного учета в течение 14 дней.
4.1. Задолженность по коммунальным платежам на дату подписания Договора отсутствует.
"""


def test_every_named_duty_becomes_an_obligation_with_a_due_date():
    items = extract_obligations(DKP_TEXT, base_date=date(2026, 5, 26))
    kinds = {item["kind"]: item for item in items}
    assert {"payment", "registration", "handover", "deregistration"} <= set(kinds)
    assert kinds["payment"]["deadline_date"] in {"2026-07-20", "2026-05-31"}
    assert kinds["registration"]["deadline_date"] == "2026-06-20"
    assert kinds["deregistration"]["deadline_date"] == "2026-06-09"


def test_amount_of_the_first_payment_is_taken_from_the_text():
    items = extract_obligations(DKP_TEXT, base_date=date(2026, 5, 26))
    payment = next(item for item in items if item["kind"] == "payment")
    assert payment["amount"] is not None


def test_key_dates_carry_the_contract_signing_day():
    dates = extract_key_dates(DKP_TEXT, base_date=date(2026, 5, 26))
    assert dates["contract_date"] == date(2026, 5, 26)
    assert dates["registration_deadline"] == date(2026, 6, 20)


def test_a_sentence_without_a_date_is_not_guessed():
    items = extract_obligations("Продавец обязуется передать Объект по акту.", base_date=date(2026, 5, 26))
    assert items == []


ANALYSIS = {
    "date": "2026-05-26",
    "obligations": [
        {
            "kind": "payment",
            "description": "Задаток в течение 5 дней",
            "amount": 270000,
            "deadline_days": 5,
            "deadline_date": None,
        },
        {"kind": "registration", "description": "Регистрация", "deadline_date": "2026-06-20"},
        {"kind": "handover", "description": "Передача без срока"},
    ],
    "key_dates": {"contract_date": "2026-05-26", "payment_deadline": "2026-07-20"},
}


def test_entries_resolve_relative_dates_from_the_contract_date():
    entries = build_entries(ANALYSIS, reminder_days=3, with_obligations=True)
    by_type = {e["obligation_type"]: e for e in entries}
    assert by_type["payment"]["due_date"] == date(2026, 5, 31)
    assert by_type["payment"]["amount"] == Decimal("270000")
    assert by_type["payment"]["reminder_days"] == 3
    assert "handover" not in by_type  # no date — never guessed


def test_calendar_events_are_a_separate_switch():
    obligations_only = build_entries(ANALYSIS, with_obligations=True, with_calendar=False)
    assert all(e["obligation_type"] != "deal_event" for e in obligations_only)
    with_calendar = build_entries(ANALYSIS, with_obligations=False, with_calendar=True)
    assert {e["obligation_type"] for e in with_calendar} == {"deal_event"}
    assert {e["title"] for e in with_calendar} == {"Подписание договора", "Срок окончательного расчёта"}


def test_entries_are_sorted_by_due_date():
    entries = build_entries(ANALYSIS, with_obligations=True, with_calendar=True)
    assert [e["due_date"] for e in entries] == sorted(e["due_date"] for e in entries)


EXECUTED_ANALYSIS = {
    "date": "2026-05-26",
    "execution": {"contract_signed": True, "transfer_completed": True, "source": "act"},
    "obligations": [
        {"kind": "other", "description": "Принять объект по акту", "deadline_date": "2026-06-10"},
        {"kind": "handover", "description": "Передача объекта", "deadline_date": "2026-06-10"},
        {"kind": "payment", "description": "Окончательный расчёт", "deadline_date": "2026-06-15"},
        {"kind": "registration", "description": "Регистрация", "deadline_date": "2026-06-20"},
    ],
    "key_dates": {"contract_date": "2026-05-26", "transfer_deadline": "2026-06-10"},
}


class _Rows:
    def __init__(self, row):
        self._row = row

    def mappings(self):
        return self

    def first(self):
        return self._row


class _Session:
    def __init__(self):
        self.statements: list[str] = []

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        if "UPDATE app.properties" in sql:
            return _Rows({"property_id": "55555555-5555-4555-8555-555555555555"})
        if "UPDATE app.deals" in sql:
            return _Rows({"deal_stage": "CLOSING"})
        return _Rows(None)


@pytest.mark.asyncio
async def test_signed_act_moves_the_deal_to_closing():
    session = _Session()
    outcome = await mark_execution_outcome(
        session,
        deal_id="66666666-6666-4666-8666-666666666666",
        analysis={
            "execution": {"contract_signed": True, "transfer_completed": True},
            "our_participation": {"side": "BUYER"},
        },
    )
    assert outcome["property_status"] == "ACTIVE"
    assert outcome["deal_stage"] == "CLOSING"
    deal_sql = next(s for s in session.statements if "UPDATE app.deals" in s)
    assert "deal_stage = 'CLOSING'" in deal_sql
    assert "'INITIATION', 'VERIFICATION', 'MORTGAGE', 'REGISTRATION'" in deal_sql
    assert "COMPLETED" not in deal_sql


def test_signed_act_leaves_no_acceptance_duty_on_the_calendar():
    entries = build_entries(EXECUTED_ANALYSIS, with_obligations=True, with_calendar=True)
    kinds = {e["obligation_type"] for e in entries}
    assert kinds == {"payment", "registration"}
    assert all("Принять" not in e["title"] for e in entries)

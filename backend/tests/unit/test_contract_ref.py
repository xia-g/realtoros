"""Номер договора: извлечение из назначения платежа и сравнение номеров."""

from __future__ import annotations

import pytest

from backend.core.contract_ref import (
    contract_core,
    contract_from_text,
    normalize_contract,
    same_contract,
)

PURPOSE = (
    "Оплата по договору №2182\u2011НП/И от 26.05.2026.Адрес г.СПБ,наб.Петроградская "
    "д.18,корп.3,лит.В,пом.20\u2011Н.Плательщик Шульгина Ирина Юрьевна,без НДС"
)


def test_contract_is_taken_from_the_payment_purpose() -> None:
    # Неразрывный дефис из документа приводится к обычному.
    assert contract_from_text(PURPOSE) == "2182-НП/И"


def test_payment_order_number_is_not_mistaken_for_the_contract() -> None:
    text = "Платёжное поручение №171788 от 22.06.2026. Оплата по договору №2182-НП/И"
    assert contract_from_text(text) == "2182-НП/И"


def test_text_without_contract_gives_empty_string() -> None:
    assert contract_from_text("Оплата услуг связи за июнь") == ""
    assert contract_from_text("") == ""
    assert contract_from_text(None) == ""


def test_contract_core_is_the_numeric_part() -> None:
    assert contract_core("2182-НП/И") == "2182"
    assert contract_core("№ 2182") == "2182"
    assert contract_core("без номера") == ""


def test_normalisation_unifies_dashes_case_and_spaces() -> None:
    assert normalize_contract("№ 2182\u2011нп/и") == normalize_contract("2182-НП/И")


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("2182-НП/И", "2182-НШИ"),      # суффикс стороны/помещения меняется
        ("2182-НП/И", "2182"),
        ("2182\u2011НП/И", "2182-НП/И"),
    ],
)
def test_same_deal_is_recognised_by_its_number_core(left: str, right: str) -> None:
    assert same_contract(left, right) is True


def test_different_deals_are_not_merged() -> None:
    assert same_contract("2182-НП/И", "2183-НП/И") is False
    assert same_contract("", "2182") is False
    assert same_contract("171788", "2182-НШИ") is False
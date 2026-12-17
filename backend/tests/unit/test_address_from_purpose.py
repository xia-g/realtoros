"""Адрес из назначения платежа: модель его не извлекает, а в тексте он есть."""

from __future__ import annotations

import pytest

from backend.api.routes.uploads import _address_from_text

PURPOSE = (
    "Оплата по договору №2182\u2011НП/И от 26.05.2026.Адрес г.СПБ,наб.Петроградская "
    "д.18,корп.3,лит.В,пом.20\u2011Н.Плательщик Шульгина Ирина Юрьевна,без НДС"
)


def test_address_is_taken_from_the_payment_purpose() -> None:
    address = _address_from_text(PURPOSE)
    assert "Петроградская" in address
    assert "д.18" in address.replace(" ", "")
    # Хвост назначения в адрес не попадает.
    assert "Плательщик" not in address
    assert "НДС" not in address


def test_address_without_the_word_address() -> None:
    text = "Оплата за помещение, наб. Петроградская д.18, корп.3, лит.В, пом.20-Н"
    assert "Петроградская" in _address_from_text(text)


def test_text_without_address_gives_empty_string() -> None:
    assert _address_from_text("Оплата услуг связи за июнь, без НДС") == ""
    assert _address_from_text("") == ""


def test_too_short_fragment_is_rejected() -> None:
    # «адрес: г. СПб» — не адрес, по такому совпадение искать нельзя.
    assert _address_from_text("адрес: СПб") == ""
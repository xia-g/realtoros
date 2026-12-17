"""Номер договора из текста платёжного документа.

В назначении платежа номер договора пишут как угодно: «№2182‑НП/И» (с
неразрывным дефисом), «№ 2182-НП/И», «2182/НП-И». В карточке сделки он при этом
может стоять иначе — «2182-НШИ». Поэтому сравнивать строки напрямую бессмысленно:
сравниваем цифровую основу («2182»), а разделители и регистр приводим к одному
виду.

Отдельная ловушка: в платёжном поручении два номера — номер самого поручения
(«171788») и номер договора в назначении. Сделку искать надо по второму, иначе
поиск идёт по номеру платёжки и не находит ничего.
"""

from __future__ import annotations

import re

#: Неразрывный дефис, короткое и длинное тире — в документах встречаются все.
_DASHES = str.maketrans({"‑": "-", "–": "-", "—": "-", "−": "-", "\u00a0": " "})

#: «договор №…», «договору № …», «ДОГОВОР N …»
_CONTRACT = re.compile(
    r"договор\w*[^\w№]{0,12}?(?:№|N|No)?\s*([0-9][0-9A-Za-zА-Яа-яЁё\-/]*)",
    re.IGNORECASE,
)


def normalize_contract(value: str | None) -> str:
    """Привести номер к сравнимому виду: дефисы, регистр, лишние пробелы."""
    raw = str(value or "").translate(_DASHES)
    raw = raw.replace("№", "").replace("N ", "").strip().upper()
    raw = re.sub(r"\s+", "", raw)
    return raw.strip("-/.")


def contract_core(value: str | None) -> str:
    """Цифровая основа номера: «2182-НП/И» → «2182»."""
    digits = re.match(r"\d+", normalize_contract(value))
    return digits.group(0) if digits else ""


def contract_from_text(text: str | None) -> str:
    """Номер договора из назначения платежа; пустая строка, если его нет."""
    body = str(text or "").translate(_DASHES)
    match = _CONTRACT.search(body)
    return normalize_contract(match.group(1)) if match else ""


def same_contract(left: str | None, right: str | None) -> bool:
    """Один и тот же договор? Совпадает номер целиком или его цифровая основа.

    Основа нужна для «2182‑НП/И» против «2182-НШИ»: суффикс в документах
    меняется (это пометка стороны или помещения), а номер договора — нет.
    """
    normalized_left = normalize_contract(left)
    normalized_right = normalize_contract(right)
    if not normalized_left or not normalized_right:
        return False
    if normalized_left == normalized_right:
        return True
    core = contract_core(normalized_left)
    return bool(core) and core == contract_core(normalized_right)
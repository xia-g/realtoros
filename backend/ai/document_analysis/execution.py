"""Whether the contract is signed and whether the object has already changed hands.

A ДКП and its act of acceptance are, by definition, executed documents: uploading
them means "this already happened". Treating them as futures puts «Подписание
договора» and «Передача объекта по акту» into the calendar as pending duties — the
owner's complaint — and leaves the object marked DRAFT although it is already ours
(or already sold).

The text decides. When it does not (a scan without the signature block), the state
stays ``None`` and the panel must ask the operator instead of guessing.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

#: Proof of an electronic signature. Between «подписан» and «подписью» the
#: contracts put qualifiers («подписан квалифицированными электронными подписями»,
#: «подписан усиленной квалифицированной электронной подписью»), so the pattern
#: allows them — but NOT «сторонами»: «договор подписан сторонами» is a template's
#: future fact, which is why the bare word «подписан» proves nothing.
_SIGNED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"подписан\w*\s+(?:простой\s+|усиленной\s+квалифицированной\s+|"
        r"квалифицированн\w+\s+)?(?:электронн\w+\s+)?(?:цифровой\s+)?подпис\w+"
    ),
    re.compile(r"(?:эцп|укэп|уэп)"),
    re.compile(r"электронной\s+(?:цифровой\s+)?подписью"),
    # Рукописные реквизиты: раздел подписей сторон («Подпись продавца», «подписи сторон»).
    re.compile(r"подпис[ьи]?\s+(?:сторон|продавца|покупателя|арендодателя|арендатора)"),
    re.compile(r"скреплен\w*\s+подписями\s+и\s+печатями"),
    re.compile(r"подписан\w*\s+сторонами\s+и\s+заверен"),
    re.compile(r"м\.\s?п\."),
)

#: Phrases that prove the object has been handed over.
_TRANSFER_MARKERS = (
    "передача объекта",
    "объект передан",
    "объект переходит",
    "передал",
    "передала",
    "принял",
    "приняла",
    "претензий не имеет",
    "претензий по",
    "акт подписан",
    "во исполнение",
    "фактически передан",
)

_TRANSFER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile("|".join(re.escape(marker) for marker in _TRANSFER_MARKERS)),
)

#: Types of documents that can serve as proof of execution.
_ACT_TYPES = ("act", "acceptance_act", "transfer_act")
_CONTRACT_TYPES = ("dkp", "contract", "supply_contract", "lease")


def _normalize(text: str) -> str:
    """OCR выдаёт перевод строки после каждого слова.

    «договор\\nподписан\\nквалифицированными\\nэлектронными\\nподписями» — без
    нормализации ни один многословный маркер не совпадает, и подписанный ДКП
    выглядит неподписанным. Пустая строка приводит все пробелы к одиночным.
    """
    return " ".join((text or "").split())


def _first(text: str, patterns: tuple[re.Pattern[str], ...]) -> tuple[str, int]:
    """Первое совпадение: (что нашли, позиция) или ("", -1)."""
    lowered = text.lower()
    for pattern in patterns:
        match = pattern.search(lowered)
        if match:
            return match.group(0), match.start()
    return "", -1


def _quote_at(text: str, position: int, width: int = 160) -> str:
    if position < 0:
        return ""
    start = max(0, position - width // 4)
    return " ".join(text[start:position + width].split())


def detect_execution(text: str, analysis: Mapping[str, Any] | None) -> dict[str, Any]:
    """``contract_signed`` / ``transfer_completed`` as True, False or None (unknown)."""
    analysis = analysis or {}
    doc_type = str(analysis.get("document_type") or "").strip().lower()
    text = _normalize(text)

    signed_marker, signed_pos = _first(text, _SIGNED_PATTERNS)
    transfer_marker, transfer_pos = _first(text, _TRANSFER_PATTERNS)

    # A signature block in the file is proof for a contract; an act that says the
    # object was handed over proofes the handover.
    contract_signed: bool | None
    transfer_completed: bool | None

    if doc_type in _CONTRACT_TYPES:
        contract_signed = True if signed_marker else None
        transfer_completed = None  # a contract alone cannot prove the handover
    elif doc_type in _ACT_TYPES:
        transfer_completed = True if (transfer_marker or signed_marker) else None
        # An act confirms both the handover and the signatures, so the contract is
        # signed by the time the act exists.
        contract_signed = True
    else:
        contract_signed = True if signed_marker else None
        transfer_completed = True if transfer_marker else None

    # Оператору нужна цитата того доказательства, которым принято решение:
    # для акта — про передачу объекта, для договора — про подпись.
    if transfer_completed and transfer_pos >= 0:
        evidence = _quote_at(text, transfer_pos)
    elif signed_pos >= 0:
        evidence = _quote_at(text, signed_pos)
    elif transfer_pos >= 0:
        evidence = _quote_at(text, transfer_pos)
    else:
        evidence = ""

    return {
        "contract_signed": contract_signed,
        "transfer_completed": transfer_completed,
        "evidence": evidence[:300],
        "document_type": doc_type,
        # True when the operator has to answer: the text gave no proof either way.
        "needs_confirmation": contract_signed is None or transfer_completed is None,
        "source": "text" if (signed_marker or transfer_marker) else "none",
    }


#: Calendar titles that describe a moment already in the past once the papers are signed.
_CONTRACT_SIGNED_TITLES = re.compile(r"подписан", re.IGNORECASE)
#: «Принять объект», «Приём-передача» — the duty an act of acceptance discharges.
_TRANSFER_TITLES = re.compile(
    r"передач|передаче|передан|акт|принят|приним|приём|прием", re.IGNORECASE
)
#: Types that can carry a handover/acceptance duty. The analysis often names the
#: duty in ``description`` only, which lands as ``other`` — skipping it by type
#: alone would keep «Принять объект» on the calendar of an already executed deal.
_TRANSFER_TYPES = ("transfer", "handover", "deal_event", "other")
#: «Оплата по акту сверки» is a payment, not a handover: the word «акт» alone
#: must not retire it.
_PAYMENT_TITLES = re.compile(r"оплат|платеж|платёж|взнос|расч[её]т", re.IGNORECASE)


def is_already_done(entry_type: str, title: str, execution: Mapping[str, Any] | None) -> bool:
    """Should this entry be skipped because the event already happened."""
    if not execution:
        return False
    title = title or ""
    if execution.get("contract_signed") and _CONTRACT_SIGNED_TITLES.search(title):
        return True
    if execution.get("transfer_completed"):
        if (
            entry_type in _TRANSFER_TYPES
            and _TRANSFER_TITLES.search(title)
            and not _PAYMENT_TITLES.search(title)
        ):
            return True
    return False

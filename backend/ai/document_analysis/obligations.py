"""Deterministic obligations and key dates of a contract.

The Qwen stage fills ``obligations``/``key_dates`` when the model is available.
When it is not (``anchors_only``), the contract still names its deadlines in
plain Russian sentences — «задаток … в течение 5 дней», «зарегистрировать
переход права … до 20.01.2027», «передать объект по акту … в течение 10 дней».
This module reads those sentences with patterns and computes the due date from
the document date, so the calendar gets its entries without the model.

Obligation kinds are the post-OCR canonical ones:
``payment`` (деньги по сделке), ``registration``, ``handover``,
``deregistration``, ``utilities``, ``notary``.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from .normalize import clean_text_value, parse_date

_SENTENCE_SPLIT = re.compile(r"(?<=[.;!?])\s+|\n+")

_DEADLINE_DAYS = re.compile(
    r"в\s+течен\w*\s+(\d{1,3})\s*(?:\([^)]*\)\s*)?"
    r"(календарн\w*\s+|рабоч\w*\s+)?(?:дн\w*|банковск\w*\s+дн\w*)",
    re.IGNORECASE,
)
_DEADLINE_DATE = re.compile(
    r"(?:до|не\s+позднее|в\s+срок\s+до|к)\s+(\d{1,2}[./]\d{1,2}[./]\d{4}|\d{1,2}\s+[а-яё]+\s+\d{4}\s*г?\.?)",
    re.IGNORECASE,
)
_MONEY = re.compile(
    r"(\d[\d\s\u00a0]{2,}(?:[.,]\d{1,2})?)\s*(?:\([^)]*\)\s*)?(?:руб|₽|р\.)",
    re.IGNORECASE,
)

# (pattern, kind, title) — the first rule that matches a sentence owns it.
_OBLIGATION_RULES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"задат|аванс|предоплат", re.IGNORECASE), "payment", "Внесение задатка (аванса)"),
    (
        re.compile(r"окончательн\w*\s+(?:расч|платеж)|оставш\w*\s+част\w*\s+цен|полн\w*\s+расчет", re.IGNORECASE),
        "payment",
        "Окончательный расчёт по договору",
    ),
    (
        re.compile(
            r"регистрац\w*\s+переход|зарегистрир\w*\s+переход|(?:права?|договор\w*)\s+(?:собственности\s+)?подлеж\w*\s+государственн\w*\s+регистрац",
            re.IGNORECASE,
        ),
        "registration",
        "Государственная регистрация перехода права (договора)",
    ),
    (
        re.compile(r"переда\w*\s+(?:объект|недвижим|квартир|помещен|имуществ)|передаточн\w*\s+акт", re.IGNORECASE),
        "handover",
        "Передача объекта по передаточному акту",
    ),
    (
        re.compile(r"снят\w*\s+с\s+регистрационн|освобод\w*\s+(?:помещен|квартир|объект)", re.IGNORECASE),
        "deregistration",
        "Освобождение объекта и снятие с регистрационного учёта",
    ),
    (
        re.compile(r"задолженност\w*\s+по\s+(?:коммунальн|жилищн|эксплуатационн)", re.IGNORECASE),
        "utilities",
        "Погашение задолженности по коммунальным платежам",
    ),
    (
        re.compile(r"нотариальн\w*\s+(?:удостовер|согласи)|согласи\w*\s+супруг", re.IGNORECASE),
        "notary",
        "Нотариальное удостоверение / согласие супруга",
    ),
)

# Monetary kinds get their amount from the anchors' named amount.
_KIND_AMOUNT = {
    "payment": ("deposit", "remainder"),
}

# Sentence fragments that name a date but are not an obligation of ours.
_NOISE = re.compile(
    r"дата\s+подписани|настоящ\w*\s+договор\s+вступает|выдан\w*\s+нотариус|свидетельств\w*\s+о\s+браке",
    re.IGNORECASE,
)

_KEY_DATE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("transfer_deadline", re.compile(r"переда\w*\s+(?:объект|недвижим|квартир)|передаточн\w*\s+акт", re.IGNORECASE)),
    ("registration_deadline", re.compile(r"регистрац\w*\s+переход|зарегистр\w*\s+переход", re.IGNORECASE)),
    ("payment_deadline", re.compile(r"окончательн\w*\s+расч|полн\w*\s+расчет", re.IGNORECASE)),
    ("deregistration_deadline", re.compile(r"снят\w*\s+с\s+регистрационн", re.IGNORECASE)),
)


def _deadline(sentence: str, base: date | None) -> tuple[int | None, date | None]:
    """(days after signing, calendar date) named by one sentence."""
    m = _DEADLINE_DAYS.search(sentence)
    days = int(m.group(1)) if m else None
    if days is not None and days > 730:
        days = None
    explicit = None
    m = _DEADLINE_DATE.search(sentence)
    if m:
        explicit = parse_date(m.group(1))
        if explicit is None:
            # «до 20 января 2027 г.» — parse_date already handles text dates;
            # a bare «к 20.01.2027» is handled by the numeric branch.
            explicit = parse_date(m.group(1).rstrip("."))
    if explicit is None and m is None:
        explicit = parse_date(sentence)
    if explicit is None and days is not None and base is not None:
        explicit = base + timedelta(days=days)
    return days, explicit


def _money(sentence: str) -> str | None:
    """The ruble sum named in one sentence, as a plain decimal string."""
    m = _MONEY.search(sentence)
    if not m:
        return None
    raw = m.group(1).replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        return str(float(raw)).rstrip("0").rstrip(".") if "." in raw else raw
    except ValueError:
        return None


def extract_obligations(
    text: str,
    *,
    base_date: date | None = None,
    amounts: dict | None = None,
    limit: int = 12,
) -> list[dict]:
    """Obligations named by the contract, with a resolved due date."""
    if not text:
        return []
    amounts = amounts or {}
    seen: set[str] = set()
    out: list[dict] = []
    for raw in _SENTENCE_SPLIT.split(text):
        sentence = clean_text_value(raw)
        if len(sentence) < 15 or _NOISE.search(sentence):
            continue
        # The duty is named by the first verb phrase of the sentence: «передать
        # Объект по передаточному акту … с момента регистрации перехода права»
        # is a handover, not a registration. Pick the earliest matching rule.
        matches = sorted(
            (
                (pattern.search(sentence).start(), kind, title)
                for pattern, kind, title in _OBLIGATION_RULES
                if pattern.search(sentence)
            ),
            key=lambda item: item[0],
        )
        for _, kind, title in matches:
            if kind in seen:
                continue
            days, due = _deadline(sentence, base_date)
            if due is None:
                continue
            amount = _money(sentence)
            if amount is None:
                for name in _KIND_AMOUNT.get(kind, ()):
                    if amounts.get(name) is not None:
                        amount = str(amounts[name])
                        break
            out.append(
                {
                    "kind": kind,
                    "title": title,
                    "description": sentence[:500],
                    "deadline_days": days,
                    "deadline_date": due.isoformat(),
                    "amount": amount,
                }
            )
            seen.add(kind)
            break
        if len(out) >= limit:
            break
    return out


def _explicit_date(sentence: str) -> date | None:
    m = _DEADLINE_DATE.search(sentence)
    if not m:
        return None
    return parse_date(m.group(1)) or parse_date(m.group(1).rstrip("."))


def extract_key_dates(text: str, *, base_date: date | None = None) -> dict[str, date]:
    """Named dates of the contract itself (signing, transfer, registration…).

    An explicit calendar date always wins over «в течение N дней»: the deadline
    of a step may be given twice, and «до 20.06.2026» is the true one.
    """
    if not text:
        return {}
    out: dict[str, date] = {}
    if base_date is not None:
        out["contract_date"] = base_date
    explicit: dict[str, date] = {}
    relative: dict[str, date] = {}
    for raw in _SENTENCE_SPLIT.split(text):
        sentence = clean_text_value(raw)
        if len(sentence) < 15:
            continue
        for name, pattern in _KEY_DATE_RULES:
            if name in explicit or not pattern.search(sentence):
                continue
            named = _explicit_date(sentence)
            if named is not None:
                explicit[name] = named
                continue
            if name in relative:
                continue
            days, due = _deadline(sentence, base_date)
            if due is not None:
                relative[name] = due
    for name, value in relative.items():
        out.setdefault(name, value)
    for name, value in explicit.items():
        out[name] = value
    return out

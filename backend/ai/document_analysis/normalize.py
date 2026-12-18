"""Deterministic layer: OCR text repair, identifier validation, pattern anchors.

Tesseract output for scanned Russian contracts frequently arrives one word per
line (``ДОГОВОР\\n№\\n4471-СМ\\nкупли-продажи``).  Everything downstream —
regex anchors and the LLM prompt — needs readable paragraphs, so
:func:`refold_lines` rebuilds them first.

The validators here are the source of truth for identifiers: a value that fails
an official checksum is never promoted to the analysis result, whatever the LLM
claims.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# ── OCR text repair ──────────────────────────────────────────────────

_PAGE_MARKER = re.compile(r"^---\s*Page\s+\d+\s*---$", re.IGNORECASE)
_CLAUSE = re.compile(r"^\d+(?:\.\d+)*\.?$")


def refold_lines(text: str) -> str:
    """Join the Tesseract "one token per line" artefact back into paragraphs.

    Only runs when the majority of non-empty lines are 1–2 tokens; normal text
    is returned untouched.  A line that looks like a clause number
    (``2.1.``) and follows terminal punctuation starts a new paragraph.
    """
    if not text:
        return text
    lines = [ln.strip() for ln in text.splitlines()]
    meaningful = [ln for ln in lines if ln and not _PAGE_MARKER.match(ln)]
    if len(meaningful) < 4:
        return text
    short = sum(1 for ln in meaningful if len(ln.split()) <= 2)
    if short / len(meaningful) < 0.6:
        return text

    out: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            out.append(" ".join(buf))
            buf.clear()

    for line in lines:
        if not line:
            flush()
            continue
        if _PAGE_MARKER.match(line):
            flush()
            out.append(line)
            continue
        if _CLAUSE.match(line) and buf and buf[-1].endswith((".", ",", ";", ":")):
            flush()
        buf.append(line)
    flush()
    return "\n".join(out)


def squeeze_whitespace(text: str) -> str:
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ── Identifier checksums ────────────────────────────────────────────

def digits_only(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def inn_valid(inn: str) -> bool:
    """10-digit (org) and 12-digit (person) INN checksums from ФНС."""
    d = digits_only(inn)
    if len(d) == 10:
        weights = (2, 4, 10, 3, 5, 9, 4, 6, 8)
        control = sum(int(x) * w for x, w in zip(d, weights)) % 11 % 10
        return control == int(d[9])
    if len(d) == 12:
        w1 = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
        w2 = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
        c1 = sum(int(x) * w for x, w in zip(d, w1)) % 11 % 10
        c2 = sum(int(x) * w for x, w in zip(d, w2)) % 11 % 10
        return c1 == int(d[10]) and c2 == int(d[11])
    return False


def ogrn_valid(ogrn: str) -> bool:
    d = digits_only(ogrn)
    if len(d) == 13:
        return int(d[:12]) % 11 % 10 == int(d[12])
    if len(d) == 15:
        return int(d[:14]) % 13 % 10 == int(d[14])
    return False


def snils_valid(snils: str) -> bool:
    d = digits_only(snils)
    if len(d) != 11:
        return False
    base = d[:9]
    total = sum(int(c) * (9 - i) for i, c in enumerate(base))
    if total < 100:
        check = total
    elif total in (100, 101):
        check = 0
    else:
        check = total % 101
        if check == 100:
            check = 0
    return check == int(d[9:11])


_CADASTRAL = re.compile(r"^\d{2}:\d{2}:\d{6,7}:\d{1,6}$")


def cadastral_valid(value: str) -> bool:
    return bool(_CADASTRAL.match((value or "").strip()))


def passport_valid(series: str, number: str) -> bool:
    return bool(re.fullmatch(r"\d{4}", digits_only(series))) and bool(
        re.fullmatch(r"\d{6}", digits_only(number))
    )


# ── Value normalisation ─────────────────────────────────────────────

_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11,
    "декабря": 12,
}
_TEXT_DATE = re.compile(
    r"\b(\d{1,2})[»\"'’]?\s+(января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)\s+(\d{4})",
    re.IGNORECASE,
)
_NUM_DATE = re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b")

#: Words that introduce the document's own number ("ДОГОВОР № 4471-СМ").
#: A bare uppercase run is not enough: "ТП № 27" (passport office) must not win.
_DOC_NUMBER_WORD = (
    r"ДОГОВОР\w*|АКТ\w*|СОГЛАШЕНИ\w+|КОНТРАКТ\w*|ПОЛИС\w*|"
    r"СЧ[ЕЁ]Т\w*|НАКЛАДНАЯ|ДОВЕРЕННОСТЬ|РАСПИСКА"
)
_NUMBER_RE = re.compile(
    rf"(?:{_DOC_NUMBER_WORD})[^\n]{{0,40}}?№\s*(?P<num>[\wА-ЯЁа-яё\-/]{{1,32}})",
    re.IGNORECASE,
)

#: Document-type words used to locate the document's own date as opposed to a
#: referenced one ("К договору ... от 26.05.2026" is not the act's date).
_DOC_KEYWORD_RE = re.compile(
    rf"\b(?:{_DOC_NUMBER_WORD})\b",
    re.IGNORECASE,
)


def parse_date(value: str | date | None) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    s = str(value).strip()
    m = _NUM_DATE.search(s)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    m = _TEXT_DATE.search(s)
    if m:
        try:
            return date(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)))
        except ValueError:
            return None
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        return None


_AMOUNT = re.compile(r"\d[\d\s\u00a0]*(?:[.,]\d{1,2})?")


def parse_amount(value: str | int | float | Decimal | None) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    s = str(value).strip().replace("\u00a0", " ")
    s = re.sub(r"(руб\.?|рублей|₽|коп\.?|копеек)", "", s, flags=re.IGNORECASE).strip()
    m = _AMOUNT.search(s)
    if not m:
        return None
    raw = m.group(0).replace(" ", "").replace(",", ".")
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def clean_text_value(value: str) -> str:
    if not value:
        return ""
    value = re.sub(r"\s+", " ", str(value)).strip(" .,;:")
    return value


# ── Pattern anchors ─────────────────────────────────────────────────

_ORG_SUFFIX = (
    r"(?:ООО|АО|ПАО|ЗАО|ИП|ОАО|ФГУП|ГУП|ГБУ|ГКУ|МУП|НКО|ТСЖ|ЖСК|СНТ|Комитет|"
    r"Учреждение|Фонд|Департамент|Администрация)"
)


def _primary_date(folded: str, dates_with_pos: list[tuple[int, date | None]]) -> date | None:
    """Pick the document's own date instead of a date it merely refers to.

    The document's own date follows its title; a referenced document is quoted
    before it — an act opens with "К договору ... от 26.05.2026" and only then
    gives its own "«29» июня 2026". So: take the first date that appears after
    the first document keyword that is not itself a reference ("К договору").
    """
    candidates = sorted((item for item in dates_with_pos if item[1]), key=lambda item: item[0])
    if not candidates:
        return None

    for match in _DOC_KEYWORD_RE.finditer(folded[:4000]):
        before = folded[max(0, match.start() - 14):match.start()]
        if re.search(r"(?:^|\s)[Кк]\s+$", before) or re.search(
            r"(?:во\s+исполнение|на\s+основании)\s+$", before, re.IGNORECASE
        ):
            continue  # the keyword introduces a reference, not this document
        for pos, value in candidates:
            if pos >= match.start():
                return value
        break
    return candidates[0][1]


#: Words introducing a cross-reference, e.g. "К договору ... №", "в соответствии с договором ... №".
_REFERENCE_MARKER = re.compile(
    r"(?:^|\s)(?:к|ко|с|со|по|согласно|во\s+исполнение|на\s+основании|в\s+соответствии\s+с)(?:\s|$)"
)


def _is_reference_number(text: str, start: int) -> bool:
    """True when the match is part of a reference to another document."""
    window = text[max(0, start - 60):start].lower()
    return bool(_REFERENCE_MARKER.search(window))


def extract_anchors(text: str) -> dict:
    """Deterministic fields every stage can trust more than a generative guess."""
    folded = refold_lines(text)
    anchors: dict = {"text": folded}

    m = None
    for candidate in _NUMBER_RE.finditer(folded):
        # "К договору ... № 4471-СМ" is a reference to another document, not
        # this document's own number.
        if _is_reference_number(folded, candidate.start()):
            continue
        m = candidate
        break
    if m:
        anchors["number"] = clean_text_value(m.group("num"))

    dates_with_pos = [
        (m.start(), parse_date(m.group(0))) for m in _NUM_DATE.finditer(folded)
    ] + [(m.start(), parse_date(m.group(0))) for m in _TEXT_DATE.finditer(folded)]
    ordered = [d for _, d in sorted(dates_with_pos, key=lambda x: x[0]) if d]
    anchors["dates"] = ordered
    primary = _primary_date(folded, dates_with_pos)
    if primary:
        # The document's own date first: downstream merge takes [0].
        anchors["dates"] = [primary] + [d for d in ordered if d != primary]
        anchors["date"] = primary

    inns = {}
    for m in re.finditer(r"ИНН\s*[:\s]?\s*(\d{10,12})", folded):
        v = m.group(1)
        inns[v] = inn_valid(v)
    anchors["inns"] = inns

    ogrns = {}
    for m in re.finditer(
        r"(?:ОГРН|основной\s+государственный\s+регистрационный\s+номер)\s*[:\s]?\s*(\d{13,15})",
        folded,
        re.IGNORECASE,
    ):
        v = m.group(1)
        ogrns[v] = ogrn_valid(v)
    anchors["ogrns"] = ogrns

    kpps = set(re.findall(r"КПП\s*[:\s]?\s*(\d{9})", folded))
    anchors["kpps"] = sorted(kpps)

    cadastrals = {v for v in re.findall(r"\b\d{2}:\d{2}:\d{6,7}:\d{1,6}\b", folded)
                  if cadastral_valid(v)}
    anchors["cadastrals"] = sorted(cadastrals)

    snils = sorted({digits_only(v) for v in re.findall(r"СНИЛС\s*[:\s]?([\d\s\-]{11,16})", folded)})
    anchors["snils"] = [s for s in snils if snils_valid(s)]

    passports = []
    for m in re.finditer(r"паспорт[^\d]{0,20}(\d{2})\s*(\d{2})\s*(\d{6})", folded, re.IGNORECASE):
        series, number = m.group(1) + m.group(2), m.group(3)
        if passport_valid(series, number):
            passports.append({"series": series, "number": number})
    for m in re.finditer(r"серия\s*(\d{4})\s*(?:номер|№)\s*(\d{6})", folded, re.IGNORECASE):
        if passport_valid(m.group(1), m.group(2)):
            passports.append({"series": m.group(1), "number": m.group(2)})
    anchors["passports"] = passports

    m = re.search(r"площад\w*[^\d]{0,15}([\d\s.,]+)\s*кв\.?\s*м", folded, re.IGNORECASE)
    if m:
        anchors["area_sqm"] = parse_amount(m.group(1))

    amounts = {}
    price = re.search(
        r"Цена\s+продажи[\w\s]*?составляет\s+([\d\s\u00a0]+?)\s*\([^)]*\)\s*рубл",
        folded, re.IGNORECASE,
    )
    if price:
        amounts["price"] = parse_amount(price.group(1))
    deposit = re.search(
        r"задаток[^\d]{0,60}?([\d\s\u00a0]{4,})\s*\([^)]*\)\s*рубл", folded, re.IGNORECASE
    )
    if deposit:
        amounts["deposit"] = parse_amount(deposit.group(1))
    remainder = re.search(
        r"оставшаяся\s+часть[^\d]{0,80}?составляет\s+([\d\s\u00a0]{4,})\s*\([^)]*\)\s*рубл",
        folded, re.IGNORECASE,
    )
    if remainder:
        amounts["remainder"] = parse_amount(remainder.group(1))
    vat = re.search(
        r"НДС[^\d]{0,80}?составляет\s+([\d\s\u00a0]{4,})\s*\([^)]*\)\s*рубл", folded, re.IGNORECASE
    )
    if vat:
        amounts["vat"] = parse_amount(vat.group(1))
    anchors["amounts"] = {k: v for k, v in amounts.items() if v is not None}

    m = re.search(r"по\s+адресу:\s*(.{10,220}?)(?:,\s*площад|;|\n)", folded, re.IGNORECASE)
    if m:
        anchors["property_address"] = clean_text_value(m.group(1))

    anchors["tax_notes"] = extract_tax_notes(folded)

    type_hint = _detect_type(folded, anchors)
    anchors["type_hint"] = type_hint
    return anchors


_TAX_AGENT_RE = re.compile(
    r"(?:пункт\w*\s+3\s+стать[иье]\s+161|п\.?\s*3\s*ст\.?\s*161|стать[иье]\s+161\s+Налогового\s+кодекса)",
    re.IGNORECASE,
)


def extract_tax_notes(text: str) -> list[dict]:
    """Tax duties the contract states outright, with the sentence as evidence.

    НДС as a tax-agent duty is not a payment date or a party attribute, so the
    model often drops it. The wording is formulaic («уплата НДС … пунктом 3
    статьи 161 … осуществляется Покупателем»), so the pattern layer keeps it.
    """
    folded = refold_lines(text)
    notes: list[dict] = []
    seen: set[str] = set()
    vat_amount = _find_vat_amount(folded)
    for match in _TAX_AGENT_RE.finditer(folded):
        window = folded[max(0, match.start() - 250) : match.end() + 500]
        quote = _tax_quote(window)
        if not quote:
            continue
        key = quote[:80]
        if key in seen:
            continue
        seen.add(key)
        notes.append(
            {
                "kind": "vat_agent",
                "payer": "buyer",
                "legal_basis": "п. 3 ст. 161 НК РФ",
                "amount": vat_amount,
                "quote": quote[:600],
            }
        )
    return notes


def _find_vat_amount(text: str) -> Decimal | None:
    """Explicit VAT amount stated in the document, if any."""
    for pattern in (
        r"НДС[^\d]{0,80}?составляет\s+([\d\s\u00a0]{4,})",
        r"в\s+том\s+числе[^\d]{0,160}?([\d\s\u00a0]{7,})\s*рубл",
    ):
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            amount = parse_amount(m.group(1))
            if amount is not None:
                return amount
    return None


def _tax_quote(window: str) -> str:
    sentences = re.split(r"(?<=[.;])\s+", window)
    picked = [
        sentence
        for sentence in sentences
        if re.search(r"НДС|добавленн", sentence, re.IGNORECASE)
        and re.search(r"покупател", sentence, re.IGNORECASE)
    ]
    if not picked:
        return ""
    return clean_text_value(" ".join(picked))


_TYPE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("dkp", ("договор купли-продажи", "купли-продажи")),
    ("lease", ("договор аренды", "договор найма")),
    ("act", ("передаточный акт", "акт приема-передачи", "акт приёма-передачи")),
    ("receipt", ("расписка", "квитанция")),
    ("invoice", ("счет-фактура", "счёт-фактура", "упд", "счет на оплату")),
    ("power_of_attorney", ("доверенность", "уполномочива")),
    ("egrn", ("выписка из егрн", "егрн", "единого государственного реестра недвижимости")),
    ("passport", ("паспорт гражданина", "код подразделения")),
    ("contract", ("договор",)),
]

# Rules searched in the title zone (the beginning of the OCR text), in priority
# order. An act starts with «К договору № … АКТ приёма-передачи», so the act
# phrase must win over the reference to the parent contract; an ЕГРН extract
# starts with «Выписка из …» and must win over deals mentioned further down.
_TITLE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("egrn", ("выписка из егрн", "выписка из единого государственного реестра")),
    ("act", ("передаточный акт", "акт приема-передачи", "акт приёма-передачи")),
    ("dkp", ("купли-продажи", "договор купли-продажи")),
    ("lease", ("договор аренды", "договор найма")),
    ("invoice", ("счет-фактура", "счёт-фактура", "универсальный передаточный документ")),
    ("receipt", ("расписка", "квитанция")),
    ("power_of_attorney", ("доверенность",)),
]

_TITLE_CHARS = 250


def _best_type(text: str, *, min_hits: int = 1) -> str:
    best, best_hits = "unknown", 0
    for name, needles in _TYPE_RULES:
        hits = sum(1 for needle in needles if needle in text)
        if hits > best_hits:
            best, best_hits = name, hits
    return best if best_hits >= min_hits else "unknown"


def _detect_type(text: str, anchors: dict) -> str:
    """Detect the document type, preferring the title over body references.

    The body of a sale contract repeatedly mentions «выписка из ЕГРН» and the
    passports of the parties, so plain keyword counting used to win for those
    references and labelled a ДКП as an ЕГРН extract. The title zone decides
    first; keyword counting over the body is only a fallback.
    """
    head = text[:2500].lower()
    title = head[:_TITLE_CHARS]
    for name, needles in _TITLE_RULES:
        if any(needle in title for needle in needles):
            return "egrn" if name == "passport" and anchors.get("cadastrals") else name
    best = _best_type(head)
    if best == "passport" and anchors.get("cadastrals"):
        return "egrn"
    return best

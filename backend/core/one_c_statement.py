"""Выписка по счёту в формате обмена 1С («1CClientBankExchange»).

Банки и 1С отдают выписку не таблицей и не PDF, а текстовым файлом обмена:

    1CClientBankExchange
    РасчСчет=40802810326320002685
    СекцияДокумент=Платежное поручение входящее
    Номер=123
    Дата=05.01.2026
    Сумма=150000.00
    Плательщик=ООО "Ромашка"
    Получатель=ИП Шульгина И.Ю.
    НазначениеПлатежа=Оплата по договору № 5 от 01.01.2026
    КонецДокумента

Гнать такой файл через языковую модель бессмысленно: это машинный формат на
сотни тысяч символов, а нужны из него строки — дата, номер, сумма, контрагент,
назначение. Поэтому разбираем детерминированно, а модель не вызываем вовсе.

Направление платежа определяется по счёту: если в документе наш счёт указан у
получателя — деньги пришли (кредит), если у плательщика — ушли (дебет).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from backend.application.bank_statement_cycle import ParsedStatement, StatementTransaction

#: Маркер формата в первой строке файла.
_MARKER = "1cclientbankexchange"

_CONTRACT = re.compile(r"договор\w*\s*№\s*([\w\-/]+)", re.IGNORECASE)

#: Поля, которые 1С повторяет в каждой секции.
_WANTED = {
    "номер",
    "дата",
    "сумма",
    "плательщик",
    "плательщиксчет",
    "плательщикинн",
    "получатель",
    "получательсчет",
    "получательинн",
    "назначениеплатежа",
    "видоперации",
}


def looks_like_1c_exchange(text: str) -> bool:
    """True, если текст — файл обмена 1С (первая значимая строка — маркер)."""
    for line in (text or "").splitlines()[:5]:
        if line.strip().lower() == _MARKER:
            return True
    return False


def _amount(raw: str) -> Decimal:
    """«1 234 567,89» и «1234567.89» → Decimal, мусор → 0."""
    cleaned = str(raw or "").replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _date(raw: str) -> date | None:
    parts = str(raw or "").strip().split(".")
    if len(parts) != 3:
        return None
    try:
        return date(int(parts[2]), int(parts[1]), int(parts[0]))
    except ValueError:
        return None


def _sections(text: str) -> list[dict[str, str]]:
    """Секции документов: каждая начинается с «СекцияДокумент=…»."""
    documents: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().lower()
        if key == "секциядокумент":
            current = {"секциядокумент": value.strip()}
            documents.append(current)
            continue
        if current is None:
            continue
        if key == "конецдокумента":
            current = None
            continue
        if key in ("конецфайла",):
            current = None
            continue
        if key in _WANTED:
            current[key] = value.strip()
    return documents


def parse_1c_exchange(text: str) -> ParsedStatement:
    """Разобрать файл обмена 1С в те же строки, что и текстовую выписку."""
    parsed = ParsedStatement()
    head: dict[str, str] = {}
    for raw in (text or "").splitlines():
        if raw.strip().lower().startswith("секциядокумент"):
            break
        key, _, value = raw.partition("=")
        head[key.strip().lower()] = value.strip()

    our_account = head.get("расчсчет", "")
    parsed.account_number = our_account
    parsed.period_from = _date(head.get("датаначала", ""))
    parsed.period_to = _date(head.get("датаконца", ""))
    if head.get("начальныйостаток"):
        parsed.opening_balance = _amount(head["начальныйостаток"])
    if head.get("конечныйостаток"):
        parsed.closing_balance = _amount(head["конечныйостаток"])

    for section in _sections(text):
        op_date = _date(section.get("дата", ""))
        total = _amount(section.get("сумма", ""))
        if op_date is None or total == 0:
            continue
        payer_account = section.get("плательщиксчет", "")
        payee_account = section.get("получательсчет", "")
        # Наш счёт у получателя — деньги пришли; у плательщика — ушли.
        incoming = bool(our_account) and payee_account == our_account
        outgoing = bool(our_account) and payer_account == our_account
        if incoming and outgoing:  # перевод между своими счетами: считаем приход
            outgoing = False
        if not incoming and not outgoing:
            # Наш счёт не назван: смотрим на вид операции.
            incoming = "входящ" in section.get("секциядокумент", "").lower()

        purpose = section.get("назначениеплатежа", "")
        counterparty = (
            section.get("плательщик", "") if incoming else section.get("получатель", "")
        )
        contract = ""
        if match := _CONTRACT.search(purpose):
            contract = match.group(1)

        parsed.transactions.append(
            StatementTransaction(
                number=len(parsed.transactions) + 1,
                operation_date=op_date,
                document_number=section.get("номер", ""),
                purpose=purpose,
                counterparty=counterparty,
                contract_number=contract,
                debit=Decimal("0") if incoming else total,
                credit=total if incoming else Decimal("0"),
            )
        )
    return parsed
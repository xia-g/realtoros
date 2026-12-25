"""Платёжное поручение: разбор реквизитов → проведение платежа по сделке.

Платёжное поручение — самостоятельный документ, а не банковская выписка:
одна операция с суммой, датой, плательщиком, получателем и назначением.
Проведение идёт через ``PaymentRecordingService`` (слой ``deal_payments``),
то есть в каноническом платёжном домене, а не в legacy ``accounting.*``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.payment_domain.recording import (
    AllocationInput,
    PaymentInput,
    PaymentRecordingService,
)
from backend.application.operation_review import OperationReviewService
from backend.core.contract_ref import contract_from_text

_PAYMENT_ORDER_RE = re.compile(
    r"плат[её]жн\w*\s+поручени|поручени\w*\s*(?:№|N\s*)?\s*\d",
    re.IGNORECASE,
)
_DATE_TOKEN_RE = re.compile(r"(?<!\d)(\d{2})[.\-/](\d{2})[.\-/](\d{4})(?!\d)")
_DATE_RE = _DATE_TOKEN_RE
_NUMBER_RE = re.compile(
    r"(?:поручени[ея]\s*(?:№|N)?|№)\s*([\w\u0400-\u04ff\-/]+)", re.IGNORECASE
)
_NUMBER_LINE_RE = re.compile(r"плат[её]жн\w*\s+поручени[ея]", re.IGNORECASE)
_PURPOSE_LABEL_RE = re.compile(r"назначени[ея]\s+платежа", re.IGNORECASE)
_PARTY_HINT_RE = re.compile(
    r"\b(?:ООО|ОАО|ЗАО|ПАО|АО|ИП|ГКУ|ГБУ|ГУП|МУП|МБУ|ФГБУ|ФГУП|АНО|НКО|ТСЖ|ЖСК)\b"
)
_FIO_LINE_RE = re.compile(r"[А-ЯЁ][а-яё\-]+(?:\s+[А-ЯЁ][а-яё\-]+){1,2}")
_PURPOSE_RE = re.compile(
    r"назначени[ея]\s+платежа\s*:?\s*(.+?)(?="
    r"\n\s*(?:подпис|м\.?\s*п|отметк|поступ\.?\s+в\s+банк|банк\s+плательщика)|$)",
    re.IGNORECASE | re.DOTALL,
)
_PAYER_RE = re.compile(
    r"(?<!банк )плательщик\s*:?\s*(.+?)(?=\n|сч[её]т|бин|инн|кпп|банк|$)", re.IGNORECASE
)
_RECIPIENT_RE = re.compile(
    r"(?<!банк )получател[ья]\s*:?\s*(.+?)(?=\n|сч[её]т|бин|инн|кпп|банк|$)", re.IGNORECASE
)
_SUM_RE = re.compile(
    r"сумма(?:\s+платежа)?\s*:?\s*([0-9][0-9\s\u00a0.,\-\u2010-\u2015]{1,24})", re.IGNORECASE
)
_AMOUNT_RE = re.compile(
    r"(?<!\d)(\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?|\d+[.,]\d{2})(?!\d)"
)


@dataclass(frozen=True)
class PaymentOrderData:
    number: str
    paid_at: date
    amount: Decimal
    payer: str
    recipient: str
    purpose: str
    contract_number: str
    direction: str
    payment_type: str


def looks_like_payment_order(text: str | None) -> bool:
    body = str(text or "")
    if not _PAYMENT_ORDER_RE.search(body):
        return False
    return not re.search(r"выписк\w*\s+по\s+сч[её]т|оборот\w*\s+по\s+сч[её]т", body, re.IGNORECASE)


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _to_decimal(raw: Any) -> Decimal | None:
    if raw is None:
        return None
    if isinstance(raw, Decimal):
        return raw if raw > 0 else None
    if isinstance(raw, (int, float)):
        value = Decimal(str(raw))
        return value if value > 0 else None
    body = str(raw).replace("\u00a0", " ").strip()
    body = re.sub(r"[^\d,.\-\u2010-\u2015]", "", body)
    # Бланк пишет рубли и копейки через тире: «13082200-00» / «13082200‑00»
    body = re.sub(r"(?<=\d)[\-\u2010-\u2015](?=\d{2}$)", ".", body)
    body = body.replace(",", ".")
    if body.count(".") > 1:
        head, _, tail = body.rpartition(".")
        body = head.replace(".", "") + "." + tail
    try:
        value = Decimal(body)
    except (InvalidOperation, ValueError):
        return None
    return value if value > 0 else None


def _parse_date(raw: Any) -> date | None:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    value = str(raw or "").strip()
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value[:10], fmt).date()
        except ValueError:
            continue
    return None


def _amount_from_analysis(analysis: Mapping[str, Any]) -> Decimal | None:
    amounts = analysis.get("amounts")
    candidates: list[tuple[str, Decimal]] = []
    if isinstance(amounts, Mapping):
        for kind, value in amounts.items():
            parsed = _to_decimal(value)
            if parsed is not None:
                candidates.append((str(kind), parsed))
    elif isinstance(amounts, list):
        for item in amounts:
            if isinstance(item, Mapping):
                parsed = _to_decimal(item.get("amount") or item.get("value"))
                kind = str(item.get("kind") or item.get("type") or "")
            else:
                parsed = _to_decimal(item)
                kind = ""
            if parsed is not None:
                candidates.append((kind, parsed))
    for kind, value in candidates:
        if kind.lower() in {"price", "total", "payment", "sum", "amount"}:
            return value
    return max((value for _, value in candidates), default=None)


def _party_from_text(pattern: re.Pattern[str], body: str) -> str:
    match = pattern.search(body)
    if not match:
        return ""
    return _clean(match.group(1))[:200]


def _parties_from_analysis(analysis: Mapping[str, Any]) -> tuple[str, str]:
    payer = recipient = ""
    for org in analysis.get("organizations") or []:
        if not isinstance(org, Mapping):
            continue
        role = str(org.get("role") or "").lower()
        name = _clean(org.get("name"))
        if not name:
            continue
        if not payer and ("плательщик" in role or role in {"payer", "buyer", "tenant"}):
            payer = name
        if not recipient and ("получател" in role or role in {"recipient", "seller", "landlord"}):
            recipient = name
    return payer, recipient


def _date_near_label(body: str) -> date | None:
    """Дата из поля «Дата» бланка 0401060 (метка может стоять до и после даты)."""
    for match in _DATE_TOKEN_RE.finditer(body):
        after = body[match.end():match.end() + 24]
        before = body[max(0, match.start() - 24):match.start()]
        if re.match(r"\s*Дата\b", after, re.IGNORECASE) or re.search(
            r"(?:^|\n)\s*Дата\s*:?\s*$", before, re.IGNORECASE
        ):
            try:
                return date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
            except ValueError:
                continue
    return None


def _number_from_body(body: str) -> str:
    """Номер поручения: OCR бланка ставит его строкой выше метки."""
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if not _NUMBER_LINE_RE.search(line):
            continue
        inline = re.search(r"№\s*([0-9A-Za-zА-Яа-яЁё\-/]+)", line)
        if inline:
            return _clean(inline.group(1))[:100]
        for prev in range(index - 1, max(-1, index - 4), -1):
            candidate = lines[prev].strip()
            if not candidate or _DATE_TOKEN_RE.fullmatch(candidate):
                continue
            if re.fullmatch(r"[0-9A-Za-zА-Яа-яЁё\-/]{1,30}", candidate) and re.search(r"\d", candidate):
                return candidate
    return ""


def _purpose_from_body(body: str) -> str:
    """Назначение платежа: в бланке метка стоит после текста поля."""
    lines = body.splitlines()
    for index, line in enumerate(lines):
        match = _PURPOSE_LABEL_RE.search(line)
        if not match:
            continue
        inline = _clean(line[match.end():].lstrip(" :"))
        if len(inline) >= 4:
            return inline[:1000]
        collected: list[str] = []
        for prev in reversed(lines[:index]):
            stripped = prev.strip()
            if not stripped:
                if collected:
                    break
                continue
            if not re.search(r"[A-Za-zА-Яа-яЁё]", stripped):
                break
            collected.append(stripped)
            if len(collected) >= 8:
                break
        if collected:
            return _clean(" ".join(reversed(collected)))[:1000]
    return ""


def _party_from_body(body: str, label: str) -> str:
    """Плательщик/получатель: значение на той же строке или выше метки."""
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if re.search(r"банк\w*\s+" + label, line, re.IGNORECASE):
            continue
        match = re.search(label, line, re.IGNORECASE)
        if not match:
            continue
        inline = _clean(line[match.end():].lstrip(" :"))
        if len(inline) >= 3:
            return inline[:200]
        for prev in range(index - 1, max(-1, index - 10), -1):
            candidate = _clean(lines[prev])
            if not candidate:
                continue
            if _PARTY_HINT_RE.search(candidate) or _FIO_LINE_RE.fullmatch(candidate):
                return candidate[:200]
    return ""


def _direction(analysis: Mapping[str, Any], payer: str, recipient: str) -> str:
    our = analysis.get("our_participation") or {}
    participants = our.get("participants") if isinstance(our, Mapping) else None
    own_names: list[str] = []
    for item in participants or []:
        if not isinstance(item, Mapping):
            continue
        role = str(item.get("role") or "").lower()
        if "плательщик" in role or "payer" in role:
            return "out"
        if "получател" in role or "recipient" in role:
            return "in"
        for key in ("own_name", "name"):
            name = _clean(item.get(key)).lower()
            if name:
                own_names.append(name)
    payer_l, recipient_l = payer.lower(), recipient.lower()
    for name in own_names:
        if name and name in recipient_l and name not in payer_l:
            return "in"
        if name and name in payer_l and name not in recipient_l:
            return "out"
    if isinstance(our, Mapping):
        side = str(our.get("side") or "").upper()
        if side == "SELLER":
            return "in"
        if side == "BUYER":
            return "out"
    if re.search(r"поступл|выручк|возврат\s+от|продаж", payer_l or "", re.IGNORECASE):
        return "in"
    return "out"


def _payment_type(direction: str, purpose: str) -> str:
    body = purpose.lower()
    if direction == "in":
        if "комисси" in body or "вознагражд" in body:
            return "commission_income"
        if "задаток" in body or "аванс" in body:
            return "client_deposit"
        return "commission_income"
    if "поставщик" in body or "для клиента" in body or "от имени" in body:
        return "supplier_payment"
    return "expense"


def parse_payment_order(
    text_value: str,
    analysis: Mapping[str, Any] | None = None,
    *,
    today: date | None = None,
) -> tuple[PaymentOrderData | None, list[str]]:
    analysis = analysis or {}
    body = str(text_value or "").replace("\r", "\n").replace("\u00a0", " ")
    errors: list[str] = []

    amount = None
    for match in _SUM_RE.finditer(body):
        candidate = match.group(1)
        if re.search(r"[A-Za-z\u0400-\u04ff]", candidate):
            continue
        amount = _to_decimal(candidate)
        if amount is not None:
            break
    if amount is None:
        amount = _amount_from_analysis(analysis)
    if amount is None:
        match = _AMOUNT_RE.search(body)
        if match:
            amount = _to_decimal(match.group(1))
    if amount is None:
        errors.append("PAYMENT_ORDER_AMOUNT_NOT_FOUND")

    paid_at = _date_near_label(body)
    if paid_at is None:
        for key in ("date", "document_date", "payment_date"):
            paid_at = _parse_date(analysis.get(key))
            if paid_at is not None:
                break
    if paid_at is None:
        match = _DATE_RE.search(body)
        if match:
            try:
                paid_at = date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
            except ValueError:
                paid_at = None
    if paid_at is None:
        errors.append("PAYMENT_ORDER_DATE_NOT_FOUND")

    purpose = _purpose_from_body(body)
    if not purpose:
        purpose_match = _PURPOSE_RE.search(body)
        purpose = _clean(purpose_match.group(1))[:1000] if purpose_match else _clean(
            analysis.get("purpose")
        )[:1000]

    # Номер поручения: бланк надёжнее модели — та иногда ставит в номер дату.
    number = _number_from_body(body)
    if not number:
        number = _clean(analysis.get("document_number") or analysis.get("number"))[:100]
    if not number:
        number_match = _NUMBER_RE.search(body)
        if number_match:
            number = _clean(number_match.group(1))[:100]

    payer = _party_from_body(body, r"плательщик\w*")
    recipient = _party_from_body(body, r"получател[ья]")
    if not payer:
        payer = _party_from_text(_PAYER_RE, body)
    if not recipient:
        recipient = _party_from_text(_RECIPIENT_RE, body)
    if not payer or not recipient:
        analysis_payer, analysis_recipient = _parties_from_analysis(analysis)
        payer = payer or analysis_payer
        recipient = recipient or analysis_recipient

    contract_number = contract_from_text(purpose or body)
    direction = _direction(analysis, payer, recipient)
    payment_type = _payment_type(direction, purpose)

    if errors or amount is None or paid_at is None:
        return None, errors
    return (
        PaymentOrderData(
            number=number,
            paid_at=paid_at,
            amount=amount,
            payer=payer,
            recipient=recipient,
            purpose=purpose,
            contract_number=contract_number,
            direction=direction,
            payment_type=payment_type,
        ),
        [],
    )


async def _deal_for_order(
    session: AsyncSession,
    tenant_id: str | UUID,
    *,
    explicit_deal_id: str | None,
    resolution: Mapping[str, Any] | None,
    contract_number: str,
) -> str | None:
    if explicit_deal_id:
        return str(explicit_deal_id)
    if resolution:
        matched = resolution.get("matched_deal_id")
        decision = str(resolution.get("decision") or "")
        if matched and decision in {"auto_attach", "attach_to_deal", "candidate"}:
            return str(matched)
    if not contract_number:
        return None
    digits = re.sub(r"\D", "", contract_number)
    if len(digits) < 3:
        return None
    rows = await session.execute(
        text(
            """
            SELECT deal_id::text AS deal_id, deal_number
              FROM app.deals
             WHERE tenant_id = CAST(:tenant_id AS uuid)
               AND deleted_at IS NULL
               AND deal_number IS NOT NULL
            """
        ),
        {"tenant_id": str(tenant_id)},
    )
    for row in rows.mappings():
        deal_digits = re.sub(r"\D", "", str(row["deal_number"] or ""))
        if len(deal_digits) >= 3 and (digits in deal_digits or deal_digits in digits):
            return row["deal_id"]
    return None


async def record_payment_order(
    session: AsyncSession,
    *,
    document_id: str,
    tenant_id: str | UUID,
    user_id: str | UUID,
    text_value: str,
    analysis: Mapping[str, Any] | None = None,
    resolution: Mapping[str, Any] | None = None,
    deal_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    data, errors = parse_payment_order(text_value, analysis)
    if data is None:
        return {"applied": False, "status": "review", "errors": errors}
    resolved_deal_id = await _deal_for_order(
        session,
        tenant_id,
        explicit_deal_id=deal_id,
        resolution=resolution,
        contract_number=data.contract_number,
    )
    summary = {
        "number": data.number,
        "amount": str(data.amount),
        "paid_at": data.paid_at.isoformat(),
        "direction": data.direction,
        "payment_type": data.payment_type,
        "payer": data.payer,
        "recipient": data.recipient,
        "purpose": data.purpose,
        "contract_number": data.contract_number,
        "deal_id": resolved_deal_id,
    }
    if dry_run:
        return {"applied": False, "status": "payment_order_preview", "payment_order": summary}

    allocation = AllocationInput(
        amount=data.amount,
        deal_id=UUID(str(resolved_deal_id)) if resolved_deal_id else None,
        allocation_type=data.payment_type,
        contract_ref=data.contract_number or None,
        note=data.purpose or None,
    )
    payload = PaymentInput(
        tenant_id=UUID(str(tenant_id)),
        actor_id=UUID(str(user_id)),
        amount=data.amount,
        paid_at=data.paid_at,
        direction=data.direction,
        method="bank_transfer",
        payment_type=data.payment_type,
        source_type="payment_order",
        source_line_id=data.number or "1",
        source_document_id=str(document_id),
        contract_id=data.contract_number or None,
        description=data.purpose or f"Платёжное поручение № {data.number}".strip(),
        allocations=[allocation],
        document_ref=data.number or str(document_id),
    )
    try:
        async with session.begin_nested():
            result = await PaymentRecordingService(session).record(payload)
    except Exception as exc:  # noqa: BLE001 — показываем причину оператору
        return {
            "applied": False,
            "status": "review",
            "payment_order": summary,
            "error": f"{type(exc).__name__}: {exc}",
        }
    await OperationReviewService(session).record_operation(
        tenant_id=tenant_id,
        source_type="payment_order",
        source_document_id=str(document_id),
        line_number=1,
        operation_date=data.paid_at,
        direction=data.direction,
        amount=data.amount,
        counterparty=data.payer if data.direction == "in" else data.recipient,
        purpose=data.purpose,
        contract_number=data.contract_number,
        payment_type=data.payment_type,
        deal_id=resolved_deal_id,
        payer=data.payer,
        recipient=data.recipient,
        actor_id=user_id,
    )
    summary["payment_id"] = str(result.payment_id)
    summary["state"] = str(result.state)
    summary["duplicate"] = bool(result.duplicate)
    summary["ledger_entry_id"] = str(result.ledger_entry_id) if result.ledger_entry_id else None
    return {
        "applied": True,
        "status": "payment_recorded",
        "deal_id": resolved_deal_id,
        "payment_order": summary,
        "errors": [],
    }

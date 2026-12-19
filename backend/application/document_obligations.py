"""Turn the obligations of an analysed document into calendar entries.

The analysis already names the obligations of the contract and its key dates;
until now nothing wrote them anywhere. This module writes them to
``public.obligations`` — the table behind the «Обязательства / Календарь»
screen — under two operator switches:

* ``ai.post_ocr.obligations.auto_create`` — payment, registration, handover and
  other duties of the contract;
* ``ai.post_ocr.calendar.auto_create`` — the contract's own key dates as
  calendar events (``deal_event``), amount 0.

``ai.post_ocr.calendar.reminder_days`` sets how many days before the due date the
entry is announced. Both switches are off by default: nothing is created until
the operator turns them on. An entry without a resolvable date is skipped — the
calendar never guesses.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from sqlalchemy import text

from backend.ai.document_analysis.execution import is_already_done
from sqlalchemy.ext.asyncio import AsyncSession

OBLIGATIONS_KEY = "ai.post_ocr.obligations.auto_create"
CALENDAR_KEY = "ai.post_ocr.calendar.auto_create"
REMINDER_KEY = "ai.post_ocr.calendar.reminder_days"
TAXES_AUTO_POST_KEY = "ai.post_ocr.taxes.auto_post"
TAX_REMINDER_KEY = "ai.post_ocr.taxes.reminder_days"

OBLIGATION_TITLES = {
    "payment": "Оплата по договору",
    "deposit": "Задаток (аванс)",
    "registration": "Государственная регистрация перехода права",
    "handover": "Передача объекта по акту",
    "transfer": "Передача объекта по акту",
    "deregistration": "Снятие с регистрационного учёта",
    "utilities": "Коммунальные платежи",
    "notary": "Нотариальное удостоверение",
    "tax": "Налог",
}
# The analysis sometimes names the duty, sometimes only the paragraph; the
# obligation_type column stores the canonical kind and the UI names it.
_KNOWN_TYPES = {
    "payment", "deposit", "registration", "handover", "transfer",
    "deregistration", "utilities", "notary", "tax", "other", "deal_event",
}

KEY_DATE_TITLES = {
    "contract_date": "Подписание договора",
    "payment_deadline": "Срок окончательного расчёта",
    "transfer_deadline": "Срок передачи объекта",
    "registration_deadline": "Срок регистрации перехода права",
    "deregistration_deadline": "Срок снятия с регистрационного учёта",
}

_COMPANY_BY_INN = text(
    "SELECT id::text AS id FROM public.companies WHERE inn = :inn LIMIT 1"
)
_COMPANY_BY_NAME = text(
    "SELECT id::text AS id FROM public.companies WHERE lower(name) = lower(:name) LIMIT 1"
)
_COMPANY_INSERT = text(
    """
    INSERT INTO public.companies (id, name, inn, ogrn)
    VALUES (CAST(:id AS uuid), :name, :inn, :ogrn)
    ON CONFLICT (id) DO NOTHING
    """
)
_EXISTS = text(
    """
    SELECT 1 FROM public.obligations
     WHERE company_id = CAST(:company_id AS uuid)
       AND document_id IS NOT DISTINCT FROM CAST(:document_id AS uuid)
       AND obligation_type = :obligation_type
       AND title = :title
       AND due_date = CAST(:due_date AS date)
     LIMIT 1
    """
)
_INSERT = text(
    """
    INSERT INTO public.obligations (
        company_id, obligation_type, title, description, amount, due_date,
        status, document_id, linked_entity_type, linked_entity_id,
        reminder_days, notes
    ) VALUES (
        CAST(:company_id AS uuid), :obligation_type, :title, :description,
        CAST(:amount AS numeric), CAST(:due_date AS date), 'pending',
        CAST(:document_id AS uuid), :linked_entity_type,
        CAST(:linked_entity_id AS uuid), :reminder_days, :notes
    )
    RETURNING id::text AS id
    """
)


def _to_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _to_decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value).replace(" ", "").replace(",", "."))
    except (InvalidOperation, ValueError, AttributeError):
        return Decimal("0")


def _contract_date(analysis: Mapping[str, Any]) -> date | None:
    dates = analysis.get("key_dates") or {}
    for name in ("contract_date", "signing_date"):
        found = _to_date(dates.get(name))
        if found:
            return found
    return _to_date(analysis.get("date"))


def build_entries(
    analysis: Mapping[str, Any] | None,
    *,
    reminder_days: int = 3,
    with_obligations: bool = True,
    with_calendar: bool = False,
    execution: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Obligations and key dates that can become calendar entries.

    Pure function: every entry carries its own due date or is dropped.
    """
    analysis = analysis or {}
    execution = execution if execution is not None else analysis.get("execution")
    base = _contract_date(analysis)
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    if with_obligations:
        for item in analysis.get("obligations") or []:
            if not isinstance(item, Mapping):
                continue
            kind = str(item.get("kind") or "other").strip().lower()
            if kind not in _KNOWN_TYPES or kind == "deal_event":
                kind = "other"
            due = _to_date(item.get("deadline_date"))
            if due is None:
                days = item.get("deadline_days")
                try:
                    days_n = int(days) if days not in (None, "") else None
                except (TypeError, ValueError):
                    days_n = None
                if days_n is not None and base is not None and 0 <= days_n <= 730:
                    due = base + timedelta(days=days_n)
            if due is None:
                continue
            title = OBLIGATION_TITLES.get(kind) or str(item.get("description") or "Обязанность")[:300]
            if is_already_done(kind, title, execution):
                # Сделка/акт уже подписаны: это не будущая обязанность, а факт.
                continue
            key = (kind, title, due.isoformat())
            if key in seen:
                continue
            seen.add(key)
            entries.append(
                {
                    "obligation_type": kind,
                    "title": title[:300],
                    "description": str(item.get("description") or "")[:2000],
                    "amount": _to_decimal(item.get("amount")),
                    "due_date": due,
                    "reminder_days": reminder_days,
                    "notes": "Создано автоматически из анализа документа",
                }
            )

    if with_calendar:
        for name, value in (analysis.get("key_dates") or {}).items():
            due = _to_date(value)
            if due is None:
                continue
            title = KEY_DATE_TITLES.get(name) or str(name)[:300]
            if is_already_done("deal_event", title, execution):
                continue
            key = ("deal_event", title, due.isoformat())
            if key in seen:
                continue
            seen.add(key)
            entries.append(
                {
                    "obligation_type": "deal_event",
                    "title": title[:300],
                    "description": "",
                    "amount": Decimal("0"),
                    "due_date": due,
                    "reminder_days": reminder_days,
                    "notes": "Создано автоматически из анализа документа",
                }
            )
    entries.sort(key=lambda e: e["due_date"])
    return entries


async def _resolve_company(
    session: AsyncSession, *, tenant_id: str, organization: Mapping[str, Any] | None
) -> str | None:
    inn = str((organization or {}).get("inn") or "").strip()
    name = str((organization or {}).get("name") or "").strip()
    if inn:
        row = (await session.execute(_COMPANY_BY_INN, {"inn": inn})).mappings().first()
        if row:
            return row["id"]
    if name:
        row = (await session.execute(_COMPANY_BY_NAME, {"name": name})).mappings().first()
        if row:
            return row["id"]
    org_id = str((organization or {}).get("id") or "").strip()
    if not org_id or not name:
        return None
    await session.execute(
        _COMPANY_INSERT,
        {
            "id": org_id,
            "name": name[:200],
            "inn": inn[:12],
            "ogrn": str((organization or {}).get("ogrn") or "")[:15],
        },
    )
    return org_id


async def write_document_entries(
    session: AsyncSession,
    *,
    tenant_id: str,
    document_id: str,
    deal_id: str | None,
    analysis: Mapping[str, Any] | None,
    organization: Mapping[str, Any] | None,
    reminder_days: int,
    with_obligations: bool,
    with_calendar: bool,
) -> dict[str, Any]:
    """Persist the entries of one document; safe to re-run (deduplicated)."""
    entries = build_entries(
        analysis,
        reminder_days=reminder_days,
        with_obligations=with_obligations,
        with_calendar=with_calendar,
    )
    result: dict[str, Any] = {
        "offered": len(entries),
        "created": 0,
        "skipped": 0,
        "company_id": None,
        "error": None,
    }
    if not entries:
        return result
    company_id = await _resolve_company(session, tenant_id=tenant_id, organization=organization)
    result["company_id"] = company_id
    if not company_id:
        result["error"] = "company_unresolved"
        return result
    for entry in entries:
        params = {
            "company_id": company_id,
            "document_id": document_id or None,
            "obligation_type": entry["obligation_type"],
            "title": entry["title"],
            "due_date": entry["due_date"],
        }
        if (await session.execute(_EXISTS, params)).first():
            result["skipped"] += 1
            continue
        await session.execute(
            _INSERT,
            {
                **params,
                "description": entry["description"],
                "amount": entry["amount"],
                "linked_entity_type": "deal" if deal_id else None,
                "linked_entity_id": deal_id or None,
                "reminder_days": entry["reminder_days"],
                "notes": entry["notes"],
            },
        )
        result["created"] += 1
    return result

_PROPERTY_STATUS_BY_SIDE = {"SELLER": "SOLD", "BUYER": "ACTIVE"}

_PENDING_ENTRIES = text(
    """
    SELECT o.id::text AS id, o.obligation_type, o.title
      FROM public.obligations o
     WHERE o.status = 'pending'
       AND (
            (CAST(:deal_id AS uuid) IS NOT NULL AND o.linked_entity_id = CAST(:deal_id AS uuid))
         OR (CAST(:deal_id AS uuid) IS NOT NULL AND o.document_id IN (
                SELECT d.document_id FROM app.documents d
                 WHERE d.deal_id = CAST(:deal_id AS uuid)))
         OR (CAST(:deal_id AS uuid) IS NULL AND o.document_id = CAST(:document_id AS uuid))
       )
    """
)
_DELETE_ENTRIES = text(
    "DELETE FROM public.obligations WHERE id = CAST(:id AS uuid) AND status = 'pending'"
)


async def retire_completed_entries(
    session: AsyncSession,
    *,
    deal_id: str | None,
    document_id: str | None,
    execution: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Drop pending calendar entries the deal has already executed.

    A contract applied before the papers proved signed leaves «Подписание
    договора» / «Передача объекта по акту» pending. Once the act is attached,
    those are facts, not duties: the same ``is_already_done`` rule that keeps
    ``build_entries`` from creating them removes the stale rows.
    """
    if not execution or not (deal_id or document_id):
        return {"removed": 0, "titles": []}
    rows = (
        await session.execute(
            _PENDING_ENTRIES, {"deal_id": deal_id or None, "document_id": document_id or None}
        )
    ).mappings().all()
    removed: list[str] = []
    for row in rows:
        if not is_already_done(str(row["obligation_type"]), str(row["title"] or ""), execution):
            continue
        await session.execute(_DELETE_ENTRIES, {"id": row["id"]})
        removed.append(row["title"])
    return {"removed": len(removed), "titles": removed}


async def mark_execution_outcome(
    session: AsyncSession,
    *,
    deal_id: str | None,
    analysis: Mapping[str, Any] | None,
    property_type: str | None = None,
    total_area: Any = None,
) -> dict[str, Any]:
    """Объект уже передан подписанным актом — статус объекта это отражает.

    Покупатель получает ACTIVE (объект у нас), продавец — SOLD (объект ушёл).
    Без подписанного акта статус не трогаем: DRAFT остаётся до подтверждения.

    ACTIVE требует известных типа и площади (``ck_properties_type_known_when_active``,
    ``ck_properties_area``). Недостающее берём из документа; если и документ его не
    называет, объект остаётся DRAFT с явной причиной, а не падает на constraint.

    Переданный по подписанному акту объект переводит сделку в CLOSING (если она
    ещё в подготовке/проверке/ипотеке/регистрации); завершённые и отменённые
    стадии не трогаем.
    """
    if not deal_id:
        return {}
    analysis = analysis or {}
    execution = analysis.get("execution") or {}
    if not execution.get("transfer_completed"):
        return {}
    side = str((analysis.get("our_participation") or {}).get("side") or "").upper()
    status = _PROPERTY_STATUS_BY_SIDE.get(side)
    if not status:
        return {}
    row = (
        await session.execute(
            text(
                """
                UPDATE app.properties p
                   SET property_type = CASE
                           WHEN p.property_type::text = 'UNKNOWN'
                           THEN CAST(:property_type AS varchar)
                           ELSE p.property_type
                       END,
                       total_area = COALESCE(p.total_area, CAST(:total_area AS numeric)),
                       status = CAST(:status AS varchar),
                       updated_at = now()
                  FROM app.deals d
                 WHERE d.deal_id = CAST(:deal_id AS uuid)
                   AND p.property_id = d.property_id
                   AND p.status::text = 'DRAFT'
                   AND (
                        p.property_type::text <> 'UNKNOWN'
                        OR CAST(:property_type AS varchar) IS NOT NULL
                   )
                   AND COALESCE(p.total_area, CAST(:total_area AS numeric)) IS NOT NULL
                RETURNING p.property_id::text AS property_id
                """
            ),
            {
                "deal_id": deal_id,
                "status": status,
                "property_type": (property_type or "").strip() or None,
                "total_area": str(total_area) if total_area is not None else None,
            },
        )
    ).mappings().first()
    outcome: dict[str, Any] = {}
    if row is not None:
        outcome.update(property_status=status, property_id=row["property_id"])
    else:
        blocked = (
            await session.execute(
                text(
                    """
                    SELECT p.property_type::text AS property_type, p.total_area::text AS total_area
                      FROM app.properties p
                      JOIN app.deals d ON d.property_id = p.property_id
                     WHERE d.deal_id = CAST(:deal_id AS uuid)
                    """
                ),
                {"deal_id": deal_id},
            )
        ).mappings().first()
        if blocked is not None:
            reason = "PROPERTY_TYPE_UNKNOWN" if (blocked["property_type"] or "UNKNOWN") == "UNKNOWN" else "PROPERTY_AREA_UNKNOWN"
            outcome.update(property_status="DRAFT", property_reason=reason)
    stage_row = (
        await session.execute(
            text(
                """
                UPDATE app.deals
                   SET deal_stage = 'CLOSING', updated_at = now()
                 WHERE deal_id = CAST(:deal_id AS uuid)
                   AND deal_stage IN ('INITIATION', 'VERIFICATION', 'MORTGAGE', 'REGISTRATION')
                RETURNING deal_stage::text AS deal_stage
                """
            ),
            {"deal_id": deal_id},
        )
    ).mappings().first()
    if stage_row is not None:
        outcome["deal_stage"] = stage_row["deal_stage"]
    return outcome

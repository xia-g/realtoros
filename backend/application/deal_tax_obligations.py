"""Tax obligations of a deal: УСН, НДС and their accrual in the books.

Pipeline position::

    upload → OCR → analysis → deal write → **tax accrual (this module)**

Everything the document says about payments already becomes an obligation. What
was missing is the tax side of the deal itself: what the tenant owes because of
it, when, and how it is posted. This module derives that from the tenant's own
tax profile — never from a hardcoded rate:

* the regime and the УСН rate come from ``accounting.tax_regime``
  (``settings_json.usn_rate``, written by the accounting onboarding); the
  regime stored on ``public.companies.tax_regime`` is the fallback and the
  statutory default (6 % / 15 %) the last one;
* НДС comes from ``settings_json.has_vat`` / ``settings_json.vat_rate`` and is
  paid to the budget in three equal instalments (ст. 174 НК РФ, 28-е число
  каждого из трёх месяцев, следующих за кварталом).

Each payment becomes a ``public.obligations`` row linked to the deal (the
«Обязательства» screen and the deal card read it) and an accrual posting in
``app.ledger_entries`` / ``app.posting_legs`` (Дт 99/90.03/76 — Кт 68).

When the system cannot compute the taxes yet — no own company, no tax profile,
no side, no price — it does not invent numbers: it opens a task in ``app.tasks``
(«догрузите документ / заполните данные») linked to the deal, and the next
document of the same deal retries the accrual and closes the task.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Mapping
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.domains.accounting.models import LedgerEntry
from backend.infrastructure.accounting.ledger_repository import PostgresLedgerEntryRepository

logger = logging.getLogger(__name__)

AUTO_POST_KEY = "ai.post_ocr.taxes.auto_post"
REMINDER_KEY = "ai.post_ocr.taxes.reminder_days"

VAT_ACCOUNT = "68"
USN_ACCOUNT_DEBIT = "99"
VAT_SALE_ACCOUNT_DEBIT = "90.03"
VAT_AGENT_ACCOUNT_DEBIT = "76"

USN_OBLIGATION = "tax_usn"
VAT_OBLIGATION = "vat_payable"

USN_DEFAULT_RATE: dict[str, Decimal] = {
    "usn_income": Decimal("6"),
    "usn_income_expense": Decimal("15"),
}
USN_MIN_RATE = Decimal("1")
USN_MAX_RATE = Decimal("20")
VAT_MAX_RATE = Decimal("30")

TASK_TITLE = "Налоги сделки: нужны данные"

#: Public.companies.tax_regime → accounting regime names.
_COMPANY_REGIME = {
    "usn_income": "usn_income",
    "usn_income_expense": "usn_income_expense",
    "usn": "usn_income",
    "osno": "osno",
    "patent": "psn",
}


@dataclass(frozen=True)
class TaxProfile:
    """The tenant's tax profile for one company on one date."""

    company_id: str
    regime_type: str
    usn_rate: Decimal | None
    has_vat: bool
    vat_rate: Decimal | None


@dataclass(frozen=True)
class TaxCharge:
    """One payment to the budget derived from a deal."""

    kind: str  # usn | vat_sale | vat_agent
    obligation_type: str
    title: str
    description: str
    amount: Decimal
    due_date: date
    debit_account: str

    @property
    def credit_account(self) -> str:
        return VAT_ACCOUNT


# --------------------------------------------------------------------------- helpers


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12) + (month - 1) + delta
    return total // 12, (total % 12) + 1


def _quarter(day: date) -> int:
    return (day.month - 1) // 3 + 1


def vat_due_dates(event_date: date) -> list[date]:
    """Three НДС instalments: 28-е of the three months after the quarter."""
    first_year, first_month = _add_months(event_date.year, _quarter(event_date) * 3, 1)
    dates: list[date] = []
    for index in range(3):
        year, month = _add_months(first_year, first_month, index)
        dates.append(date(year, month, 28))
    return dates


def usn_due_date(event_date: date) -> date:
    """Deadline of the УСН payment for the quarter the income falls into.

    Q1–Q3 are the advance payments (28.04 / 28.07 / 28.10); Q4 is the annual
    payment of an ИП (28.04 of the next year).
    """
    quarter = _quarter(event_date)
    if quarter == 1:
        return date(event_date.year, 4, 28)
    if quarter == 2:
        return date(event_date.year, 7, 28)
    if quarter == 3:
        return date(event_date.year, 10, 28)
    return date(event_date.year + 1, 4, 28)


def _expenses_from(analysis: Mapping[str, Any] | None) -> Decimal:
    analysis = analysis or {}
    for key in ("expenses", "purchase_price", "acquisition_price"):
        value = _to_decimal(analysis.get(key))
        if value and value > 0:
            return value
    return Decimal("0")


def _vat_from_analysis(analysis: Mapping[str, Any] | None) -> Decimal | None:
    """The НДС amount the document itself names (``amounts.kind = "vat"``)."""
    for item in (analysis or {}).get("amounts") or []:
        if not isinstance(item, Mapping) or str(item.get("kind")) != "vat":
            continue
        value = _to_decimal(item.get("amount"))
        if value and value > 0:
            return value
    return None


def _state_seller(analysis: Mapping[str, Any] | None, participation: Mapping[str, Any] | None) -> bool:
    """Buying from a state/municipal body makes the tenant a VAT agent."""
    for note in (analysis or {}).get("tax_notes") or []:
        if isinstance(note, Mapping) and str(note.get("kind")) == "vat_agent":
            return True
    marks = (
        "муниципальн",
        "государственн",
        "администраци",
        "департамент",
        "комитет",
        "казн",
    )
    data = analysis or {}
    for key in ("organizations", "persons"):
        for item in data.get(key) or []:
            if not isinstance(item, Mapping):
                continue
            role = str(item.get("role") or "").lower()
            if "seller" not in role and "продав" not in role:
                continue
            name = str(item.get("name") or item.get("full_name") or "").lower()
            if any(mark in name for mark in marks):
                return True
    for item in (participation or {}).get("counterparties") or []:
        role = str(item.get("role") or "").lower()
        name = str(item.get("name") or "").lower()
        if ("seller" in role or "продав" in role) and any(mark in name for mark in marks):
            return True
    return False


def _valid_usn_rate(raw: Any, regime: str) -> Decimal:
    rate = _to_decimal(raw)
    if rate is None or not (USN_MIN_RATE <= rate <= USN_MAX_RATE):
        return USN_DEFAULT_RATE.get(regime, Decimal("6"))
    return rate


def _valid_vat_rate(raw: Any) -> Decimal | None:
    rate = _to_decimal(raw)
    if rate is None or rate <= 0 or rate > VAT_MAX_RATE:
        return None
    return rate


def compute_tax_charges(
    profile: TaxProfile,
    *,
    price: Decimal,
    side: str,
    event_date: date,
    expenses: Decimal = Decimal("0"),
    state_seller: bool = False,
    document_vat: Decimal | None = None,
) -> list[TaxCharge]:
    """Taxes the deal creates for the tenant, as concrete budget payments.

    A purchase creates no УСН (no income yet) and no НДС unless the seller is a
    state body (agent). A sale creates УСН on the income and, with ``has_vat``,
    НДС paid in three instalments.
    """
    if price is None or price <= 0:
        return []
    charges: list[TaxCharge] = []

    if side == "SELLER":
        regime = profile.regime_type
        if regime in USN_DEFAULT_RATE:
            rate = _valid_usn_rate(profile.usn_rate, regime)
            base = price
            if regime == "usn_income_expense":
                base = price - (expenses or Decimal("0"))
                if base < 0:
                    base = Decimal("0")
            amount = _money(base * rate / Decimal("100"))
            if regime == "usn_income_expense":
                minimum = _money(price / Decimal("100"))
                amount = max(amount, minimum)
            if amount > 0:
                quarter = _quarter(event_date)
                charges.append(
                    TaxCharge(
                        kind="usn",
                        obligation_type=USN_OBLIGATION,
                        title=f"УСН за {quarter} квартал {event_date.year} года",
                        description=(
                            f"Налог по УСН ({rate}%) с дохода по сделке. "
                            f"Режим: {regime}, ставка взята из налогового профиля."
                        ),
                        amount=amount,
                        due_date=usn_due_date(event_date),
                        debit_account=USN_ACCOUNT_DEBIT,
                    )
                )
        if profile.has_vat and profile.vat_rate:
            vat = _money(price * profile.vat_rate / (Decimal("100") + profile.vat_rate))
            if vat > 0:
                charges.extend(
                    _vat_instalments(
                        vat,
                        event_date,
                        kind="vat_sale",
                        debit_account=VAT_SALE_ACCOUNT_DEBIT,
                        basis=f"НДС {profile.vat_rate}% с продажи (в том числе в цене)",
                    )
                )
    elif side == "BUYER" and state_seller:
        # Налоговый агент (п. 3 ст. 161 НК): база — цена с НДС. Сумма из
        # документа (amounts.kind = "vat") точнее ставки профиля: она уже
        # посчитана сторонами по цене договора.
        vat = _money(document_vat) if document_vat and document_vat > 0 else None
        if vat is None:
            # Агентский НДС не зависит от нашего режима: ставка 20/120 от цены
            # с НДС действует и на УСН (п. 3 ст. 161 НК), профиль нужен только
            # если ставка когда-нибудь изменится.
            rate = profile.vat_rate or Decimal("20")
            vat = _money(price * rate / (Decimal("100") + rate))
        if vat and vat > 0:
            rate_text = f"{profile.vat_rate}%" if profile.vat_rate else "20/120"
            charges.extend(
                _vat_instalments(
                    vat,
                    event_date,
                    kind="vat_agent",
                    debit_account=VAT_AGENT_ACCOUNT_DEBIT,
                    basis=f"НДС {rate_text} как налоговый агент при покупке у госоргана (п. 3 ст. 161 НК)",
                )
            )
    return charges


def _vat_instalments(
    total: Decimal,
    event_date: date,
    *,
    kind: str,
    debit_account: str,
    basis: str,
) -> list[TaxCharge]:
    dates = vat_due_dates(event_date)
    share = _money(total / Decimal("3"))
    parts = [share, share, _money(total - share * 2)]
    charges: list[TaxCharge] = []
    for index, (due, amount) in enumerate(zip(dates, parts), start=1):
        if amount <= 0:
            continue
        charges.append(
            TaxCharge(
                kind=kind,
                obligation_type=VAT_OBLIGATION,
                title=f"НДС к уплате, платёж {index}/3",
                description=f"{basis}. Срок — 28-е число, ст. 174 НК РФ.",
                amount=amount,
                due_date=due,
                debit_account=debit_account,
            )
        )
    return charges


# --------------------------------------------------------------------------- storage


async def load_tax_profile(
    session: AsyncSession,
    *,
    organization_id: str | UUID,
    on_date: date,
) -> TaxProfile | None:
    """The tenant's own company profile; ``None`` when it is not set up."""
    company = (
        await session.execute(
            text(
                """
                SELECT c.id::text AS id, c.tax_regime
                  FROM app.organizations o
                  JOIN public.companies c
                    ON (o.inn <> '' AND c.inn = o.inn)
                    OR (o.ogrn <> '' AND c.ogrn = o.ogrn)
                 WHERE o.organization_id = CAST(:organization_id AS uuid)
                 LIMIT 1
                """
            ),
            {"organization_id": str(organization_id)},
        )
    ).mappings().first()
    if not company:
        return None

    try:
        row = (
            await session.execute(
                text(
                    """
                    SELECT regime_type::text AS regime_type, rate_override
                      FROM app.tax_regimes
                     WHERE organization_id = CAST(:organization_id AS uuid)
                       AND is_active
                       AND valid_from <= :on_date
                       AND (valid_to IS NULL OR valid_to > :on_date)
                       AND deleted_at IS NULL
                     ORDER BY valid_from DESC
                     LIMIT 1
                    """
                ),
                {"organization_id": str(organization_id), "on_date": on_date},
            )
        ).mappings().first()
    except Exception as exc:  # noqa: BLE001 — реестр режимов может быть не развёрнут
        logger.warning("app.tax_regimes unavailable: %s", exc)
        row = None

    settings: Mapping[str, Any] = {}
    regime_type = _COMPANY_REGIME.get(str(company["tax_regime"] or "").lower(), "usn_income")
    if row:
        # app.tax_regimes хранит режим в верхнем регистре (ck_tax_regimes_type).
        raw_regime = str(row["regime_type"] or "").lower()
        regime_type = _COMPANY_REGIME.get(raw_regime, raw_regime or regime_type)
        rate = row["rate_override"]
        # rate_override — единая ставка режима: для усн-режимов это ставка УСН,
        # для режимов с НДС (osno / vat) — ставка НДС.
        if regime_type in ("osno", "vat") and rate is not None:
            settings = {"has_vat": True, "vat_rate": float(rate)}
        elif rate is not None:
            settings = {"usn_rate": float(rate)}

    has_vat = bool(settings.get("has_vat")) or regime_type == "osno"
    vat_rate = _valid_vat_rate(settings.get("vat_rate")) or (
        Decimal("20") if has_vat and regime_type == "osno" else None
    )
    return TaxProfile(
        company_id=company["id"],
        regime_type=regime_type,
        usn_rate=_valid_usn_rate(settings.get("usn_rate"), regime_type),
        has_vat=has_vat and vat_rate is not None,
        vat_rate=vat_rate,
    )


async def apply_deal_taxes(
    session: AsyncSession,
    *,
    tenant_id: str | UUID,
    user_id: str | UUID | None,
    deal_id: str,
    document_id: str | None,
    organization_id: str | None,
    analysis: Mapping[str, Any] | None,
    participation: Mapping[str, Any] | None,
    price: Decimal | None,
    event_date: date | None = None,
    reminder_days: int = 7,
) -> dict[str, Any]:
    """Accrue the deal's taxes or open a task asking for the missing data."""
    analysis = analysis or {}
    event_date = event_date or _event_date(analysis)
    side = str((participation or {}).get("side") or "")

    result: dict[str, Any] = {
        "status": "skipped",
        "reason": None,
        "deal_id": deal_id,
        "company_id": None,
        "charges": [],
        "entries": [],
        "task_id": None,
    }

    if not organization_id:
        return await _needs_data(
            session,
            result,
            tenant_id=tenant_id,
            user_id=user_id,
            deal_id=deal_id,
            reason="own_organization_unresolved",
            detail="В документе не найдено наше ИП/организация — невозможно выбрать налоговый профиль.",
        )

    profile = await load_tax_profile(
        session, organization_id=organization_id, on_date=event_date
    )
    if profile is None:
        return await _needs_data(
            session,
            result,
            tenant_id=tenant_id,
            user_id=user_id,
            deal_id=deal_id,
            reason="tax_profile_unresolved",
            detail="Для нашей организации не настроен налоговый режим (accounting.tax_regime).",
        )
    result["company_id"] = profile.company_id

    if not side:
        return await _needs_data(
            session,
            result,
            tenant_id=tenant_id,
            user_id=user_id,
            deal_id=deal_id,
            reason="side_unresolved",
            detail="Не определена наша сторона в сделке (покупатель или продавец).",
        )
    if not price or price <= 0:
        return await _needs_data(
            session,
            result,
            tenant_id=tenant_id,
            user_id=user_id,
            deal_id=deal_id,
            reason="price_unresolved",
            detail="В документах нет цены сделки — налоговую базу посчитать нельзя.",
        )
    if not user_id:
        return await _needs_data(
            session,
            result,
            tenant_id=tenant_id,
            user_id=user_id,
            deal_id=deal_id,
            reason="actor_missing",
            detail="Неизвестен пользователь, от имени которого проводится сделка.",
        )

    state_seller = _state_seller(analysis, participation)
    charges = compute_tax_charges(
        profile,
        price=price,
        side=side,
        event_date=event_date,
        expenses=_expenses_from(analysis),
        state_seller=state_seller,
        document_vat=_vat_from_analysis(analysis),
    )
    if not charges:
        result["status"] = "no_charge"
        result["reason"] = "no_tax_due"
        await _close_tasks(session, tenant_id=tenant_id, deal_id=deal_id, user_id=user_id)
        return result

    created = 0
    for charge in charges:
        inserted = await _write_obligation(
            session,
            tenant_id=tenant_id,
            deal_id=deal_id,
            document_id=document_id,
            company_id=profile.company_id,
            charge=charge,
            reminder_days=reminder_days,
        )
        if inserted:
            created += 1
            result["charges"].append(
                {
                    "kind": charge.kind,
                    "title": charge.title,
                    "amount": str(charge.amount),
                    "due_date": str(charge.due_date),
                    "obligation_type": charge.obligation_type,
                }
            )
        entry = await _write_accrual(
            session,
            tenant_id=tenant_id,
            user_id=user_id,
            deal_id=deal_id,
            charge=charge,
        )
        if entry:
            result["entries"].append(entry)

    if not _state_seller(analysis, participation) and (
        profile.has_vat and side == "BUYER"
    ):
        logger.info("deal %s: no VAT accrual, seller is not a state body", deal_id)

    await _close_tasks(session, tenant_id=tenant_id, deal_id=deal_id, user_id=user_id)
    result["status"] = "applied"
    result["created"] = created
    return result


def _event_date(analysis: Mapping[str, Any]) -> date:
    dates = analysis.get("key_dates") or {}
    for key in ("contract_date", "signing_date"):
        raw = dates.get(key) if isinstance(dates, Mapping) else None
        if raw:
            for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
                try:
                    return datetime.strptime(str(raw)[:10], fmt).date()
                except ValueError:
                    continue
    return datetime.now(timezone.utc).date()


async def _needs_data(
    session: AsyncSession,
    result: dict[str, Any],
    *,
    tenant_id: str | UUID,
    user_id: str | UUID | None,
    deal_id: str,
    reason: str,
    detail: str,
) -> dict[str, Any]:
    result["status"] = "needs_data"
    result["reason"] = reason
    if user_id:
        result["task_id"] = await _ensure_task(
            session,
            tenant_id=tenant_id,
            user_id=user_id,
            deal_id=deal_id,
            detail=detail,
        )
    return result


async def _ensure_task(
    session: AsyncSession,
    *,
    tenant_id: str | UUID,
    user_id: str | UUID,
    deal_id: str,
    detail: str,
) -> str | None:
    existing = (
        await session.execute(
            text(
                """
                SELECT task_id::text
                  FROM app.tasks
                 WHERE tenant_id = CAST(:tenant_id AS uuid)
                   AND deal_id = CAST(:deal_id AS uuid)
                   AND title LIKE :title
                   AND status IN ('OPEN', 'IN_PROGRESS')
                   AND deleted_at IS NULL
                 LIMIT 1
                """
            ),
            {"tenant_id": str(tenant_id), "deal_id": deal_id, "title": f"{TASK_TITLE}%"},
        )
    ).scalar()
    if existing:
        return existing
    task_id = (
        await session.execute(
            text(
                """
                INSERT INTO app.tasks
                       (tenant_id, title, description, status, priority,
                        assignee_user_id, deal_id, created_by, updated_by)
                VALUES (CAST(:tenant_id AS uuid), :title, :description, 'OPEN', 'HIGH',
                        CAST(:user_id AS uuid), CAST(:deal_id AS uuid),
                        CAST(:user_id AS uuid), CAST(:user_id AS uuid))
                RETURNING task_id::text
                """
            ),
            {
                "tenant_id": str(tenant_id),
                "title": TASK_TITLE,
                "description": detail,
                "user_id": str(user_id),
                "deal_id": deal_id,
            },
        )
    ).scalar()
    return task_id


async def _close_tasks(
    session: AsyncSession,
    *,
    tenant_id: str | UUID,
    deal_id: str,
    user_id: str | UUID,
) -> None:
    await session.execute(
        text(
            """
            UPDATE app.tasks
               SET status = 'COMPLETED', updated_at = clock_timestamp(),
                   updated_by = CAST(:user_id AS uuid)
             WHERE tenant_id = CAST(:tenant_id AS uuid)
               AND deal_id = CAST(:deal_id AS uuid)
               AND title LIKE :title
               AND status IN ('OPEN', 'IN_PROGRESS')
               AND deleted_at IS NULL
            """
        ),
        {
            "tenant_id": str(tenant_id),
            "deal_id": deal_id,
            "title": f"{TASK_TITLE}%",
            "user_id": str(user_id),
        },
    )


async def _write_obligation(
    session: AsyncSession,
    *,
    tenant_id: str | UUID,
    deal_id: str,
    document_id: str | None,
    company_id: str,
    charge: TaxCharge,
    reminder_days: int,
) -> bool:
    exists = (
        await session.execute(
            text(
                """
                SELECT 1
                  FROM public.obligations
                 WHERE company_id = CAST(:company_id AS uuid)
                   AND linked_entity_type = 'deal'
                   AND linked_entity_id = CAST(:deal_id AS uuid)
                   AND obligation_type = :obligation_type
                   AND title = :title
                   AND due_date = :due_date
                   AND notes LIKE 'tax-auto:%'
                 LIMIT 1
                """
            ),
            {
                "company_id": company_id,
                "deal_id": deal_id,
                "obligation_type": charge.obligation_type,
                "title": charge.title,
                "due_date": charge.due_date,
            },
        )
    ).scalar()
    if exists:
        return False
    await session.execute(
        text(
            """
            INSERT INTO public.obligations
                   (company_id, obligation_type, title, description, amount,
                    due_date, status, document_id, linked_entity_type,
                    linked_entity_id, reminder_days, notes)
            VALUES (CAST(:company_id AS uuid), :obligation_type, :title, :description,
                    :amount, :due_date, 'pending',
                    CAST(:document_id AS uuid), 'deal',
                    CAST(:deal_id AS uuid), :reminder_days, :notes)
            """
        ),
        {
            "company_id": company_id,
            "obligation_type": charge.obligation_type,
            "title": charge.title[:300],
            "description": charge.description,
            "amount": charge.amount,
            "due_date": charge.due_date,
            "document_id": document_id or None,
            "deal_id": deal_id,
            "reminder_days": reminder_days,
            "notes": f"tax-auto:{deal_id}:{charge.kind}:{charge.due_date.isoformat()}",
        },
    )
    return True


async def _write_accrual(
    session: AsyncSession,
    *,
    tenant_id: str | UUID,
    user_id: str | UUID,
    deal_id: str,
    charge: TaxCharge,
) -> dict[str, Any] | None:
    compact = str(deal_id).replace("-", "")[:8].upper()
    entry_number = f"TAX-{compact}-{charge.kind.upper()}-{charge.due_date:%Y%m%d}"
    exists = (
        await session.execute(
            text(
                """
                SELECT 1 FROM app.ledger_entries
                 WHERE tenant_id = CAST(:tenant_id AS uuid)
                   AND entry_number = :entry_number
                 LIMIT 1
                """
            ),
            {"tenant_id": str(tenant_id), "entry_number": entry_number},
        )
    ).scalar()
    if exists:
        return None
    entry = LedgerEntry(
        tenant_id=UUID(str(tenant_id)),
        entry_number=entry_number,
        deal_id=UUID(str(deal_id)),
        description=charge.title[:500],
        posting_date=datetime.combine(charge.due_date, datetime.min.time(), tzinfo=timezone.utc),
    )
    amount = float(charge.amount)
    entry.add_leg(charge.debit_account, debit=amount, credit=0.0)
    entry.add_leg(charge.credit_account, debit=0.0, credit=amount)
    entry.validate_double_entry_balance()
    await PostgresLedgerEntryRepository(session, actor_id=UUID(str(user_id))).save(entry)
    return {
        "entry_number": entry_number,
        "debit": charge.debit_account,
        "credit": charge.credit_account,
        "amount": str(charge.amount),
        "date": charge.due_date.isoformat(),
    }

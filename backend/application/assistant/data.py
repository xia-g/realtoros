"""Read-only выборки данных для помощника (tenant-scoped, канонические таблицы)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.operation_review import OperationReviewService

_STOPWORDS = frozenset(
    {
        "какой", "какая", "какое", "какие", "сколько", "покажи", "скажи", "расскажи",
        "про", "для", "что", "где", "кто", "как", "все", "всё", "наш", "наша", "наши",
        "клиент", "клиента", "объект", "объекта", "сделк", "сделка", "сделке", "сделку",
        "документ", "документы", "сумма", "сумму", "комиссия", "комиссии", "данные",
        "есть", "ли", "или", "это", "этого", "этой", "на", "по", "из", "за", "от",
        "and", "the", "what", "how", "much",
    }
)


def _iso(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, UUID):
        return str(value)
    return value


def _clean(row: Any) -> dict[str, Any]:
    return {key: _iso(value) for key, value in dict(row).items()}


_CYR_UPPER = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
_CYR_LOWER = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"


def _fold(column: str) -> str:
    """Locale-независимая свёртка регистра (ILIKE не складывает кириллицу в C-locale)."""
    return f"lower(translate(COALESCE({column}, ''), '{_CYR_UPPER}', '{_CYR_LOWER}'))"


def query_tokens(question: str) -> list[str]:
    """Значимые слова вопроса для поиска по сущностям."""
    raw = []
    for word in (question or "").replace("?", " ").replace(",", " ").split():
        token = word.strip("«»\"'().:;!—–-").lower()
        if len(token) >= 3 and token not in _STOPWORDS:
            raw.append(token)
    seen: list[str] = []
    for token in raw:
        if token not in seen:
            seen.append(token)
    return seen[:6]


class AssistantDataService:
    """Собрать факты из канонической схемы в рамках одного тенанта."""

    def __init__(self, session: AsyncSession, *, tenant_id: str | UUID, organization_id: str | None = None) -> None:
        self._session = session
        self._tenant_id = str(tenant_id)
        self._organization_id = organization_id

    async def find_deals(self, question: str, limit: int = 3) -> list[dict[str, Any]]:
        tokens: list[str] = []
        words = [w for w in (question or "").split() if w.lower() not in _STOPWORDS]
        full = " ".join(words).strip().lower()
        if 2 <= len(full) <= 64:
            tokens.append(full)
        for token in query_tokens(question):
            if token not in tokens:
                tokens.append(token)
        if not tokens:
            return []
        clauses = []
        params: dict[str, Any] = {
            "tenant_id": self._tenant_id,
            "limit": max(1, min(limit, 10)),
        }
        for idx, token in enumerate(tokens[:6]):
            key = f"q{idx}"
            params[key] = f"%{token}%"
            clauses.append(
                f"({_fold('d.deal_number')} LIKE :{key} OR {_fold('p.address_raw')} LIKE :{key} "
                f"OR {_fold('c.last_name')} LIKE :{key} OR {_fold('c.first_name')} LIKE :{key} "
                f"OR {_fold('c.phone')} LIKE :{key} OR CAST(d.deal_id AS text) LIKE :{key})"
            )
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT DISTINCT d.deal_id, d.deal_number, d.deal_stage,
                           d.transaction_price, d.commission_expected, d.commission_agreed,
                           d.target_closing_date, d.actual_closing_date,
                           p.address_raw, p.property_type, p.total_area, p.cadastral_number
                      FROM app.deals d
                      JOIN app.properties p ON p.property_id = d.property_id
                      LEFT JOIN app.deal_parties dp ON dp.deal_id = d.deal_id
                      LEFT JOIN app.clients c ON c.client_id = dp.client_id
                     WHERE d.tenant_id = CAST(:tenant_id AS uuid)
                       AND d.deleted_at IS NULL
                       AND ({' OR '.join(clauses)})
                     ORDER BY d.deal_number
                     LIMIT :limit
                    """
                ),
                params,
            )
        ).mappings().all()
        return [_clean(r) for r in rows]

    async def deal_card(self, deal_id: str) -> dict[str, Any] | None:
        deal = (
            await self._session.execute(
                text(
                    """
                    SELECT d.deal_id, d.deal_number, d.deal_stage, d.transaction_price,
                           d.deposit_amount, d.commission_expected, d.commission_agreed,
                           d.target_closing_date, d.actual_closing_date,
                           p.property_id, p.address_raw, p.property_type, p.status AS property_status,
                           p.total_area, p.living_area, p.kitchen_area, p.floor, p.floors_total,
                           p.build_year, p.cadastral_number
                      FROM app.deals d
                      JOIN app.properties p ON p.property_id = d.property_id
                     WHERE d.tenant_id = CAST(:tenant_id AS uuid)
                       AND d.deal_id = CAST(:deal_id AS uuid)
                       AND d.deleted_at IS NULL
                    """
                ),
                {"tenant_id": self._tenant_id, "deal_id": deal_id},
            )
        ).mappings().first()
        if not deal:
            return None
        parties = (
            await self._session.execute(
                text(
                    """
                    SELECT dp.role,
                           COALESCE(
                               NULLIF(trim(concat_ws(' ', c.last_name, c.first_name, c.middle_name)), ''),
                               cp.name
                           ) AS name,
                           c.phone AS client_phone, c.email AS client_email,
                           c.inn AS client_inn, cp.inn AS counterparty_inn
                      FROM app.deal_parties dp
                      LEFT JOIN app.clients c ON c.client_id = dp.client_id
                      LEFT JOIN app.counterparties cp ON cp.counterparty_id = dp.counterparty_id
                     WHERE dp.tenant_id = CAST(:tenant_id AS uuid)
                       AND dp.deal_id = CAST(:deal_id AS uuid)
                     ORDER BY dp.created_at
                    """
                ),
                {"tenant_id": self._tenant_id, "deal_id": deal_id},
            )
        ).mappings().all()
        payments = (
            await self._session.execute(
                text(
                    """
                    SELECT p.payment_id, p.paid_at, p.amount AS payment_amount, p.direction,
                           p.method, p.payment_type, p.description,
                           a.allocation_id, a.allocation_type, a.amount AS allocation_amount,
                           a.contract_ref,
                           (SELECT ta.tax_treatment
                              FROM app.payment_tax_assessments ta
                             WHERE ta.status = 'active'
                               AND (ta.allocation_id = a.allocation_id
                                    OR (ta.allocation_id IS NULL AND ta.payment_id = p.payment_id))
                             ORDER BY ta.assessed_at DESC
                             LIMIT 1) AS tax_treatment
                      FROM app.payment_allocations a
                      JOIN app.deal_payments p ON p.payment_id = a.payment_id
                     WHERE a.tenant_id = CAST(:tenant_id AS uuid)
                       AND a.deal_id = CAST(:deal_id AS uuid)
                     ORDER BY p.paid_at DESC, p.created_at DESC
                     LIMIT 50
                    """
                ),
                {"tenant_id": self._tenant_id, "deal_id": deal_id},
            )
        ).mappings().all()
        documents = (
            await self._session.execute(
                text(
                    """
                    SELECT document_id, document_type, title, lifecycle_state, created_at
                      FROM app.documents
                     WHERE tenant_id = CAST(:tenant_id AS uuid)
                       AND deal_id = CAST(:deal_id AS uuid)
                       AND deleted_at IS NULL
                     ORDER BY created_at DESC
                     LIMIT 30
                    """
                ),
                {"tenant_id": self._tenant_id, "deal_id": deal_id},
            )
        ).mappings().all()
        missing = (
            await self._session.execute(
                text(
                    """
                    SELECT COALESCE(r.label, r.document_type, '') AS label,
                           COALESCE(r.document_type, '') AS document_type,
                           dp.status AS requirement_status
                      FROM app.deal_document_packages dp
                      LEFT JOIN app.document_requirements r ON r.id = dp.requirement_id
                     WHERE dp.tenant_id = CAST(:tenant_id AS uuid)
                       AND dp.deal_id = CAST(:deal_id AS uuid)
                       AND dp.deleted_at IS NULL
                       AND COALESCE(r.is_required, true)
                       AND dp.document_id IS NULL
                       AND dp.status NOT IN ('verified', 'attached', 'received')
                     ORDER BY r.sort_order
                    """
                ),
                {"tenant_id": self._tenant_id, "deal_id": deal_id},
            )
        ).mappings().all()
        payment_items = [_clean(r) for r in payments]
        commission_allocated = sum(
            float(item["allocation_amount"] or 0)
            for item in payment_items
            if item.get("allocation_type") == "commission_income"
        )
        return {
            "deal": _clean(deal),
            "parties": [_clean(r) for r in parties],
            "payments": payment_items,
            "commission_income_allocated": round(commission_allocated, 2),
            "documents": [_clean(r) for r in documents],
            "missing_documents": [_clean(r) for r in missing],
        }

    async def commissions_summary(
        self,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"tenant_id": self._tenant_id}
        period = []
        if date_from:
            period.append("AND p.paid_at >= :date_from")
            params["date_from"] = date_from
        if date_to:
            period.append("AND p.paid_at <= :date_to")
            params["date_to"] = date_to
        period_sql = " ".join(period)
        totals = (
            await self._session.execute(
                text(
                    f"""
                    SELECT COALESCE(SUM(a.amount), 0) AS commission_total,
                           COUNT(*) AS commission_allocations,
                           COUNT(DISTINCT a.deal_id) AS deals_with_commission
                      FROM app.payment_allocations a
                      JOIN app.deal_payments p ON p.payment_id = a.payment_id
                     WHERE a.tenant_id = CAST(:tenant_id AS uuid)
                       AND a.allocation_type = 'commission_income'
                       {period_sql}
                    """
                ),
                params,
            )
        ).mappings().first()
        by_treatment = (
            await self._session.execute(
                text(
                    f"""
                    SELECT COALESCE(ta.tax_treatment, 'unassessed') AS tax_treatment,
                           COALESCE(SUM(a.amount), 0) AS amount
                      FROM app.payment_allocations a
                      JOIN app.deal_payments p ON p.payment_id = a.payment_id
                      LEFT JOIN app.payment_tax_assessments ta
                        ON ta.status = 'active'
                       AND (ta.allocation_id = a.allocation_id
                            OR (ta.allocation_id IS NULL AND ta.payment_id = p.payment_id))
                     WHERE a.tenant_id = CAST(:tenant_id AS uuid)
                       AND a.allocation_type = 'commission_income'
                       {period_sql}
                     GROUP BY COALESCE(ta.tax_treatment, 'unassessed')
                    """
                ),
                params,
            )
        ).mappings().all()
        by_deal = (
            await self._session.execute(
                text(
                    f"""
                    SELECT d.deal_number, COALESCE(d.deal_stage, '') AS deal_stage,
                           COALESCE(SUM(a.amount), 0) AS commission
                      FROM app.payment_allocations a
                      JOIN app.deal_payments p ON p.payment_id = a.payment_id
                      LEFT JOIN app.deals d ON d.deal_id = a.deal_id
                     WHERE a.tenant_id = CAST(:tenant_id AS uuid)
                       AND a.allocation_type = 'commission_income'
                       {period_sql}
                     GROUP BY d.deal_number, d.deal_stage
                     ORDER BY commission DESC
                     LIMIT 10
                    """
                ),
                params,
            )
        ).mappings().all()
        return {
            "totals": _clean(totals) if totals else {},
            "by_tax_treatment": [_clean(r) for r in by_treatment],
            "top_deals": [_clean(r) for r in by_deal],
        }

    async def find_properties(self, question: str, limit: int = 5) -> list[dict[str, Any]]:
        tokens = query_tokens(question)
        if not tokens:
            return []
        clauses, params = [], {"tenant_id": self._tenant_id, "limit": limit}
        for idx, token in enumerate(tokens[:4]):
            key = f"q{idx}"
            params[key] = f"%{token}%"
            clauses.append(
                f"({_fold('p.address_raw')} LIKE :{key} "
                f"OR {_fold('p.cadastral_number')} LIKE :{key})"
            )
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT p.property_id, p.property_type, p.status, p.address_raw,
                           p.cadastral_number, p.total_area, p.floor, p.floors_total, p.build_year
                      FROM app.properties p
                     WHERE p.tenant_id = CAST(:tenant_id AS uuid)
                       AND p.deleted_at IS NULL
                       AND ({' OR '.join(clauses)})
                     ORDER BY p.created_at DESC
                     LIMIT :limit
                    """
                ),
                params,
            )
        ).mappings().all()
        return [_clean(r) for r in rows]

    async def find_clients(self, question: str, limit: int = 5) -> list[dict[str, Any]]:
        tokens = query_tokens(question)
        if not tokens:
            return []
        clauses, params = [], {"tenant_id": self._tenant_id, "limit": limit}
        for idx, token in enumerate(tokens[:4]):
            key = f"q{idx}"
            params[key] = f"%{token}%"
            clauses.append(
                f"({_fold('c.last_name')} LIKE :{key} OR {_fold('c.first_name')} LIKE :{key} "
                f"OR {_fold('c.middle_name')} LIKE :{key} OR {_fold('c.phone')} LIKE :{key} "
                f"OR {_fold('c.email')} LIKE :{key} OR {_fold('c.inn')} LIKE :{key})"
            )
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT c.client_id, c.last_name, c.first_name, c.middle_name,
                           c.phone, c.email, c.inn, c.client_type, c.qualification_status
                      FROM app.clients c
                     WHERE c.tenant_id = CAST(:tenant_id AS uuid)
                       AND c.deleted_at IS NULL
                       AND ({' OR '.join(clauses)})
                     ORDER BY c.created_at DESC
                     LIMIT :limit
                    """
                ),
                params,
            )
        ).mappings().all()
        return [_clean(r) for r in rows]

    async def find_documents(self, question: str, limit: int = 5) -> list[dict[str, Any]]:
        """Документы из intake: метаданные, анализ и извлечённые поля."""
        if not self._organization_id:
            return []
        tokens = query_tokens(question)
        if not tokens:
            return []
        clauses, params = [], {"org_id": self._organization_id, "limit": limit}
        for idx, token in enumerate(tokens[:4]):
            key = f"q{idx}"
            params[key] = f"%{token}%"
            clauses.append(
                f"({_fold('original_filename')} LIKE :{key} "
                f"OR {_fold('metadata::text')} LIKE :{key})"
            )
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT document_id, original_filename, status, uploaded_at,
                           metadata -> 'analysis' AS analysis,
                           metadata -> 'ocr_result' -> 'normalized_document' -> 'fields' AS fields
                      FROM public.document_intake
                     WHERE organization_id = :org_id
                       AND ({' OR '.join(clauses)})
                     ORDER BY uploaded_at DESC
                     LIMIT :limit
                    """
                ),
                params,
            )
        ).mappings().all()
        return [_clean(r) for r in rows]

    async def review_overview(self) -> dict[str, Any]:
        service = OperationReviewService(self._session)
        pending = await service.list_tasks(
            tenant_id=self._tenant_id,
            status="pending_question",
            limit=20,
        )
        needs_review = await service.list_tasks(
            tenant_id=self._tenant_id,
            status="needs_review",
            limit=20,
        )
        uncreated = await service.uncreated_deals(tenant_id=self._tenant_id, limit=20)
        return {
            "pending_question_count": pending["total"],
            "pending_questions": pending["items"],
            "needs_review_count": needs_review["total"],
            "needs_review": needs_review["items"],
            "uncreated_deals_count": uncreated["total"],
            "uncreated_deals": uncreated["items"],
        }

    async def overview(self) -> dict[str, Any]:
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT COUNT(*) AS deals_total,
                           COUNT(*) FILTER (WHERE deal_stage NOT IN
                               ('COMPLETED', 'CANCELLED', 'ARCHIVED')) AS deals_open,
                           COALESCE(SUM(transaction_price), 0) AS transaction_price_total,
                           COALESCE(SUM(commission_expected), 0) AS commission_expected_total,
                           COALESCE(SUM(commission_agreed), 0) AS commission_agreed_total
                      FROM app.deals
                     WHERE tenant_id = CAST(:tenant_id AS uuid)
                       AND deleted_at IS NULL
                    """
                ),
                {"tenant_id": self._tenant_id},
            )
        ).mappings().first()
        return _clean(row) if row else {}

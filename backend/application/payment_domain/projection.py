"""TaxProjection — налоговые представления из активных квалификаций.

Налоговая отчётность строится только из активных `payment_tax_assessments`;
`pending_confirmation` и `transit` в базу не попадают никогда (INV-18).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class TaxProjection:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def tax_summary(
        self, tenant_id: str | UUID, *, date_from: date, date_to: date
    ) -> dict[str, Any]:
        """Доходы/расходы для УСН и исключённые суммы за период."""
        rows = await self._session.execute(
            text(
                """
                SELECT a.tax_treatment,
                       p.payment_type,
                       p.direction,
                       SUM(COALESCE(al.amount, p.amount)) AS total
                  FROM app.payment_tax_assessments a
                  JOIN app.deal_payments p ON p.payment_id = a.payment_id
                  LEFT JOIN app.payment_allocations al ON al.allocation_id = a.allocation_id
                 WHERE a.tenant_id = CAST(:tenant_id AS uuid)
                   AND a.status = 'active'
                   AND p.recording_state = 'posted'
                   AND a.tax_recognition_date BETWEEN :date_from AND :date_to
                 GROUP BY a.tax_treatment, p.payment_type, p.direction
                """
            ),
            {"tenant_id": str(tenant_id), "date_from": date_from, "date_to": date_to},
        )
        income = Decimal("0")
        expense = Decimal("0")
        refunds = Decimal("0")
        excluded = Decimal("0")
        for row in rows.mappings():
            total = Decimal(str(row["total"]))
            treatment = row["tax_treatment"]
            if treatment == "taxable_income":
                income += total
            elif treatment == "taxable_expense":
                expense += total
            elif row["payment_type"] == "refund":
                refunds += total
            else:
                excluded += total
        usn_base = income - refunds - expense
        return {
            "income": income,
            "refunds": refunds,
            "expense": expense,
            "usn_tax_base": max(usn_base, Decimal("0")),
            "excluded": excluded,
        }

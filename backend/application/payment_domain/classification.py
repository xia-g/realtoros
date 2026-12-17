"""Классификация платежа: экономическая сущность → черновик налоговой квалификации.

Матрица — docs/architecture/payments/PAYMENT_CLASSIFICATION_MATRIX.md.
Fail-closed: неизвестное и неподтверждённое получает ``pending_confirmation``
и не попадает в налоговую базу.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

PaymentType = Literal[
    "commission_income",
    "principal_transit",
    "client_deposit",
    "deposit_offset",
    "refund",
    "expense",
    "supplier_payment",
    "other",
]
TaxTreatment = Literal[
    "taxable_income",
    "taxable_expense",
    "non_taxable",
    "transit",
    "agent_vat_161",
    "pending_confirmation",
]


@dataclass(frozen=True)
class AssessmentDecision:
    tax_treatment: TaxTreatment
    tax_recognition_date: date | None
    tax_basis: str
    blocked_reason: str | None = None


_TRANSIT_TYPES = {"principal_transit", "supplier_payment"}


def classify_payment(
    *,
    payment_type: PaymentType,
    method: str,
    paid_at: date,
    contract_id: str | None = None,
    kkt_document_ref: str | None = None,
    kkt_required: bool | None = None,
    document_ref: str | None = None,
) -> AssessmentDecision:
    """Черновик налоговой квалификации по матрице (без обращения к БД)."""
    if payment_type == "commission_income":
        if method == "bank_transfer":
            return AssessmentDecision("taxable_income", paid_at, "Выписка банка, кассовый метод (ст. 346.17 НК РФ)")
        if method == "card":
            if kkt_document_ref:
                return AssessmentDecision(
                    "taxable_income", paid_at, f"Фискальный документ {kkt_document_ref} (ст. 346.17 НК РФ)"
                )
            return AssessmentDecision(
                "pending_confirmation", None, "", "Нет фискального документа по карточному расчёту"
            )
        if method == "cash":
            if kkt_document_ref:
                return AssessmentDecision(
                    "taxable_income", paid_at, f"Кассовый чек {kkt_document_ref} (ККТ, ст. 346.17 НК РФ)"
                )
            if kkt_required is False and document_ref:
                return AssessmentDecision("taxable_income", paid_at, f"ПКО {document_ref} (ККТ не применима)")
            if kkt_required is False:
                return AssessmentDecision("pending_confirmation", None, "", "Нет ПКО для наличной комиссии")
            return AssessmentDecision(
                "pending_confirmation", None, "", "Наличная комиссия: нужен фискальный документ (ККТ)"
            )
        return AssessmentDecision("pending_confirmation", None, "", "Неизвестный способ расчёта")

    if payment_type in _TRANSIT_TYPES:
        if not contract_id:
            return AssessmentDecision(
                "pending_confirmation", None, "", "Транзит без договорного основания (нужна проверка договора, ст. 251 НК РФ)"
            )
        return AssessmentDecision(
            "transit", paid_at, f"Транзит по договору {contract_id} (ст. 251 НК РФ)"
        )

    if payment_type == "client_deposit":
        if not contract_id:
            return AssessmentDecision("pending_confirmation", None, "", "Задаток без договора")
        return AssessmentDecision("non_taxable", paid_at, f"Задаток по договору {contract_id} (до зачёта)")

    if payment_type == "deposit_offset":
        if not contract_id:
            return AssessmentDecision("pending_confirmation", None, "", "Зачёт задатка без договора")
        return AssessmentDecision("taxable_income", paid_at, f"Зачёт задатка в доход по договору {contract_id}")

    if payment_type == "expense":
        if document_ref or contract_id:
            return AssessmentDecision(
                "taxable_expense", paid_at, f"Расход подтверждён: {document_ref or contract_id} (ст. 346.16 НК РФ)"
            )
        return AssessmentDecision("pending_confirmation", None, "", "Расход без подтверждающих документов")

    if payment_type == "refund":
        # Корректировка исходного дохода: применяется в TaxProjection и сторно-проводкой.
        return AssessmentDecision("non_taxable", paid_at, "Возврат: корректировка исходного дохода")

    return AssessmentDecision("pending_confirmation", None, "", "Неизвестная категория платежа")

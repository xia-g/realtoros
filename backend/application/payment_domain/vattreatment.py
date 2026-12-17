"""VATTreatmentService — НДС отдельно от движения денег (ст. 161 НК РФ).

Сам факт агентского договора не делает операцию подпадающей под ст. 161 НК:
решение принимается по виду операции и основанию.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

VATKind = Literal["own_sale", "agent_161", "principal_vat", "agent_fee", "transit", "none"]


@dataclass(frozen=True)
class VATTreatment:
    kind: VATKind
    is_our_tax_obligation: bool
    basis: str


class VATTreatmentService:
    """Классификация НДС отдельной моделью, не зависящей от `contour`."""

    @staticmethod
    def classify(
        *,
        operation: str,
        is_agent: bool = False,
        acts_in_own_name: bool = False,
        counterparty_is_government_lessor: bool = False,
        contract_basis: str | None = None,
    ) -> VATTreatment:
        if operation == "agent_fee":
            return VATTreatment("agent_fee", True, "Собственное вознаграждение агента (собственная реализация)")
        if operation == "own_sale":
            return VATTreatment("own_sale", True, "Собственная реализация")
        if operation == "principal_sale":
            return VATTreatment("principal_vat", False, "НДС принципала по его реализации")
        if operation == "transit":
            if not contract_basis:
                return VATTreatment("none", False, "Транзит без договорного основания: не квалифицируется")
            if is_agent and not acts_in_own_name:
                return VATTreatment("transit", False, "Транзит принципала: не наша база")
            return VATTreatment("transit", False, "Транзит: не наша база")
        if operation == "purchase_from_government" and counterparty_is_government_lessor:
            if not contract_basis:
                return VATTreatment("none", False, "Нет договора: ст. 161 НК не применяется автоматически")
            return VATTreatment(
                "agent_161", True, "Налоговый агент: покупка у госоргана (п. 3 ст. 161 НК РФ)"
            )
        return VATTreatment("none", False, "Нет НДС-обязанности")

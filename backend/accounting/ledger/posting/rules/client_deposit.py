"""Posting rule: Deal Client Deposit — DR 51 (bank account), CR 76 (settlements with debtors/creditors)."""

from __future__ import annotations

from typing import Any
from backend.accounting.ledger.posting.base import PostingRule, PostingResult, PostingLine


def is_deal_deposit(decision: dict) -> bool:
    """Predicate to determine if an event is an authoritative deal client deposit."""
    if decision.get("event_type") != "client_payment":
        return False

    source_system = (decision.get("source_system") or "").strip()
    source_type = (decision.get("source_type") or "").strip()
    description = (decision.get("description") or "").lower()

    if source_system == "deal_management":
        if source_type in ("deal.accounting_ready", "deal.deposit", "deal_deposit"):
            if "deposit" in description or source_type in ("deal.deposit", "deal_deposit"):
                return True
        elif "deposit" in description:
            return True

    return False


def is_ambiguous_payment(decision: dict) -> bool:
    """Check if the payment has contradictory or ambiguous deposit markers."""
    source_system = (decision.get("source_system") or "").strip()
    source_type = (decision.get("source_type") or "").strip()
    description = (decision.get("description") or "").lower()

    if source_system == "deal_management":
        # Contradictory markers: claims deposit but also supplier/purchases/invoices
        if "deposit" in description and ("supplier" in description or "vendor" in description):
            return True
        # Claims deal_management client payment but lacks both deposit and client context
        if not ("deposit" in description or "client" in description or source_type in ("deal.deposit", "deal.accounting_ready")):
            return True

    return False


class ClientDeposit(PostingRule):
    rule_code = "client_deposit"
    priority = 92
    description = "Deal client deposit → liability on suspense account (DR 51 / CR 76)"

    def supports(self, event_type: str, decision: dict, explanations: list[dict]) -> bool:
        if event_type != "client_payment":
            return False
        if is_ambiguous_payment(decision):
            return False
        return is_deal_deposit(decision)

    def generate(self, event_type: str, decision: dict, explanations: list[dict]) -> PostingResult:
        if is_ambiguous_payment(decision):
            raise ValueError(f"Ambiguous client payment event context for decision {decision.get('id')}.")
        if not is_deal_deposit(decision):
            raise ValueError(f"Event is not an authoritative deal deposit for decision {decision.get('id')}.")

        try:
            amount = float(decision["amount"])
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Invalid or missing amount in decision: {e}")

        if amount <= 0:
            raise ValueError(f"Event amount must be positive, got {amount}")

        currency = decision.get("currency", "RUB")
        return PostingResult(
            rule_code=self.rule_code,
            lines=[
                PostingLine("51", "debit", amount, currency),
                PostingLine("76", "credit", amount, currency),
            ],
        )

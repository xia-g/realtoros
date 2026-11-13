"""Posting rule: Expense Payment — DR 44 (or 26), CR 60."""

from __future__ import annotations

from backend.accounting.ledger.posting.base import PostingRule, PostingResult, PostingLine


class ExpensePayment(PostingRule):
    rule_code = "expense_payment"
    priority = 80
    description = "Expense/purchase → cost recognition"

    def supports(self, event_type: str, decision: dict, explanations: list[dict]) -> bool:
        # Strictly purchase only. agent_commission is operational revenue handled exclusively by AgencyCommissionRevenue.
        return event_type in ("purchase",)

    def generate(self, event_type: str, decision: dict, explanations: list[dict]) -> PostingResult:
        if event_type != "purchase":
            raise ValueError(f"ExpensePayment only supports 'purchase', got '{event_type}'")

        try:
            amount = float(decision["amount"])
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Invalid or missing amount in decision: {e}")

        if amount <= 0:
            raise ValueError(f"Event amount must be positive, got {amount}")

        currency = decision.get("currency", "RUB")
        return PostingResult(rule_code=self.rule_code, lines=[
            PostingLine("44", "debit", amount, currency),
            PostingLine("60", "credit", amount, currency),
        ])

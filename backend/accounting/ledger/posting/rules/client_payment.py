"""Posting rule: Client Payment — DR 51, CR 62."""

from __future__ import annotations

from backend.accounting.ledger.posting.base import PostingRule, PostingResult, PostingLine
from backend.accounting.ledger.posting.rules.client_deposit import is_deal_deposit, is_ambiguous_payment


class ClientPayment(PostingRule):
    rule_code = "client_payment"
    priority = 90
    description = "Client payment → cash receipt (trade receivable settlement)"

    def supports(self, event_type: str, decision: dict, explanations: list[dict]) -> bool:
        if event_type not in ("client_payment", "bank_inflow"):
            return False
        # Deal deposits and ambiguous payments must not match generic ClientPayment
        if is_deal_deposit(decision) or is_ambiguous_payment(decision):
            return False
        return True

    def generate(self, event_type: str, decision: dict, explanations: list[dict]) -> PostingResult:
        if event_type not in ("client_payment", "bank_inflow"):
            raise ValueError(f"ClientPayment only supports 'client_payment' or 'bank_inflow', got '{event_type}'")
        if is_deal_deposit(decision):
            raise ValueError("Deal deposit events must be processed by ClientDeposit, not ClientPayment.")
        if is_ambiguous_payment(decision):
            raise ValueError(f"Ambiguous client payment event context for decision {decision.get('id')}.")

        try:
            amount = float(decision["amount"])
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Invalid or missing amount in decision: {e}")

        if amount <= 0:
            raise ValueError(f"Event amount must be positive, got {amount}")

        currency = decision.get("currency", "RUB")
        return PostingResult(rule_code=self.rule_code, lines=[
            PostingLine("51", "debit", amount, currency),
            PostingLine("62", "credit", amount, currency),
        ])

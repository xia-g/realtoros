"""Posting rules registry."""

from backend.accounting.ledger.posting.rules.agency_commission_revenue import AgencyCommissionRevenue
from backend.accounting.ledger.posting.rules.bank_transfer import BankTransfer
from backend.accounting.ledger.posting.rules.client_deposit import ClientDeposit, is_deal_deposit, is_ambiguous_payment
from backend.accounting.ledger.posting.rules.client_payment import ClientPayment
from backend.accounting.ledger.posting.rules.expense_payment import ExpensePayment
from backend.accounting.ledger.posting.rules.manual_adjustment import ManualAdjustment
from backend.accounting.ledger.posting.rules.sale_to_revenue import SaleToRevenue

__all__ = [
    "AgencyCommissionRevenue",
    "BankTransfer",
    "ClientDeposit",
    "ClientPayment",
    "ExpensePayment",
    "ManualAdjustment",
    "SaleToRevenue",
    "is_deal_deposit",
    "is_ambiguous_payment",
]

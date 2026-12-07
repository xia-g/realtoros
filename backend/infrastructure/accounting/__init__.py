"""Accounting infrastructure package — PostgreSQL adapters for the ledger aggregate."""

from backend.infrastructure.accounting.ledger_repository import PostgresLedgerEntryRepository

__all__ = ["PostgresLedgerEntryRepository"]

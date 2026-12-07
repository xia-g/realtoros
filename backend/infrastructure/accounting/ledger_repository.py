"""PostgreSQL persistence for the ``LedgerEntry`` aggregate.

The generic ``PostgresRepository`` writes only the aggregate root table, so a
transaction recorded through it lands in ``app.ledger_entries`` without its
``app.posting_legs`` rows. The deferred triggers
``trg_verify_ledger_complete_on_entry`` / ``trg_verify_ledger_balance_deferred``
reject such an entry at COMMIT (``23514``). This adapter writes the entry and
its legs in one statement pair on the caller's session; the unit of work still
owns the transaction boundary.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.domains.accounting.models import LedgerEntry, PostingLeg
from backend.platform.errors.base import DomainInvariantError, UnsupportedOperationError


class PostgresLedgerEntryRepository:
    """Append-only ledger repository: inserts the entry and its posting legs."""

    def __init__(self, session: AsyncSession, actor_id: Optional[UUID] = None):
        self.session = session
        self._actor_id = actor_id

    async def get_by_id(self, entity_id: UUID) -> Optional[LedgerEntry]:
        res = await self.session.execute(
            text(
                """
                SELECT ledger_entry_id, tenant_id, deal_id, entry_number, description, entry_date
                  FROM app.ledger_entries
                 WHERE ledger_entry_id = :entry_id
                """
            ),
            {"entry_id": str(entity_id)},
        )
        row = res.mappings().first()
        if row is None:
            return None
        entry = LedgerEntry(
            id=row["ledger_entry_id"],
            tenant_id=row["tenant_id"],
            deal_id=row["deal_id"],
            entry_number=row["entry_number"],
            description=row["description"],
            posting_date=row["entry_date"],
        )
        legs = await self.session.execute(
            text(
                """
                SELECT leg_id, ledger_entry_id, account_code, direction, amount
                  FROM app.posting_legs
                 WHERE ledger_entry_id = :entry_id
                 ORDER BY created_at, leg_id
                """
            ),
            {"entry_id": str(entity_id)},
        )
        for leg in legs.mappings().all():
            entry.legs.append(
                PostingLeg(
                    id=leg["leg_id"],
                    ledger_entry_id=leg["ledger_entry_id"],
                    account_number=leg["account_code"],
                    debit_amount=float(leg["amount"]) if leg["direction"] == "DEBIT" else 0.0,
                    credit_amount=float(leg["amount"]) if leg["direction"] == "CREDIT" else 0.0,
                )
            )
        return entry

    async def save(self, aggregate: LedgerEntry) -> None:
        entry = aggregate
        if not entry.tenant_id:
            raise DomainInvariantError("LedgerEntry requires a tenant_id")
        if not entry.legs:
            raise DomainInvariantError("LedgerEntry requires at least one posting leg")
        if not entry.entry_number:
            entry.entry_number = f"LE-{entry.id.hex[:16].upper()}"

        posted_by = self._actor_id or entry.tenant_id
        await self.session.execute(
            text(
                """
                INSERT INTO app.ledger_entries
                    (ledger_entry_id, tenant_id, deal_id, entry_number, entry_date, description, posted_by)
                VALUES
                    (:entry_id, :tenant_id, :deal_id, :entry_number, :entry_date, :description, :posted_by)
                """
            ),
            {
                "entry_id": str(entry.id),
                "tenant_id": str(entry.tenant_id),
                "deal_id": str(entry.deal_id) if entry.deal_id else None,
                "entry_number": entry.entry_number,
                "entry_date": entry.posting_date,
                "description": entry.description or "",
                "posted_by": str(posted_by),
            },
        )

        for leg in entry.legs:
            direction, amount = self._leg_direction_and_amount(leg)
            if direction is None:
                continue
            await self.session.execute(
                text(
                    """
                    INSERT INTO app.posting_legs
                        (leg_id, ledger_entry_id, tenant_id, account_code, direction, amount)
                    VALUES
                        (:leg_id, :entry_id, :tenant_id, :account_code, :direction, :amount)
                    """
                ),
                {
                    "leg_id": str(leg.id),
                    "entry_id": str(entry.id),
                    "tenant_id": str(entry.tenant_id),
                    "account_code": leg.account_number,
                    "direction": direction,
                    "amount": amount,
                },
            )

    async def delete(self, entity_id: UUID) -> None:
        raise UnsupportedOperationError("app.ledger_entries is append-only; deletion is not allowed")

    @staticmethod
    def _leg_direction_and_amount(leg: PostingLeg) -> tuple[Optional[str], float]:
        debit = leg.debit_amount or 0.0
        credit = leg.credit_amount or 0.0
        if debit > 0 and credit > 0:
            raise DomainInvariantError(
                f"Posting leg for account {leg.account_number} carries both debit and credit"
            )
        if debit > 0:
            return "DEBIT", round(debit, 2)
        if credit > 0:
            return "CREDIT", round(credit, 2)
        return None, 0.0

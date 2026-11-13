"""PostingEngine — orchestrates posting rules, generates deterministic postings.

Invariant: Posting = f(Decision, PostingRulesVersion)
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

import asyncpg

from backend.accounting.db.pool import get_pool
from backend.accounting.ledger.chart.accounts import seed_sql
from backend.accounting.ledger.posting.base import PostingResult
from backend.accounting.ledger.posting.rules.agency_commission_revenue import AgencyCommissionRevenue
from backend.accounting.ledger.posting.rules.bank_transfer import BankTransfer
from backend.accounting.ledger.posting.rules.client_deposit import ClientDeposit
from backend.accounting.ledger.posting.rules.client_payment import ClientPayment
from backend.accounting.ledger.posting.rules.expense_payment import ExpensePayment
from backend.accounting.ledger.posting.rules.manual_adjustment import ManualAdjustment
from backend.accounting.ledger.posting.rules.sale_to_revenue import SaleToRevenue


@dataclass
class PostedBatch:
    batch_id: str
    entry_id: str
    posting_hash: str
    lines: list
    total_debit: float
    total_credit: float


class PostingEngine:
    """Deterministic posting engine.

    Posting = f(Decision, PostingRulesVersion)
    """

    def __init__(self):
        self._rules = [
            SaleToRevenue(),
            AgencyCommissionRevenue(),
            ClientDeposit(),
            ClientPayment(),
            ExpensePayment(),
            BankTransfer(),
            ManualAdjustment(),
        ]
        self._rules.sort(key=lambda r: -r.priority)

    async def evaluate(
        self,
        decision_id: str,
        posting_rules_version: str,
        company_id: str,
        trace_id: str | None = None,
    ) -> PostedBatch:
        """Evaluate decision and create ledger postings with strict transaction and lifecycle gates."""
        if not company_id:
            raise ValueError("company_id is required for posting evaluation")

        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                # 1. Transaction-scoped advisory lock for company + decision concurrency safety
                lock_key = int(
                    hashlib.sha256(f"posting:{company_id}:{decision_id}".encode()).hexdigest()[:15],
                    16,
                )
                await conn.execute("SELECT pg_advisory_xact_lock($1)", lock_key)

                # 2. Load decision and linked event
                dec = await conn.fetchrow(
                    """SELECT d.id, d.event_id, d.decision_version, d.ruleset_version,
                              d.included, d.reason, d.superseded_at,
                              e.id AS event_id, e.event_type, e.amount, e.currency, e.company_id,
                              e.event_date, e.recognition_status, e.requires_review, e.decision_state,
                              e.source_system, e.source_type, e.source_id, e.event_fingerprint,
                              e.description, e.is_current
                       FROM accounting.accounting_decision d
                       JOIN accounting.accounting_event e ON e.id = d.event_id
                       WHERE d.id = $1 AND d.superseded_at IS NULL""",
                    decision_id,
                )
                if not dec:
                    raise ValueError(f"Decision {decision_id} not found or superseded")

                # Multi-company isolation
                if str(dec["company_id"]) != str(company_id):
                    raise ValueError(
                        f"Company mismatch: decision belongs to company {dec['company_id']}, not {company_id}"
                    )

                if not dec["included"]:
                    raise ValueError(f"Decision {decision_id} is not included for posting")

                if not dec["is_current"]:
                    raise ValueError(f"Event for decision {decision_id} is not current")

                # 3. Recognition and review lifecycle gates
                if dec["requires_review"] is True:
                    raise ValueError(f"Event for decision {decision_id} requires review before posting.")

                recognition_status = dec["recognition_status"]
                if recognition_status == "pending":
                    raise ValueError(f"Event for decision {decision_id} has pending recognition status.")
                if recognition_status not in ("recognized", "confirmed"):
                    raise ValueError(
                        f"Event for decision {decision_id} has ineligible recognition status: '{recognition_status}'."
                    )

                decision_state = dec["decision_state"]
                if decision_state == "pending":
                    raise ValueError(f"Event for decision {decision_id} has pending decision state.")
                if decision_state not in ("included", "review_required"):
                    raise ValueError(
                        f"Event for decision {decision_id} has ineligible decision state: '{decision_state}'."
                    )

                entry_date = dec["event_date"].date() if hasattr(dec["event_date"], "date") else date.today()

                # 4. Resolve company tax regime strictly from accounting.tax_regime (fail-closed, no public.companies fallback)
                regime_row = await conn.fetchrow(
                    """SELECT id AS regime_id, regime_type, valid_from, valid_to, settings_json, is_active
                       FROM accounting.tax_regime
                       WHERE company_id = $1
                         AND is_active = true
                         AND valid_from <= $2::date
                         AND (valid_to IS NULL OR valid_to >= $2::date)
                       ORDER BY valid_from DESC
                       LIMIT 1""",
                    company_id,
                    entry_date,
                )

                if regime_row is None:
                    raise ValueError(
                        f"No active tax regime found in accounting.tax_regime for company {company_id} on {entry_date}. "
                        "Automatic posting rejected."
                    )

                settings_val = regime_row["settings_json"]
                if isinstance(settings_val, str):
                    try:
                        settings_dict = json.loads(settings_val)
                    except Exception:
                        settings_dict = {}
                elif isinstance(settings_val, dict):
                    settings_dict = settings_val
                else:
                    settings_dict = {}

                tax_regime_dict = {
                    "regime_id": str(regime_row["regime_id"]) if regime_row.get("regime_id") else None,
                    "regime_type": str(regime_row["regime_type"]),
                    "settings_json": settings_dict,
                }

                # Validate regime_type supported
                if tax_regime_dict["regime_type"] not in ("usn_income", "usn_income_expense", "psn", "osno"):
                    raise ValueError(
                        f"Unsupported tax regime '{tax_regime_dict['regime_type']}' for company {company_id}."
                    )

                # 5. Load explanations
                expls = await conn.fetch(
                    "SELECT rule_code, weight, message, payload_json FROM accounting.decision_explanation WHERE decision_id = $1",
                    decision_id,
                )
                expl_list = [dict(r) for r in expls]

                # 6. Exclusive rule selection
                event_type = dec["event_type"]
                decision = dict(dec)
                decision["tax_regime"] = tax_regime_dict
                decision["entry_date"] = entry_date

                matching_rules = []
                for rule in self._rules:
                    if rule.supports(event_type, decision, expl_list):
                        matching_rules.append(rule)

                if len(matching_rules) == 0:
                    raise ValueError(f"No posting rule found for event_type={event_type}")
                if len(matching_rules) > 1:
                    matched_codes = [r.rule_code for r in matching_rules]
                    raise ValueError(
                        f"Ambiguous posting rules matched: {matched_codes} for event_type={event_type}. "
                        "Rule selection must be mutually exclusive."
                    )

                selected_rule = matching_rules[0]

                # Seal the review gate: automated rules strictly require decision_state == "included"
                if selected_rule.rule_code == "manual_adjustment":
                    if decision_state != "review_required":
                        raise ValueError(
                            f"Rule 'manual_adjustment' requires decision_state='review_required', got '{decision_state}'."
                        )
                else:
                    if decision_state != "included":
                        raise ValueError(
                            f"Decision {decision_id} has decision_state='{decision_state}' and cannot be posted "
                            f"by automated rule '{selected_rule.rule_code}'. Automated rules strictly require decision_state='included'."
                        )

                result: PostingResult = selected_rule.generate(event_type, decision, expl_list)
                result.validate()

                # 7. Journal validation & Chart of Accounts verification
                total_debit = sum(l.amount for l in result.lines if l.direction == "debit")
                total_credit = sum(l.amount for l in result.lines if l.direction == "credit")
                if abs(total_debit - total_credit) > 0.01:
                    raise ValueError(f"Unbalanced journal entry: debit={total_debit} credit={total_credit}")

                for line in result.lines:
                    if line.amount <= 0:
                        raise ValueError(f"Ledger line amount must be positive, got {line.amount}")
                    if line.direction not in ("debit", "credit"):
                        raise ValueError(f"Invalid ledger line direction: {line.direction}")

                    acct = await conn.fetchrow(
                        """SELECT account_code, is_active, effective_from, effective_to
                           FROM accounting.chart_of_accounts
                           WHERE account_code = $1""",
                        line.account_code,
                    )
                    if not acct:
                        raise ValueError(f"Account '{line.account_code}' not found in chart of accounts.")
                    if not acct["is_active"]:
                        raise ValueError(f"Account '{line.account_code}' is inactive in chart of accounts.")
                    if acct["effective_from"] > entry_date or (acct["effective_to"] and acct["effective_to"] < entry_date):
                        raise ValueError(
                            f"Account '{line.account_code}' is not effective on date {entry_date}."
                        )

                # 8. Compute deterministic hash
                amount = float(decision["amount"])
                hash_input = {
                    "event_type": event_type,
                    "amount": f"{amount:.2f}",
                    "currency": decision["currency"],
                    "posting_rules_version": posting_rules_version,
                    "lines": sorted([(l.account_code, l.direction, f"{l.amount:.2f}") for l in result.lines]),
                }
                posting_hash = hashlib.sha256(
                    json.dumps(hash_input, sort_keys=True, ensure_ascii=False).encode()
                ).hexdigest()

                # 9. Concurrency & Idempotency Check
                existing_batch = await conn.fetchrow(
                    """SELECT pb.id AS batch_id, pb.company_id, pb.posting_rules_version,
                              le.id AS entry_id, le.posting_hash, pb.total_debit, pb.total_credit
                       FROM accounting.posting_batch pb
                       JOIN accounting.ledger_entry le ON le.batch_id = pb.id
                       WHERE pb.decision_id = $1 AND pb.company_id = $2""",
                    decision_id,
                    company_id,
                )
                if existing_batch:
                    if existing_batch["posting_hash"] != posting_hash:
                        raise ValueError(
                            f"Conflicting posting already exists for decision {decision_id} with different "
                            f"posting_hash (existing={existing_batch['posting_hash']}, calculated={posting_hash}). "
                            "Changed financial input or rule configuration is not accepted as a harmless retry."
                        )

                    existing_lines = await conn.fetch(
                        """SELECT account_code, direction, amount
                           FROM accounting.ledger_line
                           WHERE entry_id = $1
                           ORDER BY created_at""",
                        existing_batch["entry_id"],
                    )
                    return PostedBatch(
                        batch_id=str(existing_batch["batch_id"]),
                        entry_id=str(existing_batch["entry_id"]),
                        posting_hash=existing_batch["posting_hash"],
                        lines=[{"account": r["account_code"], "direction": r["direction"], "amount": float(r["amount"])} for r in existing_lines],
                        total_debit=float(existing_batch["total_debit"]),
                        total_credit=float(existing_batch["total_credit"]),
                    )

                # 10. Resolve open tax period
                period = await conn.fetchrow(
                    """SELECT id FROM accounting.tax_period
                       WHERE company_id = $1 AND date_from <= $2 AND date_to >= $2
                         AND status = 'open'
                       LIMIT 1""",
                    company_id,
                    entry_date,
                )
                if not period:
                    raise ValueError(
                        f"No open tax period found for company {company_id} on {entry_date}. "
                        "Every ledger line must belong to exactly one tax period."
                    )

                # 11. Atomic persistence inside transaction
                batch_id = str(uuid.uuid4())
                entry_id = str(uuid.uuid4())

                await conn.execute(
                    """INSERT INTO accounting.posting_batch
                       (id, company_id, decision_id, posting_rules_version, status, total_debit, total_credit, is_closed, created_at)
                       VALUES ($1, $2, $3, $4, 'completed', $5, $6, false, now())""",
                    batch_id,
                    company_id,
                    decision_id,
                    posting_rules_version,
                    total_debit,
                    total_credit,
                )

                await conn.execute(
                    """INSERT INTO accounting.ledger_entry
                       (id, batch_id, company_id, period_id, entry_date, description,
                        is_reversal, posting_hash, created_by, trace_id, created_at)
                       VALUES ($1, $2, $3, $4, $5, $6, false, $7, $8, $9, now())""",
                    entry_id,
                    batch_id,
                    company_id,
                    period["id"],
                    entry_date,
                    f"Posting for decision {decision_id}: {event_type} {amount:,.2f}",
                    posting_hash,
                    decision.get("created_by"),
                    trace_id,
                )

                for line in result.lines:
                    await conn.execute(
                        """INSERT INTO accounting.ledger_line
                           (id, entry_id, account_code, direction, amount, currency, created_at)
                           VALUES ($1, $2, $3, $4, $5, $6, now())""",
                        str(uuid.uuid4()),
                        entry_id,
                        line.account_code,
                        line.direction,
                        line.amount,
                        line.currency,
                    )

                await conn.execute(
                    """INSERT INTO accounting.posting_decision_link
                       (id, decision_id, batch_id, posting_rule_code, posting_rule_version, decision_version, created_at)
                       VALUES ($1, $2, $3, $4, $5, $6, now())""",
                    str(uuid.uuid4()),
                    decision_id,
                    batch_id,
                    result.rule_code,
                    posting_rules_version,
                    decision["decision_version"],
                )

                return PostedBatch(
                    batch_id=batch_id,
                    entry_id=entry_id,
                    posting_hash=posting_hash,
                    lines=[{"account": l.account_code, "direction": l.direction, "amount": l.amount} for l in result.lines],
                    total_debit=total_debit,
                    total_credit=total_credit,
                )

    async def seed_chart(self) -> None:
        """Seed chart of accounts (idempotent)."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(seed_sql())

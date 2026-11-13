"""E2E Integration Test Suite for Accounting Core v5 PostingEngine Alignment.

Executes exclusively against disposable PostgreSQL 17.10 cluster.
Verifies all mandatory integration scenarios:
- Recognition and review gates (Scenarios 17-21)
- Transaction atomicity & concurrency protection (Scenarios 22-27)
- Chart of accounts validation (Scenarios 28-31)
- End-to-end deal bridge commission & deposit postings
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
import uuid
import pytest
import asyncpg

from backend.accounting.db.pool import get_pool, release_pool
from backend.accounting.ledger.posting.engine import PostingEngine
from backend.accounting.ledger.posting.base import PostingRule, PostingResult, PostingLine

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN", "")
pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN not set (disposable PostgreSQL required)"
)


@pytest.fixture(autouse=True)
async def cleanup_pool():
    yield
    await release_pool()


async def seed_test_company(
    conn: asyncpg.Connection,
    company_id: uuid.UUID,
    regime_type: str = "usn_income",
    settings_json: str = "{}",
    active: bool = True,
    valid_from: date = date(2020, 1, 1),
    valid_to: date | None = None,
) -> None:
    """Helper to insert company and tax regime."""
    await conn.execute(
        """INSERT INTO public.companies
           (id, name, inn, kpp, ogrn, legal_address, actual_address, okved,
            bank_name, bank_bik, bank_account, phone, email, ceo_name, ceo_position,
            tax_regime, is_active, created_at, updated_at)
           VALUES ($1, 'Test Company', '7701234567', '770101001', '1234567890123',
                   'Moscow', 'Moscow', '68.31', 'Bank', '044525225', '40702810000000000001',
                   '+79991112233', 'test@example.com', 'Director', 'CEO',
                   $2, $3, now(), now())
           ON CONFLICT (id) DO UPDATE SET tax_regime = $2, is_active = $3""",
        company_id, regime_type, active,
    )
    await conn.execute(
        """INSERT INTO accounting.tax_regime
           (id, company_id, regime_type, valid_from, valid_to, settings_json, is_active, created_at)
           VALUES ($1, $2, $3::accounting.tax_regime_type, $4, $5, $6::jsonb, $7, now())
           ON CONFLICT (company_id, valid_from) DO UPDATE
           SET regime_type = $3::accounting.tax_regime_type, valid_to = $5, settings_json = $6::jsonb, is_active = $7""",
        uuid.uuid4(), company_id, regime_type, valid_from, valid_to, settings_json, active,
    )


async def seed_tax_period(
    conn: asyncpg.Connection,
    company_id: uuid.UUID,
    event_date: date,
    status: str = "open",
) -> uuid.UUID:
    """Helper to ensure open tax period exists."""
    period_id = uuid.uuid4()
    start_date = date(event_date.year, 1, 1)
    end_date = date(event_date.year, 12, 31)
    await conn.execute(
        """INSERT INTO accounting.tax_period
           (id, company_id, period_type, date_from, date_to, status, created_at)
           VALUES ($1, $2, 'quarter'::accounting.tax_period_type, $3, $4, $5::accounting.period_status, now())""",
        period_id, company_id, start_date, end_date, status,
    )
    return period_id


async def create_event_and_decision(
    conn: asyncpg.Connection,
    company_id: uuid.UUID,
    event_type: str,
    amount: float = 50000.0,
    recognition_status: str = "recognized",
    requires_review: bool = False,
    decision_state: str = "included",
    source_system: str = "deal_management",
    source_type: str = "deal.accounting_ready",
    description: str = "Test transaction",
    event_date: datetime | None = None,
    included: bool = True,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Helper to create a batch, event and decision."""
    if event_date is None:
        event_date = datetime(2026, 11, 15, 12, 0, 0, tzinfo=timezone.utc)

    # Ensure monthly partition exists
    await conn.execute("SELECT accounting.create_monthly_partition($1::date)", event_date.date())

    batch_id = uuid.uuid4()
    await conn.execute(
        """INSERT INTO accounting.accounting_batch
           (id, company_id, source, external_batch_key, status, started_at, completed_at, created_at)
           VALUES ($1, $2, 'test', $3, 'completed'::accounting.batch_status, now(), now(), now())""",
        batch_id, company_id, f"batch_{batch_id}",
    )

    event_id = uuid.uuid4()
    fp = f"fp_{event_id}"
    await conn.execute(
        """INSERT INTO accounting.accounting_event
           (id, company_id, batch_id, event_type, event_date, amount, currency,
            source_system, source_type, source_id, event_fingerprint,
            recognition_status, is_tax_relevant, requires_review, description,
            version, is_current, decision_state, processing_state, created_at, updated_at)
           VALUES ($1, $2, $3, $4::accounting.event_type, $5, $6, 'RUB',
                   $7, $8, $9, $10,
                   $11::accounting.recognition_status, true, $12, $13,
                   1, true, $14::accounting.decision_state, 'done'::accounting.processing_state, now(), now())""",
        event_id, company_id, batch_id, event_type, event_date, Decimal(str(amount)),
        source_system, source_type, f"src_{event_id}", fp,
        recognition_status, requires_review, description, decision_state,
    )

    decision_id = uuid.uuid4()
    await conn.execute(
        """INSERT INTO accounting.accounting_decision
           (id, event_id, decision_version, ruleset_version, policy_version,
            included, reason, manual_override, superseded_at, created_at)
           VALUES ($1, $2, 1, '2026.06.15', '2026.06.15',
                   $3, 'Test decision reason', false, NULL, now())""",
        decision_id, event_id, included,
    )

    return event_id, decision_id


class TestPostingEngineLifecycleGates:
    """Scenarios 17-21: Recognition and Review State Gates."""

    @pytest.mark.asyncio
    async def test_scenario_17_pending_recognition_rejected(self):
        """Scenario 17: Pending recognition is rejected."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission", recognition_status="pending"
            )

        with pytest.raises(ValueError, match="pending recognition status"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

    @pytest.mark.asyncio
    async def test_scenario_18_pending_decision_rejected(self):
        """Scenario 18: Pending decision state is rejected."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission",
                recognition_status="recognized", decision_state="pending"
            )

        with pytest.raises(ValueError, match="pending decision state"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

    @pytest.mark.asyncio
    async def test_scenario_19_requires_review_true_rejected(self):
        """Scenario 19: requires_review == True is rejected."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission",
                recognition_status="recognized", requires_review=True, decision_state="included"
            )

        with pytest.raises(ValueError, match="requires review before posting"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

    @pytest.mark.asyncio
    async def test_scenario_20_conflict_unresolved_state_rejected(self):
        """Scenario 20: Ineligible decision state is rejected."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission",
                recognition_status="recognized", decision_state="excluded"
            )

        with pytest.raises(ValueError, match="ineligible decision state"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

    @pytest.mark.asyncio
    async def test_scenario_21_only_eligible_states_accepted(self):
        """Scenario 21: Only recognized/confirmed + included + not review is accepted."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission",
                recognition_status="confirmed", requires_review=False, decision_state="included"
            )

        res = await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))
        assert res.batch_id is not None
        assert res.total_debit == 50000.0

    @pytest.mark.asyncio
    async def test_agency_commission_revenue_rejected_when_decision_state_review_required(self):
        """Automated rule agency_commission_revenue rejected when decision_state == 'review_required'."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission",
                recognition_status="recognized", requires_review=False, decision_state="review_required"
            )

        with pytest.raises(ValueError, match="Automated rules strictly require decision_state='included'"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

        # Verify 0 rows in posting_batch and ledger_entry
        async with pool.acquire() as conn:
            pb_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.posting_batch WHERE decision_id = $1", decision_id
            )
            le_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.ledger_entry WHERE company_id = $1", company_id
            )
            assert pb_count == 0
            assert le_count == 0

    @pytest.mark.asyncio
    async def test_client_deposit_rejected_when_decision_state_review_required(self):
        """Automated rule client_deposit rejected when decision_state == 'review_required'."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "client_payment",
                source_system="deal_management",
                source_type="deal.accounting_ready",
                description="Client deposit for deal 101",
                recognition_status="recognized", requires_review=False, decision_state="review_required"
            )

        with pytest.raises(ValueError, match="Automated rules strictly require decision_state='included'"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

        async with pool.acquire() as conn:
            pb_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.posting_batch WHERE decision_id = $1", decision_id
            )
            le_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.ledger_entry WHERE company_id = $1", company_id
            )
            assert pb_count == 0
            assert le_count == 0

    @pytest.mark.asyncio
    async def test_manual_adjustment_rejected_when_decision_state_included(self):
        """Manual adjustment rule rejected when decision_state == 'included'."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "manual", amount=30000.0,
                recognition_status="recognized", requires_review=False, decision_state="included"
            )

        with pytest.raises(ValueError, match="Rule 'manual_adjustment' requires decision_state='review_required'"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

        async with pool.acquire() as conn:
            pb_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.posting_batch WHERE decision_id = $1", decision_id
            )
            le_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.ledger_entry WHERE company_id = $1", company_id
            )
            assert pb_count == 0
            assert le_count == 0

    @pytest.mark.asyncio
    async def test_manual_adjustment_succeeds_when_review_required_with_valid_reason_code(self):
        """Manual adjustment succeeds when decision_state == 'review_required' with valid reason code."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "manual", amount=45000.0,
                recognition_status="recognized", requires_review=False, decision_state="review_required"
            )
            await conn.execute(
                """INSERT INTO accounting.decision_explanation
                   (id, decision_id, rule_code, weight, message, payload_json, created_at)
                   VALUES ($1, $2, 'manual_adjustment', 1.0, 'Operator manual review correction', $3::jsonb, now())""",
                uuid.uuid4(), decision_id, json.dumps({"reason_code": "user_correction"}),
            )

        res = await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))
        assert res.batch_id is not None
        assert res.total_debit == 45000.0
        assert res.total_credit == 45000.0
        assert len(res.lines) == 2
        for line in res.lines:
            assert line["account"] == "76"

        async with pool.acquire() as conn:
            pb_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.posting_batch WHERE decision_id = $1", decision_id
            )
            le_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.ledger_entry WHERE company_id = $1", company_id
            )
            ll_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.ledger_line WHERE entry_id IN (SELECT id FROM accounting.ledger_entry WHERE company_id = $1)", company_id
            )
            assert pb_count == 1
            assert le_count == 1
            assert ll_count == 2


class TestPostingEngineTransactionsAndIdempotency:
    """Scenarios 22-27: Transaction Atomicity, Advisory Locks & Idempotency."""

    @pytest.mark.asyncio
    async def test_scenario_22_failure_rolls_back_all_writes(self):
        """Scenario 22: Failure during evaluation rolls back all writes; 0 orphan rows."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            # Do NOT seed tax period — period resolution will fail
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission",
                recognition_status="recognized", decision_state="included"
            )

        with pytest.raises(ValueError, match="No open tax period found"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

        # Verify 0 rows in posting_batch and ledger_entry
        async with pool.acquire() as conn:
            pb_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.posting_batch WHERE decision_id = $1", decision_id
            )
            le_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.ledger_entry WHERE company_id = $1", company_id
            )
            assert pb_count == 0
            assert le_count == 0

    @pytest.mark.asyncio
    async def test_scenario_24_repeated_posting_creates_only_one_journal(self):
        """Scenario 24: Repeated evaluation of same decision returns idempotent existing batch."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission", amount=75000.0,
                recognition_status="recognized", decision_state="included"
            )

        res1 = await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))
        res2 = await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

        assert res1.batch_id == res2.batch_id
        assert res1.entry_id == res2.entry_id
        assert res1.posting_hash == res2.posting_hash

        # Verify DB has exactly 1 batch and 1 entry
        async with pool.acquire() as conn:
            pb_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.posting_batch WHERE decision_id = $1", decision_id
            )
            assert pb_count == 1

    @pytest.mark.asyncio
    async def test_scenario_25_concurrent_posting_serializes_cleanly(self):
        """Scenario 25: Concurrent posting attempts serialize via advisory lock; 1 batch created."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission", amount=60000.0,
                recognition_status="recognized", decision_state="included"
            )

        # Run 2 concurrent evaluates
        results = await asyncio.gather(
            engine.evaluate(str(decision_id), "2026.06.15", str(company_id)),
            engine.evaluate(str(decision_id), "2026.06.15", str(company_id)),
        )

        assert results[0].batch_id == results[1].batch_id
        async with pool.acquire() as conn:
            pb_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.posting_batch WHERE decision_id = $1", decision_id
            )
            assert pb_count == 1

    @pytest.mark.asyncio
    async def test_scenario_26_changed_financial_fingerprint_not_accepted(self):
        """Scenario 26: Conflicting financial input on retry is rejected with error."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            event_id, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission", amount=50000.0,
                recognition_status="recognized", decision_state="included"
            )

        # First evaluation
        await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

        # Mutate the event amount to simulate conflicting financial modification
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE accounting.accounting_event SET amount = 99999.0 WHERE id = $1", event_id
            )

        with pytest.raises(ValueError, match="Conflicting posting already exists"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

    @pytest.mark.asyncio
    async def test_scenario_27_separate_companies_do_not_collide(self):
        """Scenario 27: Separate companies evaluate and post independently."""
        pool = await get_pool()
        company_a = uuid.uuid4()
        company_b = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_a, regime_type="usn_income")
            await seed_test_company(conn, company_b, regime_type="osno", settings_json='{"vat_rate": 20}')
            await seed_tax_period(conn, company_a, date(2026, 11, 15))
            await seed_tax_period(conn, company_b, date(2026, 11, 15))

            _, dec_a = await create_event_and_decision(
                conn, company_a, "agent_commission", amount=120000.0,
                recognition_status="recognized", decision_state="included"
            )
            _, dec_b = await create_event_and_decision(
                conn, company_b, "agent_commission", amount=120000.0,
                recognition_status="recognized", decision_state="included"
            )

        res_a = await engine.evaluate(str(dec_a), "2026.06.15", str(company_a))
        res_b = await engine.evaluate(str(dec_b), "2026.06.15", str(company_b))

        assert res_a.batch_id != res_b.batch_id
        # Company A (USN): pure revenue (total debit = 120,000)
        assert res_a.total_debit == 120000.0
        # Company B (OSNO): revenue + VAT (total debit = 120,000 + 20,000 = 140,000)
        assert res_b.total_debit == 140000.0

    @pytest.mark.asyncio
    async def test_missing_tax_regime_fails_closed_zero_rows_persisted(self):
        """Missing tax regime in accounting.tax_regime fails closed with 0 rows persisted."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            # Seed company ONLY in public.companies (legacy or non-accounting entity)
            await conn.execute(
                """INSERT INTO public.companies
                   (id, name, inn, kpp, ogrn, legal_address, actual_address, okved,
                    bank_name, bank_bik, bank_account, phone, email, ceo_name, ceo_position,
                    tax_regime, is_active, created_at, updated_at)
                   VALUES ($1, 'Company No Accounting Regime', '7701999999', '770101001', '1234567890999',
                           'Moscow', 'Moscow', '68.31', 'Bank', '044525225', '40702810000000000099',
                           '+79991119999', 'test_noregi@example.com', 'Director', 'CEO',
                           'usn_income', true, now(), now())
                   ON CONFLICT (id) DO NOTHING""",
                company_id,
            )
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission",
                recognition_status="recognized", decision_state="included"
            )

        with pytest.raises(ValueError, match="No active tax regime found in accounting.tax_regime"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

        async with pool.acquire() as conn:
            pb_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.posting_batch WHERE decision_id = $1", decision_id
            )
            le_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.ledger_entry WHERE company_id = $1", company_id
            )
            assert pb_count == 0
            assert le_count == 0

    @pytest.mark.asyncio
    async def test_expired_tax_regime_fails_closed_zero_rows_persisted(self):
        """Expired tax regime in accounting.tax_regime fails closed with 0 rows persisted."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            # Seed company with regime expired before event entry_date (event date is 2026-11-15)
            await seed_test_company(
                conn, company_id, regime_type="usn_income",
                valid_from=date(2020, 1, 1), valid_to=date(2025, 12, 31),
            )
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission",
                recognition_status="recognized", decision_state="included"
            )

        with pytest.raises(ValueError, match="No active tax regime found in accounting.tax_regime"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

        async with pool.acquire() as conn:
            pb_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.posting_batch WHERE decision_id = $1", decision_id
            )
            le_count = await conn.fetchval(
                "SELECT count(*) FROM accounting.ledger_entry WHERE company_id = $1", company_id
            )
            assert pb_count == 0
            assert le_count == 0


class TestPostingEngineChartAndIntegrity:
    """Scenarios 28-31: Chart of Accounts & Company Context Validation."""

    @pytest.mark.asyncio
    async def test_scenario_28_missing_debit_account_rejected(self):
        """Scenario 28: Missing debit account in chart of accounts rejects posting."""
        pool = await get_pool()
        company_id = uuid.uuid4()

        class RuleWithBadDebit(PostingRule):
            rule_code = "rule_with_bad_debit"
            priority = 110
            def supports(self, evt, dec, expl): return evt == "sale"
            def generate(self, evt, dec, expl):
                return PostingResult(rule_code=self.rule_code, lines=[
                    PostingLine("99.88.77", "debit", 100.0),
                    PostingLine("90.01", "credit", 100.0),
                ])

        engine = PostingEngine()
        await engine.seed_chart()
        engine._rules = [r for r in engine._rules if r.rule_code != "sale_to_revenue"]
        engine._rules.insert(0, RuleWithBadDebit())

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "sale", amount=100.0,
                recognition_status="recognized", decision_state="included"
            )

        with pytest.raises(ValueError, match="Account '99.88.77' not found in chart of accounts"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

    @pytest.mark.asyncio
    async def test_scenario_29_missing_credit_account_rejected(self):
        """Scenario 29: Missing credit account in chart of accounts rejects posting."""
        pool = await get_pool()
        company_id = uuid.uuid4()

        class RuleWithBadCredit(PostingRule):
            rule_code = "rule_with_bad_credit"
            priority = 110
            def supports(self, evt, dec, expl): return evt == "sale"
            def generate(self, evt, dec, expl):
                return PostingResult(rule_code=self.rule_code, lines=[
                    PostingLine("62", "debit", 100.0),
                    PostingLine("99.88.66", "credit", 100.0),
                ])

        engine = PostingEngine()
        await engine.seed_chart()
        engine._rules = [r for r in engine._rules if r.rule_code != "sale_to_revenue"]
        engine._rules.insert(0, RuleWithBadCredit())

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "sale", amount=100.0,
                recognition_status="recognized", decision_state="included"
            )

        with pytest.raises(ValueError, match="Account '99.88.66' not found in chart of accounts"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))

    @pytest.mark.asyncio
    async def test_scenario_30_foreign_company_rejected(self):
        """Scenario 30: Evaluating a decision with mismatched company_id is rejected."""
        pool = await get_pool()
        company_owner = uuid.uuid4()
        foreign_company = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_owner, regime_type="usn_income")
            await seed_test_company(conn, foreign_company, regime_type="usn_income")
            await seed_tax_period(conn, company_owner, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_owner, "agent_commission",
                recognition_status="recognized", decision_state="included"
            )

        with pytest.raises(ValueError, match="Company mismatch"):
            await engine.evaluate(str(decision_id), "2026.06.15", str(foreign_company))

    @pytest.mark.asyncio
    async def test_scenario_31_inactive_account_rejected(self):
        """Scenario 31: Inactive account in chart of accounts rejects posting."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "agent_commission",
                recognition_status="recognized", decision_state="included"
            )
            # Mark account 62 inactive temporarily
            await conn.execute("UPDATE accounting.chart_of_accounts SET is_active = false WHERE account_code = '62'")

        try:
            with pytest.raises(ValueError, match="Account '62' is inactive in chart of accounts"):
                await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))
        finally:
            # Restore account 62
            async with pool.acquire() as conn:
                await conn.execute("UPDATE accounting.chart_of_accounts SET is_active = true WHERE account_code = '62'")


class TestDealBridgePostingEndToEnd:
    """End-to-end integration of Deal intents into posted ledger entries."""

    @pytest.mark.asyncio
    async def test_e2e_deal_deposit_posting_dr51_cr76(self):
        """Deal client deposit posts correctly to DR 51 / CR 76."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "client_payment", amount=150000.0,
                source_system="deal_management",
                source_type="deal.accounting_ready",
                description="Client deposit for deal 999",
                recognition_status="recognized", decision_state="included"
            )

        res = await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))
        assert res.total_debit == 150000.0
        assert res.total_credit == 150000.0
        assert len(res.lines) == 2
        lines_by_acct = {l["account"]: l for l in res.lines}
        assert lines_by_acct["51"]["direction"] == "debit"
        assert lines_by_acct["76"]["direction"] == "credit"

    @pytest.mark.asyncio
    async def test_e2e_ordinary_client_payment_posting_dr51_cr62(self):
        """Ordinary client payment posts correctly to DR 51 / CR 62."""
        pool = await get_pool()
        company_id = uuid.uuid4()
        engine = PostingEngine()
        await engine.seed_chart()

        async with pool.acquire() as conn:
            await seed_test_company(conn, company_id, regime_type="usn_income")
            await seed_tax_period(conn, company_id, date(2026, 11, 15))
            _, decision_id = await create_event_and_decision(
                conn, company_id, "client_payment", amount=85000.0,
                source_system="bank_statement",
                source_type="bank_transaction",
                description="Regular invoice settlement",
                recognition_status="recognized", decision_state="included"
            )

        res = await engine.evaluate(str(decision_id), "2026.06.15", str(company_id))
        assert res.total_debit == 85000.0
        assert res.total_credit == 85000.0
        assert len(res.lines) == 2
        lines_by_acct = {l["account"]: l for l in res.lines}
        assert lines_by_acct["51"]["direction"] == "debit"
        assert lines_by_acct["62"]["direction"] == "credit"

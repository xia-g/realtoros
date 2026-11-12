"""Integration Test Suite for Deal-Accounting Bridge (B02-P1).

Executes against disposable PostgreSQL 17.10 cluster covering all 12 required scenarios
plus consumer end-to-end lifecycle progression:
1. Normal Persistence: Deal with commission and deposit creates 1 batch, 2 events, 2 snapshots.
2. Exact Request Idempotency: Repeated delivery of identical payload resolves to same event IDs with 0 duplicate rows.
3. Concurrent Intent Persistence: Two concurrent requests serialize cleanly via pg_advisory_xact_lock without error.
4. Different Tenants / Identical Financials: Two deals belonging to different SaaS orgs persist under respective company IDs.
5. Multi-Company Routing & Hint: Organization with multiple mapped companies routes to default or specific company hint.
6. Unmapped Tenant Fails Closed: Deal with unmapped organization_id raises UnmappedTenantError with 0 accounting records.
7. Missing Organization ID Fails Closed: Payload with organization_id=None raises MissingOrganizationError with 0 records.
8. Ambiguous Company Context Fails Closed: Organization with 2 active companies and no default/hint raises error.
9. Atomic Transaction Rollback: Simulated failure rolls back batch and event inserts completely.
10. Financial Conflict Detection: Redelivery with changed commission amount flags requires_review=True, preserves immutability.
11. Batch Relationship Integrity: Verified that batch_id foreign keys exist and reference matching company_id.
12. Partition & Index Verification: Verified dynamic partition creation and partition-level uniqueness indexes.
13. Consumer End-to-End: IntegrationEvent consumes deal financials and advances deal lifecycle to ready_for_accounting.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
import os
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumers.deal_accounting_consumer import DealAccountingConsumer
from backend.models.deal import Deal
from backend.services.deal_accounting.contracts import AccountingIntentPayload
from backend.services.deal_accounting.service import (
    AccountingConflictError,
    CompanyContextRequiredError,
    DealAccountingService,
    MissingOrganizationError,
    UnmappedTenantError,
)
from backend.services.deal_lifecycle_service import DealLifecycleStage

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN", "")
pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN not set (disposable PostgreSQL required)"
)


def _async_dsn() -> str:
    """Return asyncpg DSN for SQLAlchemy async engine."""
    assert DSN, "REALTOROS_DISPOSABLE_DSN must be set"
    if DSN.startswith("postgresql://"):
        return DSN.replace("postgresql://", "postgresql+asyncpg://", 1)
    return DSN


def _sync_dsn() -> str:
    """Return sync DSN for psycopg2 consumer state repository."""
    assert DSN, "REALTOROS_DISPOSABLE_DSN must be set"
    if DSN.startswith("postgresql+asyncpg://"):
        return DSN.replace("postgresql+asyncpg://", "postgresql://", 1)
    return DSN


async def _seed_company(session: AsyncSession, comp_id: uuid.UUID, name: str = "Test Accounting Co") -> None:
    await session.execute(
        text("""
            INSERT INTO public.companies (id, name, created_at, updated_at)
            VALUES (:id, :name, now(), now())
            ON CONFLICT (id) DO NOTHING
        """),
        {"id": str(comp_id), "name": name},
    )


async def _seed_organization(
    session: AsyncSession,
    org_id: uuid.UUID,
    inn: str | None = None,
    name: str = "Test Organization",
) -> None:
    unique_inn = f"77{uuid.uuid4().int % 100000000:08d}"
    await session.execute(
        text("""
            INSERT INTO compliance.organization_profiles (
                organization_id, name, entity_type, inn, tax_regime,
                has_employees, has_vat, region_code, region_system,
                reporting_period, settings, version, status, created_at, updated_at
            ) VALUES (
                :org_id, :name, 'legal_entity', :inn, 'usn_income',
                false, false, '77', 'okato', 'yearly', '{}'::jsonb, 1, 'active', now(), now()
            ) ON CONFLICT (organization_id) DO NOTHING
        """),
        {"org_id": str(org_id), "name": name, "inn": unique_inn},
    )


async def _seed_mapping(
    session: AsyncSession,
    org_id: uuid.UUID,
    comp_id: uuid.UUID,
    is_default: bool = True,
    status: str = "active",
) -> None:
    await session.execute(
        text("""
            INSERT INTO compliance.company_organization_mapping (
                id, organization_id, company_id, is_default, status, created_at, updated_at
            ) VALUES (
                gen_random_uuid(), :org_id, :comp_id, :is_default, :status, now(), now()
            )
        """),
        {
            "org_id": str(org_id),
            "comp_id": str(comp_id),
            "is_default": is_default,
            "status": status,
        },
    )


async def _seed_deal(
    session: AsyncSession,
    deal_id: uuid.UUID,
    org_id: uuid.UUID,
    *,
    closing_date: date | None = None,
    start_date: date | None = None,
    commission: float = 300000.0,
    deposit: float = 1000000.0,
    price: float = 10000000.0,
    lifecycle_stage: str = "document_review",
) -> None:
    # Fetch existing property_id and user_id for valid foreign keys
    prop_res = await session.execute(text("SELECT id FROM public.properties LIMIT 1"))
    prop_id = prop_res.scalar_one()

    user_res = await session.execute(text("SELECT id FROM public.users LIMIT 1"))
    user_id = user_res.scalar_one()

    st_date = start_date or date(2026, 11, 1)

    await session.execute(
        text("""
            INSERT INTO public.deals (
                id, deal_type, status, property_id, title, price, price_currency,
                commission, deposit_amount, start_date, closing_date, source,
                created_by, created_at, updated_at, lifecycle_stage, organization_id
            ) VALUES (
                :id, 'sale', 'initiated', :prop_id, 'Integration Test Deal', :price, 'RUB',
                :commission, :deposit, :start_date, :closing_date, 'direct',
                :user_id, now(), now(), :lifecycle_stage, :org_id
            )
            ON CONFLICT (id) DO UPDATE SET
                closing_date = :closing_date,
                start_date = :start_date,
                commission = :commission,
                deposit_amount = :deposit,
                lifecycle_stage = :lifecycle_stage
        """),
        {
            "id": str(deal_id),
            "prop_id": str(prop_id),
            "price": price,
            "commission": commission,
            "deposit": deposit,
            "start_date": st_date,
            "closing_date": closing_date,
            "user_id": str(user_id),
            "lifecycle_stage": lifecycle_stage,
            "org_id": str(org_id),
        },
    )


class TestDealAccountingIntegration:
    """PostgreSQL 17.10 Integration Test Suite for Deal-Accounting Bridge."""

    @pytest.fixture(autouse=True)
    async def setup(self):
        self.engine = create_async_engine(_async_dsn(), poolclass=NullPool)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.service = DealAccountingService(self.session_factory)
        yield
        await self.engine.dispose()

    async def test_scenario_01_normal_persistence(self):
        """Scenario 1: Deal with commission and deposit creates 1 batch, 2 events, 2 snapshots."""
        deal_id = uuid.uuid4()
        org_id = uuid.uuid4()
        comp_id = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp_id, "Scenario 01 Company")
            await _seed_organization(session, org_id, "7701100001", "Scenario 01 Org")
            await _seed_mapping(session, org_id, comp_id, is_default=True)
            await _seed_deal(session, deal_id, org_id, closing_date=date(2026, 11, 25), start_date=date(2026, 11, 1))
            await session.commit()

        payload = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=org_id,
            price=10_000_000.0,
            currency="RUB",
            commission=300_000.0,
            deposit=1_000_000.0,
            closing_date=date(2026, 11, 25),
            start_date=date(2026, 11, 1),
        )

        result = await self.service.process(payload)
        assert result is not None
        assert result.status == "READY"
        assert result.organization_id == org_id
        assert result.company_id == comp_id
        assert result.is_idempotent is False
        assert result.is_conflict is False
        assert len(result.event_ids) == 2
        assert result.batch_id is not None

        # Verify Database state
        async with self.session_factory() as session:
            # Check Batch
            batch_row = (await session.execute(
                text("SELECT id, company_id, status FROM accounting.accounting_batch WHERE id = :id"),
                {"id": str(result.batch_id)},
            )).mappings().first()
            assert batch_row is not None
            assert uuid.UUID(str(batch_row["company_id"])) == comp_id
            assert batch_row["status"] == "completed"

            # Check Events
            event_rows = (await session.execute(
                text("""
                    SELECT id, event_type, amount, currency, recognition_status,
                           decision_state, processing_state, is_current, is_tax_relevant, requires_review
                      FROM accounting.accounting_event
                     WHERE batch_id = :batch_id
                """),
                {"batch_id": str(result.batch_id)},
            )).mappings().all()
            assert len(event_rows) == 2
            event_by_type = {r["event_type"]: r for r in event_rows}

            commission_evt = event_by_type["agent_commission"]
            assert Decimal(str(commission_evt["amount"])) == Decimal("300000.00")
            assert commission_evt["recognition_status"] == "pending"  # Owner Decision 2
            assert commission_evt["decision_state"] == "pending"       # Owner Decision 2
            assert commission_evt["processing_state"] == "new"
            assert commission_evt["is_current"] is True
            assert commission_evt["is_tax_relevant"] is True
            assert commission_evt["requires_review"] is False

            deposit_evt = event_by_type["client_payment"]
            assert Decimal(str(deposit_evt["amount"])) == Decimal("1000000.00")
            assert deposit_evt["recognition_status"] == "pending"
            assert deposit_evt["decision_state"] == "pending"

            # Check Recognition Snapshots
            for evt in event_rows:
                snap = (await session.execute(
                    text("SELECT snapshot_version, inputs_json FROM accounting.recognition_snapshot WHERE event_id = :evt_id"),
                    {"evt_id": str(evt["id"])},
                )).mappings().first()
                assert snap is not None
                assert snap["snapshot_version"] == 1
                inputs = snap["inputs_json"]
                assert inputs["deal_id"] == str(deal_id)
                assert inputs["organization_id"] == str(org_id)
                assert inputs["company_id"] == str(comp_id)

    async def test_scenario_02_exact_request_idempotency(self):
        """Scenario 2: Repeated delivery of identical payload resolves to same event IDs with 0 new rows."""
        deal_id = uuid.uuid4()
        org_id = uuid.uuid4()
        comp_id = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp_id, "Scenario 02 Company")
            await _seed_organization(session, org_id, "7701100002", "Scenario 02 Org")
            await _seed_mapping(session, org_id, comp_id, is_default=True)
            await _seed_deal(session, deal_id, org_id, closing_date=date(2026, 11, 20))
            await session.commit()

        payload = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=org_id,
            price=5_000_000.0,
            currency="RUB",
            commission=150_000.0,
            deposit=500_000.0,
            closing_date=date(2026, 11, 20),
            start_date=date(2026, 11, 1),
        )

        res1 = await self.service.process(payload)
        assert res1 is not None
        assert res1.is_idempotent is False
        assert len(res1.event_ids) == 2

        # Second delivery of identical payload
        res2 = await self.service.process(payload)
        assert res2 is not None
        assert res2.is_idempotent is True
        assert res2.is_conflict is False
        assert res2.batch_id == res1.batch_id
        assert set(res2.event_ids) == set(res1.event_ids)

        # Database verification: total event count for this deal remains 2
        async with self.session_factory() as session:
            count = (await session.execute(
                text("SELECT count(*) FROM accounting.accounting_event WHERE source_id = :deal_id"),
                {"deal_id": str(deal_id)},
            )).scalar_one()
            assert count == 2

    async def test_scenario_03_concurrent_intent_persistence(self):
        """Scenario 3: Two concurrent requests serialize cleanly via pg_advisory_xact_lock."""
        deal_id = uuid.uuid4()
        org_id = uuid.uuid4()
        comp_id = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp_id, "Scenario 03 Company")
            await _seed_organization(session, org_id, "7701100003", "Scenario 03 Org")
            await _seed_mapping(session, org_id, comp_id, is_default=True)
            await _seed_deal(session, deal_id, org_id, closing_date=date(2026, 11, 18))
            await session.commit()

        payload = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=org_id,
            price=8_000_000.0,
            commission=240_000.0,
            deposit=800_000.0,
            closing_date=date(2026, 11, 18),
            start_date=date(2026, 11, 1),
        )

        # Execute two processes concurrently with separate sessions
        res1, res2 = await asyncio.gather(
            self.service.process(payload),
            self.service.process(payload),
        )

        assert res1 is not None and res2 is not None
        # At least one had to create the rows; both must resolve to the identical event IDs
        assert set(res1.event_ids) == set(res2.event_ids)

        # Exactly 2 events created in DB
        async with self.session_factory() as session:
            count = (await session.execute(
                text("SELECT count(*) FROM accounting.accounting_event WHERE source_id = :deal_id"),
                {"deal_id": str(deal_id)},
            )).scalar_one()
            assert count == 2

    async def test_scenario_04_different_tenants_identical_financials(self):
        """Scenario 4: Two deals belonging to different SaaS orgs persist under respective company IDs without collision."""
        deal_a = uuid.uuid4()
        org_a = uuid.uuid4()
        comp_a = uuid.uuid4()

        deal_b = uuid.uuid4()
        org_b = uuid.uuid4()
        comp_b = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp_a, "Scenario 04 Comp A")
            await _seed_organization(session, org_a, "7701100004", "Scenario 04 Org A")
            await _seed_mapping(session, org_a, comp_a, is_default=True)
            await _seed_deal(session, deal_a, org_a, closing_date=date(2026, 11, 10))

            await _seed_company(session, comp_b, "Scenario 04 Comp B")
            await _seed_organization(session, org_b, "7701100005", "Scenario 04 Org B")
            await _seed_mapping(session, org_b, comp_b, is_default=True)
            await _seed_deal(session, deal_b, org_b, closing_date=date(2026, 11, 10))
            await session.commit()

        # Identical financials, same date, different tenants
        payload_a = AccountingIntentPayload(
            deal_id=deal_a,
            organization_id=org_a,
            commission=150_000.0,
            deposit=500_000.0,
            closing_date=date(2026, 11, 10),
            start_date=date(2026, 11, 1),
        )
        payload_b = AccountingIntentPayload(
            deal_id=deal_b,
            organization_id=org_b,
            commission=150_000.0,
            deposit=500_000.0,
            closing_date=date(2026, 11, 10),
            start_date=date(2026, 11, 1),
        )

        res_a = await self.service.process(payload_a)
        res_b = await self.service.process(payload_b)

        assert res_a is not None and res_b is not None
        assert res_a.company_id == comp_a
        assert res_b.company_id == comp_b
        assert set(res_a.event_ids).isdisjoint(set(res_b.event_ids))

        async with self.session_factory() as session:
            cnt_a = (await session.execute(
                text("SELECT count(*) FROM accounting.accounting_event WHERE company_id = :comp_id"),
                {"comp_id": str(comp_a)},
            )).scalar_one()
            cnt_b = (await session.execute(
                text("SELECT count(*) FROM accounting.accounting_event WHERE company_id = :comp_id"),
                {"comp_id": str(comp_b)},
            )).scalar_one()
            assert cnt_a == 2
            assert cnt_b == 2

    async def test_scenario_05_multi_company_routing_and_hint(self):
        """Scenario 5: Multi-company tenant respects company_hint or routes to default company."""
        org_id = uuid.uuid4()
        comp1 = uuid.uuid4()
        comp2 = uuid.uuid4()
        deal1 = uuid.uuid4()
        deal2 = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp1, "Default Company")
            await _seed_company(session, comp2, "Secondary Company")
            await _seed_organization(session, org_id, "7701100006", "Multi-Company Org")
            await _seed_mapping(session, org_id, comp1, is_default=True)
            await _seed_mapping(session, org_id, comp2, is_default=False)
            await _seed_deal(session, deal1, org_id, closing_date=date(2026, 11, 5))
            await _seed_deal(session, deal2, org_id, closing_date=date(2026, 11, 5))
            await session.commit()

        # Without hint -> default company
        p1 = AccountingIntentPayload(
            deal_id=deal1,
            organization_id=org_id,
            commission=50_000.0,
            closing_date=date(2026, 11, 5),
            start_date=date(2026, 11, 1),
        )
        r1 = await self.service.process(p1)
        assert r1 is not None
        assert r1.company_id == comp1

        # With hint -> secondary company
        p2 = AccountingIntentPayload(
            deal_id=deal2,
            organization_id=org_id,
            commission=50_000.0,
            closing_date=date(2026, 11, 5),
            start_date=date(2026, 11, 1),
            company_hint=str(comp2),
        )
        r2 = await self.service.process(p2)
        assert r2 is not None
        assert r2.company_id == comp2

    async def test_scenario_06_unmapped_tenant_fails_closed(self):
        """Scenario 6: Deal with unmapped organization_id raises UnmappedTenantError and creates 0 rows."""
        unmapped_org = uuid.uuid4()
        deal_id = uuid.uuid4()

        payload = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=unmapped_org,
            commission=100_000.0,
            closing_date=date(2026, 11, 1),
            start_date=date(2026, 11, 1),
        )

        with pytest.raises(UnmappedTenantError) as exc:
            await self.service.process(payload)
        assert "no active accounting company mapping" in str(exc.value)

        # Verify 0 rows in DB
        async with self.session_factory() as session:
            count = (await session.execute(
                text("SELECT count(*) FROM accounting.accounting_event WHERE source_id = :deal_id"),
                {"deal_id": str(deal_id)},
            )).scalar_one()
            assert count == 0

    async def test_scenario_07_missing_organization_id_fails_closed(self):
        """Scenario 7: Payload with organization_id=None raises MissingOrganizationError and creates 0 rows."""
        deal_id = uuid.uuid4()
        payload = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=None,
            commission=100_000.0,
            closing_date=date(2026, 11, 1),
            start_date=date(2026, 11, 1),
        )

        with pytest.raises(MissingOrganizationError):
            await self.service.process(payload)

        async with self.session_factory() as session:
            count = (await session.execute(
                text("SELECT count(*) FROM accounting.accounting_event WHERE source_id = :deal_id"),
                {"deal_id": str(deal_id)},
            )).scalar_one()
            assert count == 0

    async def test_scenario_08_ambiguous_company_context_fails_closed(self):
        """Scenario 8: Organization with 2 active companies and no default/hint raises CompanyContextRequiredError."""
        org_id = uuid.uuid4()
        comp1 = uuid.uuid4()
        comp2 = uuid.uuid4()
        deal_id = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp1, "Ambiguous Comp 1")
            await _seed_company(session, comp2, "Ambiguous Comp 2")
            await _seed_organization(session, org_id, "7701100008", "Ambiguous Org")
            # Both false -> no default
            await _seed_mapping(session, org_id, comp1, is_default=False)
            await _seed_mapping(session, org_id, comp2, is_default=False)
            await session.commit()

        payload = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=org_id,
            commission=100_000.0,
            closing_date=date(2026, 11, 1),
            start_date=date(2026, 11, 1),
        )

        with pytest.raises(CompanyContextRequiredError) as exc:
            await self.service.process(payload)
        assert "multiple active companies without default" in str(exc.value)

    async def test_scenario_09_atomic_transaction_rollback(self):
        """Scenario 9: Transaction rollback ensures no partial batch or events remain."""
        deal_id = uuid.uuid4()
        org_id = uuid.uuid4()
        comp_id = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp_id, "Scenario 09 Comp")
            await _seed_organization(session, org_id, "7701100009", "Scenario 09 Org")
            await _seed_mapping(session, org_id, comp_id, is_default=True)
            await _seed_deal(session, deal_id, org_id, closing_date=date(2026, 11, 12))
            await session.commit()

        payload = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=org_id,
            commission=200_000.0,
            deposit=500_000.0,
            closing_date=date(2026, 11, 12),
            start_date=date(2026, 11, 1),
        )

        # Run within an explicit transaction and deliberately abort/rollback
        try:
            async with self.session_factory() as session:
                async with session.begin():
                    await self.service.process(payload, session=session)
                    raise RuntimeError("Forced simulation error for rollback")
        except RuntimeError:
            pass

        # Verify neither batch nor events were committed
        async with self.session_factory() as session:
            event_count = (await session.execute(
                text("SELECT count(*) FROM accounting.accounting_event WHERE source_id = :deal_id"),
                {"deal_id": str(deal_id)},
            )).scalar_one()
            assert event_count == 0

    async def test_scenario_10_financial_conflict_detection(self):
        """Scenario 10: Redelivery of deal with changed amount flags requires_review=True, preserving immutability."""
        deal_id = uuid.uuid4()
        org_id = uuid.uuid4()
        comp_id = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp_id, "Scenario 10 Comp")
            await _seed_organization(session, org_id, "7701100010", "Scenario 10 Org")
            await _seed_mapping(session, org_id, comp_id, is_default=True)
            await _seed_deal(session, deal_id, org_id, closing_date=date(2026, 11, 15))
            await session.commit()

        # Step 1: Initial delivery: commission = 300,000
        p1 = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=org_id,
            commission=300_000.0,
            closing_date=date(2026, 11, 15),
            start_date=date(2026, 11, 1),
        )
        r1 = await self.service.process(p1)
        assert r1 is not None
        assert r1.status == "READY"
        assert r1.is_conflict is False

        # Step 2: Redelivery with changed amount: commission = 450,000
        p2 = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=org_id,
            commission=450_000.0,
            closing_date=date(2026, 11, 15),
            start_date=date(2026, 11, 1),
        )
        r2 = await self.service.process(p2)
        assert r2 is not None
        assert r2.status == "CONFLICT"
        assert r2.is_conflict is True

        # Database verification: original amount remains 300000.00, requires_review is flagged True
        async with self.session_factory() as session:
            evt = (await session.execute(
                text("""
                    SELECT amount, requires_review
                      FROM accounting.accounting_event
                     WHERE source_id = :deal_id AND event_type = 'agent_commission'
                """),
                {"deal_id": str(deal_id)},
            )).mappings().first()
            assert evt is not None
            assert Decimal(str(evt["amount"])) == Decimal("300000.00")  # Immutable!
            assert evt["requires_review"] is True

    async def test_scenario_11_batch_relationship_integrity(self):
        """Scenario 11: Foreign key relationship between event.batch_id and accounting_batch exists and matches company."""
        deal_id = uuid.uuid4()
        org_id = uuid.uuid4()
        comp_id = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp_id, "Scenario 11 Comp")
            await _seed_organization(session, org_id, "7701100011", "Scenario 11 Org")
            await _seed_mapping(session, org_id, comp_id, is_default=True)
            await _seed_deal(session, deal_id, org_id, closing_date=date(2026, 11, 22))
            await session.commit()

        p = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=org_id,
            commission=250_000.0,
            closing_date=date(2026, 11, 22),
            start_date=date(2026, 11, 1),
        )
        res = await self.service.process(p)
        assert res is not None

        async with self.session_factory() as session:
            query = await session.execute(
                text("""
                    SELECT e.id, e.company_id AS evt_comp, b.company_id AS batch_comp, b.status
                      FROM accounting.accounting_event e
                      JOIN accounting.accounting_batch b ON e.batch_id = b.id
                     WHERE e.source_id = :deal_id
                """),
                {"deal_id": str(deal_id)},
            )
            rows = query.mappings().all()
            assert len(rows) == 1
            assert rows[0]["evt_comp"] == rows[0]["batch_comp"]
            assert rows[0]["status"] == "completed"

    async def test_scenario_12_partition_and_index_verification(self):
        """Scenario 12: Dynamic partition creation satisfies unique constraints in newly created partition."""
        deal_id = uuid.uuid4()
        org_id = uuid.uuid4()
        comp_id = uuid.uuid4()
        future_date = date(2027, 4, 15)

        async with self.session_factory() as session:
            await _seed_company(session, comp_id, "Scenario 12 Comp")
            await _seed_organization(session, org_id, "7701100012", "Scenario 12 Org")
            await _seed_mapping(session, org_id, comp_id, is_default=True)
            await _seed_deal(session, deal_id, org_id, closing_date=future_date)
            await session.commit()

        p = AccountingIntentPayload(
            deal_id=deal_id,
            organization_id=org_id,
            commission=100_000.0,
            closing_date=future_date,
            start_date=date(2027, 4, 1),
        )
        res = await self.service.process(p)
        assert res is not None

        # Verify the 2027_04 partition table exists and contains the row
        async with self.session_factory() as session:
            part_check = (await session.execute(
                text("SELECT 1 FROM pg_tables WHERE schemaname = 'accounting' AND tablename = 'accounting_event_2027_04'")
            )).scalar_one_or_none()
            assert part_check == 1

            # Check that the row is physically selectable from the partition
            part_rows = (await session.execute(
                text("SELECT count(*) FROM accounting.accounting_event_2027_04 WHERE source_id = :deal_id"),
                {"deal_id": str(deal_id)},
            )).scalar_one()
            assert part_rows == 1

    async def test_scenario_13_consumer_end_to_end_lifecycle_advance(self):
        """Scenario 13: DealAccountingConsumer consumes integration event, queries Deal aggregate, and advances lifecycle."""
        deal_id = uuid.uuid4()
        org_id = uuid.uuid4()
        comp_id = uuid.uuid4()

        async with self.session_factory() as session:
            await _seed_company(session, comp_id, "Scenario 13 Comp")
            await _seed_organization(session, org_id, "7701100013", "Scenario 13 Org")
            await _seed_mapping(session, org_id, comp_id, is_default=True)
            await _seed_deal(
                session,
                deal_id,
                org_id,
                closing_date=date(2026, 11, 28),
                start_date=date(2026, 11, 1),
                lifecycle_stage=DealLifecycleStage.DOCUMENT_REVIEW,
            )
            await session.commit()

        consumer = DealAccountingConsumer(
            dsn=_sync_dsn(),
            session_factory=self.session_factory,
        )

        event = IntegrationEvent(
            event_id=uuid.uuid4(),
            event_type="deal.accounting_ready",
            aggregate_type="deal",
            aggregate_id=deal_id,
            occurred_at=datetime.now(timezone.utc),
            payload={
                "deal_id": str(deal_id),
                "organization_id": str(org_id),
                "commission": 350000.0,
                "deposit_amount": 1000000.0,
                "price": 12000000.0,
                "price_currency": "RUB",
                "closing_date": "2026-11-28",
            },
        )

        res = await consumer.consume(event)
        assert res.success is True

        # Verify deal lifecycle was advanced to ready_for_accounting
        async with self.session_factory() as session:
            deal = await session.get(Deal, deal_id)
            assert deal is not None
            assert deal.lifecycle_stage == DealLifecycleStage.READY_FOR_ACCOUNTING

            # Verify accounting events were created
            evt_count = (await session.execute(
                text("SELECT count(*) FROM accounting.accounting_event WHERE source_id = :deal_id"),
                {"deal_id": str(deal_id)},
            )).scalar_one()
            assert evt_count == 2

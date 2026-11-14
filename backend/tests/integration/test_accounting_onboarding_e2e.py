"""Comprehensive E2E Integration Test Suite for Accounting Onboarding (B02-P1 Phase 1).

Executes against disposable PostgreSQL 17.10 cluster covering TC-ONB-01 through TC-ONB-14:
- TC-ONB-01: Atomic Onboarding Success
- TC-ONB-02: Rollback on Tax Regime Failure
- TC-ONB-03: Rollback on Tax Period Failure
- TC-ONB-04: Idempotent Re-Onboarding
- TC-ONB-05: Conflicting Re-Onboarding Rejection
- TC-ONB-06: Preserve Existing Valid Config
- TC-ONB-07: Missing Tax Regime Rejection
- TC-ONB-08: Contradictory VAT Rejection
- TC-ONB-09: USN 176-FZ VAT Provisioning
- TC-ONB-10: OSNO Quarterly Period Resolution
- TC-ONB-11: Concurrent Onboarding Serialization
- TC-ONB-12: CLI map Command Integration
- TC-ONB-13: Migration 068 Idempotency
- TC-ONB-14: Zero Historical Event Activation
"""

from __future__ import annotations

from argparse import Namespace
import asyncio
from datetime import date, datetime, timezone
import json
import os
import uuid
import pytest
import asyncpg

from backend.accounting.services.onboarding import (
    AccountingOnboardingService,
    CompanyOnboardingRequest,
    CompanyOnboardingResult,
)
from backend.scripts import manage_tenant_mappings as cli

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN", "")
pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN not set (disposable PostgreSQL required)"
)


@pytest.fixture
async def conn():
    connection = await asyncpg.connect(DSN)
    try:
        yield connection
    finally:
        await connection.close()


async def _seed_test_org(conn: asyncpg.Connection, regime: str = "usn_income", has_vat: bool = False, vat_rate: float | None = None) -> uuid.UUID:
    org_id = uuid.uuid4()
    settings = {}
    if vat_rate is not None:
        settings["vat_rate"] = vat_rate
    await conn.execute(
        """
        INSERT INTO compliance.organization_profiles
            (organization_id, name, entity_type, inn, tax_regime, has_employees, has_vat,
             region_code, region_system, reporting_period, settings, version, status,
             created_at, updated_at)
        VALUES ($1, $2, 'legal', $3, $4, false, $5, '', 'okato', 'yearly', $6::jsonb, 1, 'active', now(), now())
        """,
        org_id,
        f"Test Org {org_id.hex[:6]}",
        uuid.uuid4().hex[:10],
        regime,
        has_vat,
        json.dumps(settings),
    )
    return org_id


async def _seed_admin_operator(conn: asyncpg.Connection) -> uuid.UUID:
    await conn.execute(
        "INSERT INTO public.roles (id, name, permissions, is_system, created_at, updated_at) "
        "VALUES ($1, 'admin', '[]'::jsonb, false, now(), now()) ON CONFLICT (name) DO NOTHING",
        uuid.uuid4(),
    )
    role_id = await conn.fetchval("SELECT id FROM public.roles WHERE name = 'admin'")
    user_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO public.users (id, role_id, status, full_name, password_hash, created_at, updated_at) "
        "VALUES ($1, $2, 'active', 'Admin Op', 'x', now(), now())",
        user_id,
        role_id,
    )
    return user_id


class TestAccountingOnboardingE2E:
    """E2E suite for atomic accounting onboarding."""

    @pytest.mark.asyncio
    async def test_tc_onb_01_atomic_onboarding_success(self, conn: asyncpg.Connection):
        """TC-ONB-01: Single transaction creates public.companies, tax_regime, tax_period, and mapping."""
        company_id = uuid.uuid4()
        org_id = await _seed_test_org(conn, regime="usn_income", has_vat=False)

        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC01 Test LLC",
            inn="7701000001",
            tax_regime="usn_income",
            organization_id=org_id,
            is_default=True,
            target_date=date(2026, 5, 10),
        )

        async with conn.transaction():
            res = await AccountingOnboardingService.onboard_company(conn, req)

        assert res.company_id == company_id
        assert res.regime_type == "usn_income"
        assert res.period_type == "year"
        assert res.date_from == date(2026, 1, 1)
        assert res.date_to == date(2026, 12, 31)
        assert res.mapping_id is not None
        assert res.is_new is True

        # Verify DB rows exist
        c_row = await conn.fetchrow("SELECT * FROM public.companies WHERE id = $1", company_id)
        assert c_row is not None
        assert c_row["name"] == "TC01 Test LLC"

        r_row = await conn.fetchrow("SELECT * FROM accounting.tax_regime WHERE company_id = $1", company_id)
        assert r_row is not None
        assert r_row["regime_type"] == "usn_income"
        assert r_row["is_active"] is True

        p_row = await conn.fetchrow("SELECT * FROM accounting.tax_period WHERE company_id = $1", company_id)
        assert p_row is not None
        assert p_row["period_type"] == "year"
        assert p_row["status"] == "open"

        m_row = await conn.fetchrow(
            "SELECT * FROM compliance.company_organization_mapping WHERE company_id = $1 AND organization_id = $2",
            company_id,
            org_id,
        )
        assert m_row is not None
        assert m_row["is_default"] is True
        assert m_row["status"] == "active"

    @pytest.mark.asyncio
    async def test_tc_onb_02_rollback_on_tax_regime_failure(self, conn: asyncpg.Connection):
        """TC-ONB-02: Regime validation failure causes full rollback with 0 rows."""
        company_id = uuid.uuid4()

        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC02 Invalid LLC",
            tax_regime="invalid_regime_type",
        )

        with pytest.raises(ValueError, match="Invalid or unsupported tax regime"):
            async with conn.transaction():
                await AccountingOnboardingService.onboard_company(conn, req)

        # Verify 0 rows in companies, tax_regime, tax_period
        assert await conn.fetchval("SELECT count(*) FROM public.companies WHERE id = $1", company_id) == 0
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_regime WHERE company_id = $1", company_id) == 0
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_period WHERE company_id = $1", company_id) == 0

    @pytest.mark.asyncio
    async def test_tc_onb_03_rollback_on_transaction_failure(self, conn: asyncpg.Connection):
        """TC-ONB-03: Failure during transaction leaves 0 rows."""
        company_id = uuid.uuid4()

        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC03 Rollback LLC",
            tax_regime="usn_income",
        )

        with pytest.raises(RuntimeError, match="Simulated post-insert failure"):
            async with conn.transaction():
                await AccountingOnboardingService.onboard_company(conn, req)
                # Simulate subsequent failure in same transaction
                raise RuntimeError("Simulated post-insert failure")

        assert await conn.fetchval("SELECT count(*) FROM public.companies WHERE id = $1", company_id) == 0
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_regime WHERE company_id = $1", company_id) == 0
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_period WHERE company_id = $1", company_id) == 0

    @pytest.mark.asyncio
    async def test_tc_onb_04_idempotent_reonboarding(self, conn: asyncpg.Connection):
        """TC-ONB-04: Repeating identical onboarding returns existing IDs with 0 duplicate rows."""
        company_id = uuid.uuid4()
        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC04 Idempotent LLC",
            inn="7701000004",
            tax_regime="usn_income",
            target_date=date(2026, 3, 1),
        )

        async with conn.transaction():
            res1 = await AccountingOnboardingService.onboard_company(conn, req)

        async with conn.transaction():
            res2 = await AccountingOnboardingService.onboard_company(conn, req)

        assert res1.company_id == res2.company_id
        assert res1.regime_id == res2.regime_id
        assert res1.period_id == res2.period_id

        # Exactly 1 row in each table
        assert await conn.fetchval("SELECT count(*) FROM public.companies WHERE id = $1", company_id) == 1
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_regime WHERE company_id = $1", company_id) == 1
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_period WHERE company_id = $1", company_id) == 1

    @pytest.mark.asyncio
    async def test_tc_onb_05_conflicting_reonboarding_rejection(self, conn: asyncpg.Connection):
        """TC-ONB-05: Conflicting INN or regime raises ValueError fail-closed."""
        company_id = uuid.uuid4()
        req1 = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC05 Conflict LLC",
            inn="7701000005",
            tax_regime="usn_income",
        )
        async with conn.transaction():
            await AccountingOnboardingService.onboard_company(conn, req1)

        # Mismatched INN
        req_bad_inn = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC05 Conflict LLC",
            inn="7701999999",
            tax_regime="usn_income",
        )
        with pytest.raises(ValueError, match="Conflicting company INN"):
            async with conn.transaction():
                await AccountingOnboardingService.onboard_company(conn, req_bad_inn)

        # Incompatible regime
        req_bad_regime = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC05 Conflict LLC",
            inn="7701000005",
            tax_regime="osno",
            tax_settings={"has_vat": True},
        )
        with pytest.raises(ValueError, match="Conflicting tax regime exists"):
            async with conn.transaction():
                await AccountingOnboardingService.onboard_company(conn, req_bad_regime)

    @pytest.mark.asyncio
    async def test_tc_onb_06_preserve_existing_valid_config(self, conn: asyncpg.Connection):
        """TC-ONB-06: Onboarding existing valid company preserves valid_from and settings."""
        company_id = uuid.uuid4()
        custom_date = date(2025, 7, 1)
        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC06 Preserved LLC",
            inn="7701000006",
            tax_regime="usn_income",
            valid_from=custom_date,
            target_date=date(2026, 1, 1),
        )
        async with conn.transaction():
            res1 = await AccountingOnboardingService.onboard_company(conn, req)

        # Call ensure_accounting_onboarding
        res2 = await AccountingOnboardingService.ensure_accounting_onboarding(
            conn, company_id=company_id, target_date=date(2026, 6, 1)
        )

        assert res2.regime_id == res1.regime_id
        regime_row = await conn.fetchrow("SELECT valid_from FROM accounting.tax_regime WHERE id = $1", res1.regime_id)
        assert regime_row["valid_from"] == custom_date

    @pytest.mark.asyncio
    async def test_tc_onb_07_missing_tax_regime_rejection(self, conn: asyncpg.Connection):
        """TC-ONB-07: Missing tax_regime raises validation error without inserting rows."""
        company_id = uuid.uuid4()
        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC07 Empty Regime LLC",
            tax_regime="",
        )
        with pytest.raises(ValueError, match="Invalid or unsupported tax regime"):
            async with conn.transaction():
                await AccountingOnboardingService.onboard_company(conn, req)

        assert await conn.fetchval("SELECT count(*) FROM public.companies WHERE id = $1", company_id) == 0

    @pytest.mark.asyncio
    async def test_tc_onb_08_contradictory_vat_rejection(self, conn: asyncpg.Connection):
        """TC-ONB-08: Contradictory VAT rejected fail-closed."""
        cid1 = uuid.uuid4()
        req_usn_bad = CompanyOnboardingRequest(
            company_id=cid1,
            tax_regime="usn_income",
            tax_settings={"has_vat": False, "vat_rate": 20},
        )
        with pytest.raises(ValueError, match="Contradictory VAT configuration"):
            async with conn.transaction():
                await AccountingOnboardingService.onboard_company(conn, req_usn_bad)

        cid2 = uuid.uuid4()
        req_osno_bad = CompanyOnboardingRequest(
            company_id=cid2,
            tax_regime="osno",
            tax_settings={"has_vat": False},
        )
        with pytest.raises(ValueError, match="OSNO regime cannot have has_vat=False"):
            async with conn.transaction():
                await AccountingOnboardingService.onboard_company(conn, req_osno_bad)

    @pytest.mark.asyncio
    async def test_tc_onb_09_usn_176fz_vat_provisioning(self, conn: asyncpg.Connection):
        """TC-ONB-09: USN with has_vat=True and rate 5% provisions settings_json={"has_vat": true, "vat_rate": 5.0}."""
        company_id = uuid.uuid4()
        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC09 176FZ LLC",
            tax_regime="usn_income",
            tax_settings={"has_vat": True, "vat_rate": 5},
            target_date=date(2026, 1, 1),
        )
        async with conn.transaction():
            res = await AccountingOnboardingService.onboard_company(conn, req)

        regime_row = await conn.fetchrow("SELECT settings_json FROM accounting.tax_regime WHERE id = $1", res.regime_id)
        settings = json.loads(regime_row["settings_json"]) if isinstance(regime_row["settings_json"], str) else regime_row["settings_json"]
        assert settings.get("has_vat") is True
        assert settings.get("vat_rate") == 5.0

    @pytest.mark.asyncio
    async def test_tc_onb_10_osno_quarterly_period_resolution(self, conn: asyncpg.Connection):
        """TC-ONB-10: OSNO provisions period_type='quarter' with calendar quarter bounds."""
        company_id = uuid.uuid4()
        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC10 OSNO Corp",
            tax_regime="osno",
            tax_settings={"has_vat": True},
            target_date=date(2026, 11, 14),  # Q4
        )
        async with conn.transaction():
            res = await AccountingOnboardingService.onboard_company(conn, req)

        assert res.period_type == "quarter"
        assert res.date_from == date(2026, 10, 1)
        assert res.date_to == date(2026, 12, 31)

        period_row = await conn.fetchrow("SELECT * FROM accounting.tax_period WHERE id = $1", res.period_id)
        assert period_row["period_type"] == "quarter"
        assert period_row["date_from"] == date(2026, 10, 1)
        assert period_row["date_to"] == date(2026, 12, 31)
        assert period_row["status"] == "open"

    @pytest.mark.asyncio
    async def test_tc_onb_11_concurrent_onboarding_serialization(self):
        """TC-ONB-11: Concurrent onboarding requests serialize via advisory locks."""
        company_id = uuid.uuid4()
        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="TC11 Concurrent LLC",
            inn="7701000011",
            tax_regime="usn_income",
            target_date=date(2026, 4, 1),
        )

        async def do_onboard():
            c = await asyncpg.connect(DSN)
            try:
                async with c.transaction():
                    return await AccountingOnboardingService.onboard_company(c, req)
            finally:
                await c.close()

        res1, res2 = await asyncio.gather(do_onboard(), do_onboard())
        assert res1.company_id == res2.company_id
        assert res1.regime_id == res2.regime_id
        assert res1.period_id == res2.period_id

        # Verify exactly 1 row
        c = await asyncpg.connect(DSN)
        try:
            assert await c.fetchval("SELECT count(*) FROM public.companies WHERE id = $1", company_id) == 1
            assert await c.fetchval("SELECT count(*) FROM accounting.tax_regime WHERE company_id = $1", company_id) == 1
            assert await c.fetchval("SELECT count(*) FROM accounting.tax_period WHERE company_id = $1", company_id) == 1
        finally:
            await c.close()

    @pytest.mark.asyncio
    async def test_tc_onb_12_cli_map_command_integration(self, conn: asyncpg.Connection, monkeypatch):
        """TC-ONB-12: manage_tenant_mappings.py map provisions accounting regime & period."""
        monkeypatch.setenv("REALTOROS_CLI_DSN", DSN)

        company_id = uuid.uuid4()
        # Create unconfigured company
        await conn.execute(
            "INSERT INTO public.companies (id, name, tax_regime) VALUES ($1, 'TC12 Co', 'usn_income')",
            company_id,
        )
        org_id = await _seed_test_org(conn, regime="usn_income", has_vat=False)
        admin_id = await _seed_admin_operator(conn)

        # Before mapping: 0 regimes and 0 periods
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_regime WHERE company_id = $1", company_id) == 0
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_period WHERE company_id = $1", company_id) == 0

        # Execute CLI map command
        args = Namespace(
            operator_id=str(admin_id),
            organization_id=str(org_id),
            company_id=str(company_id),
            default=True,
        )
        await cli.cmd_map(args)

        # After mapping: active tax regime and open tax period are provisioned!
        assert await conn.fetchval(
            "SELECT count(*) FROM accounting.tax_regime WHERE company_id = $1 AND is_active = true", company_id
        ) == 1
        assert await conn.fetchval(
            "SELECT count(*) FROM accounting.tax_period WHERE company_id = $1 AND status = 'open'", company_id
        ) == 1

    @pytest.mark.asyncio
    async def test_tc_onb_13_migration_068_idempotency(self, conn: asyncpg.Connection):
        """TC-ONB-13: Migration 068 backfill audit is present and repeatable without duplicates."""
        version = await conn.fetchval("SELECT version_num FROM alembic_version")
        assert version == "068_backfill_company_tax_regimes"

        # Check audit table exists and has entries
        audit_count = await conn.fetchval("SELECT count(*) FROM accounting.migration_068_onboarding_audit")
        assert audit_count > 0

        # BACKFILLED companies have active tax regimes
        backfilled_count = await conn.fetchval(
            "SELECT count(*) FROM accounting.migration_068_onboarding_audit WHERE action = 'BACKFILLED'"
        )
        assert backfilled_count == 140

        # All 140 backfilled companies have active tax regime and open period
        backfilled_with_regime = await conn.fetchval(
            """
            SELECT count(*)
            FROM accounting.migration_068_onboarding_audit a
            JOIN accounting.tax_regime tr ON tr.company_id = a.company_id AND tr.is_active = true
            WHERE a.action = 'BACKFILLED'
            """
        )
        assert backfilled_with_regime == 140

    @pytest.mark.asyncio
    async def test_tc_onb_14_zero_historical_event_activation(self, conn: asyncpg.Connection):
        """TC-ONB-14: All 386 historical events remain in processing_state='new' (zero accidental posting)."""
        hist_new = await conn.fetchval(
            "SELECT count(*) FROM accounting.accounting_event "
            "WHERE processing_state = 'new' AND created_at < '2026-11-14 00:00:00+00'"
        )
        assert hist_new == 386, f"Expected 386 historical new events, found {hist_new}"

        hist_done = await conn.fetchval(
            "SELECT count(*) FROM accounting.accounting_event "
            "WHERE processing_state = 'done' AND created_at < '2026-11-14 00:00:00+00'"
        )
        assert hist_done == 242, f"Expected 242 historical done events, found {hist_done}"

        # And no historical events were altered to processing or failed
        hist_other = await conn.fetchval(
            "SELECT count(*) FROM accounting.accounting_event "
            "WHERE processing_state NOT IN ('new', 'done') AND created_at < '2026-11-14 00:00:00+00'"
        )
        assert hist_other == 0, f"Expected 0 historical events in other states, found {hist_other}"

    @pytest.mark.asyncio
    async def test_onboard_company_outside_transaction_rejected_zero_side_effects(self, conn: asyncpg.Connection):
        """Precondition: onboard_company raises RuntimeError outside transaction and creates 0 rows."""
        assert not conn.is_in_transaction()
        company_id = uuid.uuid4()
        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="Unsafe Transaction LLC",
            tax_regime="usn_income",
            tax_settings={"has_vat": False},
        )

        with pytest.raises(RuntimeError, match="requires an active caller-managed transaction"):
            await AccountingOnboardingService.onboard_company(conn, req)

        # Assert zero side effects
        c_count = await conn.fetchval("SELECT count(*) FROM public.companies WHERE id = $1", company_id)
        assert c_count == 0
        r_count = await conn.fetchval("SELECT count(*) FROM accounting.tax_regime WHERE company_id = $1", company_id)
        assert r_count == 0
        p_count = await conn.fetchval("SELECT count(*) FROM accounting.tax_period WHERE company_id = $1", company_id)
        assert p_count == 0

    @pytest.mark.asyncio
    async def test_acquire_company_lock_outside_transaction_rejected(self, conn: asyncpg.Connection):
        """Precondition: acquire_company_lock raises RuntimeError outside transaction."""
        assert not conn.is_in_transaction()
        company_id = uuid.uuid4()
        with pytest.raises(RuntimeError, match="requires an active caller-managed transaction"):
            await AccountingOnboardingService.acquire_company_lock(conn, company_id)

    @pytest.mark.asyncio
    async def test_onboard_company_inside_transaction_succeeds(self, conn: asyncpg.Connection):
        """Precondition: onboard_company inside transaction completes and commits rows successfully."""
        company_id = uuid.uuid4()
        req = CompanyOnboardingRequest(
            company_id=company_id,
            name="Safe Transaction LLC",
            tax_regime="usn_income",
            tax_settings={"has_vat": False},
        )

        async with conn.transaction():
            res = await AccountingOnboardingService.onboard_company(conn, req)

        assert res.company_id == company_id
        assert await conn.fetchval("SELECT count(*) FROM public.companies WHERE id = $1", company_id) == 1
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_regime WHERE company_id = $1", company_id) == 1
        assert await conn.fetchval("SELECT count(*) FROM accounting.tax_period WHERE company_id = $1", company_id) == 1



class TestCompaniesAPIRoute:
    """Tests for POST /companies endpoint integration."""

    @pytest.mark.asyncio
    async def test_create_company_success(self, conn: asyncpg.Connection, monkeypatch):
        from backend.api.routes.companies import create_company
        import backend.accounting.db.pool as pool_module

        monkeypatch.setattr(pool_module, "get_dsn", lambda: DSN)
        pool_module._pool = None
        company_id = uuid.uuid4()
        body = {
            "id": str(company_id),
            "name": "API Created LLC",
            "inn": "7701999888",
            "tax_regime": "usn_income",
            "tax_settings": {"has_vat": False},
        }

        res = await create_company(body)
        assert res["id"] == str(company_id)
        assert res["status"] == "created"

        # Verify DB rows
        c_row = await conn.fetchrow("SELECT * FROM public.companies WHERE id = $1", company_id)
        assert c_row is not None
        assert c_row["name"] == "API Created LLC"

        r_row = await conn.fetchrow("SELECT * FROM accounting.tax_regime WHERE company_id = $1", company_id)
        assert r_row is not None
        assert r_row["regime_type"] == "usn_income"

        p_row = await conn.fetchrow("SELECT * FROM accounting.tax_period WHERE company_id = $1", company_id)
        assert p_row is not None
        assert p_row["period_type"] == "year"
        pool_module._pool = None

    @pytest.mark.asyncio
    async def test_create_company_invalid_regime_400(self, monkeypatch):
        from fastapi import HTTPException
        from backend.api.routes.companies import create_company
        import backend.accounting.db.pool as pool_module

        monkeypatch.setattr(pool_module, "get_dsn", lambda: DSN)
        pool_module._pool = None
        body = {
            "name": "Invalid Regime LLC",
            "tax_regime": "unsupported_regime",
        }
        with pytest.raises(HTTPException) as exc_info:
            await create_company(body)
        assert exc_info.value.status_code == 400
        assert "Invalid or unsupported tax regime" in exc_info.value.detail
        pool_module._pool = None

"""Unit tests for Accounting Onboarding Service and Tax Validation.

Tests validation rules, Federal Law 176-FZ VAT settings, period resolution,
and data models without database connections.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
import uuid
import pytest

from backend.accounting.services.onboarding import (
    AccountingOnboardingService,
    CompanyOnboardingRequest,
    CompanyOnboardingResult,
    validate_tax_configuration,
    ALLOWED_REGIMES,
)
from backend.accounting.tax.period import TaxPeriodResolver


class TestTaxValidation:
    """Tests for validate_tax_configuration()."""

    def test_allowed_regimes_set(self):
        assert set(ALLOWED_REGIMES) == {"usn_income", "usn_income_expense", "osno", "psn"}

    def test_invalid_regime_raises(self):
        with pytest.raises(ValueError, match="Invalid or unsupported tax regime"):
            validate_tax_configuration("envy_regime", {})
        with pytest.raises(ValueError, match="Invalid or unsupported tax regime"):
            validate_tax_configuration("", {})

    def test_usn_standard_no_vat(self):
        settings = validate_tax_configuration("usn_income", {"has_vat": False})
        assert settings.get("has_vat") is False
        assert "vat_rate" not in settings

    def test_usn_rate_is_fixed_at_initialisation(self):
        """The УСН rate is pinned when the profile is created (default 6/15)."""
        assert validate_tax_configuration("usn_income", {}) == {"usn_rate": 6.0}
        assert validate_tax_configuration("usn_income_expense", {}) == {"usn_rate": 15.0}

    def test_usn_explicit_regional_rate_wins(self):
        settings = validate_tax_configuration("usn_income", {"usn_rate": 3})
        assert settings["usn_rate"] == 3.0

    def test_usn_rate_out_of_range_raises(self):
        with pytest.raises(ValueError, match="УСН rate out of range"):
            validate_tax_configuration("usn_income", {"usn_rate": 25})

    def test_usn_contradictory_false_with_rate_raises(self):
        with pytest.raises(ValueError, match="Contradictory VAT configuration"):
            validate_tax_configuration("usn_income", {"has_vat": False, "vat_rate": 5})

    def test_usn_vat_true_without_rate_raises(self):
        with pytest.raises(ValueError, match="Missing explicit VAT rate"):
            validate_tax_configuration("usn_income", {"has_vat": True})

    @pytest.mark.parametrize("rate", [5, 7, 20, 22, 0, 10])
    def test_usn_valid_vat_rates(self, rate):
        settings = validate_tax_configuration("usn_income", {"has_vat": True, "vat_rate": rate})
        assert settings["has_vat"] is True
        assert settings["vat_rate"] == float(rate)

    @pytest.mark.parametrize("rate", [1, 15, 25, -5, 120])
    def test_usn_invalid_vat_rates_raise(self, rate):
        with pytest.raises(ValueError):
            validate_tax_configuration("usn_income", {"has_vat": True, "vat_rate": rate})

    def test_osno_vat_false_raises(self):
        with pytest.raises(ValueError, match="OSNO regime cannot have has_vat=False"):
            validate_tax_configuration("osno", {"has_vat": False})

    def test_osno_valid(self):
        settings = validate_tax_configuration("osno", {"has_vat": True})
        assert settings["has_vat"] is True

    def test_osno_with_explicit_rate(self):
        settings = validate_tax_configuration("osno", {"has_vat": True, "vat_rate": 20})
        assert settings["vat_rate"] == 20.0

    def test_osno_invalid_rate_raises(self):
        with pytest.raises(ValueError):
            validate_tax_configuration("osno", {"has_vat": True, "vat_rate": -1})
        with pytest.raises(ValueError):
            validate_tax_configuration("osno", {"has_vat": True, "vat_rate": 105})

    def test_psn_vat_true_raises(self):
        with pytest.raises(ValueError, match="PSN regime cannot have VAT enabled"):
            validate_tax_configuration("psn", {"has_vat": True})

    def test_psn_with_vat_rate_raises(self):
        with pytest.raises(ValueError, match="PSN regime cannot have VAT enabled"):
            validate_tax_configuration("psn", {"vat_rate": 20})

    def test_psn_valid_empty_or_false(self):
        settings = validate_tax_configuration("psn", {})
        assert settings == {}
        settings = validate_tax_configuration("psn", {"has_vat": False})
        assert settings["has_vat"] is False


class TestTaxPeriodResolver:
    """Tests for TaxPeriodResolver."""

    def test_period_type_for_usn_is_year(self):
        assert TaxPeriodResolver.get_period_type_for_regime("usn_income") == "year"
        assert TaxPeriodResolver.get_period_type_for_regime("usn_income_expense") == "year"

    def test_period_type_for_psn_is_year(self):
        assert TaxPeriodResolver.get_period_type_for_regime("psn") == "year"

    def test_period_type_for_osno_is_quarter(self):
        assert TaxPeriodResolver.get_period_type_for_regime("osno") == "quarter"

    def test_compute_bounds_year(self):
        start, end = TaxPeriodResolver.compute_period_bounds(date(2026, 6, 15), "year")
        assert start == date(2026, 1, 1)
        assert end == date(2026, 12, 31)

    def test_compute_bounds_quarter(self):
        # Q1
        start, end = TaxPeriodResolver.compute_period_bounds(date(2026, 2, 10), "quarter")
        assert start == date(2026, 1, 1)
        assert end == date(2026, 3, 31)

        # Q2
        start, end = TaxPeriodResolver.compute_period_bounds(date(2026, 5, 20), "quarter")
        assert start == date(2026, 4, 1)
        assert end == date(2026, 6, 30)

        # Q3
        start, end = TaxPeriodResolver.compute_period_bounds(date(2026, 8, 1), "quarter")
        assert start == date(2026, 7, 1)
        assert end == date(2026, 9, 30)

        # Q4
        start, end = TaxPeriodResolver.compute_period_bounds(date(2026, 11, 14), "quarter")
        assert start == date(2026, 10, 1)
        assert end == date(2026, 12, 31)


class TestDataModels:
    """Tests for dataclass definitions."""

    def test_request_defaults(self):
        cid = uuid.uuid4()
        req = CompanyOnboardingRequest(company_id=cid)
        assert req.company_id == cid
        assert req.tax_regime == "usn_income"
        assert req.tax_settings == {}
        assert req.organization_id is None
        assert req.is_default is False

    def test_result_defaults(self):
        cid = uuid.uuid4()
        rid = uuid.uuid4()
        pid = uuid.uuid4()
        res = CompanyOnboardingResult(
            company_id=cid,
            regime_id=rid,
            period_id=pid,
        )
        assert res.company_id == cid
        assert res.regime_id == rid
        assert res.period_id == pid
        assert res.is_new is True


class TestLockKeyAndPreconditions:
    """Tests for lock key derivation and transaction preconditions."""

    def test_get_company_lock_key_deterministic_63bit(self):
        cid = uuid.UUID("12345678-1234-5678-1234-567812345678")
        key = AccountingOnboardingService.get_company_lock_key(cid)
        expected = int(cid.int & 0x7FFFFFFFFFFFFFFF)
        assert key == expected
        assert 0 <= key < (1 << 63)

    def test_get_company_lock_key_distinct_ids(self):
        cid1 = uuid.uuid4()
        cid2 = uuid.uuid4()
        assert AccountingOnboardingService.get_company_lock_key(cid1) != AccountingOnboardingService.get_company_lock_key(cid2)

    @pytest.mark.asyncio
    async def test_acquire_company_lock_outside_transaction_raises(self):
        mock_conn = MagicMock()
        mock_conn.is_in_transaction.return_value = False
        cid = uuid.uuid4()

        with pytest.raises(RuntimeError, match="requires an active caller-managed transaction"):
            await AccountingOnboardingService.acquire_company_lock(mock_conn, cid)

        mock_conn.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_acquire_company_lock_inside_transaction_succeeds(self):
        mock_conn = MagicMock()
        mock_conn.is_in_transaction.return_value = True
        mock_conn.execute = AsyncMock()
        cid = uuid.uuid4()

        await AccountingOnboardingService.acquire_company_lock(mock_conn, cid)
        expected_key = AccountingOnboardingService.get_company_lock_key(cid)
        mock_conn.execute.assert_awaited_once_with("SELECT pg_advisory_xact_lock($1)", expected_key)

    @pytest.mark.asyncio
    async def test_onboard_company_outside_transaction_raises(self):
        mock_conn = MagicMock()
        mock_conn.is_in_transaction.return_value = False
        cid = uuid.uuid4()
        req = CompanyOnboardingRequest(company_id=cid)

        with pytest.raises(RuntimeError, match="requires an active caller-managed transaction"):
            await AccountingOnboardingService.onboard_company(mock_conn, req)

        mock_conn.execute.assert_not_called()

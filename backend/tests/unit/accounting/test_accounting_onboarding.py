"""Unit tests for Accounting Onboarding Service and Tax Validation.

Tests validation rules, Federal Law 176-FZ VAT settings, period resolution,
and data models without database connections.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import uuid
import pytest

from backend.accounting.services.onboarding import (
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

    def test_usn_empty_settings_allowed(self):
        settings = validate_tax_configuration("usn_income", {})
        assert settings == {}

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

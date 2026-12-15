"""Taxes of a deal: УСН rate from the profile, НДС by instalments, dates."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from backend.application.deal_tax_obligations import (
    TaxProfile,
    compute_tax_charges,
    _state_seller,
    usn_due_date,
    vat_due_dates,
)


def _profile(**overrides) -> TaxProfile:
    data = {
        "company_id": "00000000-0000-0000-0000-000000000001",
        "regime_type": "usn_income",
        "usn_rate": Decimal("6"),
        "has_vat": False,
        "vat_rate": None,
    }
    data.update(overrides)
    return TaxProfile(**data)


class TestDueDates:
    def test_vat_instalments_follow_the_quarter(self):
        assert vat_due_dates(date(2026, 5, 26)) == [
            date(2026, 7, 28),
            date(2026, 8, 28),
            date(2026, 9, 28),
        ]

    def test_vat_instalments_cross_the_year(self):
        assert vat_due_dates(date(2026, 11, 20)) == [
            date(2027, 1, 28),
            date(2027, 2, 28),
            date(2027, 3, 28),
        ]

    @pytest.mark.parametrize(
        ("event", "due"),
        [
            (date(2026, 2, 1), date(2026, 4, 28)),
            (date(2026, 5, 1), date(2026, 7, 28)),
            (date(2026, 8, 1), date(2026, 10, 28)),
            (date(2026, 11, 1), date(2027, 4, 28)),
        ],
    )
    def test_usn_deadline_by_quarter(self, event, due):
        assert usn_due_date(event) == due


class TestComputeCharges:
    def test_sale_income_usn_uses_profile_rate(self):
        charges = compute_tax_charges(
            _profile(usn_rate=Decimal("5")),
            price=Decimal("1000000"),
            side="SELLER",
            event_date=date(2026, 5, 20),
        )
        assert len(charges) == 1
        charge = charges[0]
        assert charge.obligation_type == "tax_usn"
        assert charge.amount == Decimal("50000.00")
        assert charge.due_date == date(2026, 7, 28)
        assert charge.debit_account == "99"

    def test_sale_income_expense_uses_expenses_and_minimum(self):
        charges = compute_tax_charges(
            _profile(regime_type="usn_income_expense", usn_rate=Decimal("15")),
            price=Decimal("1000000"),
            side="SELLER",
            event_date=date(2026, 5, 20),
            expenses=Decimal("900000"),
        )
        assert charges[0].amount == Decimal("15000.00")

    def test_sale_income_expense_never_below_one_percent(self):
        charges = compute_tax_charges(
            _profile(regime_type="usn_income_expense", usn_rate=Decimal("15")),
            price=Decimal("1000000"),
            side="SELLER",
            event_date=date(2026, 5, 20),
            expenses=Decimal("1000000"),
        )
        assert charges[0].amount == Decimal("10000.00")

    def test_sale_with_vat_splits_vat_in_three_payments(self):
        charges = compute_tax_charges(
            _profile(has_vat=True, vat_rate=Decimal("20")),
            price=Decimal("1200000"),
            side="SELLER",
            event_date=date(2026, 5, 20),
        )
        vat = [c for c in charges if c.obligation_type == "vat_payable"]
        assert len(vat) == 3
        assert sum(c.amount for c in vat) == Decimal("200000.00")
        assert vat[0].amount == vat[1].amount
        assert vat[2].amount == Decimal("200000.00") - vat[0].amount * 2
        assert [c.due_date for c in vat] == [
            date(2026, 7, 28),
            date(2026, 8, 28),
            date(2026, 9, 28),
        ]
        assert vat[0].debit_account == "90.03"

    def test_purchase_creates_no_tax(self):
        charges = compute_tax_charges(
            _profile(has_vat=True, vat_rate=Decimal("20")),
            price=Decimal("13082200"),
            side="BUYER",
            event_date=date(2026, 5, 20),
        )
        assert charges == []

    def test_purchase_from_state_body_uses_document_vat(self):
        charges = compute_tax_charges(
            _profile(),
            price=Decimal("18178000"),
            side="BUYER",
            event_date=date(2026, 5, 20),
            state_seller=True,
            document_vat=Decimal("3278000"),
        )
        assert len(charges) == 3
        assert all(c.kind == "vat_agent" for c in charges)
        assert sum(c.amount for c in charges) == Decimal("3278000.00")
        assert charges[0].debit_account == "76"

    def test_purchase_from_state_body_without_document_vat_uses_rate(self):
        charges = compute_tax_charges(
            _profile(has_vat=True, vat_rate=Decimal("20")),
            price=Decimal("1000000"),
            side="BUYER",
            event_date=date(2026, 5, 20),
            state_seller=True,
        )
        assert len(charges) == 3
        assert sum(c.amount for c in charges) == Decimal("166666.67")

    def test_zero_price_or_unknown_side_creates_nothing(self):
        assert (
            compute_tax_charges(
                _profile(), price=Decimal("0"), side="SELLER", event_date=date(2026, 5, 1)
            )
            == []
        )
        assert (
            compute_tax_charges(
                _profile(), price=Decimal("100"), side="", event_date=date(2026, 5, 1)
            )
            == []
        )

    def test_osno_sale_has_no_usn(self):
        charges = compute_tax_charges(
            _profile(regime_type="osno"),
            price=Decimal("1000000"),
            side="SELLER",
            event_date=date(2026, 5, 20),
        )
        assert charges == []

    def test_tax_note_marks_the_buyer_as_vat_agent(self):
        charges = compute_tax_charges(
            _profile(),
            price=Decimal("18178000"),
            side="BUYER",
            event_date=date(2026, 5, 20),
            state_seller=_state_seller(
                {"tax_notes": [{"kind": "vat_agent", "payer": "buyer"}]}, None
            ),
            document_vat=Decimal("3278000"),
        )
        assert len(charges) == 3
        assert all(c.kind == "vat_agent" for c in charges)


def test_usn_buyer_from_state_body_still_owes_agent_vat():
    # УСН не освобождает от агентского НДС (п. 3 ст. 161 НК): без суммы
    # в документе считаем 20/120 от цены.
    charges = compute_tax_charges(
        _profile(),
        price=Decimal("1000000"),
        side="BUYER",
        event_date=date(2026, 5, 20),
        state_seller=True,
    )
    assert len(charges) == 3
    assert sum(c.amount for c in charges) == Decimal("166666.67")
    assert all(c.kind == "vat_agent" for c in charges)

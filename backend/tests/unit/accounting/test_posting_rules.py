"""Unit test suite for Accounting Core v5 Posting Rules Alignment.

Covers:
- Rule routing (Scenarios 1-9)
- Dynamic company VAT policy for agency commission (Scenarios 10-16)
  - 2025 vs 2026 date boundary (20% vs 22%)
  - USN with 5%, 7%, and standard rates
  - USN VAT exemption & fail-closed validations
- Safe deposit classification (Finding 5)
  - Trusted source types (deal.deposit, deal_deposit)
  - Cyrillic deposit keywords (депозит, задаток, обеспечительн)
  - 'аванс' alone — NOT a deposit
  - Contradictory / supplier ambiguity
- Journal line and balance validation (Scenarios 32-34)
"""

from __future__ import annotations

from datetime import date
import pytest

from backend.accounting.ledger.posting.base import PostingLine, PostingResult
from backend.accounting.ledger.posting.rules.agency_commission_revenue import AgencyCommissionRevenue
from backend.accounting.ledger.posting.rules.bank_transfer import BankTransfer
from backend.accounting.ledger.posting.rules.client_deposit import ClientDeposit, is_deal_deposit, is_ambiguous_payment
from backend.accounting.ledger.posting.rules.client_payment import ClientPayment
from backend.accounting.ledger.posting.rules.expense_payment import ExpensePayment
from backend.accounting.ledger.posting.rules.manual_adjustment import ManualAdjustment
from backend.accounting.ledger.posting.rules.sale_to_revenue import SaleToRevenue


class TestRuleRouting:
    """Test Scenarios 1-9: Deterministic and mutually exclusive rule routing."""

    def test_scenario_01_agent_commission_routed_to_agency_commission_rule(self):
        """Scenario 1: agent_commission is routed to AgencyCommissionRevenue."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "50000.00",
            "currency": "RUB",
            "source_system": "deal_management",
            "entry_date": date(2026, 6, 15),
            "tax_regime": {"regime_type": "usn_income", "settings_json": {}},
        }
        assert rule.supports("agent_commission", decision, []) is True

    def test_scenario_02_agent_commission_not_captured_by_expense_payment(self):
        """Scenario 2: agent_commission is NOT captured by ExpensePayment."""
        expense_rule = ExpensePayment()
        decision = {
            "amount": "50000.00",
            "currency": "RUB",
            "source_system": "deal_management",
        }
        assert expense_rule.supports("agent_commission", decision, []) is False

        with pytest.raises(ValueError, match="only supports 'purchase'"):
            expense_rule.generate("agent_commission", decision, [])

    def test_scenario_03_deal_deposit_routed_to_deposit_rule(self):
        """Scenario 3: Deal deposit is routed to ClientDeposit rule."""
        deposit_rule = ClientDeposit()
        decision = {
            "event_type": "client_payment",
            "amount": "100000.00",
            "currency": "RUB",
            "source_system": "deal_management",
            "source_type": "deal.accounting_ready",
            "description": "Client deposit for deal 123",
        }
        assert deposit_rule.supports("client_payment", decision, []) is True
        res = deposit_rule.generate("client_payment", decision, [])
        assert res.rule_code == "client_deposit"
        assert len(res.lines) == 2
        assert res.lines[0].account_code == "51" and res.lines[0].direction == "debit"
        assert res.lines[1].account_code == "76" and res.lines[1].direction == "credit"

    def test_scenario_04_deal_deposit_not_captured_by_generic_client_payment(self):
        """Scenario 4: Deal deposit is NOT captured by generic ClientPayment."""
        generic_rule = ClientPayment()
        decision = {
            "event_type": "client_payment",
            "amount": "100000.00",
            "currency": "RUB",
            "source_system": "deal_management",
            "source_type": "deal.accounting_ready",
            "description": "Client deposit for deal 123",
        }
        assert generic_rule.supports("client_payment", decision, []) is False
        with pytest.raises(ValueError, match="Deal deposit events must be processed by ClientDeposit"):
            generic_rule.generate("client_payment", decision, [])

    def test_scenario_05_ordinary_client_payment_retains_existing_behavior(self):
        """Scenario 5: Ordinary client payment retains DR 51 / CR 62."""
        generic_rule = ClientPayment()
        decision = {
            "event_type": "client_payment",
            "amount": "75000.00",
            "currency": "RUB",
            "source_system": "bank_import",
            "source_type": "bank_statement",
            "description": "Payment for invoice 456",
        }
        assert generic_rule.supports("client_payment", decision, []) is True
        res = generic_rule.generate("client_payment", decision, [])
        assert res.rule_code == "client_payment"
        assert len(res.lines) == 2
        assert res.lines[0].account_code == "51" and res.lines[0].direction == "debit"
        assert res.lines[1].account_code == "62" and res.lines[1].direction == "credit"

    def test_scenario_06_client_payment_without_deposit_context_not_classified_as_deposit(self):
        """Scenario 6: client_payment without explicit deposit context is rejected by ClientDeposit."""
        deposit_rule = ClientDeposit()
        decision = {
            "event_type": "client_payment",
            "amount": "75000.00",
            "currency": "RUB",
            "source_system": "bank_import",
            "source_type": "bank_statement",
            "description": "Payment for services",
        }
        assert deposit_rule.supports("client_payment", decision, []) is False

    def test_scenario_07_ambiguous_source_context_fails_closed(self):
        """Scenario 7: Ambiguous source context fails closed in both rules."""
        ambiguous_decision = {
            "event_type": "client_payment",
            "amount": "50000.00",
            "currency": "RUB",
            "source_system": "deal_management",
            "source_type": "deal.accounting_ready",
            "description": "Client deposit payment to supplier vendor invoice",
        }
        assert is_ambiguous_payment(ambiguous_decision) is True
        assert ClientDeposit().supports("client_payment", ambiguous_decision, []) is False
        assert ClientPayment().supports("client_payment", ambiguous_decision, []) is False

    def test_scenario_08_multiple_matching_rules_rejected(self):
        """Scenario 8: If multiple rules match an event, engine rejects as ambiguous."""
        all_rules = [
            SaleToRevenue(),
            AgencyCommissionRevenue(),
            ClientDeposit(),
            ClientPayment(),
            ExpensePayment(),
            BankTransfer(),
            ManualAdjustment(),
        ]
        test_cases = [
            ("sale", {"amount": "1000", "currency": "RUB"}),
            ("agent_commission", {"amount": "1000", "currency": "RUB", "entry_date": date(2026, 1, 15), "tax_regime": {"regime_type": "usn_income"}}),
            ("purchase", {"amount": "1000", "currency": "RUB"}),
            ("client_payment", {"event_type": "client_payment", "amount": "1000", "currency": "RUB", "source_system": "deal_management", "source_type": "deal.accounting_ready", "description": "deposit"}),
            ("client_payment", {"event_type": "client_payment", "amount": "1000", "currency": "RUB", "source_system": "bank", "description": "regular payment"}),
            ("bank_inflow", {"amount": "1000", "currency": "RUB"}),
            ("bank_outflow", {"amount": "1000", "currency": "RUB"}),
            ("transfer", {"amount": "1000", "currency": "RUB"}),
        ]
        for evt_type, dec in test_cases:
            matches = [r for r in all_rules if r.supports(evt_type, dec, [])]
            assert len(matches) == 1, f"Expected exactly 1 rule for {evt_type}, got {[r.rule_code for r in matches]}"

    def test_scenario_09_no_matching_rule_produces_no_journal(self):
        """Scenario 9: Unmatched event type does not match regular rules."""
        rules = [
            SaleToRevenue(),
            AgencyCommissionRevenue(),
            ClientDeposit(),
            ClientPayment(),
            ExpensePayment(),
            BankTransfer(),
        ]
        dec = {"amount": "1000", "currency": "RUB"}
        matches = [r for r in rules if r.supports("unknown_event_type", dec, [])]
        assert len(matches) == 0


class TestDynamicCompanyVATPolicy:
    """Test Scenarios 10-16: Dynamic company tax regime and 2025/2026 date-aware rates."""

    def test_scenario_10_usn_company_produces_pure_dr62_cr90(self):
        """Scenario 10: Confirmed USN/no-VAT company produces DR 62 / CR 90.01 only."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "120000.00",
            "currency": "RUB",
            "entry_date": date(2026, 6, 1),
            "tax_regime": {
                "regime_type": "usn_income",
                "settings_json": {"has_vat": False},
            },
        }
        res = rule.generate("agent_commission", decision, [])
        assert res.rule_code == "agency_commission_revenue"
        assert len(res.lines) == 2
        assert res.lines[0] == PostingLine("62", "debit", 120000.00, "RUB")
        assert res.lines[1] == PostingLine("90.01", "credit", 120000.00, "RUB")

    def test_usn_with_5_percent_vat(self):
        """USN with 5% VAT obligation under 176-FZ produces 5% VAT lines."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "105000.00",
            "currency": "RUB",
            "entry_date": date(2026, 3, 1),
            "tax_regime": {
                "regime_type": "usn_income",
                "settings_json": {"has_vat": True, "vat_rate": 5},
            },
        }
        res = rule.generate("agent_commission", decision, [])
        assert len(res.lines) == 4
        # 105,000 * 5 / 105 = 5,000
        assert res.lines[0] == PostingLine("62", "debit", 105000.00, "RUB")
        assert res.lines[1] == PostingLine("90.01", "credit", 105000.00, "RUB")
        assert res.lines[2] == PostingLine("90.03", "debit", 5000.00, "RUB")
        assert res.lines[3] == PostingLine("68", "credit", 5000.00, "RUB")
        res.validate()

    def test_usn_with_7_percent_vat(self):
        """USN with 7% VAT obligation under 176-FZ produces 7% VAT lines."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "107000.00",
            "currency": "RUB",
            "entry_date": date(2026, 3, 1),
            "tax_regime": {
                "regime_type": "usn_income_expense",
                "settings_json": {"has_vat": True, "vat_rate": 7},
            },
        }
        res = rule.generate("agent_commission", decision, [])
        assert len(res.lines) == 4
        # 107,000 * 7 / 107 = 7,000
        assert res.lines[0] == PostingLine("62", "debit", 107000.00, "RUB")
        assert res.lines[1] == PostingLine("90.01", "credit", 107000.00, "RUB")
        assert res.lines[2] == PostingLine("90.03", "debit", 7000.00, "RUB")
        assert res.lines[3] == PostingLine("68", "credit", 7000.00, "RUB")
        res.validate()

    def test_usn_with_has_vat_true_missing_rate_fails_closed(self):
        """USN with has_vat=True but missing explicit rate must fail closed."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "100000.00",
            "currency": "RUB",
            "entry_date": date(2026, 3, 1),
            "tax_regime": {
                "regime_type": "usn_income",
                "settings_json": {"has_vat": True},  # missing vat_rate
            },
        }
        with pytest.raises(ValueError, match="Missing explicit VAT rate for VAT-liable USN regime"):
            rule.generate("agent_commission", decision, [])

    def test_usn_with_has_vat_false_and_rate_provided_fails_closed(self):
        """USN with has_vat=False but vat_rate provided is contradictory."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "100000.00",
            "currency": "RUB",
            "entry_date": date(2026, 3, 1),
            "tax_regime": {
                "regime_type": "usn_income",
                "settings_json": {"has_vat": False, "vat_rate": 5},
            },
        }
        with pytest.raises(ValueError, match="Contradictory VAT configuration"):
            rule.generate("agent_commission", decision, [])

    def test_scenario_11_osno_date_boundary_2025_uses_20_percent(self):
        """Date boundary 2025-12-31: OSNO default VAT rate is 20% (20/120)."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "120000.00",
            "currency": "RUB",
            "entry_date": date(2025, 12, 31),
            "tax_regime": {
                "regime_type": "osno",
                "settings_json": {},  # default rate
            },
        }
        res = rule.generate("agent_commission", decision, [])
        assert len(res.lines) == 4
        # 120,000 * 20 / 120 = 20,000
        assert res.lines[0] == PostingLine("62", "debit", 120000.00, "RUB")
        assert res.lines[1] == PostingLine("90.01", "credit", 120000.00, "RUB")
        assert res.lines[2] == PostingLine("90.03", "debit", 20000.00, "RUB")
        assert res.lines[3] == PostingLine("68", "credit", 20000.00, "RUB")
        res.validate()

    def test_scenario_11_osno_date_boundary_2026_uses_22_percent(self):
        """Date boundary 2026-01-01: OSNO default VAT rate is 22% (22/122), 122,000 RUB example."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "122000.00",
            "currency": "RUB",
            "entry_date": date(2026, 1, 1),
            "tax_regime": {
                "regime_type": "osno",
                "settings_json": {},  # default rate on/after 2026-01-01
            },
        }
        res = rule.generate("agent_commission", decision, [])
        assert len(res.lines) == 4
        # 122,000 * 22 / 122 = 22,000
        assert res.lines[0] == PostingLine("62", "debit", 122000.00, "RUB")
        assert res.lines[1] == PostingLine("90.01", "credit", 122000.00, "RUB")
        assert res.lines[2] == PostingLine("90.03", "debit", 22000.00, "RUB")
        assert res.lines[3] == PostingLine("68", "credit", 22000.00, "RUB")
        res.validate()

    def test_scenario_12_company_with_missing_tax_regime_is_rejected(self):
        """Scenario 12: Missing tax regime rejects automatic posting."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "120000.00",
            "currency": "RUB",
            "entry_date": date(2026, 1, 1),
            "tax_regime": None,
        }
        with pytest.raises(ValueError, match="Missing tax regime configuration"):
            rule.generate("agent_commission", decision, [])

    def test_scenario_13_company_with_contradictory_vat_configuration_is_rejected(self):
        """Scenario 13: Contradictory VAT configuration is rejected (e.g. OSNO has_vat=False)."""
        rule = AgencyCommissionRevenue()
        decision_osno_contradictory = {
            "amount": "120000.00",
            "currency": "RUB",
            "entry_date": date(2026, 1, 1),
            "tax_regime": {
                "regime_type": "osno",
                "settings_json": {"has_vat": False},
            },
        }
        with pytest.raises(ValueError, match="Contradictory VAT configuration"):
            rule.generate("agent_commission", decision_osno_contradictory, [])

    def test_scenario_14_company_requiring_vat_with_invalid_rate_is_rejected(self):
        """Scenario 14: Invalid VAT rate in settings is rejected."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "120000.00",
            "currency": "RUB",
            "entry_date": date(2026, 1, 1),
            "tax_regime": {
                "regime_type": "osno",
                "settings_json": {"vat_rate": -5},
            },
        }
        with pytest.raises(ValueError, match="Invalid VAT rate"):
            rule.generate("agent_commission", decision, [])

    def test_scenario_15_unsupported_tax_regime_is_rejected(self):
        """Scenario 15: Unsupported tax regime is rejected."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "120000.00",
            "currency": "RUB",
            "entry_date": date(2026, 1, 1),
            "tax_regime": {
                "regime_type": "foreign_tax_scheme_xyz",
                "settings_json": {},
            },
        }
        with pytest.raises(ValueError, match="Unsupported tax regime"):
            rule.generate("agent_commission", decision, [])

    def test_scenario_16_different_companies_evaluated_independently(self):
        """Scenario 16: Independent companies evaluate independently."""
        rule = AgencyCommissionRevenue()
        dec_comp1 = {
            "amount": "100000.00",
            "currency": "RUB",
            "entry_date": date(2026, 1, 1),
            "tax_regime": {"regime_type": "usn_income", "settings_json": {}},
        }
        dec_comp2 = {
            "amount": "100000.00",
            "currency": "RUB",
            "entry_date": date(2026, 1, 1),
            "tax_regime": {"regime_type": "osno", "settings_json": {"vat_rate": 22}},
        }
        res1 = rule.generate("agent_commission", dec_comp1, [])
        res2 = rule.generate("agent_commission", dec_comp2, [])
        assert len(res1.lines) == 2
        assert len(res2.lines) == 4


class TestSafeDepositClassification:
    """Finding 5: Safe deposit classification and Russian metadata tests."""

    def test_trusted_source_type_deal_deposit(self):
        """Trusted source_type 'deal.deposit' identifies deposit directly."""
        decision = {
            "event_type": "client_payment",
            "source_system": "deal_management",
            "source_type": "deal.deposit",
            "description": "Payment for transaction #123",
        }
        assert is_deal_deposit(decision) is True
        assert is_ambiguous_payment(decision) is False
        assert ClientDeposit().supports("client_payment", decision, []) is True

    def test_trusted_source_type_deal_deposit_underscore(self):
        """Trusted source_type 'deal_deposit' identifies deposit directly."""
        decision = {
            "event_type": "client_payment",
            "source_system": "deal_management",
            "source_type": "deal_deposit",
            "description": "Any description",
        }
        assert is_deal_deposit(decision) is True
        assert ClientDeposit().supports("client_payment", decision, []) is True

    def test_russian_description_zadatok(self):
        """Russian keyword 'задаток' with deal.accounting_ready identifies deposit."""
        decision = {
            "event_type": "client_payment",
            "source_system": "deal_management",
            "source_type": "deal.accounting_ready",
            "description": "Задаток за квартиру по сделке 456",
        }
        assert is_deal_deposit(decision) is True
        assert ClientDeposit().supports("client_payment", decision, []) is True

    def test_russian_description_obespechitelny(self):
        """Russian keyword 'обеспечительный' with deal.accounting_ready identifies deposit."""
        decision = {
            "event_type": "client_payment",
            "source_system": "deal_management",
            "source_type": "deal.accounting_ready",
            "description": "Обеспечительный платеж клиента",
        }
        assert is_deal_deposit(decision) is True
        assert ClientDeposit().supports("client_payment", decision, []) is True

    def test_avans_alone_not_a_deposit(self):
        """The word 'аванс' alone MUST NOT classify as a deposit; routes to ClientPayment."""
        decision = {
            "event_type": "client_payment",
            "source_system": "deal_management",
            "source_type": "deal.accounting_ready",
            "description": "Аванс за объект недвижимости",
        }
        assert is_deal_deposit(decision) is False
        assert is_ambiguous_payment(decision) is False
        # ClientDeposit rejects
        assert ClientDeposit().supports("client_payment", decision, []) is False
        # ClientPayment accepts as ordinary settlement (DR 51 / CR 62)
        assert ClientPayment().supports("client_payment", decision, []) is True

    def test_ordinary_client_payment_not_a_deposit(self):
        """Ordinary client payment without deposit metadata routes to ClientPayment."""
        decision = {
            "event_type": "client_payment",
            "source_system": "bank_statement",
            "source_type": "bank_inflow",
            "description": "Оплата счета № 789",
        }
        assert is_deal_deposit(decision) is False
        assert ClientPayment().supports("client_payment", decision, []) is True

    def test_supplier_vendor_ambiguity_remains_blocked(self):
        """Deposit description mentioning supplier/vendor is blocked as ambiguous."""
        decision = {
            "event_type": "client_payment",
            "source_system": "deal_management",
            "source_type": "deal.accounting_ready",
            "description": "Задаток поставщику за строительные материалы",
        }
        assert is_ambiguous_payment(decision) is True
        assert ClientDeposit().supports("client_payment", decision, []) is False
        assert ClientPayment().supports("client_payment", decision, []) is False


class TestJournalValidation:
    """Test Scenarios 32-34: Journal balance and line validation."""

    def test_scenario_32_unbalanced_journal_rejected(self):
        """Scenario 32: Unbalanced journal is rejected."""
        result = PostingResult(
            rule_code="test",
            lines=[
                PostingLine("62", "debit", 100.0),
                PostingLine("90.01", "credit", 90.0),
            ],
        )
        with pytest.raises(ValueError, match="Posting imbalance"):
            result.validate()

    def test_scenario_33_invalid_or_non_positive_journal_line_rejected(self):
        """Scenario 33: Non-positive amount in rule generate is rejected."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "-500.00",
            "currency": "RUB",
            "entry_date": date(2026, 1, 1),
            "tax_regime": {"regime_type": "usn_income", "settings_json": {}},
        }
        with pytest.raises(ValueError, match="Event amount must be positive"):
            rule.generate("agent_commission", decision, [])

    def test_scenario_34_vat_journal_balances_correctly(self):
        """Scenario 34: OSNO VAT journal balances debits and credits exactly."""
        rule = AgencyCommissionRevenue()
        decision = {
            "amount": "345678.90",
            "currency": "RUB",
            "entry_date": date(2026, 1, 1),
            "tax_regime": {"regime_type": "osno", "settings_json": {"vat_rate": 22}},
        }
        res = rule.generate("agent_commission", decision, [])
        res.validate()
        total_debit = sum(l.amount for l in res.lines if l.direction == "debit")
        total_credit = sum(l.amount for l in res.lines if l.direction == "credit")
        assert round(total_debit, 2) == round(total_credit, 2)

"""Posting rule: Agency Commission Revenue — DR 62, CR 90.01 (+ DR 90.03, CR 68 if VAT applies)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import json
from typing import Any

from backend.accounting.ledger.posting.base import PostingRule, PostingResult, PostingLine


class AgencyCommissionRevenue(PostingRule):
    rule_code = "agency_commission_revenue"
    priority = 95
    description = "Agency commission → operational revenue (DR 62 / CR 90.01) with dynamic company tax policy"

    def supports(self, event_type: str, decision: dict, explanations: list[dict]) -> bool:
        return event_type in ("agent_commission",)

    def generate(self, event_type: str, decision: dict, explanations: list[dict]) -> PostingResult:
        if event_type != "agent_commission":
            raise ValueError(f"AgencyCommissionRevenue only supports 'agent_commission', got '{event_type}'")

        try:
            amount_val = Decimal(str(decision["amount"]))
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Invalid or missing amount in decision: {e}")

        if amount_val <= Decimal("0"):
            raise ValueError(f"Event amount must be positive, got {amount_val}")

        currency = decision.get("currency", "RUB")

        # Resolve accounting date (entry_date / event_date)
        entry_date_val = decision.get("entry_date")
        if entry_date_val is None and decision.get("event_date"):
            ed = decision["event_date"]
            entry_date_val = ed.date() if hasattr(ed, "date") else ed

        if entry_date_val is None:
            raise ValueError("Missing accounting date (entry_date/event_date) for VAT determination.")
        elif isinstance(entry_date_val, str):
            entry_date_val = date.fromisoformat(entry_date_val[:10])
        elif isinstance(entry_date_val, datetime):
            entry_date_val = entry_date_val.date()

        # Resolve company tax configuration from decision context
        tax_regime_info = decision.get("tax_regime")
        if not tax_regime_info:
            raise ValueError("Missing tax regime configuration for agency commission revenue posting.")

        regime_type = tax_regime_info.get("regime_type")
        if not regime_type:
            raise ValueError("Missing regime_type in company tax configuration.")

        settings = tax_regime_info.get("settings_json") or {}
        if isinstance(settings, str):
            try:
                settings = json.loads(settings)
            except Exception:
                settings = {}

        has_vat = settings.get("has_vat")
        vat_rate_raw = settings.get("vat_rate")

        # Helper to normalize vat rate to percentage
        def _normalize_rate(raw_val: Any) -> Decimal:
            try:
                val = Decimal(str(raw_val))
                if val < Decimal("0") or val > Decimal("100"):
                    raise ValueError(f"Invalid VAT rate range: {val}")
                return val if val > Decimal("1") else val * Decimal("100")
            except (ValueError, TypeError) as ex:
                raise ValueError(f"Invalid VAT rate in tax configuration: {raw_val} ({ex})")

        is_vat_liable = False
        rate_pct: Decimal | None = None

        if regime_type in ("usn_income", "usn_income_expense"):
            if has_vat is False:
                if vat_rate_raw is not None:
                    raise ValueError("Contradictory VAT configuration: has_vat=False but vat_rate is provided.")
                is_vat_liable = False
            elif has_vat is True:
                # Under 2025/2026 reform (176-FZ), USN taxpayers with VAT must explicitly configure their rate (5%, 7%, or standard)
                if vat_rate_raw is None:
                    raise ValueError(
                        "Missing explicit VAT rate for VAT-liable USN regime. "
                        "Taxpayer on USN with VAT must explicitly configure rate (5%, 7%, or standard rate)."
                    )
                rate_pct = _normalize_rate(vat_rate_raw)
                # Validate rate compatibility with 2026/effective rules
                standard_rate = Decimal("22.0") if entry_date_val >= date(2026, 1, 1) else Decimal("20.0")
                allowed_rates = {Decimal("5.0"), Decimal("7.0"), standard_rate}
                # Also allow 10% or 0% if explicitly chosen
                if rate_pct not in allowed_rates and rate_pct not in {Decimal("0.0"), Decimal("10.0")}:
                    raise ValueError(
                        f"Incompatible VAT rate {rate_pct}% for USN regime on {entry_date_val}. "
                        f"Expected 5%, 7%, or statutory standard rate {standard_rate}%."
                    )
                is_vat_liable = True
            else:
                # has_vat is not explicitly set
                if vat_rate_raw is not None:
                    rate_pct = _normalize_rate(vat_rate_raw)
                    is_vat_liable = True
                else:
                    # Default USN (below statutory threshold) is VAT-exempt
                    is_vat_liable = False

        elif regime_type == "osno":
            if has_vat is False:
                raise ValueError("Contradictory VAT configuration: OSNO regime cannot have has_vat=False.")
            is_vat_liable = True
            if vat_rate_raw is not None:
                rate_pct = _normalize_rate(vat_rate_raw)
            else:
                # Date-aware statutory standard VAT rate fallback
                rate_pct = Decimal("22.0") if entry_date_val >= date(2026, 1, 1) else Decimal("20.0")

        elif regime_type == "psn":
            if has_vat is True or vat_rate_raw is not None:
                raise ValueError(f"Contradictory VAT configuration: regime '{regime_type}' cannot have VAT enabled.")
            is_vat_liable = False

        else:
            raise ValueError(f"Unsupported tax regime '{regime_type}'. Automatic posting rejected.")

        # Base operational revenue lines (DR 62 / CR 90.01 for contract amount)
        amount_float = float(amount_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        lines = [
            PostingLine("62", "debit", amount_float, currency),
            PostingLine("90.01", "credit", amount_float, currency),
        ]

        if is_vat_liable and rate_pct is not None and rate_pct > Decimal("0"):
            # Calculated VAT using settlement factor: rate / (100 + rate)
            factor = rate_pct / (Decimal("100") + rate_pct)
            vat_dec = (amount_val * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            vat_float = float(vat_dec)

            lines.append(PostingLine("90.03", "debit", vat_float, currency))
            lines.append(PostingLine("68", "credit", vat_float, currency))

        return PostingResult(rule_code=self.rule_code, lines=lines)

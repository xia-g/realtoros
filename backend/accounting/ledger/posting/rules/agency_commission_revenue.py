"""Posting rule: Agency Commission Revenue — DR 62, CR 90.01 (+ DR 90.03, CR 68 if VAT applies)."""

from __future__ import annotations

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
            amount = float(decision["amount"])
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Invalid or missing amount in decision: {e}")

        if amount <= 0:
            raise ValueError(f"Event amount must be positive, got {amount}")

        currency = decision.get("currency", "RUB")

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

        lines = [
            PostingLine("62", "debit", amount, currency),
            PostingLine("90.01", "credit", amount, currency),
        ]

        # Simplified regimes (no VAT)
        if regime_type in ("usn_income", "usn_income_expense", "psn"):
            if settings.get("has_vat") is True or settings.get("vat_rate") is not None:
                raise ValueError(
                    f"Contradictory VAT configuration: regime '{regime_type}' cannot have VAT enabled."
                )
            return PostingResult(rule_code=self.rule_code, lines=lines)

        # General regime (OSNO) — VAT liable
        elif regime_type == "osno":
            if settings.get("has_vat") is False:
                raise ValueError("Contradictory VAT configuration: OSNO regime cannot have has_vat=False.")

            vat_rate_raw = settings.get("vat_rate")
            if vat_rate_raw is not None:
                try:
                    vat_rate_val = float(vat_rate_raw)
                    if vat_rate_val < 0 or vat_rate_val > 100:
                        raise ValueError(f"Invalid VAT rate: {vat_rate_val}")
                except (ValueError, TypeError):
                    raise ValueError(f"Invalid VAT rate in settings: {vat_rate_raw}")
                rate_pct = vat_rate_val if vat_rate_val > 1 else vat_rate_val * 100.0
            else:
                # Default standard Russian VAT rate under OSNO (20%)
                rate_pct = 20.0

            vat = round(amount * rate_pct / (100.0 + rate_pct), 2)
            lines.append(PostingLine("90.03", "debit", vat, currency))
            lines.append(PostingLine("68", "credit", vat, currency))
            return PostingResult(rule_code=self.rule_code, lines=lines)

        else:
            raise ValueError(f"Unsupported tax regime '{regime_type}'. Automatic posting rejected.")

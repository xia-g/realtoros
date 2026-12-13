"""Atomic Accounting Onboarding Service.

Provides unified, fail-closed, idempotent onboarding for accounting companies:
- public.companies
- accounting.tax_regime
- accounting.tax_period
- compliance.company_organization_mapping (optional)

Contract:
- Single database transaction.
- Transactional advisory locking on company ID.
- Semantic idempotency: duplicate requests return existing IDs without side-effects.
- Conflicting requests (e.g. INN mismatch or conflicting tax regime) fail closed.
- Validates tax regime against accounting.tax_regime_type ('usn_income', 'usn_income_expense', 'osno', 'psn').
- Validates VAT settings according to Russian tax rules (Federal Law 176-FZ).
- Period resolution via TaxPeriodResolver.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import logging
from typing import Any
import uuid

import asyncpg

from backend.accounting.tax.period import TaxPeriodResolver

logger = logging.getLogger("accounting.onboarding")

ALLOWED_REGIMES = ("usn_income", "usn_income_expense", "osno", "psn")


@dataclass
class CompanyOnboardingRequest:
    company_id: uuid.UUID
    name: str = ""
    inn: str = ""
    kpp: str = ""
    ogrn: str = ""
    legal_address: str = ""
    actual_address: str = ""
    okved: str = ""
    bank_name: str = ""
    bank_bik: str = ""
    bank_account: str = ""
    phone: str = ""
    email: str = ""
    ceo_name: str = ""
    ceo_position: str = ""
    tax_regime: str = "usn_income"
    tax_settings: dict[str, Any] = field(default_factory=dict)
    valid_from: date | None = None
    valid_to: date | None = None
    target_date: date | None = None
    organization_id: uuid.UUID | None = None
    is_default: bool = False
    operator_id: uuid.UUID | None = None


@dataclass
class CompanyOnboardingResult:
    company_id: uuid.UUID
    regime_id: uuid.UUID
    period_id: uuid.UUID
    mapping_id: uuid.UUID | None = None
    regime_type: str = "usn_income"
    period_type: str = "year"
    date_from: date = field(default_factory=lambda: date(2026, 1, 1))
    date_to: date = field(default_factory=lambda: date(2026, 12, 31))
    is_new: bool = True


def validate_tax_configuration(regime_type: str, tax_settings: dict[str, Any]) -> dict[str, Any]:
    """Validate tax regime and settings, returning normalized settings dict.

    Fail-closed on missing required rates or contradictory configurations.
    """
    if not regime_type or regime_type not in ALLOWED_REGIMES:
        raise ValueError(f"Invalid or unsupported tax regime: '{regime_type}'. Must be one of {ALLOWED_REGIMES}")

    settings = dict(tax_settings or {})
    has_vat = settings.get("has_vat")
    vat_rate = settings.get("vat_rate")

    if regime_type in ("usn_income", "usn_income_expense"):
        # Ставка УСН фиксируется здесь, при инициализации: дальше её читают
        # налоговые обязательства сделок. Явная ставка (региональная) важнее
        # федеральной по умолчанию.
        default_rate = Decimal("6") if regime_type == "usn_income" else Decimal("15")
        usn_rate = settings.get("usn_rate")
        if usn_rate is None:
            settings["usn_rate"] = float(default_rate)
        else:
            try:
                rate_dec = Decimal(str(usn_rate))
            except Exception:
                raise ValueError(f"Invalid УСН rate: {usn_rate}")
            if not (Decimal("0") < rate_dec <= Decimal("20")):
                raise ValueError(f"УСН rate out of range: {usn_rate}")
            settings["usn_rate"] = float(rate_dec)
        if has_vat is False:
            if vat_rate is not None:
                raise ValueError("Contradictory VAT configuration: has_vat=False but vat_rate is provided.")
        elif has_vat is True:
            if vat_rate is None:
                raise ValueError("Missing explicit VAT rate for VAT-liable USN regime.")
            try:
                rate_dec = Decimal(str(vat_rate))
                if rate_dec < Decimal("0") or rate_dec > Decimal("100"):
                    raise ValueError()
            except Exception:
                raise ValueError(f"Invalid VAT rate for USN: {vat_rate}")
            allowed_rates = {Decimal("5"), Decimal("7"), Decimal("20"), Decimal("22"), Decimal("0"), Decimal("10")}
            if rate_dec not in allowed_rates:
                raise ValueError(f"Incompatible VAT rate {rate_dec}% for USN regime. Expected 5%, 7%, or standard rate.")
            settings["vat_rate"] = float(rate_dec)
        else:
            if vat_rate is not None:
                raise ValueError("vat_rate provided but has_vat is not set to True.")

    elif regime_type == "osno":
        if has_vat is False:
            raise ValueError("Contradictory VAT configuration: OSNO regime cannot have has_vat=False.")
        if vat_rate is not None:
            try:
                rate_dec = Decimal(str(vat_rate))
                if rate_dec < Decimal("0") or rate_dec > Decimal("100"):
                    raise ValueError()
                settings["vat_rate"] = float(rate_dec)
            except Exception:
                raise ValueError(f"Invalid VAT rate for OSNO: {vat_rate}")

    elif regime_type == "psn":
        if has_vat is True or vat_rate is not None:
            raise ValueError("Contradictory VAT configuration: PSN regime cannot have VAT enabled.")

    return settings


class AccountingOnboardingService:
    """Service orchestrating atomic, idempotent accounting onboarding."""

    @classmethod
    def get_company_lock_key(cls, company_id: uuid.UUID) -> int:
        """Derive 63-bit integer advisory lock key for company serialization."""
        return int(company_id.int & 0x7FFFFFFFFFFFFFFF)

    @classmethod
    async def acquire_company_lock(cls, conn: asyncpg.Connection, company_id: uuid.UUID) -> None:
        """Acquire transaction-scoped advisory lock on company_id."""
        if not conn.is_in_transaction():
            raise RuntimeError(
                f"AccountingOnboardingService.acquire_company_lock requires an active caller-managed "
                f"transaction for company {company_id}."
            )
        lock_key = cls.get_company_lock_key(company_id)
        await conn.execute("SELECT pg_advisory_xact_lock($1)", lock_key)

    @classmethod
    async def onboard_company(
        cls,
        conn: asyncpg.Connection,
        request: CompanyOnboardingRequest,
    ) -> CompanyOnboardingResult:
        """Atomically onboard a company with accounting regime, period, and optional tenant mapping."""
        company_id = request.company_id
        if not company_id:
            raise ValueError("company_id is required for onboarding.")

        # Enforce caller-managed transaction precondition
        if not conn.is_in_transaction():
            raise RuntimeError(
                f"AccountingOnboardingService.onboard_company requires an active caller-managed "
                f"transaction for company {company_id}. Calling outside a transaction is forbidden."
            )

        # 1. Acquire transactional advisory lock on company_id to serialize concurrent requests
        await cls.acquire_company_lock(conn, company_id)

        # 2. Validate tax configuration
        validated_settings = validate_tax_configuration(request.tax_regime, request.tax_settings)

        # 3. Check public.companies
        comp_row = await conn.fetchrow(
            "SELECT id, name, inn, tax_regime, is_active FROM public.companies WHERE id = $1",
            company_id,
        )
        is_new_company = comp_row is None

        if comp_row is not None:
            # Semantic compatibility check
            if not comp_row["is_active"]:
                raise ValueError(f"Company {company_id} exists but is marked inactive.")
            if request.inn and comp_row["inn"] and request.inn.strip() != comp_row["inn"].strip():
                raise ValueError(
                    f"Conflicting company INN: existing '{comp_row['inn']}', requested '{request.inn}'."
                )
        else:
            # Insert public.companies
            await conn.execute(
                """INSERT INTO public.companies
                   (id, name, inn, kpp, ogrn, legal_address, actual_address, okved,
                    bank_name, bank_bik, bank_account, phone, email, ceo_name, ceo_position,
                    tax_regime, is_active, created_at, updated_at)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, true, now(), now())
                   ON CONFLICT (id) DO NOTHING""",
                company_id,
                request.name or "",
                request.inn or "",
                request.kpp or "",
                request.ogrn or "",
                request.legal_address or "",
                request.actual_address or "",
                request.okved or "",
                request.bank_name or "",
                request.bank_bik or "",
                request.bank_account or "",
                request.phone or "",
                request.email or "",
                request.ceo_name or "",
                request.ceo_position or "",
                request.tax_regime,
            )

        # 4. Check and provision accounting.tax_regime
        target_date = request.target_date or date.today()
        valid_from = request.valid_from or date(target_date.year, 1, 1)

        existing_regime = await conn.fetchrow(
            """SELECT id, regime_type, valid_from, valid_to, settings_json, is_active
               FROM accounting.tax_regime
               WHERE company_id = $1 AND is_active = true
               ORDER BY valid_from DESC LIMIT 1""",
            company_id,
        )

        if existing_regime is not None:
            existing_type = str(existing_regime["regime_type"])
            if existing_type != request.tax_regime:
                raise ValueError(
                    f"Conflicting tax regime exists for company {company_id}: "
                    f"active regime is '{existing_type}', requested '{request.tax_regime}'."
                )
            regime_id = existing_regime["id"]
        else:
            regime_id = uuid.uuid4()
            settings_json_str = json.dumps(validated_settings)
            await conn.execute(
                """INSERT INTO accounting.tax_regime
                   (id, company_id, regime_type, valid_from, valid_to, settings_json, is_active, created_at)
                   VALUES ($1, $2, $3::accounting.tax_regime_type, $4, $5, $6::jsonb, true, now())
                   ON CONFLICT (company_id, valid_from) DO UPDATE
                   SET regime_type = EXCLUDED.regime_type, settings_json = EXCLUDED.settings_json, is_active = true""",
                regime_id,
                company_id,
                request.tax_regime,
                valid_from,
                request.valid_to,
                settings_json_str,
            )

        # 5. Check and provision accounting.tax_period
        period_type = TaxPeriodResolver.get_period_type_for_regime(request.tax_regime)
        date_from, date_to = TaxPeriodResolver.compute_period_bounds(target_date, period_type)

        existing_period = await conn.fetchrow(
            """SELECT id, period_type, date_from, date_to, status
               FROM accounting.tax_period
               WHERE company_id = $1 AND date_from <= $2 AND date_to >= $2 AND status = 'open'
               LIMIT 1""",
            company_id,
            target_date,
        )

        if existing_period is not None:
            period_id = existing_period["id"]
            period_type = existing_period["period_type"]
            date_from = existing_period["date_from"]
            date_to = existing_period["date_to"]
        else:
            period_id = uuid.uuid4()
            await conn.execute(
                """INSERT INTO accounting.tax_period
                   (id, company_id, period_type, date_from, date_to, status, created_at)
                   VALUES ($1, $2, $3::accounting.tax_period_type, $4, $5, 'open'::accounting.period_status, now())
                   ON CONFLICT (company_id, period_type, date_from) DO UPDATE
                   SET status = 'open'::accounting.period_status""",
                period_id,
                company_id,
                period_type,
                date_from,
                date_to,
            )

        # 6. Optional tenant mapping provisioning
        mapping_id = None
        if request.organization_id is not None:
            org_id = request.organization_id
            # Verify organization exists in compliance.organization_profiles
            org_row = await conn.fetchrow(
                "SELECT organization_id, status FROM compliance.organization_profiles WHERE organization_id = $1",
                org_id,
            )
            if not org_row:
                raise ValueError(f"Organization {org_id} not found in compliance.organization_profiles.")
            if org_row["status"] != "active":
                raise ValueError(f"Organization {org_id} is not active (status='{org_row['status']}').")

            # Lock all active mappings for this organization in deterministic order
            await conn.fetch(
                """SELECT id, company_id, is_default
                   FROM compliance.company_organization_mapping
                   WHERE organization_id = $1 AND status = 'active'
                   ORDER BY id FOR UPDATE""",
                org_id,
            )

            # Check existing mapping between (organization_id, company_id)
            existing_map = await conn.fetchrow(
                """SELECT id, status, is_default
                   FROM compliance.company_organization_mapping
                   WHERE organization_id = $1 AND company_id = $2""",
                org_id,
                company_id,
            )

            now = datetime.now(timezone.utc)
            operator_str = str(request.operator_id) if request.operator_id else "onboarding_service"

            if existing_map:
                mapping_id = existing_map["id"]
                if existing_map["status"] == "revoked":
                    # Reactivate
                    if request.is_default:
                        await conn.execute(
                            """UPDATE compliance.company_organization_mapping
                               SET is_default = false, updated_at = $1
                               WHERE organization_id = $2 AND status = 'active' AND is_default = true""",
                            now,
                            org_id,
                        )
                    await conn.execute(
                        """UPDATE compliance.company_organization_mapping
                           SET status = 'active', revoked_at = NULL, revoked_by = NULL,
                               revocation_reason = NULL, updated_at = $1, is_default = $2
                           WHERE id = $3""",
                        now,
                        request.is_default,
                        mapping_id,
                    )
                elif existing_map["status"] == "active" and request.is_default != existing_map["is_default"]:
                    if request.is_default:
                        await conn.execute(
                            """UPDATE compliance.company_organization_mapping
                               SET is_default = false, updated_at = $1
                               WHERE organization_id = $2 AND status = 'active' AND is_default = true AND id <> $3""",
                            now,
                            org_id,
                            mapping_id,
                        )
                    await conn.execute(
                        """UPDATE compliance.company_organization_mapping
                           SET is_default = $1, updated_at = $2
                           WHERE id = $3""",
                        request.is_default,
                        now,
                        mapping_id,
                    )
            else:
                # Check 1:1 active mapping constraint on company
                company_has_active = await conn.fetchval(
                    """SELECT 1 FROM compliance.company_organization_mapping
                       WHERE company_id = $1 AND status = 'active'""",
                    company_id,
                )
                if company_has_active:
                    raise ValueError(f"Company {company_id} is already actively mapped to another organization.")

                if request.is_default:
                    await conn.execute(
                        """UPDATE compliance.company_organization_mapping
                           SET is_default = false, updated_at = $1
                           WHERE organization_id = $2 AND status = 'active' AND is_default = true""",
                        now,
                        org_id,
                    )

                mapping_id = uuid.uuid4()
                await conn.execute(
                    """INSERT INTO compliance.company_organization_mapping
                       (id, organization_id, company_id, is_default, status, created_at, updated_at, created_by)
                       VALUES ($1, $2, $3, $4, 'active', $5, $5, $6)""",
                    mapping_id,
                    org_id,
                    company_id,
                    request.is_default,
                    now,
                    operator_str,
                )

        return CompanyOnboardingResult(
            company_id=company_id,
            regime_id=regime_id,
            period_id=period_id,
            mapping_id=mapping_id,
            regime_type=request.tax_regime,
            period_type=period_type,
            date_from=date_from,
            date_to=date_to,
            is_new=is_new_company,
        )

    @classmethod
    async def ensure_accounting_onboarding(
        cls,
        conn: asyncpg.Connection,
        company_id: uuid.UUID,
        organization_id: uuid.UUID | None = None,
        target_date: date | None = None,
        operator_id: uuid.UUID | None = None,
    ) -> CompanyOnboardingResult:
        """Ensure an existing company has valid accounting regime and period.

        If missing, authoritatively derives configuration from the linked organization profile.
        Fails closed if the organization profile is missing, contradictory, or unmapped.
        """
        # 1. Check if company already has active tax regime and open period
        check_date = target_date or date.today()
        active_regime = await conn.fetchrow(
            """SELECT id, regime_type, settings_json, valid_from
               FROM accounting.tax_regime
               WHERE company_id = $1 AND is_active = true
                 AND valid_from <= $2::date
                 AND (valid_to IS NULL OR valid_to >= $2::date)
               ORDER BY valid_from DESC LIMIT 1""",
            company_id,
            check_date,
        )
        open_period = await conn.fetchrow(
            """SELECT id, period_type, date_from, date_to
               FROM accounting.tax_period
               WHERE company_id = $1 AND date_from <= $2 AND date_to >= $2 AND status = 'open'
               LIMIT 1""",
            company_id,
            check_date,
        )

        if active_regime is not None and open_period is not None:
            # Already accounting ready
            return CompanyOnboardingResult(
                company_id=company_id,
                regime_id=active_regime["id"],
                period_id=open_period["id"],
                regime_type=str(active_regime["regime_type"]),
                period_type=str(open_period["period_type"]),
                date_from=open_period["date_from"],
                date_to=open_period["date_to"],
                is_new=False,
            )

        # 2. Derive configuration from mapped organization profile
        org_id = organization_id
        if org_id is None:
            org_id = await conn.fetchval(
                """SELECT organization_id FROM compliance.company_organization_mapping
                   WHERE company_id = $1 AND status = 'active' LIMIT 1""",
                company_id,
            )

        if org_id is None:
            raise ValueError(
                f"Cannot onboard company {company_id} into accounting: company is unmapped "
                "and lacks explicit tax configuration. Platform Operator mapping required."
            )

        org_profile = await conn.fetchrow(
            """SELECT organization_id, tax_regime, has_vat, settings
               FROM compliance.organization_profiles
               WHERE organization_id = $1""",
            org_id,
        )
        if not org_profile:
            raise ValueError(f"Organization profile {org_id} not found for company {company_id}.")

        raw_regime = (org_profile["tax_regime"] or "").strip().lower()
        # Canonical normalization: 'osn' -> 'osno'
        normalized_regime = "osno" if raw_regime == "osn" else raw_regime

        if normalized_regime not in ALLOWED_REGIMES:
            raise ValueError(
                f"Organization profile {org_id} has unsupported tax_regime '{raw_regime}' "
                f"for company {company_id}. Valid regimes: {ALLOWED_REGIMES}."
            )

        # Check public.companies for regime conflict
        comp_regime_raw = await conn.fetchval(
            "SELECT tax_regime FROM public.companies WHERE id = $1",
            company_id,
        )
        if comp_regime_raw:
            comp_norm = "osno" if comp_regime_raw.strip().lower() == "osn" else comp_regime_raw.strip().lower()
            if comp_norm in ALLOWED_REGIMES and comp_norm != normalized_regime:
                raise ValueError(
                    f"Conflicting tax regime: public.companies has '{comp_regime_raw}', "
                    f"organization profile has '{raw_regime}'. Manual triage required."
                )

        # Settings
        settings_raw = org_profile["settings"] or {}
        if isinstance(settings_raw, str):
            try:
                settings = json.loads(settings_raw)
            except Exception:
                settings = {}
        elif isinstance(settings_raw, dict):
            settings = dict(settings_raw)
        else:
            settings = {}

        settings["has_vat"] = org_profile["has_vat"]

        # If OSNO and has_vat is False in profile, that is contradictory
        if normalized_regime == "osno" and settings.get("has_vat") is False:
            raise ValueError(
                f"Organization profile {org_id} has OSNO with has_vat=False, which is contradictory. "
                "Manual triage required."
            )

        # Dispatch onboarding
        request = CompanyOnboardingRequest(
            company_id=company_id,
            tax_regime=normalized_regime,
            tax_settings=settings,
            target_date=check_date,
            organization_id=org_id,
            operator_id=operator_id,
        )
        return await cls.onboard_company(conn, request)

"""Company settings API — manage organization metadata.

Public schema — NOT accounting schema, no freeze violation.
Fields: name, INN, KPP, OGRN, addresses, bank details, CEO.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.accounting.db.pool import get_pool
from backend.accounting.services.onboarding import (
    AccountingOnboardingService,
    CompanyOnboardingRequest,
)

router = APIRouter(prefix="/companies", tags=["Companies"])


@router.get("")
async def list_companies():
    """List all companies with their settings."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        # Schema is owned by migration 062_create_public_companies; this handler
        # must never create or repair tables (Stage 1, Gate B).
        rows = await conn.fetch("SELECT * FROM public.companies ORDER BY name")
        return {"companies": [dict(r) for r in rows]}


@router.get("/{company_id}")
async def get_company(company_id: str):
    """Get a single company with all settings."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM public.companies WHERE id = $1", company_id)
        if not row:
            raise HTTPException(status_code=404, detail="Company not found")
        result = dict(row)
        # The canonical column is public.companies.tax_regime; accounting.tax_regime
        # belongs to the legacy schema and does not exist in a canonical database
        # (querying it unconditionally made this endpoint answer 500). Consult it
        # only when the table is there, and then only for the validity window.
        result["regime_type"] = row.get("tax_regime")
        has_legacy = await conn.fetchval("SELECT to_regclass('accounting.tax_regime') IS NOT NULL")
        if has_legacy:
            regime = await conn.fetchrow(
                "SELECT regime_type, valid_from, valid_to FROM accounting.tax_regime"
                " WHERE company_id = $1 AND is_active = true",
                company_id,
            )
            if regime:
                result["regime_type"] = regime["regime_type"] or result["regime_type"]
                result["regime_valid_from"] = str(regime["valid_from"]) if regime["valid_from"] else None
                result["regime_valid_to"] = str(regime["valid_to"]) if regime["valid_to"] else None
        return result


@router.post("")
async def create_company(body: dict[str, Any]):
    """Create a new company with atomic accounting onboarding."""
    pool = await get_pool()
    raw_id = body.get("id")
    try:
        cid = uuid.UUID(str(raw_id)) if raw_id else uuid.uuid4()
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid UUID for company id")

    org_id_raw = body.get("organization_id")
    org_id = None
    if org_id_raw:
        try:
            org_id = uuid.UUID(str(org_id_raw))
        except (ValueError, AttributeError):
            raise HTTPException(status_code=400, detail="Invalid UUID for organization_id")

    req = CompanyOnboardingRequest(
        company_id=cid,
        name=body.get("name", ""),
        inn=body.get("inn", ""),
        kpp=body.get("kpp", ""),
        ogrn=body.get("ogrn", ""),
        legal_address=body.get("legal_address", ""),
        actual_address=body.get("actual_address", ""),
        okved=body.get("okved", ""),
        bank_name=body.get("bank_name", ""),
        bank_bik=body.get("bank_bik", ""),
        bank_account=body.get("bank_account", ""),
        phone=body.get("phone", ""),
        email=body.get("email", ""),
        ceo_name=body.get("ceo_name", ""),
        ceo_position=body.get("ceo_position", ""),
        tax_regime=body.get("tax_regime", "usn_income"),
        tax_settings=body.get("tax_settings") or {},
        organization_id=org_id,
        is_default=bool(body.get("is_default", False)),
    )

    async with pool.acquire() as conn:
        async with conn.transaction():
            try:
                await AccountingOnboardingService.onboard_company(conn, req)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))

    return {"id": str(cid), "status": "created"}


@router.put("/{company_id}")
async def update_company(company_id: str, body: dict[str, Any]):
    """Update company settings."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        existing = await conn.fetchval("SELECT id FROM public.companies WHERE id = $1", company_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Company not found")

        fields = []
        params = []
        idx = 1
        for key in ("name", "inn", "kpp", "ogrn", "legal_address", "actual_address",
                     "okved", "bank_name", "bank_bik", "bank_account",
                     "phone", "email", "ceo_name", "ceo_position", "tax_regime"):
            if key in body:
                fields.append(f"{key} = ${idx}")
                params.append(body[key])
                idx += 1

        if fields:
            fields.append("updated_at = now()")
            params.append(company_id)
            await conn.execute(
                f"UPDATE public.companies SET {', '.join(fields)} WHERE id = ${idx}",
                *params,
            )

        # Build combined regime for tax_regime update
        main_regime = body.get("tax_regime") or body.get("tax_regime", "")
        extra_regime = body.get("tax_regime_extra", "")
        combined = f"{main_regime}+{extra_regime}" if extra_regime else main_regime

        # Update tax_regime field with combined value
        if combined:
            await conn.execute(
                "UPDATE public.companies SET tax_regime = $2, updated_at = now() WHERE id = $1",
                company_id, combined,
            )

        # Mirror the main regime into the legacy accounting table, but only when it
        # exists: a canonical database has no accounting.tax_regime, and the
        # unconditional UPDATE made every save answer 500.
        if ("tax_regime" in body or "tax_regime_extra" in body) and await conn.fetchval(
            "SELECT to_regclass('accounting.tax_regime') IS NOT NULL"
        ):
            await conn.execute(
                "UPDATE accounting.tax_regime SET regime_type = $2 WHERE company_id = $1 AND is_active = true",
                company_id, main_regime or body.get("tax_regime", "usn_income"),
            )

    return {"id": company_id, "status": "updated"}

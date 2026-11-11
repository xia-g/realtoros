"""Accounting tenant context — P0 tenant isolation (fail-closed).

Composes the canonical tenant dependency (``get_active_tenant_context``: JWT →
active membership → ``organization_id``) with the explicit organization →
accounting company mapping in ``compliance.company_organization_mapping``.

The mapping is provisioned exclusively by the Platform Operator CLI
(``backend/scripts/manage_tenant_mappings.py``). No implicit mapping based on
name, INN, tax regime, or UUID similarity is ever assumed.

When a user's organization has no active company mapping the request fails
closed — the previous "first active company" fallback is forbidden.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import uuid

from fastapi import Depends, HTTPException, status

from backend.accounting.db.pool import get_pool
from backend.api.dependencies import TenantContext, get_active_tenant_context

#: Query: all active company mappings for an organization (multi-entity support).
MAPPING_LIST_SQL = """
    SELECT m.company_id::text, m.is_default
      FROM compliance.company_organization_mapping m
     WHERE m.organization_id = $1::uuid
       AND m.status = 'active'
       AND (m.revoked_at IS NULL OR m.revoked_at > now())
     ORDER BY m.is_default DESC, m.created_at ASC
"""

#: Query: resolve a specific company hint for an organization (explicit client hint).
MAPPING_BY_HINT_SQL = """
    SELECT m.company_id::text
      FROM compliance.company_organization_mapping m
     WHERE m.organization_id = $1::uuid
       AND m.company_id = $2::uuid
       AND m.status = 'active'
       AND (m.revoked_at IS NULL OR m.revoked_at > now())
     LIMIT 1
"""

#: Error raised when multiple eligible companies exist without a default or hint.
COMPANY_CONTEXT_REQUIRED = "COMPANY_CONTEXT_REQUIRED"


@dataclass(frozen=True, slots=True)
class AccountingTenant:
    """Server-resolved accounting identity (never client-supplied)."""

    user_id: str
    organization_id: UUID
    company_id: str
    role_code: str
    membership_id: UUID


async def resolve_accounting_companies(
    organization_id: object,
) -> list[tuple[str, bool]]:
    """Return all active (company_id, is_default) mappings for an organization.

    Returns an empty list when no active mapping exists — callers must fail closed.
    """
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(MAPPING_LIST_SQL, str(organization_id))
        return [(str(row["company_id"]), bool(row["is_default"])) for row in rows]


async def resolve_accounting_company(
    organization_id: object,
    company_hint: str | None = None,
) -> str | None:
    """Resolve the accounting company for an organization.

    Resolution order:
      1. If ``company_hint`` is provided, validate it against an active mapping
         for this organization. Return it if found, otherwise ``None`` (fail closed).
      2. If exactly one active mapping exists, return it.
      3. If multiple active mappings exist and one is marked default, return it.
      4. If multiple active mappings exist without a default and no hint,
         return ``None`` — caller must raise HTTP 400 COMPANY_CONTEXT_REQUIRED.
      5. If no active mappings exist, return ``None`` (fail closed).

    Never trusts a caller-supplied company ID as authoritative — every hint is
    validated against the mapping table.
    """
    mappings = await resolve_accounting_companies(organization_id)

    if not mappings:
        return None

    # Validate explicit client hint against active mappings.
    if company_hint is not None:
        hint = str(company_hint).strip()
        if not hint:
            return None
        for company_id, _is_default in mappings:
            if company_id == hint:
                return company_id
        # Hint does not match any active mapping for this tenant → fail closed.
        return None

    # Single active mapping → deterministic.
    if len(mappings) == 1:
        return mappings[0][0]

    # Multiple active mappings: prefer the explicit default.
    defaults = [cid for cid, is_default in mappings if is_default]
    if len(defaults) == 1:
        return defaults[0]

    # Multiple active mappings, no default, no hint → caller must disambiguate.
    return None


async def get_accounting_tenant(
    tenant: TenantContext = Depends(get_active_tenant_context),
    company_hint: str | None = None,
) -> AccountingTenant:
    """Resolve the accounting tenant; unmapped organizations are rejected.

    Raises HTTP 400 COMPANY_CONTEXT_REQUIRED when multiple eligible companies
    exist without a default or explicit selection.
    """
    mappings = await resolve_accounting_companies(tenant.organization_id)

    if not mappings:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ACCOUNTING_TENANT_UNMAPPED",
        )

    # Validate explicit client hint if provided.
    if company_hint is not None:
        hint = str(company_hint).strip()
        if hint:
            matched = [cid for cid, _ in mappings if cid == hint]
            if not matched:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="TENANT_COMPANY_MISMATCH",
                )
            company_id = matched[0]
        else:
            # Blank hint → fall through to default resolution.
            company_id = None
    else:
        company_id = None

    # Resolve default when no explicit hint matched.
    if company_id is None:
        if len(mappings) == 1:
            company_id = mappings[0][0]
        else:
            defaults = [cid for cid, is_default in mappings if is_default]
            if len(defaults) == 1:
                company_id = defaults[0]
            else:
                # Multiple companies, no default, no explicit selection.
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=COMPANY_CONTEXT_REQUIRED,
                )

    return AccountingTenant(
        user_id=str(tenant.user_id),
        organization_id=tenant.organization_id,
        company_id=str(company_id),
        role_code=tenant.role_code,
        membership_id=tenant.membership_id,
    )


async def get_accounting_company_id(
    tenant: AccountingTenant = Depends(get_accounting_tenant),
) -> str:
    """Company id bound to the authenticated tenant (for existing signatures)."""
    return tenant.company_id


def reject_foreign_company(requested: str | None, tenant_company_id: str) -> None:
    """A client-supplied company may only narrow an already authorised scope.

    Any other value is an attempt to act outside the tenant and is refused with
    403 (the caller's own company is never disclosed).
    """
    if requested is None or str(requested).strip() == "":
        return
    if str(requested) != str(tenant_company_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="TENANT_COMPANY_MISMATCH",
        )


def resolve_requested_company(requested: str | None, tenant_company_id: str) -> str:
    """Validate a client-supplied company *hint* against the authorised tenant.

    Contract: absent/blank → server tenant; malformed → 400 INVALID_ORGANIZATION_ID;
    syntactically valid but different → 403 TENANT_COMPANY_MISMATCH.
    The tenant is always the server-side value, never the client's.
    """
    value = (requested or "").strip()
    if not value:
        return str(tenant_company_id)
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="INVALID_ORGANIZATION_ID",
        )
    reject_foreign_company(value, tenant_company_id)
    return str(tenant_company_id)

"""Tenant ownership guards shared by application services.

A single implementation so every read/mutation path applies the same rule and
the same non-disclosing error.
"""

from __future__ import annotations

from backend.core.exceptions import NotFoundError


def ensure_tenant_owned(
    owner_organization_id: object,
    *,
    organization_id: str | None,
    kind: str = "Deal",
    ref: str = "",
) -> None:
    """Fail closed unless the row provably belongs to the caller's tenant.

    Missing tenant context, a foreign owner and a missing row all raise the same
    ``NotFoundError`` so callers cannot probe for other tenants' rows.
    Pass the row's own tenant column: canonical ``app.deals`` carries ``tenant_id``,
    not ``organization_id``. Gate C keeps one identity space, so ``tenant_id`` and
    the caller's ``organization_id`` compare directly (1 organization ↔ 1 company).
    """
    if not str(organization_id or "").strip():
        raise NotFoundError(message=f"{kind} {ref} not found".strip())
    if owner_organization_id is None or str(owner_organization_id) != str(organization_id):
        raise NotFoundError(message=f"{kind} {ref} not found".strip())

"""P1 — legacy ``GET /api/v1/deals/{id}`` must be tenant-scoped.

The route is served by the canonical API router (``backend.api.deals``) and
uses ``DealRepository.find_by_id``. Before P1 that query filtered only on the
deal id, so isolation relied on RLS alone: a privileged (BYPASSRLS) connection
returned another tenant's deal. These tests pin the explicit tenant predicate.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def _seed_deal(f2_session: AsyncSession, f2_tenant: dict) -> str:
    deal_id = uuid4()
    async with f2_session.begin():
        await f2_session.execute(
            text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
            {"t": str(f2_tenant["tenant_id"]), "u": str(f2_tenant["user_id"])},
        )
        await f2_session.execute(
            text(
                """
                INSERT INTO app.deals (deal_id, tenant_id, deal_number, transaction_price,
                    deal_stage, property_id, lead_agent_id, version, created_by, updated_by,
                    created_at, updated_at)
                VALUES (:d, :t, :n, 1000000, 'INITIATION', :p, :u, 1, :u, :u,
                        clock_timestamp(), clock_timestamp())
                """
            ),
            {
                "d": str(deal_id),
                "t": str(f2_tenant["tenant_id"]),
                "n": f"P1-{deal_id.hex[:12]}",
                "p": str(f2_tenant["property_id"]),
                "u": str(f2_tenant["user_id"]),
            },
        )
    return str(deal_id)


@pytest.mark.asyncio
async def test_legacy_get_deal_returns_own_deal(
    f2_client: AsyncClient,
    f2_headers: dict,
    f2_tenant: dict,
    f2_session: AsyncSession,
) -> None:
    """The owning tenant still reads its own deal (the predicate is not a blanket 404)."""
    deal_id = await _seed_deal(f2_session, f2_tenant)

    resp = await f2_client.get(f"/api/v1/deals/{deal_id}", headers=f2_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] == deal_id, resp.text


@pytest.mark.asyncio
async def test_legacy_get_deal_is_tenant_scoped(
    f2_client: AsyncClient,
    f2_b_headers: dict,
    f2_tenant: dict,
    f2_session: AsyncSession,
) -> None:
    """Another tenant's id answers 404 even when the connection bypasses RLS.

    ``DATABASE_URL`` in the acceptance run is the privileged ``realtoros`` role
    (rolsuper), so this asserts the application-level predicate, not RLS.
    """
    deal_id = await _seed_deal(f2_session, f2_tenant)

    resp = await f2_client.get(f"/api/v1/deals/{deal_id}", headers=f2_b_headers)
    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["code"] == "NOT_FOUND", resp.text

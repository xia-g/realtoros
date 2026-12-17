"""Deal candidates for post-OCR resolution, read from the canonical model.

The legacy ``public.deals`` table does not exist in a canonical database
(``canonical_schema_bootstrap.sql`` keeps deals in ``app.deals``), so every
lookup here runs against ``app.deals`` + ``app.properties`` and reads the
parties from ``app.deal_parties``.

The connection is an asyncpg pool connection: the tenant context is bound
inside one explicit transaction so the FORCE RLS policies on ``app.*`` see it.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.platform.database.tenant_binding import ActorContext, bind_asyncpg_connection

_BUYER_SQL = """
    COALESCE((
        SELECT string_agg(DISTINCT COALESCE(
                   NULLIF(trim(concat_ws(' ', c.last_name, c.first_name, c.middle_name)), ''),
                   cp.name, '')
               , '; ')
          FROM app.deal_parties dp
          LEFT JOIN app.clients c ON c.client_id = dp.client_id
          LEFT JOIN app.counterparties cp ON cp.counterparty_id = dp.counterparty_id
         WHERE dp.deal_id = d.deal_id AND dp.role IN ('BUYER', 'BUYER_AGENT')
    ), '') AS buyer
"""

_SELLER_SQL = """
    COALESCE((
        SELECT string_agg(DISTINCT COALESCE(
                   NULLIF(trim(concat_ws(' ', c.last_name, c.first_name, c.middle_name)), ''),
                   cp.name, '')
               , '; ')
          FROM app.deal_parties dp
          LEFT JOIN app.clients c ON c.client_id = dp.client_id
          LEFT JOIN app.counterparties cp ON cp.counterparty_id = dp.counterparty_id
         WHERE dp.deal_id = d.deal_id AND dp.role IN ('SELLER', 'SELLER_AGENT')
    ), '') AS seller
"""

_DEAL_COLUMNS = f"""
    d.deal_id::text           AS id,
    'purchase'                AS deal_type,
    d.deal_stage::text        AS status,
    d.deal_stage::text        AS lifecycle_stage,
    d.deal_number             AS title,
    d.deal_number             AS contract_number,
    d.transaction_price       AS price,
    p.cadastral_number        AS cadastral_number,
    p.address_raw             AS address,
    {_BUYER_SQL},
    {_SELLER_SQL}
"""

_FROM = """
    FROM app.deals d
    LEFT JOIN app.properties p ON p.property_id = d.property_id
"""


class CanonicalDealStore:
    """``DealStore`` protocol implementation over the canonical tables."""

    def __init__(self, conn: Any, *, tenant_id: str, user_id: str | None = None) -> None:
        self._conn = conn
        self._tenant_id = str(tenant_id)
        self._user_id = str(user_id) if user_id else None

    async def _fetch(self, where: str, params: list[Any]) -> list[dict]:
        sql = (
            f"SELECT {_DEAL_COLUMNS} {_FROM} "
            f"WHERE d.deleted_at IS NULL AND d.tenant_id = CAST($1 AS uuid) AND {where} "
            "ORDER BY d.created_at DESC LIMIT 20"
        )
        return [dict(row) for row in await self._conn.fetch(sql, self._tenant_id, *params)]

    async def find_by_cadastral(self, cadastral: str) -> list[dict]:
        if not cadastral:
            return []
        return await self._fetch("p.cadastral_number = $2", [cadastral])

    async def find_by_address(self, address: str) -> list[dict]:
        if not address:
            return []
        return await self._fetch(
            "p.address_raw IS NOT NULL AND "
            "regexp_replace(lower(p.address_raw), '[^a-zа-я0-9]', '', 'g') = "
            "regexp_replace(lower($2), '[^a-zа-я0-9]', '', 'g')",
            [address],
        )

    async def find_by_parties(self, buyer: str, seller: str, inn: str = "") -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        for name in (buyer, seller):
            if name:
                params.append(f"%{name}%")
                idx = len(params) + 1
                clauses.append(
                    "EXISTS (SELECT 1 FROM app.deal_parties dp "
                    "LEFT JOIN app.clients c ON c.client_id = dp.client_id "
                    "LEFT JOIN app.counterparties cp ON cp.counterparty_id = dp.counterparty_id "
                    f"WHERE dp.deal_id = d.deal_id AND (cp.name ILIKE ${idx} "
                    f"OR c.last_name ILIKE ${idx} OR c.inn = ${idx + 1}))"
                )
                params.append(inn or name)
        if not clauses:
            return []
        return await self._fetch("(" + " OR ".join(clauses) + ")", params)

    async def find_by_contract(self, contract_number: str) -> list[dict]:
        if not contract_number:
            return []
        from backend.core.contract_ref import contract_core, normalize_contract

        normalized = normalize_contract(contract_number)
        if not normalized:
            return []
        # Ищем по цифровой основе: в документах номер договора пишут
        # «2182‑НП/И», а в карточке сделки он может быть «2182-НШИ» — суффикс
        # меняется, номер остаётся.
        needle = contract_core(normalized) or normalized
        return await self._fetch("d.deal_number ILIKE '%' || $2 || '%'", [needle])

    async def find_by_date_range(self, doc_date: date | None, days: int = 30) -> list[dict]:
        """No contract date is stored on ``app.deals`` — nothing to search by."""
        return []


async def resolve_over_canonical_deals(
    conn: Any,
    *,
    tenant_id: str,
    user_id: str | None = None,
    fingerprint: Any,
) -> Any:
    """Run ``DealResolver`` against the canonical store inside one bound transaction."""
    from domain.deal_resolution.candidate_finder import CandidateFinder
    from domain.deal_resolution.resolver import DealResolver

    actor = ActorContext(tenant_id=tenant_id, user_id=user_id or None, actor_type="USER") if user_id else None
    async with conn.transaction():
        if actor is not None:
            await bind_asyncpg_connection(conn, actor)
        resolver = DealResolver(CandidateFinder(CanonicalDealStore(conn, tenant_id=tenant_id, user_id=user_id)))
        return await resolver.resolve(fingerprint)

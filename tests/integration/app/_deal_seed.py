"""Seed helpers for the P45 deal/workflow integration tests.

The tenant and user are stable (upserted once) because audit records keep a FK
to the actor and are immutable; every run only adds a fresh property and deal.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID, uuid4

import asyncpg

TENANT_ID = UUID("0f0f0f0f-0000-4000-8000-000000000001")
USER_ID = UUID("0f0f0f0f-0000-4000-8000-000000000002")
OTHER_TENANT_ID = UUID("0f0f0f0f-0000-4000-8000-000000000003")
OTHER_USER_ID = UUID("0f0f0f0f-0000-4000-8000-000000000004")


async def seed_deal(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID = TENANT_ID,
    user_id: UUID = USER_ID,
    stage: str = "INITIATION",
    actual_closing_date: date | None = None,
) -> dict:
    prop_id, deal_id = uuid4(), uuid4()
    async with conn.transaction():
        await conn.execute(
            "SELECT app.bind_session($1, $2, 'SERVICE', 'seed')",
            str(tenant_id), str(user_id),
        )
        await conn.execute(
            "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
            "VALUES ($1, $2, 'AGENCY', 'ACTIVE') ON CONFLICT (tenant_id) DO NOTHING",
            str(tenant_id), f"P45 seed {tenant_id.hex[:6]}",
        )
        await conn.execute(
            "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
            "VALUES ($1, $2, 'Seed', 'User', true, true) ON CONFLICT (user_id) DO NOTHING",
            str(user_id), f"p45_{user_id.hex[:8]}@example.com",
        )
        await conn.execute(
            "INSERT INTO app.properties (property_id, tenant_id, cadastral_number, property_type, "
            "status, address_raw, address_parsed, total_area) "
            "VALUES ($1, $2, $3, 'APARTMENT', 'ACTIVE', 'Seed Address', '{}'::jsonb, 40.0)",
            str(prop_id), str(tenant_id), f"CAD-{prop_id.hex[:12]}",
        )
        await conn.execute(
            "INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage, property_id, "
            "lead_agent_id, transaction_price, actual_closing_date) "
            "VALUES ($1, $2, $3, $4, $5, $6, 1000000, $7::date)",
            str(deal_id), str(tenant_id), f"D-{deal_id.hex[:8]}", stage,
            str(prop_id), str(user_id), actual_closing_date,
        )
    return {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "deal_id": deal_id,
        "property_id": prop_id,
    }


async def cleanup_deal(conn: asyncpg.Connection, seed: dict) -> None:
    async with conn.transaction():
        await conn.execute(
            "SELECT app.bind_session($1, NULL, 'SERVICE', 'cleanup')", str(seed["tenant_id"])
        )
        await conn.execute(
            "DELETE FROM outbox.outbox_events WHERE aggregate_id = $1", str(seed["deal_id"])
        )
        await conn.execute("DELETE FROM app.deals WHERE deal_id = $1", str(seed["deal_id"]))
        await conn.execute(
            "DELETE FROM app.properties WHERE property_id = $1", str(seed["property_id"])
        )


async def read_deal(conn: asyncpg.Connection, seed: dict) -> asyncpg.Record | None:
    async with conn.transaction():
        await conn.execute(
            "SELECT app.bind_session($1, NULL, 'SERVICE', 'read')", str(seed["tenant_id"])
        )
        return await conn.fetchrow(
            "SELECT deal_stage, actual_closing_date FROM app.deals WHERE deal_id = $1",
            str(seed["deal_id"]),
        )


async def count_outbox(conn: asyncpg.Connection, seed: dict) -> int:
    async with conn.transaction():
        await conn.execute(
            "SELECT app.bind_session($1, NULL, 'SERVICE', 'read')", str(seed["tenant_id"])
        )
        return await conn.fetchval(
            "SELECT COUNT(*) FROM outbox.outbox_events WHERE aggregate_id = $1",
            str(seed["deal_id"]),
        )

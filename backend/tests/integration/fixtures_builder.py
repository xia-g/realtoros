"""Schema-driven fixture builder for disposable-PostgreSQL integration tests.

The disposable database is built from real migrations, so the builder asks the
catalog for required columns instead of hardcoding them. FK parents are inserted
first (companies → users → properties → deals), and constraint-valid enum values
are passed explicitly — nothing bypasses a FK or CHECK.
"""

from __future__ import annotations

import uuid

import datetime
import json

import sqlalchemy as sa

#: type → value for columns that are NOT NULL without a default
def _text(name: str) -> str:
    """Unique, format-safe text so UNIQUE constraints hold across seeded rows."""
    token = uuid.uuid4().hex[:12]
    if "email" in name:
        return f"u{token}@example.test"
    if name in ("name", "code", "key", "slug"):
        return f"n-{token}"
    return f"x-{token}"


_FILL = {
    "uuid": lambda: str(uuid.uuid4()),
    "text": lambda: "x",
    "character varying": lambda: "x",
    "integer": lambda: 0,
    "bigint": lambda: 0,
    "smallint": lambda: 0,
    "numeric": lambda: 0,
    "double precision": lambda: 0.0,
    "real": lambda: 0.0,
    "boolean": lambda: False,
    "jsonb": lambda: {},
    "json": lambda: {},
    "ARRAY": lambda: [],
    "USER-DEFINED": lambda: str(uuid.uuid4()),
    "date": lambda: datetime.date(2026, 1, 1),
    "timestamp with time zone": lambda: datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
    "timestamp without time zone": lambda: datetime.datetime(2026, 1, 1),
}

_PARENT_KEYS = ("organization_id", "org_id", "company_id")


async def _foreign_keys(conn, table: str):
    rows = await conn.execute(
        sa.text(
            """
            SELECT kcu.column_name AS local_column, ccu.table_name AS parent,
                   col.is_nullable AS is_nullable
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON kcu.constraint_name = tc.constraint_name
             AND kcu.table_schema = tc.table_schema
            JOIN information_schema.constraint_column_usage ccu
              ON ccu.constraint_name = tc.constraint_name
             AND ccu.table_schema = tc.table_schema
            JOIN information_schema.columns col
              ON col.table_schema = tc.table_schema
             AND col.table_name = tc.table_name
             AND col.column_name = kcu.column_name
            WHERE tc.constraint_type = 'FOREIGN KEY'
              AND tc.table_schema = 'public'
              AND tc.table_name = :t
            """
        ),
        {"t": table},
    )
    return [(local, parent, nullable) for local, parent, nullable in rows]


async def seed(conn, table: str, *, org_id=None, _seen=(), pk: str = "id", **overrides):
    """Insert one row satisfying every required column; returns its id.

    Foreign-key parents are seeded recursively (never bypassed): the disposable
    schema comes from real migrations, so the builder walks the same graph the
    application does.
    """
    rows = await conn.execute(
        sa.text(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=:t "
            "AND is_nullable='NO' AND column_default IS NULL"
        ),
        {"t": table},
    )
    # NOT NULL FK columns must be seeded even when they carry a default, otherwise
    # the row fails the constraint (e.g. users.role_id).
    for column, parent, nullable in await _foreign_keys(conn, table):
        if column in overrides or parent == table or parent in _seen:
            continue
        if nullable == "NO":
            overrides[column] = await seed(
                conn, parent, org_id=org_id, _seen=_seen + (table,)
            )

    values: dict[str, object] = {}
    for name, dtype in rows:
        if name in overrides:
            values[name] = overrides[name]
        elif org_id and name in _PARENT_KEYS:
            values[name] = org_id
        elif dtype in ("text", "character varying"):
            values[name] = _text(name)
        else:
            fill = _FILL.get(dtype)
            assert fill, f"no fixture value for {table}.{name} ({dtype})"
            values[name] = fill()

    # Explicit overrides for nullable columns must persist (e.g. deals.organization_id,
    # deals.status) — otherwise the row silently loses its tenant.
    values.update({k: v for k, v in overrides.items() if k not in values})

    if not values:
        row = await conn.execute(sa.text(f"INSERT INTO {table} DEFAULT VALUES RETURNING {pk}"))
        return str(row.scalar_one())

    cols = ", ".join(values)
    binds = ", ".join(f":{c}" for c in values)
    row = await conn.execute(
        sa.text(f"INSERT INTO {table} ({cols}) VALUES ({binds}) RETURNING {pk}"), values
    )
    return str(row.scalar_one())


async def build_tenant(conn, *, deal_title: str = "Deal"):
    """companies → users → properties → deals for one tenant.

    ``companies`` is the organisation identity (Gate C), not a separate
    ``organizations`` table — that table does not exist in this schema.
    """
    company = await seed(conn, "companies")
    # Gate C mapping: deals.organization_id references the compliance profile,
    # whose organization_id is the same identity as public.companies.id.
    await conn.execute(
        sa.text(
            "INSERT INTO compliance.organization_profiles "
            "(organization_id, name, entity_type, inn, tax_regime, has_employees, has_vat, "
            " region_code, region_system, reporting_period, settings, version, status, "
            " created_at, updated_at, created_by, updated_by, source) "
            "VALUES (CAST(:o AS uuid), 'Fixture Org', 'legal', :inn, 'usn_income', false, false, "
            " '', 'okato', 'yearly', '{}'::jsonb, 1, 'active', now(), now(), 'fixture', 'fixture', 'import') "
            "ON CONFLICT DO NOTHING"
        ),
        {"o": company, "inn": uuid.uuid4().hex[:12]},
    )
    role = await seed(conn, "roles")  # users.role_id is a FK
    user = await seed(
        conn,
        "users",
        org_id=company,
        role_id=role,
        email=f"u{uuid.uuid4().hex[:12]}@example.test",
        full_name="Fixture User",
    )
    prop = await seed(conn, "properties", deal_type="sale")
    deal = await seed(
        conn,
        "deals",
        deal_type="SALE_APARTMENT",
        property_id=prop,
        created_by=user,
        organization_id=company,
        title=deal_title,
        price=1_000_000,
        start_date=datetime.date(2026, 1, 1),
        status="initiated",  # ck_deal_status vocabulary
    )
    return {"company_id": company, "user_id": user, "property_id": prop, "deal_id": deal}

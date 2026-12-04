"""Real-PostgreSQL test — SQLAlchemySLAOverdueCandidateReader (canonical schema).

The reader used to select from an unqualified ``deal_slas`` joined to
``deals d ON d.id = ds.deal_id`` with lowercase ``d.status`` — none of which
exist in the canonical schema, so the overdue scan could never return a
candidate. This test seeds ``app.deal_slas`` / ``app.deals`` rows and checks:

- an overdue SLA on an open stage is returned;
- future deadlines, completed SLAs and closed deal stages are excluded;
- RLS keeps another tenant's SLA invisible;
- keyset pagination walks the candidates without repeats.
"""

from __future__ import annotations

import os
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.domains.deal.models import CLOSED_DEAL_STAGES
from backend.infrastructure.automation.sla_scan import SQLAlchemySLAOverdueCandidateReader
from backend.tests.integration.test_deal_knowledge_sync_postgres import (
    _async_dsn,
    _sync,
    _to_async,
)

@pytest.fixture(scope="function")
def pg_dsn():
    # Seeding public.tenants is admin-only (P0B); the runtime DSN cannot do it.
    # A missing admin DSN must fail, not skip: a silent skip would report
    # isolation and tenant-status filtering that was never checked.
    from backend.config import settings

    raw = os.environ.get("REALTOROS_E2E_DSN") or getattr(settings, "DATABASE_ADMIN_URL", "")
    assert raw, "DATABASE_ADMIN_URL is required to seed public.tenants"
    dsn = _sync(raw)
    try:
        import psycopg2

        conn = psycopg2.connect(dsn)
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('app.deal_slas')")
            if cur.fetchone()[0] is None:
                pytest.skip("canonical app.deal_slas not present")
    finally:
        conn.close()
    return dsn


@pytest.fixture
def seeded(pg_dsn):
    import psycopg2

    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    tenant_inactive = uuid.uuid4()
    user_id = uuid.uuid4()
    yesterday = date.today() - timedelta(days=2)
    tomorrow = date.today() + timedelta(days=2)
    rows: dict = {}

    admin = psycopg2.connect(pg_dsn)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute("SELECT set_config('app.current_actor_type', 'SERVICE', false)")
            for tid, status in (
                (tenant_a, "ACTIVE"),
                (tenant_b, "ACTIVE"),
                (tenant_inactive, "SUSPENDED"),
            ):
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)", (str(tid),)
                )
                cur.execute(
                    "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                    "VALUES (%s, %s, 'AGENCY', %s)",
                    (str(tid), f"SLA Reader Tenant {tid.hex[:8]}", status),
                )
            cur.execute(
                "INSERT INTO public.users (user_id, email, first_name, last_name) "
                "VALUES (%s, %s, 'Sla', 'Reader')",
                (str(user_id), f"sla-{user_id.hex[:8]}@example.test"),
            )

            def _bind(tid):
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)", (str(tid),)
                )

            def _deal(tenant_id, stage):
                deal_id, property_id = uuid.uuid4(), uuid.uuid4()
                _bind(tenant_id)
                cur.execute(
                    "INSERT INTO app.properties (property_id, tenant_id, property_type, "
                    "address_raw, address_parsed, total_area, status) "
                    "VALUES (%s, %s, 'APARTMENT', 'SLA street 1', '{}'::jsonb, 50.0, 'ACTIVE')",
                    (str(property_id), str(tenant_id)),
                )
                cur.execute(
                    "INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage, "
                    "property_id, lead_agent_id, transaction_price, created_by) "
                    "VALUES (%s, %s, %s, %s, %s, %s, 100, %s)",
                    (
                        str(deal_id),
                        str(tenant_id),
                        f"D-{deal_id.hex[:8]}",
                        stage,
                        str(property_id),
                        str(user_id),
                        str(user_id),
                    ),
                )
                return deal_id

            def _sla(tenant_id, deal_id, stage_key, due, status="pending"):
                sla_id = uuid.uuid4()
                _bind(tenant_id)
                cur.execute(
                    "INSERT INTO app.deal_slas (id, deal_id, tenant_id, stage_key, "
                    "sla_type, due_date, status) "
                    "VALUES (%s, %s, %s, %s, 'stage', %s, %s)",
                    (str(sla_id), str(deal_id), str(tenant_id), stage_key, due, status),
                )
                return sla_id

            rows["overdue"] = _sla(tenant_a, _deal(tenant_a, "INITIATION"), "S1", yesterday)
            rows["future"] = _sla(tenant_a, _deal(tenant_a, "VERIFICATION"), "S2", tomorrow)
            rows["completed_sla"] = _sla(
                tenant_a, _deal(tenant_a, "MORTGAGE"), "S3", yesterday, "completed"
            )
            for i, stage in enumerate(CLOSED_DEAL_STAGES):
                rows[f"closed_{stage}"] = _sla(
                    tenant_a, _deal(tenant_a, stage), f"S4-{i}", yesterday
                )
            rows["second_overdue"] = _sla(
                tenant_a, _deal(tenant_a, "CLOSING"), "S5", yesterday - timedelta(days=1)
            )
            rows["other_tenant"] = _sla(
                tenant_b, _deal(tenant_b, "INITIATION"), "S1", yesterday
            )
            # P0-C2 / W-2: a SUSPENDED tenant's overdue SLA must not be scanned —
            # otherwise the scan would push new ``sla.breached`` events into the
            # backlog the outbox claim predicate deliberately leaves untouched.
            rows["inactive_overdue"] = _sla(
                tenant_inactive, _deal(tenant_inactive, "INITIATION"), "S1", yesterday
            )

            # The reader runs as the runtime principal. ``tenants_self_select``
            # is granted to that NOBYPASSRLS role only (P0B), so an ad-hoc login
            # role would see zero tenants and silently exercise nothing.
    finally:
        admin.close()

    from backend.config import settings

    runtime_dsn = os.environ.get("DATABASE_URL") or getattr(settings, "DATABASE_URL", "")
    assert runtime_dsn, "DATABASE_URL (runtime DSN) is required to exercise tenant RLS"
    if "+asyncpg" not in runtime_dsn:
        runtime_dsn = _to_async(runtime_dsn)

    yield {
        **rows,
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "tenant_inactive": tenant_inactive,
        "role_dsn": runtime_dsn,
    }

    admin = psycopg2.connect(pg_dsn)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            for tid in (tenant_a, tenant_b, tenant_inactive):
                cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, false)", (str(tid),)
                )
                cur.execute(
                    "SELECT set_config('app.current_actor_type', 'SERVICE', false)"
                )
                cur.execute("DELETE FROM app.deal_slas WHERE tenant_id = %s", (str(tid),))
                cur.execute("DELETE FROM app.deals WHERE tenant_id = %s", (str(tid),))
                cur.execute(
                    "DELETE FROM app.properties WHERE tenant_id = %s", (str(tid),)
                )
                cur.execute("DELETE FROM public.tenants WHERE tenant_id = %s", (str(tid),))
            cur.execute("DELETE FROM public.users WHERE user_id = %s", (str(user_id),))
    finally:
        admin.close()


@pytest_asyncio.fixture
async def maker(seeded):
    engine = create_async_engine(seeded["role_dsn"])
    yield async_sessionmaker(bind=engine, expire_on_commit=False)
    await engine.dispose()


async def _bound(maker, tenant_id) -> AsyncSession:
    session = maker()
    await session.execute(
        text("SELECT app.bind_session(CAST(:t AS uuid), NULL, 'SERVICE', 'sla-test')"),
        {"t": str(tenant_id)},
    )
    return session


async def _candidates(seeded, maker, tenant_id, limit=50, cursor=None):
    session = await _bound(maker, tenant_id)
    try:
        return await SQLAlchemySLAOverdueCandidateReader(
            session
        ).find_overdue_candidates(before=date.today(), limit=limit, cursor=cursor)
    finally:
        await session.close()


async def test_reader_returns_only_overdue_open_stage_sla(seeded, maker):
    page = await _candidates(seeded, maker, seeded["tenant_a"])
    ids = {c.sla_id for c in page.candidates}
    assert ids == {seeded["overdue"], seeded["second_overdue"]}
    assert page.next_cursor is None


async def test_inactive_tenant_sla_is_not_scanned(seeded, maker):
    """P0-C2 / W-2: a SUSPENDED tenant's overdue SLA yields no breach candidate."""
    page = await _candidates(seeded, maker, seeded["tenant_inactive"])
    assert seeded["inactive_overdue"] not in {c.sla_id for c in page.candidates}
    assert page.candidates == ()


async def test_reader_paginates_without_repeats(seeded, maker):
    first = await _candidates(seeded, maker, seeded["tenant_a"], limit=1)
    assert len(first.candidates) == 1
    assert first.next_cursor is not None
    second = await _candidates(
        seeded, maker, seeded["tenant_a"], limit=1, cursor=first.next_cursor
    )
    assert len(second.candidates) == 1
    assert second.candidates[0].sla_id != first.candidates[0].sla_id


@pytest.mark.parametrize("stage", CLOSED_DEAL_STAGES)
async def test_closed_stage_deal_is_excluded_from_scan(seeded, maker, stage):
    page = await _candidates(seeded, maker, seeded["tenant_a"])
    ids = {c.sla_id for c in page.candidates}
    assert seeded[f"closed_{stage}"] not in ids

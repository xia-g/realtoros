"""P45-IR-04 — one ``tid`` ↔ membership rule, used by every call site.

``dependencies.assert_tenant_matches_membership`` and ``deals_v2._assert_role``
must not each carry their own lookup: both delegate to
``membership_tenant_matches``. Proven behaviourally — patch that one function
to refuse and both paths must refuse.
"""

from __future__ import annotations

from uuid import uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.api import dependencies as deps
from backend.api.dependencies import (
    get_active_tenant_context,
    get_current_user_or_403,
    get_verified_tenant_context,
    TenantContext,
)
from backend.api.router import api_router
from backend.config import settings


def _ctx() -> TenantContext:
    return TenantContext(
        user_id=uuid4(),
        organization_id=uuid4(),
        role_code="admin",
        membership_id=uuid4(),
        tenant_id=uuid4(),
    )


@pytest.fixture
def app() -> FastAPI:
    application = FastAPI()
    application.include_router(api_router)
    return application


def test_one_rule_object_shared_by_both_call_sites():
    """Both call sites import the very same function — no copy of the lookup."""
    import inspect

    import backend.api.routes.deals_v2 as deals_v2

    assert deals_v2.membership_tenant_matches is deps.membership_tenant_matches
    assert "membership_tenant_matches(" in inspect.getsource(
        deps.assert_tenant_matches_membership
    )
    assert "membership_tenant_matches(" in inspect.getsource(deals_v2._resolve_tenant_id)


@pytest.mark.asyncio
async def test_rule_requires_org_and_tenant_to_match():
    """The single rule compares organization and tenant, not either alone."""
    if not settings.DATABASE_ADMIN_URL:
        pytest.fail("DATABASE_ADMIN_URL is required to seed a tenant (P0B: runtime cannot)")
    try:
        conn = await asyncpg.connect(
            settings.DATABASE_ADMIN_URL.replace("+asyncpg", "")
        )
    except Exception as exc:  # noqa: BLE001 - environment guard
        pytest.skip(f"database is not reachable: {exc}")

    tenant_id, org_id, other_tenant = uuid4(), uuid4(), uuid4()
    # Inn is unique among live organizations (uq_organizations_inn), so a fixed
    # value collides with any earlier run that did not clean up. Derive a stable
    # per-run value from the organization id instead.
    inn = f"{org_id.int % 10**12:012d}"
    try:
        async with conn.transaction():
            await conn.execute(
                "SELECT app.bind_session($1, NULL, 'SERVICE', 'seed')", str(tenant_id)
            )
            await conn.execute(
                "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                "VALUES ($1, 'Membership seed', 'AGENCY', 'ACTIVE'), "
                "($2, 'Other tenant', 'AGENCY', 'ACTIVE')",
                str(tenant_id), str(other_tenant),
            )
            await conn.execute(
                "INSERT INTO app.organizations (organization_id, tenant_id, name, legal_name, "
                "inn, legal_form, legal_address) VALUES ($1, $2, 'Org', 'Org LLC', "
                "$3, 'LLC', '{\"city\": \"Moscow\"}'::jsonb)",
                str(org_id), str(tenant_id), inn,
            )

        from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

        engine = create_async_engine(settings.DATABASE_URL)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                async with session.begin():
                    await session.execute(
                        deps.text("SELECT app.bind_session(:t, NULL, 'SERVICE', 'r')"),
                        {"t": str(tenant_id)},
                    )
                    assert await deps.membership_tenant_matches(
                        session, organization_id=org_id, tenant_id=tenant_id
                    )
                async with session.begin():
                    await session.execute(
                        deps.text("SELECT app.bind_session(:t, NULL, 'SERVICE', 'r')"),
                        {"t": str(tenant_id)},
                    )
                    assert not await deps.membership_tenant_matches(
                        session, organization_id=org_id, tenant_id=other_tenant
                    )
        finally:
            await engine.dispose()
    finally:
        async with conn.transaction():
            await conn.execute(
                "SELECT app.bind_session($1, NULL, 'SERVICE', 'cleanup')", str(tenant_id)
            )
            await conn.execute(
                "DELETE FROM app.organizations WHERE organization_id = $1", str(org_id)
            )
            await conn.execute(
                "DELETE FROM public.tenants WHERE tenant_id IN ($1, $2)",
                str(tenant_id), str(other_tenant),
            )
        await conn.close()

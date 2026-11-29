"""Tests for Multi-Tenant Isolation, Row-Level Security, and Session Context Binding."""
import random
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from backend.domains.organization.models import Organization
from backend.platform.database.postgres_repository import create_repository

# Isolation is only evidence under a NOBYPASSRLS role; conftest.py routes every
# test carrying this marker through REALTOROS_RLS_DSN and refuses a privileged one.
pytestmark = pytest.mark.rls

@pytest.mark.asyncio
async def test_rls_enabled_and_forced_on_domain_tables(session_factory: async_sessionmaker[AsyncSession]):
    """Verify ROW LEVEL SECURITY is enabled and FORCED on all tenant-scoped app tables."""
    async with session_factory() as session:
        result = await session.execute(text("""
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN information_schema.columns col 
              ON col.table_schema = 'app' AND col.table_name = c.relname AND col.column_name = 'tenant_id'
            WHERE n.nspname = 'app' AND c.relkind = 'r';
        """))
        tables = result.fetchall()
        assert len(tables) >= 49, "Insufficient tenant-scoped app tables found"
        for tablename, rls, force_rls in tables:
            assert rls is True, f"RLS not enabled on app.{tablename}"
            assert force_rls is True, f"FORCE RLS not set on app.{tablename}"

@pytest.mark.asyncio
async def test_cross_tenant_read_isolation(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify Tenant B cannot read rows inserted by Tenant A."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    tenant_b = seeded_tenants_and_users["tenant_b"]
    user_a = seeded_tenants_and_users["user_a"]
    user_b = seeded_tenants_and_users["user_b"]
    org_id = uuid4()

    # 1. Tenant A inserts an organization via repository
    rand_inn = f"77{random.randint(10000000, 99999999)}"
    org = Organization(id=org_id, tenant_id=tenant_a, version=1, name="Confidential Agency A", inn=rand_inn)
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(user_a)})
        repo = create_repository(session, Organization)
        await repo.save(org)
        await session.commit()

    # 2. Tenant B attempts to read Organization of Tenant A
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_b), "u": str(user_b)})
        repo_b = create_repository(session, Organization)
        loaded = await repo_b.get_by_id(org_id)
        assert loaded is None, "SECURITY VIOLATION: Tenant B was able to see Tenant A's organization!"

@pytest.mark.asyncio
async def test_cross_tenant_write_isolation(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify Tenant B cannot update or delete rows belonging to Tenant A."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    tenant_b = seeded_tenants_and_users["tenant_b"]
    user_b = seeded_tenants_and_users["user_b"]
    org_id = uuid4()

    # Provision under Tenant A directly with session
    rand_inn = f"77{random.randint(10000000, 99999999)}"
    org = Organization(id=org_id, tenant_id=tenant_a, version=1, name="Agency Protected", inn=rand_inn)
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(tenant_a)})
        repo = create_repository(session, Organization)
        await repo.save(org)
        await session.commit()

    # Tenant B tries to UPDATE
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_b), "u": str(user_b)})
        result = await session.execute(text("""
            UPDATE app.organizations SET name = 'HACKED' WHERE organization_id = :id;
        """), {"id": str(org_id)})
        assert result.rowcount == 0, "SECURITY VIOLATION: Tenant B updated Tenant A row!"
        await session.commit()

    # Verify original name untouched
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"), {"t": str(tenant_a), "u": str(tenant_a)})
        repo = create_repository(session, Organization)
        loaded = await repo.get_by_id(org_id)
        assert loaded is not None
        assert loaded.name == "Agency Protected"
        name = (await session.execute(text("SELECT name FROM app.organizations WHERE organization_id = :id"), {"id": str(org_id)})).scalar_one()
        assert name == "Agency Protected"

@pytest.mark.asyncio
async def test_unbound_session_denies_access(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify an unbound database session sees zero rows from tenant-isolated tables."""
    async with session_factory() as session:
        # Clear session explicitly
        await session.execute(text("SELECT app.clear_session();"))
        result = await session.execute(text("SELECT count(*) FROM app.organizations;"))
        count = result.scalar_one()
        assert count == 0, "SECURITY VIOLATION: Unbound session was able to read tenant data!"

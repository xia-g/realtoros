"""Tests for Canonical Database Schema: relations, extensions, constraints, and partitions."""
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

@pytest.mark.asyncio
async def test_canonical_extensions_installed(session_factory: async_sessionmaker[AsyncSession]):
    """Verify required canonical PostgreSQL extensions are installed."""
    async with session_factory() as session:
        result = await session.execute(text("SELECT extname FROM pg_extension;"))
        extensions = {row[0] for row in result.fetchall()}
        assert "uuid-ossp" in extensions or "pgcrypto" in extensions, "UUID generation extension missing"
        assert "pgcrypto" in extensions, "pgcrypto extension missing"
        assert "vector" in extensions, "vector (pgvector) extension missing"

@pytest.mark.asyncio
async def test_canonical_schemas_exist(session_factory: async_sessionmaker[AsyncSession]):
    """Verify target canonical namespaces exist."""
    async with session_factory() as session:
        result = await session.execute(text("""
            SELECT schema_name FROM information_schema.schemata
            WHERE schema_name IN ('app', 'audit', 'outbox', 'analytics', 'public');
        """))
        schemas = {row[0] for row in result.fetchall()}
        assert {"app", "audit", "outbox", "analytics", "public"}.issubset(schemas)

@pytest.mark.asyncio
async def test_canonical_relations_count(session_factory: async_sessionmaker[AsyncSession]):
    """Verify the physical relations count in the bootstrapped schema matches canonical architecture."""
    async with session_factory() as session:
        # Check tables across target schemas
        result = await session.execute(text("""
            SELECT schemaname, count(*)
            FROM pg_tables
            WHERE schemaname IN ('app', 'audit', 'outbox', 'analytics', 'public')
            GROUP BY schemaname;
        """))
        counts = dict(result.fetchall())
        assert counts.get("app", 0) >= 49, f"Expected at least 49 app tables, found {counts.get('app')}"
        assert counts.get("audit", 0) >= 4, f"Expected partitioned audit tables, found {counts.get('audit')}"
        assert counts.get("outbox", 0) >= 5, f"Expected partitioned outbox tables, found {counts.get('outbox')}"
        assert counts.get("public", 0) >= 2, f"Expected public tables (tenants, users), found {counts.get('public')}"

@pytest.mark.asyncio
async def test_audit_partitions_exist(session_factory: async_sessionmaker[AsyncSession]):
    """Verify quarterly audit partitions are configured."""
    async with session_factory() as session:
        result = await session.execute(text("""
            SELECT tablename FROM pg_tables
            WHERE schemaname = 'audit' AND (tablename LIKE 'audit_records_y%' OR tablename = 'audit_records_default')
            ORDER BY tablename;
        """))
        partitions = [row[0] for row in result.fetchall()]
        assert len(partitions) >= 3, f"Expected at least 3 audit partitions, found {partitions}"

@pytest.mark.asyncio
async def test_outbox_partitions_exist(session_factory: async_sessionmaker[AsyncSession]):
    """Verify monthly outbox partitions are configured."""
    async with session_factory() as session:
        result = await session.execute(text("""
            SELECT tablename FROM pg_tables
            WHERE schemaname = 'outbox' AND tablename LIKE 'outbox_events_y%'
            ORDER BY tablename;
        """))
        partitions = [row[0] for row in result.fetchall()]
        assert len(partitions) >= 4, f"Expected at least 4 monthly partitions, found {partitions}"

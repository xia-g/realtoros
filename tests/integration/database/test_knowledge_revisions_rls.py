"""F8 knowledge_revisions — target schema and tenant isolation (096).

The table used to exist only as a lazy ``CREATE TABLE IF NOT EXISTS`` inside the
persistence layer, without a tenant column: isolation depended on every caller
adding ``metadata->>'organization_id'`` to the WHERE clause. These tests pin the
migration 096 contract instead: tenant ownership, FORCE RLS, fail-closed writes
and the per-document revision-number uniqueness the reader table always declared.
"""
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Isolation is only evidence under a NOBYPASSRLS role; conftest.py routes every
# test carrying this marker through REALTOROS_RLS_DSN and refuses a privileged one.
pytestmark = pytest.mark.rls


async def _bind_tenant(conn, tenant_id) -> None:
    await conn.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, false)"),
        {"tid": str(tenant_id)},
    )


async def _insert_revision(conn, *, tenant_id, document_id, revision_number=1) -> str:
    revision_id = f"rev-{uuid4()}"
    await conn.execute(
        text(
            """
            INSERT INTO public.knowledge_revisions
                (revision_id, tenant_id, revision_number, source_document_id,
                 created_at, snapshot_graph, metadata)
            VALUES
                (:revision_id, :tenant_id, :revision_number, :document_id,
                 (now() AT TIME ZONE 'utc'), '{}'::jsonb, '{}'::jsonb)
            """
        ),
        {
            "revision_id": revision_id,
            "tenant_id": str(tenant_id),
            "revision_number": revision_number,
            "document_id": str(document_id),
        },
    )
    return revision_id


@pytest.mark.asyncio
async def test_target_table_has_tenant_ownership_and_forced_rls(pg_engine):
    """096 defines tenant_id NOT NULL with FORCE RLS, not a metadata-only scope."""
    async with pg_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    SELECT c.relrowsecurity, c.relforcerowsecurity,
                           a.attnotnull
                      FROM pg_class c
                      JOIN pg_namespace n ON n.oid = c.relnamespace
                      JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id'
                     WHERE n.nspname = 'public' AND c.relname = 'knowledge_revisions'
                    """
                )
            )
        ).one_or_none()

    assert row is not None, "public.knowledge_revisions is missing: apply backend/migrations/ddl/096_knowledge_revisions.sql"
    assert row.relrowsecurity is True, "RLS is not enabled on public.knowledge_revisions"
    assert row.relforcerowsecurity is True, "RLS is not FORCED on public.knowledge_revisions"
    assert row.attnotnull is True, "tenant_id must be NOT NULL: an unowned revision cannot be isolated"


@pytest.mark.asyncio
async def test_unbound_writer_fails_instead_of_writing_an_unowned_row(pg_engine):
    """Without a bound tenant the DEFAULT yields NULL and NOT NULL rejects the insert."""
    async with pg_engine.connect() as conn:
        await conn.execute(text("SELECT set_config('app.current_tenant_id', '', false)"))
        with pytest.raises((IntegrityError, DBAPIError)) as excinfo:
            await conn.execute(
                text(
                    """
                    INSERT INTO public.knowledge_revisions
                        (revision_id, revision_number, source_document_id, created_at)
                    VALUES (:revision_id, 1, :document_id, (now() AT TIME ZONE 'utc'))
                    """
                ),
                {"revision_id": f"rev-{uuid4()}", "document_id": str(uuid4())},
            )
        # Both rejections are correct and both are fail-closed: the DEFAULT yields
        # NULL (NOT NULL violation) and WITH CHECK refuses an unbound row
        # (row-level security policy). Which one fires depends on evaluation order.
        message = str(excinfo.value).lower()
        assert "tenant_id" in message or "row-level security" in message


@pytest.mark.asyncio
async def test_revision_is_invisible_to_another_tenant(pg_engine, seeded_tenants_and_users):
    """A revision written under tenant A is not readable under tenant B."""
    seeded = seeded_tenants_and_users
    document_id = uuid4()

    async with pg_engine.connect() as conn:
        await _bind_tenant(conn, seeded["tenant_a"])
        revision_id = await _insert_revision(
            conn, tenant_id=seeded["tenant_a"], document_id=document_id
        )

        await _bind_tenant(conn, seeded["tenant_a"])
        own = (
            await conn.execute(
                text("SELECT count(*) FROM public.knowledge_revisions WHERE revision_id = :rid"),
                {"rid": revision_id},
            )
        ).scalar_one()
        assert own == 1

        await _bind_tenant(conn, seeded["tenant_b"])
        foreign = (
            await conn.execute(
                text("SELECT count(*) FROM public.knowledge_revisions WHERE revision_id = :rid"),
                {"rid": revision_id},
            )
        ).scalar_one()
        assert foreign == 0


@pytest.mark.asyncio
async def test_runtime_cannot_update_a_stored_revision(pg_engine, seeded_tenants_and_users):
    """The runtime role has no UPDATE: a stored revision cannot be rewritten.

    Attempting it fails with SQLSTATE 42501 (insufficient_privilege) — both for
    the row's own tenant and for a foreign tenant. There is no ON CONFLICT
    DO UPDATE path: a stored revision is immutable.
    """
    seeded = seeded_tenants_and_users
    document_id = uuid4()

    async with pg_engine.connect() as conn:
        await _bind_tenant(conn, seeded["tenant_a"])
        revision_id = await _insert_revision(
            conn, tenant_id=seeded["tenant_a"], document_id=document_id
        )
        await conn.commit()

    for tenant in (seeded["tenant_b"], seeded["tenant_a"]):
        async with pg_engine.connect() as conn:
            await _bind_tenant(conn, tenant)
            with pytest.raises(DBAPIError) as exc:
                await conn.execute(
                    text(
                        """
                        UPDATE public.knowledge_revisions
                           SET revision_number = 99
                         WHERE revision_id = :rid
                        """
                    ),
                    {"rid": revision_id},
                )
            assert exc.value.orig.sqlstate == "42501", (
                "UPDATE must be refused by privileges, not silently by RLS"
            )
            await conn.rollback()

    async with pg_engine.connect() as conn:
        await _bind_tenant(conn, seeded["tenant_a"])
        stored = (
            await conn.execute(
                text(
                    "SELECT revision_number FROM public.knowledge_revisions "
                    "WHERE revision_id = :rid"
                ),
                {"rid": revision_id},
            )
        ).scalar_one()
    assert stored == 1, "a stored revision changed"


@pytest.mark.asyncio
async def test_repeat_insert_does_not_change_stored_content(pg_engine, seeded_tenants_and_users):
    """Re-writing the same revision_id is a no-op: ON CONFLICT DO NOTHING.

    The stored row keeps its content; the writer compares content afterwards
    and raises a conflict error instead of mutating the revision.
    """
    seeded = seeded_tenants_and_users
    document_id = uuid4()

    async with pg_engine.connect() as conn:
        await _bind_tenant(conn, seeded["tenant_a"])
        revision_id = await _insert_revision(
            conn, tenant_id=seeded["tenant_a"], document_id=document_id
        )
        await conn.commit()

    async with pg_engine.connect() as conn:
        await _bind_tenant(conn, seeded["tenant_a"])
        result = await conn.execute(
            text(
                """
                INSERT INTO public.knowledge_revisions
                    (revision_id, tenant_id, revision_number, source_document_id,
                     created_at, snapshot_graph, metadata)
                VALUES
                    (:revision_id, :tenant_id, 7, :document_id,
                     (now() AT TIME ZONE 'utc'), '{"nodes": []}'::jsonb,
                     '{"reason": "rewrite"}'::jsonb)
                ON CONFLICT (revision_id) DO NOTHING
                """
            ),
            {
                "revision_id": revision_id,
                "tenant_id": str(seeded["tenant_a"]),
                "document_id": str(document_id),
            },
        )
        assert result.rowcount == 0, "ON CONFLICT DO NOTHING rewrote the revision"
        await conn.commit()

    async with pg_engine.connect() as conn:
        await _bind_tenant(conn, seeded["tenant_a"])
        row = (
            await conn.execute(
                text(
                    "SELECT revision_number, metadata FROM public.knowledge_revisions "
                    "WHERE revision_id = :rid"
                ),
                {"rid": revision_id},
            )
        ).mappings().one()
    assert row["revision_number"] == 1
    assert row["metadata"] == {}, "stored metadata was rewritten"


@pytest.mark.asyncio
async def test_runtime_effective_privileges_are_select_insert_only(pg_engine):
    """096 grants SELECT/INSERT on knowledge_revisions and nothing else."""
    async with pg_engine.connect() as conn:
        privileges = (
            await conn.execute(
                text(
                    """
                    SELECT has_table_privilege(current_user, 'public.knowledge_revisions', 'SELECT') AS can_select,
                           has_table_privilege(current_user, 'public.knowledge_revisions', 'INSERT') AS can_insert,
                           has_table_privilege(current_user, 'public.knowledge_revisions', 'UPDATE') AS can_update,
                           has_table_privilege(current_user, 'public.knowledge_revisions', 'DELETE') AS can_delete,
                           has_table_privilege(current_user, 'public.knowledge_revisions', 'TRUNCATE') AS can_truncate,
                           has_table_privilege(current_user, 'public.knowledge_revisions', 'REFERENCES') AS can_reference,
                           has_table_privilege(current_user, 'public.knowledge_revisions', 'TRIGGER') AS can_trigger
                    """
                )
            )
        ).mappings().one()
    assert privileges["can_select"] is True
    assert privileges["can_insert"] is True
    for denied in ("can_update", "can_delete", "can_truncate", "can_reference", "can_trigger"):
        assert privileges[denied] is False, f"runtime role must not have {denied}"


@pytest.mark.asyncio
async def test_revision_number_is_unique_per_document(pg_engine, seeded_tenants_and_users):
    """uq_knowledge_revisions_tenant_source_revision scopes uniqueness to tenant."""
    seeded = seeded_tenants_and_users
    document_id = uuid4()

    async with pg_engine.connect() as conn:
        constraint = (
            await conn.execute(
                text(
                    """
                    SELECT pg_get_constraintdef(oid) AS definition
                      FROM pg_constraint
                     WHERE conrelid = 'public.knowledge_revisions'::regclass
                       AND conname = 'uq_knowledge_revisions_tenant_source_revision'
                    """
                )
            )
        ).scalar_one_or_none()
    assert constraint is not None, "tenant-scoped uniqueness constraint is missing"
    assert "tenant_id" in constraint

    async with pg_engine.connect() as conn:
        await _bind_tenant(conn, seeded["tenant_a"])
        await _insert_revision(conn, tenant_id=seeded["tenant_a"], document_id=document_id)
        with pytest.raises(IntegrityError):
            await _insert_revision(conn, tenant_id=seeded["tenant_a"], document_id=document_id)
        await conn.rollback()

    # The same document number under another tenant is a different document.
    async with pg_engine.connect() as conn:
        await _bind_tenant(conn, seeded["tenant_b"])
        await _insert_revision(conn, tenant_id=seeded["tenant_b"], document_id=document_id)

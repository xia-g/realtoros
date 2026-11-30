"""Tests for 4-Layer Audit Immutability and Automatic Mutation Tracking."""
import random
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from backend.domains.organization.models import Organization
from backend.platform.database.postgres_repository import create_repository
from backend.platform.database.postgres_uow import PostgresUnitOfWork

@pytest.mark.asyncio
async def test_audit_records_automatically_generated(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Verify app.fn_audit_entity_changes() trigger records audit rows for entity mutations."""
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    org_id = uuid4()
    rand_inn = f"77{random.randint(10000000, 99999999)}"

    # Insert Organization via UOW as USER
    async with PostgresUnitOfWork(session_factory=session_factory, tenant_id=tenant_a, user_id=user_a, actor_type="USER") as uow:
        repo = create_repository(uow.session, Organization)
        await repo.save(Organization(id=org_id, tenant_id=tenant_a, version=1, name="Audited Agency", inn=rand_inn))
        await uow.commit()

    # Verify audit entry recorded
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        rows = (await session.execute(text("""
            SELECT audit_record_id, tenant_id, actor_user_id, actor_type, action_type, entity_type, entity_id
            FROM audit.audit_records
            WHERE entity_id = :id;
        """), {"id": str(org_id)})).mappings().all()

        assert len(rows) >= 1, "Expected audit trigger to generate audit record"
        rec = rows[0]
        assert rec["tenant_id"] == tenant_a
        assert rec["actor_user_id"] == user_a
        assert rec["actor_type"] == "USER"
        assert rec["entity_type"] == "organizations"
        assert rec["action_type"] in ("INSERT", "UPDATE")

@pytest.mark.asyncio
async def test_audit_record_immutability_trigger_raises_42501(
    privileged_session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Layer 1, trigger: a visible row cannot be tampered with.

    ``audit.fn_prevent_audit_tampering`` raises ``insufficient_privilege`` (42501)
    before any row is touched. This path is only reachable from a session that can
    see the row, i.e. a privileged one — under RLS the UPDATE matches no rows and
    the trigger never fires (proven by the RLS scenario below).
    """
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    org_id = uuid4()
    rand_inn = f"77{random.randint(10000000, 99999999)}"

    # Generate an audit row deterministically
    async with PostgresUnitOfWork(session_factory=privileged_session_factory, tenant_id=tenant_a, user_id=user_a, actor_type="USER") as uow:
        repo = create_repository(uow.session, Organization)
        await repo.save(Organization(id=org_id, tenant_id=tenant_a, version=1, name="Tamper Test Agency", inn=rand_inn))
        await uow.commit()

    async with privileged_session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        rows = (await session.execute(text("""
            SELECT audit_record_id, recorded_at, action_type FROM audit.audit_records WHERE entity_id = :id;
        """), {"id": str(org_id)})).mappings().all()
        assert len(rows) >= 1

        target = rows[0]
        rec_id = target["audit_record_id"]
        rec_at = target["recorded_at"]
        orig_action = target["action_type"]

    # Attempt UPDATE: the tamper trigger must refuse it with insufficient_privilege.
    async with privileged_session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        with pytest.raises(DBAPIError) as update_error:
            await session.execute(text("""
                UPDATE audit.audit_records SET action_type = 'TAMPERED'
                WHERE audit_record_id = :id AND recorded_at = :rec_at;
            """), {"id": str(rec_id), "rec_at": rec_at})
        await session.rollback()

    assert _sqlstate(update_error.value) == "42501", (
        f"audit UPDATE must be rejected with SQLSTATE 42501, got {update_error.value!r}"
    )
    assert "INV-070" in str(update_error.value)

    # Attempt DELETE: refused the same way.
    async with privileged_session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        with pytest.raises(DBAPIError) as delete_error:
            await session.execute(text("""
                DELETE FROM audit.audit_records
                WHERE audit_record_id = :id AND recorded_at = :rec_at;
            """), {"id": str(rec_id), "rec_at": rec_at})
        await session.rollback()

    assert _sqlstate(delete_error.value) == "42501", (
        f"audit DELETE must be rejected with SQLSTATE 42501, got {delete_error.value!r}"
    )

    # The record must be byte-identical after both attempts.
    async with privileged_session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        after = (await session.execute(text("""
            SELECT action_type, recorded_at FROM audit.audit_records
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})).mappings().one()
        assert after["action_type"] == orig_action
        assert after["recorded_at"] == rec_at


@pytest.mark.rls
@pytest.mark.asyncio
async def test_audit_record_immutability_rls_affects_zero_rows(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Layer 2, RLS: an UPDATE/DELETE that RLS filters out changes nothing.

    Under a NOBYPASSRLS role the tamper attempt is settled by row-level security
    before the trigger is reached, so PostgreSQL reports no error and returns
    rowcount 0. That is the documented outcome of a restrictive policy over a
    command with no permissive policy: zero rows, never a permission grant. The
    contract is measured by the rowcount and by re-reading the record — an absent
    exception must not be read as an allowed mutation.
    """
    tenant_a = seeded_tenants_and_users["tenant_a"]
    tenant_b = seeded_tenants_and_users["tenant_b"]
    user_a = seeded_tenants_and_users["user_a"]
    user_b = seeded_tenants_and_users["user_b"]
    org_id = uuid4()
    rand_inn = f"77{random.randint(10000000, 99999999)}"

    async with PostgresUnitOfWork(session_factory=session_factory, tenant_id=tenant_a, user_id=user_a, actor_type="USER") as uow:
        repo = create_repository(uow.session, Organization)
        await repo.save(Organization(id=org_id, tenant_id=tenant_a, version=1, name="RLS Tamper Test Agency", inn=rand_inn))
        await uow.commit()

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        target = (await session.execute(text("""
            SELECT audit_record_id, recorded_at, action_type FROM audit.audit_records WHERE entity_id = :id;
        """), {"id": str(org_id)})).mappings().one()
        rec_id = target["audit_record_id"]
        rec_at = target["recorded_at"]
        orig_action = target["action_type"]

        # The row is visible to its own tenant: the zero-row result cannot be
        # explained by the row being hidden from the caller.
        visible = (await session.execute(text("""
            SELECT count(*) AS n FROM audit.audit_records
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})).scalar_one()
        assert visible == 1

        update_result = await session.execute(text("""
            UPDATE audit.audit_records SET action_type = 'TAMPERED'
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})
        assert update_result.rowcount == 0, "RLS must filter the UPDATE instead of mutating the record"

        delete_result = await session.execute(text("""
            DELETE FROM audit.audit_records
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})
        assert delete_result.rowcount == 0, "RLS must filter the DELETE instead of removing the record"
        await session.commit()

    # A foreign tenant sees nothing at all, and its attempt is equally inert.
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_b), "u": str(user_b)})
        cross_update = await session.execute(text("""
            UPDATE audit.audit_records SET action_type = 'TAMPERED'
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})
        assert cross_update.rowcount == 0
        await session.rollback()

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        after = (await session.execute(text("""
            SELECT action_type, recorded_at FROM audit.audit_records
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})).mappings().one()
        assert after["action_type"] == orig_action
        assert after["recorded_at"] == rec_at

        # Why rowcount is 0 rather than 42501: the table has no permissive policy
        # for UPDATE or DELETE, so both commands are filtered, not granted.
        commands = set((await session.execute(text("""
            SELECT DISTINCT cmd FROM pg_policies
            WHERE schemaname = 'audit' AND tablename = 'audit_records'
              AND permissive = 'PERMISSIVE';
        """))).scalars().all())
        assert "UPDATE" not in commands
        assert "DELETE" not in commands
        assert "ALL" not in commands


def _sqlstate(error: DBAPIError) -> str:
    """SQLSTATE of a DBAPI error, across the asyncpg wrapper's attributes."""
    orig = getattr(error, "orig", None)
    return str(getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None) or "")


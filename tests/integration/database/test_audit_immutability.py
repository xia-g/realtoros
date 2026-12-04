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
async def test_audit_record_immutability_runtime_denied_update_delete(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """Append-only contract: the runtime role cannot UPDATE or DELETE audit rows.

    PostgreSQL checks table privileges before row-level security, so a tamper
    attempt is rejected with ``insufficient_privilege`` (42501) rather than
    matching zero rows. The runtime role holds SELECT and INSERT on
    ``audit.audit_records`` and nothing else; SELECT is confined to the caller's
    tenant by RLS and INSERT is confined by the restrictive write check. The
    privileges themselves are asserted here, so a widened grant cannot make the
    test pass.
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

    # A foreign tenant reads nothing: the SELECT policy keeps rows in-tenant.
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        visible = (await session.execute(text("""
            SELECT count(*) AS n FROM audit.audit_records
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})).scalar_one()
        assert visible == 1, "the caller's own tenant must be able to read its audit rows"

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_b), "u": str(user_b)})
        foreign_visible = (await session.execute(text("""
            SELECT count(*) AS n FROM audit.audit_records WHERE audit_record_id = :id;
        """), {"id": str(rec_id)})).scalar_one()
        assert foreign_visible == 0, "audit rows must stay inside their tenant"

    # UPDATE and DELETE are refused by the privilege check, before RLS runs.
    async with session_factory() as session:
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

    async with session_factory() as session:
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

    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        after = (await session.execute(text("""
            SELECT action_type, recorded_at FROM audit.audit_records
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})).mappings().one()
        assert after["action_type"] == orig_action
        assert after["recorded_at"] == rec_at

        # The privileges are the contract: append-only, no UPDATE/DELETE granted.
        privileges = set((await session.execute(text("""
            SELECT privilege_type FROM information_schema.role_table_grants
            WHERE table_schema = 'audit' AND table_name = 'audit_records'
              AND grantee = current_user;
        """))).scalars().all())
        assert privileges == {"SELECT", "INSERT"}, (
            "runtime role must hold only SELECT and INSERT on audit.audit_records, "
            f"got {sorted(privileges)}"
        )

        state = (await session.execute(text("""
            SELECT c.relrowsecurity, c.relforcerowsecurity FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'audit' AND c.relname = 'audit_records';
        """))).mappings().one()
        assert state["relrowsecurity"] and state["relforcerowsecurity"], (
            "audit.audit_records must keep RLS and FORCE RLS enabled"
        )

    # INSERT is allowed only inside the caller's tenant (restrictive write check).
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_b), "u": str(user_b)})
        with pytest.raises(DBAPIError) as insert_error:
            await session.execute(text("""
                INSERT INTO audit.audit_records (tenant_id, action_type, entity_type, entity_id)
                VALUES (:tenant, 'UPDATE', 'organizations', :entity);
            """), {"tenant": str(tenant_a), "entity": str(org_id)})
        await session.rollback()
    assert _sqlstate(insert_error.value) == "42501", (
        f"a cross-tenant audit INSERT must be rejected with SQLSTATE 42501, got {insert_error.value!r}"
    )


def _sqlstate(error: DBAPIError) -> str:
    """SQLSTATE of a DBAPI error, across the asyncpg wrapper's attributes."""
    orig = getattr(error, "orig", None)
    return str(getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None) or "")


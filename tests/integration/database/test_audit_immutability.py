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
async def test_audit_record_immutability_enforced(
    session_factory: async_sessionmaker[AsyncSession],
    seeded_tenants_and_users: dict,
):
    """INV-070: tampering is rejected with SQLSTATE 42501 and the row stays unchanged.

    The invariant is "the mutation is refused and the audit record is not
    modified" — not a particular refusal mechanism such as ``rowcount == 0``.
    The canonical implementation is ``audit.fn_prevent_audit_tampering``, which
    raises ``insufficient_privilege`` (42501) before any row is touched. RLS as
    the second layer is proven separately, under a NOBYPASSRLS role.
    """
    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]
    org_id = uuid4()
    rand_inn = f"77{random.randint(10000000, 99999999)}"

    # Generate an audit row deterministically
    async with PostgresUnitOfWork(session_factory=session_factory, tenant_id=tenant_a, user_id=user_a, actor_type="USER") as uow:
        repo = create_repository(uow.session, Organization)
        await repo.save(Organization(id=org_id, tenant_id=tenant_a, version=1, name="Tamper Test Agency", inn=rand_inn))
        await uow.commit()

    async with session_factory() as session:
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
    assert "INV-070" in str(update_error.value)

    # Attempt DELETE: refused the same way.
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

    # The record must be byte-identical after both attempts.
    async with session_factory() as session:
        await session.execute(text("SELECT app.bind_session(:t, :u, 'USER')"), {"t": str(tenant_a), "u": str(user_a)})
        after = (await session.execute(text("""
            SELECT action_type, recorded_at FROM audit.audit_records
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})).mappings().one()
        assert after["action_type"] == orig_action
        assert after["recorded_at"] == rec_at


def _sqlstate(error: DBAPIError) -> str:
    """SQLSTATE of a DBAPI error, across the asyncpg wrapper's attributes."""
    orig = getattr(error, "orig", None)
    return str(getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None) or "")


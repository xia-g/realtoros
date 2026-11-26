"""Tests for 4-Layer Audit Immutability and Automatic Mutation Tracking."""
import random
from uuid import uuid4
import pytest
from sqlalchemy import text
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
    """Verify Layer 1 (RLS) and Layer 2 (Tamper trigger) completely reject updates/deletes to audit rows."""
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

        # Attempt UPDATE: must update 0 rows (RLS blocks UPDATE on append-only table)
        res = await session.execute(text("""
            UPDATE audit.audit_records SET action_type = 'TAMPERED'
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})
        assert res.rowcount == 0, "SECURITY BREACH: RLS allowed UPDATE on audit table!"

        # Attempt DELETE: must delete 0 rows
        del_res = await session.execute(text("""
            DELETE FROM audit.audit_records
            WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})
        assert del_res.rowcount == 0, "SECURITY BREACH: RLS allowed DELETE on audit table!"

        # Verify record in database remains 100% unaltered
        current_action = (await session.execute(text("""
            SELECT action_type FROM audit.audit_records WHERE audit_record_id = :id AND recorded_at = :rec_at;
        """), {"id": str(rec_id), "rec_at": rec_at})).scalar_one()
        assert current_action == orig_action

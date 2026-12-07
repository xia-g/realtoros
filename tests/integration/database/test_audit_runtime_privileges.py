"""Migration 107: the runtime role cannot modify audit rows.

Two independent lines of defence are checked here:

* privileges — the runtime role holds ``SELECT, INSERT`` only, so an UPDATE is
  rejected with 42501 before any row is touched;
* catalog — the parent table and every partition, plus the schema default ACL.
"""
import os
from urllib.parse import urlparse

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.asyncio

AUDIT_TABLE = "audit.audit_records"
ALLOWED = {"SELECT", "INSERT"}
FORBIDDEN = {"UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"}


def _runtime_role() -> str:
    dsn = os.environ.get("REALTOROS_RLS_DSN")
    if not dsn:
        pytest.fail("REALTOROS_RLS_DSN is not set; audit ACLs must be checked for the runtime role")
    return urlparse(dsn).username


async def _audit_relations(conn) -> list[str]:
    rows = await conn.execute(
        text(
            """
            SELECT c.oid::regclass::text
            FROM pg_class c
            WHERE c.oid = 'audit.audit_records'::regclass
            UNION
            SELECT i.inhrelid::regclass::text
            FROM pg_inherits i
            WHERE i.inhparent = 'audit.audit_records'::regclass
            ORDER BY 1
            """
        )
    )
    return [row[0] for row in rows]


async def _granted_privileges(conn, relation: str, role: str) -> set[str]:
    rows = await conn.execute(
        text(
            """
            SELECT a.privilege_type
            FROM pg_class c
            CROSS JOIN LATERAL aclexplode(c.relacl) AS a
            JOIN pg_roles r ON r.oid = a.grantee
            WHERE c.oid = CAST(:relation AS regclass) AND r.rolname = :role
            """
        ),
        {"relation": relation, "role": role},
    )
    return {row[0] for row in rows}


async def test_audit_relations_grant_only_select_and_insert(pg_engine) -> None:
    role = _runtime_role()
    async with pg_engine.connect() as conn:
        relations = await _audit_relations(conn)
        assert relations, "audit.audit_records is missing"
        for relation in relations:
            granted = await _granted_privileges(conn, relation, role)
            assert granted == ALLOWED, f"{relation}: {sorted(granted)}"


async def test_no_forbidden_privilege_on_any_audit_relation(pg_engine) -> None:
    role = _runtime_role()
    async with pg_engine.connect() as conn:
        for relation in await _audit_relations(conn):
            for privilege in FORBIDDEN:
                row = (
                    await conn.execute(
                        text(
                            "SELECT has_table_privilege(:role, CAST(:relation AS regclass), :privilege)"
                        ),
                        {"role": role, "relation": relation, "privilege": privilege},
                    )
                ).scalar_one()
                assert not row, f"{relation} still grants {privilege}"


async def test_audit_default_acl_has_no_write_privileges(pg_engine) -> None:
    role = _runtime_role()
    async with pg_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT a.privilege_type
                    FROM pg_default_acl d
                    CROSS JOIN LATERAL aclexplode(d.defaclacl) AS a
                    WHERE d.defaclnamespace = 'audit'::regnamespace
                      AND d.defaclobjtype = 'r'
                      AND a.grantee = (SELECT oid FROM pg_roles WHERE rolname = :role)
                    """
                ),
                {"role": role},
            )
        ).scalars()
        granted = {row for row in rows}
    assert not (granted & FORBIDDEN), f"audit default ACL still grants {sorted(granted & FORBIDDEN)}"


@pytest.mark.rls
async def test_runtime_cannot_update_audit(pg_engine) -> None:
    async with pg_engine.connect() as conn:
        with pytest.raises(DBAPIError) as exc:
            await conn.execute(text("UPDATE audit.audit_records SET old_values = old_values"))
        assert getattr(exc.value.orig, "sqlstate", None) == "42501", str(exc.value.orig)


@pytest.mark.rls
async def test_runtime_cannot_delete_audit(pg_engine) -> None:
    async with pg_engine.connect() as conn:
        with pytest.raises(DBAPIError) as exc:
            await conn.execute(text("DELETE FROM audit.audit_records"))
        assert getattr(exc.value.orig, "sqlstate", None) == "42501", str(exc.value.orig)


@pytest.mark.rls
async def test_runtime_cannot_truncate_audit(pg_engine) -> None:
    async with pg_engine.connect() as conn:
        with pytest.raises(DBAPIError) as exc:
            await conn.execute(text("TRUNCATE audit.audit_records"))
        assert getattr(exc.value.orig, "sqlstate", None) == "42501", str(exc.value.orig)

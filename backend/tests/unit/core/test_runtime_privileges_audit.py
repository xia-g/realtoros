"""WI 107: audit is append-only at the privilege level.

The row trigger alone is not a defence: with FORCE RLS and no UPDATE policy an
UPDATE matches zero rows, succeeds, and never fires the trigger. The privilege
must therefore be absent, and the migration that removes it must not grant
anything (DEC-BLK-SETTINGS-GRANTS).
"""
from pathlib import Path

from backend.scripts.init_runtime_privileges import (
    DEFAULT_SCHEMA_PRIVS,
    FORBIDDEN_SCHEMA_PRIVS,
    TABLE_PRIVS,
    forbidden_checks,
    table_privileges,
)

DDL = Path(__file__).resolve().parents[4] / "backend" / "migrations" / "ddl"
MIGRATION = DDL / "107_p0b_audit_runtime_privileges.sql"
ROLLBACK = DDL / "107_p0b_audit_runtime_privileges_rollback.sql"


def test_audit_records_is_append_only_for_runtime() -> None:
    assert table_privileges("audit", "audit_records") == ("SELECT", "INSERT")


def test_partitions_inherit_the_schema_rule() -> None:
    # Partitions carry their own ACL and are not named in NARROW_TABLE_PRIVS,
    # so the narrowing has to come from the schema.
    assert table_privileges("audit", "audit_records_2026_12") == ("SELECT", "INSERT")
    assert "UPDATE" not in table_privileges("audit", "audit_records_2026_12")


def test_other_schemas_keep_their_matrix() -> None:
    assert table_privileges("app", "deals") == TABLE_PRIVS
    assert table_privileges("public", "tenants") == ("SELECT",)


def test_default_acl_for_future_audit_tables_is_narrow() -> None:
    assert DEFAULT_SCHEMA_PRIVS["audit"] == ("SELECT", "INSERT")
    assert "UPDATE" not in DEFAULT_SCHEMA_PRIVS["audit"]
    assert "DELETE" not in DEFAULT_SCHEMA_PRIVS["audit"]


def test_analytics_default_acl_is_read_only() -> None:
    assert DEFAULT_SCHEMA_PRIVS["analytics"] == ("SELECT",)


def test_forbidden_checks_report_extra_audit_privileges() -> None:
    entries = set(forbidden_checks())
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
        assert ("table", "audit.audit_records", privilege) in entries


def test_schema_wide_prohibition_covers_partitions() -> None:
    assert set(FORBIDDEN_SCHEMA_PRIVS["audit"]) >= {"UPDATE", "DELETE", "TRUNCATE"}


def test_migration_only_narrows() -> None:
    import re

    sql = MIGRATION.read_text()
    code = "\n".join(
        line for line in sql.splitlines() if not line.strip().startswith("--")
    )
    assert "REVOKE UPDATE, DELETE, TRUNCATE" in code
    # DEC-BLK-SETTINGS-GRANTS: the positive set belongs to init_runtime_privileges.
    assert not re.search(
        r"\bGRANT\s+(SELECT|INSERT|UPDATE|DELETE|ALL|USAGE|EXECUTE)\b", code, re.I
    )


def test_migration_verifies_after_revoke() -> None:
    sql = MIGRATION.read_text()
    assert "has_table_privilege" in sql
    assert "pg_default_acl" in sql
    assert "RAISE EXCEPTION" in sql


def test_migration_checks_global_default_acl_too() -> None:
    """ALTER DEFAULT PRIVILEGES ... IN SCHEMA does not cancel a global default."""
    sql = MIGRATION.read_text()
    assert "d.defaclnamespace = 0" in sql
    assert "global default ACL" in sql
    assert "REVOKE %s ON TABLES FROM %I" in sql
    # the global stop must run before the schema-specific revoke loop
    assert sql.index("global default ACL") < sql.index("IN SCHEMA audit")

    sql = ROLLBACK.read_text()
    assert "GRANT UPDATE, DELETE" in sql
